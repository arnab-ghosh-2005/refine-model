"""Anthropic Claude Haiku semantic guidance provider."""
from __future__ import annotations

import json
import os
import random
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor


HAIKU_MODEL = "claude-haiku-5-5"
DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_API_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 8192
RETRYABLE_STATUS = {429, 502, 503, 529}
MAX_RETRIES = 5
BASE_BACKOFF_SECONDS = 1.0
MAX_BACKOFF_SECONDS = 30.0
ISSUE_TYPES = {
    "none", "missing_facts", "numerical_relationship", "currency",
    "entity_or_actor", "responsibility", "terminology", "citation",
    "semantic_distortion", "fabricated_claim", "timeline", "grammar",
    "redundant_content",
}


class AnthropicSemanticProvider:
    def __init__(
        self,
        api_key=None,
        model=None,
        base_url=None,
        api_version=None,
        timeout=None,
        max_retries=MAX_RETRIES,
        batch_size=8,
        max_tokens=None,
        max_parallel_requests=4,
        transport=None,
        sleep=time.sleep,
        rand=random.random,
    ):
        self.api_key = api_key if api_key is not None else os.getenv("ANTHROPIC_API_KEY", "")
        self.model = model or os.getenv("ANTHROPIC_MODEL", HAIKU_MODEL)
        self.base_url = (base_url or os.getenv(
            "ANTHROPIC_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        self.api_version = api_version or os.getenv(
            "ANTHROPIC_API_VERSION", DEFAULT_API_VERSION)
        self.timeout = float(timeout or os.getenv("ANTHROPIC_TIMEOUT_SECONDS", "30"))
        self.max_retries = int(max_retries)
        self.batch_size = int(batch_size)
        self.max_parallel_requests = max(1, int(max_parallel_requests))
        self.max_tokens = int(
            max_tokens or os.getenv("ANTHROPIC_MAX_TOKENS", str(DEFAULT_MAX_TOKENS)))
        self.transport = transport or urllib.request.urlopen
        self.sleep = sleep
        self.rand = rand
        self.usage_lock = threading.Lock()
        self.usage = {
            "requests": 0,
            "retries": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }

    def _backoff_delay(self, attempt, retry_after=None):
        """Exponential backoff with jitter for 429/529 rate-limit and overload responses."""
        if retry_after is not None:
            try:
                return max(0.0, min(MAX_BACKOFF_SECONDS, float(retry_after)))
            except (TypeError, ValueError):
                pass
        base = min(MAX_BACKOFF_SECONDS, BASE_BACKOFF_SECONDS * (2 ** attempt))
        jitter = base * 0.5 * float(self.rand())
        return min(MAX_BACKOFF_SECONDS, base + jitter)

    @staticmethod
    def _retry_after(exc):
        headers = getattr(exc, "headers", None)
        if headers is None:
            return None
        try:
            return headers.get("Retry-After")
        except Exception:
            return None

    def _headers(self):
        """Build request headers.

        An API key is optional because third-party local gateways may not
        require authentication. When a key is configured it is sent; when
        unset, the request omits the ``x-api-key`` header instead of failing.
        """
        headers = {
            "content-type": "application/json",
            "anthropic-version": self.api_version,
        }
        if self.api_key:
            headers["x-api-key"] = self.api_key
        return headers

    def _request(self, method, path, body=None):
        url = self.base_url + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            url, data=data, method=method, headers=self._headers())
        last_error = None
        for attempt in range(self.max_retries):
            try:
                with self.usage_lock:
                    self.usage["requests"] += 1
                with self.transport(request, timeout=self.timeout) as response:
                    raw = response.read().decode("utf-8")
                return json.loads(raw)
            except urllib.error.HTTPError as exc:
                last_error = exc
                status = exc.code
                if status not in RETRYABLE_STATUS:
                    raise RuntimeError("Anthropic HTTP %d" % status) from exc
                with self.usage_lock:
                    self.usage["retries"] += 1
                if attempt + 1 < self.max_retries:
                    self.sleep(self._backoff_delay(attempt, self._retry_after(exc)))
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                last_error = exc
                with self.usage_lock:
                    self.usage["retries"] += 1
                if attempt + 1 < self.max_retries:
                    self.sleep(self._backoff_delay(attempt))
        raise RuntimeError("Anthropic request failed after retries: %s" % last_error)

    def verify_model_availability(self):
        data = self._request("GET", "/v1/models?limit=1000")
        rows = data.get("data", []) if isinstance(data, dict) else []
        ids = {row.get("id") for row in rows if isinstance(row, dict)}
        return self.model in ids

    def _extract_text(self, data):
        content = data.get("content", []) if isinstance(data, dict) else []
        text = "".join(
            block.get("text", "") for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
        usage = data.get("usage", {}) if isinstance(data, dict) else {}
        with self.usage_lock:
            self.usage["input_tokens"] += int(usage.get("input_tokens", 0))
            self.usage["output_tokens"] += int(usage.get("output_tokens", 0))
        return text

    def reset_usage(self):
        with self.usage_lock:
            self.usage = {
                "requests": 0,
                "retries": 0,
                "input_tokens": 0,
                "output_tokens": 0,
            }

    def _build_prompt(self, items):
        payload = [
            {
                "id": item["id"],
                "original": item["original"],
                "damaged": item["damaged"],
            }
            for item in items
        ]
        return (
            "Compare each original source sentence with its damaged sentence.\n"
            "Return JSON only: {\"results\":[{\"id\":\"...\","
            "\"has_semantic_error\":true,\"issue_type\":\"...\",\"confidence\":0.0,"
            "\"edits\":[{\"find\":\"exact damaged substring\",\"replace\":\"source text\"}]}]}.\n"
            "issue_type: none, missing_facts, numerical_relationship, currency, "
            "entity_or_actor, responsibility, terminology, citation, "
            "semantic_distortion, fabricated_claim, timeline, grammar, redundant_content.\n"
            "Use edits for every error. Prefer short exact find-and-replace edits. "
            "An empty original means no source counterpart; use redundant_content "
            "and replace the exact damaged sentence with an empty string. "
            "Do not invent facts or change valid wording.\n"
            "Input:\n" + json.dumps(payload, ensure_ascii=False)
        )

    def _validate_result(self, result, expected_id):
        if not isinstance(result, dict) or result.get("id") != expected_id:
            raise ValueError("invalid result id")
        if not isinstance(result.get("has_semantic_error"), bool):
            raise ValueError("has_semantic_error must be boolean")
        issue = result.get("issue_type")
        if issue not in ISSUE_TYPES:
            raise ValueError("invalid issue_type")
        confidence = result.get("confidence")
        if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
        evidence = result.get("evidence")
        if evidence is None:
            evidence = "Source-grounded %s issue detected." % issue
        if not isinstance(evidence, str):
            raise ValueError("evidence must be a string")
        correction_instruction = result.get("correction_instruction")
        if correction_instruction is None:
            correction_instruction = (
                "Apply the listed structured edits."
                if result["has_semantic_error"] else "No change required."
            )
        if not isinstance(correction_instruction, str):
            raise ValueError("correction_instruction must be a string")
        preserve = result.get("preserve", [])
        if not isinstance(preserve, list) or not all(isinstance(x, str) for x in preserve):
            raise ValueError("preserve must be a list of strings")
        if result["has_semantic_error"] != (issue != "none"):
            raise ValueError("has_semantic_error and issue_type disagree")
        edits = result.get("edits", [])
        if edits is None:
            edits = []
        if not isinstance(edits, list):
            raise ValueError("edits must be a list")
        clean_edits = []
        for edit in edits:
            if not isinstance(edit, dict):
                raise ValueError("each edit must be an object")
            find = edit.get("find")
            replace = edit.get("replace")
            if not isinstance(find, str) or not find.strip():
                raise ValueError("edit find must be a non-empty string")
            if not isinstance(replace, str):
                raise ValueError("edit replace must be a string")
            clean_edits.append({"find": find, "replace": replace})
        if not result["has_semantic_error"]:
            clean_edits = []
        return {
            "id": expected_id,
            "has_semantic_error": result["has_semantic_error"],
            "issue_type": issue,
            "confidence": float(confidence),
            "evidence": evidence.strip(),
            "correction_instruction": correction_instruction.strip(),
            "preserve": preserve,
            "edits": clean_edits,
        }

    def _detect_batch_once(self, batch):
        results = []
        body = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [{"role": "user", "content": self._build_prompt(batch)}],
        }
        data = self._request("POST", "/v1/messages", body)
        stop_reason = data.get("stop_reason") if isinstance(data, dict) else None
        if stop_reason not in (None, "end_turn"):
            raise RuntimeError("Anthropic incomplete response: %s" % stop_reason)
        text = self._extract_text(data)
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise RuntimeError("Anthropic returned invalid JSON") from exc
        rows = parsed.get("results") if isinstance(parsed, dict) else None
        if not isinstance(rows, list) or len(rows) != len(batch):
            raise RuntimeError("Anthropic JSON result count mismatch")
        by_id = {row.get("id"): row for row in rows if isinstance(row, dict)}
        for item in batch:
            results.append(self._validate_result(by_id.get(item["id"]), item["id"]))
        return results

    def detect_batch(self, items):
        batches = [
            items[start:start + self.batch_size]
            for start in range(0, len(items), self.batch_size)
        ]
        if len(batches) <= 1:
            return self._detect_batch_once(batches[0]) if batches else []
        with ThreadPoolExecutor(
                max_workers=min(self.max_parallel_requests, len(batches))) as executor:
            batch_results = list(executor.map(self._detect_batch_once, batches))
        results = []
        for rows in batch_results:
            results.extend(rows)
        return results
