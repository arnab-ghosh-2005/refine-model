"""Regression tests: batch failure isolation, bounded row retries, no caching of fallbacks,
and thread-safe pipeline bookkeeping. All provider traffic is mocked."""
import json
import os
import sys
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "_diag", "semantic_recovery"))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..")))

from engine.anthropic_semantic import AnthropicSemanticProvider  # noqa: E402
from engine.semantic_recovery import (  # noqa: E402
    HeuristicFallbackProvider, SemanticRecoveryPipeline, SemanticValidator)


def good_row(item_id, issue="none"):
    return {
        "id": item_id,
        "has_semantic_error": issue != "none",
        "issue_type": issue,
        "confidence": 0.9,
        "evidence": "ok",
        "correction_instruction": "ok",
        "preserve": [],
        "edits": [],
    }


class FakeResponse:
    def __init__(self, text):
        self.text = text

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return json.dumps({
            "content": [{"type": "text", "text": self.text}],
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }).encode("utf-8")


class ScriptedTransport:
    """Answers each request by the item ids it contains, using a per-id script.

    ``script[id]`` is a list of row-behaviours consumed one per attempt:
    ``"ok"``, ``"bad"`` (contradictory row) or ``"missing"`` (row omitted).
    """

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.lock = threading.Lock()
        self.requests = []

    def __call__(self, request, timeout):
        body = json.loads(request.data.decode("utf-8"))
        prompt = body["messages"][0]["content"]
        payload = json.loads(prompt[prompt.index("Input:\n") + len("Input:\n"):])
        ids = [p["id"] for p in payload]
        rows = []
        with self.lock:
            self.requests.append(ids)
            for item_id in ids:
                behaviour = self.script.get(item_id, ["ok"]).pop(0) if self.script.get(item_id) else "ok"
                if behaviour == "missing":
                    continue
                row = good_row(item_id)
                if behaviour == "bad":
                    row = dict(row, has_semantic_error=False, issue_type="grammar")
                rows.append(row)
        return FakeResponse(json.dumps({"results": rows}))


def make_provider(transport, batch_size=2, parallel=4):
    return AnthropicSemanticProvider(
        api_key="test-secret", model="m", batch_size=batch_size,
        max_parallel_requests=parallel, transport=transport,
        sleep=lambda _: None, rand=lambda: 0.0, max_retries=3, max_tokens=4096)


def items(n):
    return [{"id": "i%d" % k, "original": "The budget is %d." % k,
             "damaged": "The budget is %d." % k} for k in range(n)]


class BatchIsolationTests(unittest.TestCase):
    def test_contradictory_row_does_not_discard_other_batches(self):
        transport = ScriptedTransport({"i3": ["bad", "bad", "bad"]})
        provider = make_provider(transport, batch_size=2)
        rows, errors = provider.detect_batch_partial(items(8))
        self.assertEqual(len(rows), 8)
        self.assertIn("i3", errors)
        self.assertIsNone(rows[3])
        for index in (0, 1, 2, 4, 5, 6, 7):
            self.assertIsNotNone(rows[index], index)
            self.assertEqual(rows[index]["id"], "i%d" % index)

    def test_strict_detect_batch_still_raises_on_invalid_row(self):
        transport = ScriptedTransport({"i0": ["bad", "bad", "bad"]})
        provider = make_provider(transport, batch_size=2)
        with self.assertRaisesRegex(ValueError, "disagree"):
            provider.detect_batch(items(2))

    def test_retry_is_limited_to_failed_rows_and_bounded(self):
        transport = ScriptedTransport({"i1": ["bad", "ok"]})
        provider = make_provider(transport, batch_size=3)
        rows, errors = provider.detect_batch_partial(items(3))
        self.assertEqual(errors, {})
        self.assertTrue(all(row is not None for row in rows))
        # First request carries all three rows; the single retry carries only i1.
        self.assertEqual(transport.requests[0], ["i0", "i1", "i2"])
        self.assertEqual(transport.requests[1], ["i1"])
        self.assertEqual(len(transport.requests), 2)

    def test_persistently_bad_row_is_bounded_and_does_not_retry_forever(self):
        transport = ScriptedTransport({"i0": ["bad"] * 50})
        provider = make_provider(transport, batch_size=2)
        rows, errors = provider.detect_batch_partial(items(2))
        self.assertIsNone(rows[0])
        self.assertIsNotNone(rows[1])
        # ROW_RETRY_ATTEMPTS = 3 total attempts for the failing row.
        self.assertLessEqual(len(transport.requests), 3)

    def test_parallel_batches_preserve_input_order(self):
        transport = ScriptedTransport({})
        provider = make_provider(transport, batch_size=2, parallel=4)
        rows, errors = provider.detect_batch_partial(items(10))
        self.assertEqual(errors, {})
        self.assertEqual([r["id"] for r in rows], ["i%d" % k for k in range(10)])


class NoFallbackCachingTests(unittest.TestCase):
    def test_failed_provider_row_is_not_cached_and_fallback_is_not_reused(self):
        class RowFailProvider:
            def __init__(self):
                self.calls = 0

            def detect_batch_partial(self, batch):
                self.calls += 1
                return [None] * len(batch), {item["id"]: ValueError("bad") for item in batch}

            def detect_batch(self, batch):
                raise ValueError("bad")

        class Rewriter:
            def rewrite(self, *a, **k):
                return None

        provider = RowFailProvider()
        pipeline = SemanticRecoveryPipeline(
            provider, Rewriter(), SemanticValidator(), max_rewrites=0,
            fallback_provider=HeuristicFallbackProvider())
        item = {"id": "x", "original": "The budget is 20 million.",
                "damaged": "The budget is 30 million."}
        pipeline.process_batch([item])
        pipeline.process_batch([item])
        # Fallback instruction must not be stored: second batch re-asks the provider.
        self.assertEqual(provider.calls, 2)
        self.assertEqual(pipeline.metrics["cache_hits"], 0)
        self.assertEqual(len(pipeline.cache), 0)
        self.assertEqual(pipeline.metrics["provider_fallbacks"], 2)

    def test_failed_row_does_not_discard_sibling_provider_results(self):
        class Provider:
            def detect_batch_partial(self, batch):
                rows = []
                errors = {}
                for index, item in enumerate(batch):
                    if index == 0:
                        rows.append(None)
                        errors[item["id"]] = ValueError("bad row")
                    else:
                        rows.append(good_row(item["id"]))
                return rows, errors

            def detect_batch(self, batch):
                raise AssertionError("strict path must not be used")

        class Rewriter:
            def rewrite(self, *a, **k):
                return None

        pipeline = SemanticRecoveryPipeline(
            Provider(), Rewriter(), SemanticValidator(), max_rewrites=0,
            fallback_provider=HeuristicFallbackProvider())
        batch = [
            {"id": "a", "original": "The budget is 20.", "damaged": "The budget is 20."},
            {"id": "b", "original": "The budget is 20.", "damaged": "The budget is 20."},
        ]
        results = pipeline.process_batch(batch)
        self.assertEqual([r["id"] for r in results], ["a", "b"])
        self.assertEqual(pipeline.metrics["provider_fallbacks"], 1)
        self.assertEqual(len(pipeline.cache), 1)


class ThreadSafetyTests(unittest.TestCase):
    def test_concurrent_cache_and_metrics_updates_are_consistent(self):
        class Provider:
            def detect_batch(self, batch):
                return [good_row(item["id"]) for item in batch]

        pipeline = SemanticRecoveryPipeline(
            Provider(), object(), SemanticValidator(), max_rewrites=0,
            cache_max_entries=10000)
        errors = []

        def worker(offset):
            try:
                for k in range(200):
                    pipeline._cached_instruction("o%d" % (offset * 1000 + k), "d")
                    pipeline._store_instruction(
                        "o%d" % (offset * 1000 + k), "d", good_row("x"))
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(pipeline.metrics["cache_misses"], 8 * 200)
        self.assertEqual(len(pipeline.cache), 8 * 200)

    def test_usage_is_counted_across_parallel_batches(self):
        transport = ScriptedTransport({})
        provider = make_provider(transport, batch_size=1, parallel=4)
        provider.detect_batch_partial(items(12))
        self.assertEqual(provider.usage["requests"], 12)


if __name__ == "__main__":
    unittest.main()
