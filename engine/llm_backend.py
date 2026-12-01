"""Generic LLM backend for an external gateway (e.g. Claude Sonnet via a proxy).

Reuses the Gemini backend's grouping, fallback and judging logic; only the HTTP call differs.
Configure with environment variables (never hard-code keys):

  LLM_BASE_URL   full endpoint URL from your gateway, e.g.
                 https://gateway.example.com/v1/messages   (protocol "anthropic")
                 https://gateway.example.com/v1/chat/completions   (protocol "openai")
  LLM_API_KEY    the gateway key
  LLM_MODEL      exact model id the gateway expects (e.g. the Claude Sonnet 4.6 id it lists)
  LLM_PROTOCOL   "anthropic" (default) or "openai"
  LLM_AUTH_HEADER  optional, header name for the key (default x-api-key for anthropic,
                   Authorization Bearer for openai)

Results are model judgments and can vary between runs.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from engine.gemini_backend import GeminiBackends

# Shared by all jobs: at most LLM_MAX_INFLIGHT gateway requests run at once.
# Jobs still run in parallel; extra requests wait their turn instead of hitting 429/529.
_INFLIGHT = threading.BoundedSemaphore(max(1, int(os.getenv("LLM_MAX_INFLIGHT", "4"))))


class LLMBackends(GeminiBackends):
    def __init__(self, cfg, log=print):
        super().__init__(cfg, log)
        self.url = os.getenv("LLM_BASE_URL", "").strip()
        self.key = os.getenv("LLM_API_KEY", "").strip()
        self.model = os.getenv("LLM_MODEL", "").strip()
        self.protocol = os.getenv("LLM_PROTOCOL", "anthropic").strip().lower()
        self.auth_header = os.getenv("LLM_AUTH_HEADER", "").strip()

    # ------------------------------------------------------------------ setup
    def load(self):
        missing = [n for n, v in (("LLM_BASE_URL", self.url), ("LLM_API_KEY", self.key),
                                  ("LLM_MODEL", self.model)) if not v]
        if missing:
            raise RuntimeError("missing environment variable(s): %s" % ", ".join(missing))
        if self.protocol not in ("anthropic", "openai"):
            raise RuntimeError("LLM_PROTOCOL must be 'anthropic' or 'openai'")
        try:
            self._call("Reply with the single word: ok")
            self.status["llm"] = "OK  (%s via %s)" % (self.model, self.protocol)
        except Exception as e:
            msg = str(e)[:200]
            # Wrong key, model or URL: stop. Gateway busy (5xx / 529) or network trouble: start anyway,
            # and jobs retry on their own once the gateway recovers.
            if re.search(r"LLM HTTP 4\d\d", msg):
                raise RuntimeError("LLM gateway check failed: %s" % msg)
            self.log("WARNING: LLM gateway not answering at startup (%s); starting anyway" % msg[:120])
            self.status["llm"] = "UNVERIFIED  (gateway busy at startup; jobs will retry)"
        self.status["grammar / clarity model"] = "OK  (%s)" % self.model
        self.status["meaning similarity"] = "OK  (LLM judge %s)" % self.model
        self.status["NLI meaning check"] = "OK  (LLM judge %s)" % self.model
        self.status["LanguageTool grammar"] = "OFF (LLM mode)"
        return self

    # ------------------------------------------------------------------ HTTP
    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.protocol == "anthropic":
            h[self.auth_header or "x-api-key"] = self.key
            h["anthropic-version"] = "2023-06-01"
        else:
            h[self.auth_header or "Authorization"] = (self.key if self.auth_header else "Bearer " + self.key)
        return h

    def _body(self, prompt):
        if self.protocol == "anthropic":
            return {"model": self.model, "max_tokens": 4096, "temperature": 0,
                    "messages": [{"role": "user", "content": prompt}]}
        return {"model": self.model, "temperature": 0,
                "messages": [{"role": "user", "content": prompt}]}

    def _extract(self, data):
        if self.protocol == "anthropic":
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text").strip()
        return data["choices"][0]["message"]["content"].strip()

    def _call(self, prompt, json_out=False):
        if json_out:
            prompt += "\n\nReply with valid JSON only, no prose or code fences."
        req = urllib.request.Request(self.url, data=json.dumps(self._body(prompt)).encode("utf-8"),
                                     method="POST", headers=self._headers())
        last = None
        t0 = time.time()
        for attempt in range(4):
            try:
                with _INFLIGHT, urllib.request.urlopen(req, timeout=120) as r:
                    out = self._extract(json.loads(r.read().decode("utf-8")))
                self.log("LLM %s ok in %.1fs (%d chars out)" % (self.model, time.time() - t0, len(out)))
                return out
            except urllib.error.HTTPError as e:
                last = e
                self.log("LLM HTTP %d from gateway (attempt %d)" % (e.code, attempt + 1))
                if e.code in (400, 401, 403, 404):
                    raise RuntimeError("LLM HTTP %d: %s" % (e.code, e.read()[:200]))
                time.sleep(2 ** attempt)   # 429 / 5xx: back off and retry
            except (urllib.error.URLError, KeyError, IndexError, ValueError, TypeError) as e:
                last = e
                self.log("LLM request error (attempt %d): %s" % (attempt + 1, str(e)[:120]))
                time.sleep(2 ** attempt)
        raise RuntimeError("LLM request failed after retries: %s" % last)

    def _json(self, prompt):
        text = self._call(prompt, json_out=True)
        start, end = text.find("{"), text.rfind("}")
        try:
            return json.loads(text[start:end + 1]) if start != -1 else None
        except ValueError:
            return None
