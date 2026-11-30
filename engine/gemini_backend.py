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
    def rewrite(self, sentences, prompt):
        """`prompt` is the engine's instruction prefix. Each sentence is corrected separately
        and returned as one string, with no added content."""
        out = []
        for s in sentences:
            instruction = prompt.strip().rstrip(":")
            q = (
                "You are editing one sentence from an academic assignment.\n"
                "Task: %s.\n"
                "Rules: keep the same meaning, facts, numbers, names, citations, quotes, and technical terms. "
                "Do not add or remove claims. Keep the same language variant (UK or US spelling). "
                "If the sentence is already fine, return it unchanged.\n"
                "Return only the edited sentence, nothing else.\n\n"
                "Sentence: %s" % (instruction, s))
            try:
                res = self._call(q)
            except RuntimeError as e:
                self.log("  Gemini rewrite skipped one sentence: %s" % str(e)[:120])
                res = None
            out.append(res.strip().strip('"') if res else None)
        return out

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
        out = []
        for a, b in zip(A, B):
            if not b:
                out.append(0.0)
                continue
            q = "%s\n\nORIGINAL: %s\nCANDIDATE: %s" % (instruction, a, b)
            try:
                res = self._json(q) or {}
                score = float(res.get("score", 0.0))
            except (RuntimeError, TypeError, ValueError):
                score = 0.0   # on failure, roll the edit back rather than apply it unchecked
            out.append(max(0.0, min(1.0, score)))
        return out

    # ------------------------------------------------------------------ grammar tool (unused)
    def lt_matches(self, s):
        return []
