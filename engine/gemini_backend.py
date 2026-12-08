"""Gemini-only backend. Replaces the local models (LanguageTool, coedit rewrite, MiniLM similarity,
NLI) with calls to the Gemini API. Needs only GEMINI_API_KEY; no torch, no model downloads.

Implements the same methods refine_engine calls on Backends:
  rewrite(sentences, prompt) -> list of candidate strings (or None)
  similarity(A, B)           -> list of floats in [0, 1]
  entailment(A, B)           -> list of floats in [0, 1] (or None for each pair if disabled)
  lt_matches(s)              -> [] (grammar comes from the rewrite step instead)

Results are model judgments, not repeatable scores: they can vary between runs.
"""
import json
import os
import time
import urllib.error
import urllib.request

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"
# Rewrite requests carry this many consecutive sentences at most (one paragraph in practice).
GROUP_MAX_SENTENCES = 40
GROUP_MAX_WORDS = 1500
JUDGE_BATCH = 20   # sentence pairs per meaning-check request
REWRITE_WORKERS = 4  # sections rewritten at the same time


class GeminiBackends:
    def __init__(self, cfg, log=print):
        self.cfg, self.log = cfg, log
        self.model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        self.key = os.getenv("GEMINI_API_KEY", "").strip()
        # The engine checks `rw is not None` before rewriting and `lt is not None` before grammar
        # checks, so both are set to this object to switch those steps on (rewrite does the work).
        self.st = self.nli = self.tok = None
        self.rw = self
        self.lt = None
        self.rewrite_all = True   # engine reads this: send every body sentence to Gemini
        self.status = {}
        self.device = "cpu"

    # ------------------------------------------------------------------ setup
    def load(self):
        if not self.key:
            raise RuntimeError("GEMINI_API_KEY is not set")
        try:
            self._call("Reply with the single word: ok")
            self.status["gemini"] = "OK  (%s)" % self.model
        except Exception as e:
            raise RuntimeError("Gemini check failed: %s" % str(e)[:200])
        self.status["grammar / clarity model"] = "OK  (Gemini %s)" % self.model
        self.status["meaning similarity"] = "OK  (Gemini judge %s)" % self.model
        self.status["NLI meaning check"] = "OK  (Gemini judge %s)" % self.model
        self.status["LanguageTool grammar"] = "OFF (Gemini mode)"
        return self

    # ------------------------------------------------------------------ HTTP
    def _call(self, prompt, json_out=False):
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0}}
        if json_out:
            body["generationConfig"]["responseMimeType"] = "application/json"
        req = urllib.request.Request(
            API_URL % self.model, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": self.key})
        last = None
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    data = json.loads(r.read().decode("utf-8"))
                parts = data["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in parts).strip()
            except urllib.error.HTTPError as e:
                last = e
                if e.code in (400, 401, 403, 404):
                    raise RuntimeError("Gemini HTTP %d: %s" % (e.code, e.read()[:200]))
                time.sleep(2 ** attempt)   # 429 / 5xx: back off and retry
            except (urllib.error.URLError, KeyError, IndexError, ValueError) as e:
                last = e
                time.sleep(2 ** attempt)
        raise RuntimeError("Gemini request failed after retries: %s" % last)

    def _json(self, prompt):
        text = self._call(prompt, json_out=True)
        try:
            return json.loads(text)
        except ValueError:
            return None

    # ------------------------------------------------------------------ grammar / clarity
    def rewrite(self, sentences, prompt, sections=None):
        """`prompt` is the engine's instruction prefix. Sentences from the same section are sent
        together (up to GROUP_MAX_SENTENCES / GROUP_MAX_WORDS per request), so a section costs a
        few API calls instead of one per sentence. If a grouped reply is not a list of the same
        length, those sentences are sent one at a time instead."""
        instruction = prompt.strip().rstrip(":")
        out = [None] * len(sentences)
        from concurrent.futures import ThreadPoolExecutor

        def run(idxs):
            group = [sentences[i] for i in idxs]
            res = self._rewrite_group(group, instruction) if len(group) > 1 else None
            if res is None:
                res = [self._rewrite_one(s, instruction) for s in group]
            return idxs, res

        with ThreadPoolExecutor(max_workers=REWRITE_WORKERS) as pool:
            for idxs, res in pool.map(run, self._groups(sentences, sections)):
                for i, r in zip(idxs, res):
                    out[i] = r
        return out

    def _groups(self, sentences, sections=None):
        groups, cur, words = [], [], 0
        for i, s in enumerate(sentences):
            n = len(s.split())
            new_section = sections is not None and cur and sections[i] != sections[cur[-1]]
            if cur and (new_section or len(cur) >= GROUP_MAX_SENTENCES or words + n > GROUP_MAX_WORDS):
                groups.append(cur)
                cur, words = [], 0
            cur.append(i)
            words += n
        if cur:
            groups.append(cur)
        return groups

    _RULES = (
        "Rules: keep the same meaning, facts, numbers, names, citations, quotes, and technical terms. "
        "Do not add or remove claims. Keep the same language variant (UK or US spelling). "
        "If a sentence is already fine, return it unchanged. Do not merge, split, or drop sentences. "
        "Write clear, natural academic prose with varied but not artificial sentence rhythm. "
        "Avoid generic AI-writing formulas, repeated stock phrases and overly symmetrical constructions. "
        "Academic style: write in active voice (for example 'The study found' not 'It was found by the study'). "
        "Do not use question words (what, why, how, when, where, which) as questions or openers; "
        "rewrite them as statements. "
        "Use simple past or present tense; do not use continuous (progressive) tense such as "
        "'is being', 'was being', 'has been ...ing' or 'are doing'. "
        "Do not start a sentence with 'As', 'Such as', 'Note', 'Note that' or 'Note:'; "
        "rephrase the opening so the sentence states its point directly. "
        "Keep each sentence concise: remove filler and repeated words, and aim for about 25 words or fewer, "
        "while keeping the same meaning and the same number of sentences. "
        "Remove assumption wording (for example 'it is assumed', 'obviously', 'clearly', 'of course', "
        "'everyone knows') and state the point directly, without adding new claims. "
        "Never place an in-text citation in the middle of a sentence; if the sentence has one, "
        "keep it at the end of the sentence, before the full stop. Do not repeat the same citation "
        "within one sentence.")

    def _rewrite_one(self, s, instruction):
        q = ("You are editing one sentence from an academic assignment.\n"
             "Task: %s.\n%s\n"
             "Return only the edited sentence, nothing else.\n\n"
             "Sentence: %s" % (instruction, self._RULES, s))
        try:
            res = self._call(q)
        except RuntimeError as e:
            self.log("  Gemini rewrite skipped one sentence: %s" % str(e)[:120])
            return None
        return res.strip().strip('"') if res else None

    def _rewrite_group(self, group, instruction):
        """One request for several sentences. Returns None unless the reply matches in count."""
        numbered = "\n".join("%d. %s" % (i + 1, s) for i, s in enumerate(group))
        q = ("You are editing sentences from an academic assignment.\n"
             "Task: %s.\n%s\n"
             "Return JSON: {\"sentences\": [...]} with exactly %d strings, in the same order, "
             "one per numbered input sentence.\n\n"
             "Sentences:\n%s" % (instruction, self._RULES, len(group), numbered))
        try:
            res = self._json(q)
        except RuntimeError as e:
            self.log("  Gemini grouped rewrite failed, retrying one by one: %s" % str(e)[:120])
            return None
        items = res.get("sentences") if isinstance(res, dict) else None
        if not isinstance(items, list) or len(items) != len(group) or not all(isinstance(x, str) for x in items):
            self.log("  Gemini grouped reply mismatched, retrying one by one")
            return None
        return [x.strip() or None for x in items]

    # ------------------------------------------------------------------ meaning
    def similarity(self, A, B):
        """Gemini rates how well each candidate keeps the original meaning, 0.00 to 1.00."""
        if not A:
            return []
        return self._judge(A, B, "meaning_score",
                           "Rate from 0.00 to 1.00 how much of the ORIGINAL sentence's meaning, facts, "
                           "numbers and claims the CANDIDATE keeps. 1.00 = identical meaning; "
                           "0.00 = unrelated. Return JSON: {\"score\": <number>}.")

    def entailment(self, A, B):
        """Gemini rates whether the candidate is entailed by the original, and vice versa."""
        if not A:
            return []
        return self._judge(A, B, "entailment_score",
                           "Rate from 0.00 to 1.00 how strongly the ORIGINAL sentence and the CANDIDATE "
                           "sentence entail each other (mutual entailment; a paraphrase scores high, "
                           "an added or dropped claim scores low). Return JSON: {\"score\": <number>}.")

    def _judge(self, A, B, key, instruction):
        """Scores each (A, B) pair. Pairs are sent in chunks of JUDGE_BATCH, one request per chunk."""
        out = [0.0] * len(A)
        todo = [i for i, b in enumerate(B) if b]
        for start in range(0, len(todo), JUDGE_BATCH):
            chunk = todo[start:start + JUDGE_BATCH]
            pairs = "\n".join("%d. ORIGINAL: %s\n   CANDIDATE: %s" % (k + 1, A[i], B[i])
                              for k, i in enumerate(chunk))
            q = ("%s\n\nScore each numbered pair separately. Return JSON: {\"scores\": [..]} with exactly %d "
                 "numbers, in order.\n\n%s" % (instruction, len(chunk), pairs))
            scores = None
            try:
                res = self._json(q) or {}
                s = res.get("scores") if isinstance(res, dict) else None
                if isinstance(s, list) and len(s) == len(chunk):
                    scores = [float(x) for x in s]
            except (RuntimeError, TypeError, ValueError):
                scores = None
            if scores is None:
                # Reply did not match: score each pair on its own (same rubric as before).
                scores = []
                for i in chunk:
                    try:
                        res = self._json("%s\n\nORIGINAL: %s\nCANDIDATE: %s" % (instruction, A[i], B[i])) or {}
                        scores.append(float(res.get("score", 0.0)))
                    except (RuntimeError, TypeError, ValueError):
                        scores.append(0.0)   # on failure, roll the edit back rather than apply it unchecked
            for i, sc in zip(chunk, scores):
                out[i] = max(0.0, min(1.0, sc))
        return out

    # ------------------------------------------------------------------ grammar tool (unused)
    def lt_matches(self, s):
        return []
