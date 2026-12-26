"""Mocked Claude guidance and source-grounded recovery pipeline tests."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
DIAG = os.path.join(HERE, "..", "..", "_diag", "semantic_recovery")
sys.path.insert(0, DIAG)

from engine.anthropic_semantic import (  # noqa: E402
    HAIKU_MODEL, AnthropicSemanticProvider)
from engine.semantic_recovery import (  # noqa: E402
    HeuristicFallbackProvider, LocalFlanRewriter, SemanticRecoveryPipeline,
    SemanticValidator, TARGET_PROMPT_STRUCTURED, TARGET_PROMPT_STRUCTURED_RETRY,
    apply_minimal_edits, format_structured_instruction, recover_document)
import engine.dual_document_recovery as DR  # noqa: E402
import engine.refine_engine as E  # noqa: E402


class MockResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class MockTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append((request, timeout))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return MockResponse(response)


class AnthropicSemanticProviderTests(unittest.TestCase):
    def test_official_haiku_id_and_model_availability(self):
        transport = MockTransport([{
            "data": [{"id": "claude-haiku-5-5", "lifecycle": "active"}],
        }])
        provider = AnthropicSemanticProvider(
            api_key="test-secret", model=HAIKU_MODEL,
            transport=transport, sleep=lambda _: None)
        self.assertEqual(HAIKU_MODEL, "claude-haiku-5-5")
        self.assertTrue(provider.verify_model_availability())
        self.assertEqual(provider.model, "claude-haiku-5-5")

    def test_authorised_gateway_base_url_is_supported(self):
        transport = MockTransport([{"data": [{"id": "claude-haiku-5-5"}]}])
        provider = AnthropicSemanticProvider(
            api_key="test-secret", model=HAIKU_MODEL,
            base_url="https://gateway.example/v1",
            transport=transport, sleep=lambda _: None)
        self.assertTrue(provider.verify_model_availability())
        request = transport.requests[0][0]
        self.assertEqual(request.full_url,
                         "https://gateway.example/v1/v1/models?limit=1000")

    def test_local_gateway_base_url_without_v1_joins_endpoints(self):
        gateway_model = (
            "anthropic/custom_2b74daf36cd54b5c9ddf0dab93090999/"
            "claude-haiku-5.5"
        )
        payload = {
            "content": [{"type": "text", "text": json.dumps({"results": [{
                "id": "1", "has_semantic_error": False, "issue_type": "none",
                "confidence": 1.0, "evidence": "none",
                "correction_instruction": "No correction required.",
                "preserve": [],
            }]})}],
            "stop_reason": "end_turn",
            "usage": {},
        }
        transport = MockTransport([
            {"data": [{"id": gateway_model,
                       "owned_by": "free-claude-code"}]},
            payload,
        ])
        provider = AnthropicSemanticProvider(
            api_key="", model=gateway_model,
            base_url="http://127.0.0.1:8082",
            transport=transport, sleep=lambda _: None)
        self.assertTrue(provider.verify_model_availability())
        provider.detect_batch([{"id": "1", "original": "A", "damaged": "A"}])
        model_request, messages_request = (
            transport.requests[0][0], transport.requests[1][0])
        self.assertEqual(
            model_request.full_url,
            "http://127.0.0.1:8082/v1/models?limit=1000")
        self.assertEqual(
            messages_request.full_url,
            "http://127.0.0.1:8082/v1/messages")
        self.assertNotIn("x-api-key", model_request.headers)
        self.assertNotIn("x-api-key", messages_request.headers)
        lower_headers = {k.lower() for k in model_request.headers}
        self.assertIn("anthropic-version", lower_headers)

    def test_gateway_model_id_comes_from_environment(self):
        previous_model = os.environ.get("ANTHROPIC_MODEL")
        gateway_model = (
            "anthropic/custom_2b74daf36cd54b5c9ddf0dab93090999/"
            "claude-haiku-5.5"
        )
        os.environ["ANTHROPIC_MODEL"] = gateway_model
        try:
            provider = AnthropicSemanticProvider(
                api_key="", transport=MockTransport([]),
                sleep=lambda _: None)
            self.assertEqual(provider.model, gateway_model)
        finally:
            if previous_model is None:
                os.environ.pop("ANTHROPIC_MODEL", None)
            else:
                os.environ["ANTHROPIC_MODEL"] = previous_model

    def test_minimal_edit_result_validation_and_parsing(self):
        provider = AnthropicSemanticProvider(
            api_key="test-secret", transport=MockTransport([]),
            sleep=lambda _: None)
        base = {
            "id": "1",
            "has_semantic_error": True,
            "issue_type": "currency",
            "confidence": 0.98,
            "evidence": "currency changed",
            "correction_instruction": "Restore the original currency.",
            "preserve": ["figures"],
            "edits": [{"find": "$2.4 million", "replace": "£2.4 million"}],
        }
        row = provider._validate_result(base, "1")
        self.assertEqual(
            row["edits"], [{"find": "$2.4 million", "replace": "£2.4 million"}])

        clean = dict(base, has_semantic_error=False, issue_type="none",
                     correction_instruction="No correction required.")
        row = provider._validate_result(clean, "1")
        self.assertEqual(row["edits"], [])

        no_edits = {k: v for k, v in base.items() if k != "edits"}
        self.assertEqual(provider._validate_result(no_edits, "1")["edits"], [])

        for bad in (
            {"edits": "not-a-list"},
            {"edits": ["not-an-object"]},
            {"edits": [{"find": "", "replace": "x"}]},
            {"edits": [{"find": "a"}]},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    provider._validate_result(dict(base, **bad), "1")

    def test_structured_json_batch_and_usage_tracking(self):
        payload = {
            "content": [{"type": "text", "text": json.dumps({
                "results": [{
                    "id": "1",
                    "has_semantic_error": True,
                    "issue_type": "numerical_relationship",
                    "confidence": 0.98,
                    "evidence": "numbers changed",
                    "correction_instruction": "Restore the original number.",
                    "preserve": ["currency"],
                }, {
                    "id": "2",
                    "has_semantic_error": False,
                    "issue_type": "none",
                    "confidence": 1.0,
                    "evidence": "no issue",
                    "correction_instruction": "No correction required.",
                    "preserve": [],
                }],
            })}],
            "usage": {"input_tokens": 10, "output_tokens": 20},
        }
        transport = MockTransport([payload])
        provider = AnthropicSemanticProvider(
            api_key="test-secret", batch_size=2, transport=transport,
            sleep=lambda _: None)
        rows = provider.detect_batch([
            {"id": "1", "original": "A", "damaged": "B"},
            {"id": "2", "original": "C", "damaged": "C"},
        ])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["issue_type"], "numerical_relationship")
        self.assertEqual(provider.usage["input_tokens"], 10)
        self.assertEqual(provider.usage["output_tokens"], 20)

    def test_invalid_structured_json_is_rejected(self):
        payload = {
            "content": [{"type": "text", "text": json.dumps({
                "results": [{
                    "id": "1",
                    "has_semantic_error": True,
                    "issue_type": "invented_type",
                    "confidence": 0.9,
                    "evidence": "x",
                    "correction_instruction": "y",
                    "preserve": [],
                }],
            })}],
            "usage": {},
        }
        provider = AnthropicSemanticProvider(
            api_key="test-secret",
            transport=MockTransport([payload]),
            sleep=lambda _: None)
        with self.assertRaisesRegex(ValueError, "invalid issue_type"):
            provider.detect_batch([{"id": "1", "original": "A", "damaged": "B"}])

    def test_retryable_statuses_are_bounded(self):
        for status in (429, 502, 503, 529):
            with self.subTest(status=status):
                transport = MockTransport([
                    urllib.error.HTTPError("url", status, "busy", {}, io.BytesIO()),
                    {
                        "content": [{"type": "text", "text": json.dumps({
                            "results": [{
                                "id": "1",
                                "has_semantic_error": False,
                                "issue_type": "none",
                                "confidence": 1.0,
                                "evidence": "none",
                                "correction_instruction": "No correction required.",
                                "preserve": [],
                            }],
                        })}],
                        "usage": {},
                    },
                ])
                provider = AnthropicSemanticProvider(
                    api_key="test-secret", transport=transport,
                    sleep=lambda _: None)
                rows = provider.detect_batch([
                    {"id": "1", "original": "A", "damaged": "A"}])
                self.assertEqual(rows[0]["issue_type"], "none")
                self.assertEqual(provider.usage["retries"], 1)

    def test_timeout_is_bounded_and_key_is_not_exposed(self):
        transport = MockTransport([TimeoutError("slow")] * 3)
        provider = AnthropicSemanticProvider(
            api_key="test-secret", max_retries=3, transport=transport,
            sleep=lambda _: None)
        with self.assertRaises(RuntimeError) as ctx:
            provider.verify_model_availability()
        self.assertNotIn("test-secret", str(ctx.exception))
        self.assertEqual(provider.usage["retries"], 3)


    def test_backoff_is_exponential_with_jitter_and_capped_at_five_attempts(self):
        for status in (429, 503, 529):
            with self.subTest(status=status):
                delays = []
                transport = MockTransport([
                    urllib.error.HTTPError("url", status, "busy", {}, io.BytesIO())
                ] * 8)
                provider = AnthropicSemanticProvider(
                    api_key="test-secret", transport=transport,
                    sleep=delays.append, rand=lambda: 1.0)
                with self.assertRaises(RuntimeError):
                    provider.verify_model_availability()
                self.assertEqual(provider.max_retries, 5)
                self.assertEqual(provider.usage["retries"], 5)
                self.assertEqual(len(delays), 4)
                self.assertEqual(delays, [1.5, 3.0, 6.0, 12.0])
                self.assertEqual(len(transport.requests), 5)

    def test_request_omits_sampling_parameters(self):
        payload = {
            "content": [{"type": "text", "text": json.dumps({"results": [{
                "id": "1", "has_semantic_error": False, "issue_type": "none",
                "confidence": 1.0, "evidence": "none",
                "correction_instruction": "No correction required.", "preserve": [],
            }]})}],
            "usage": {},
        }
        transport = MockTransport([payload])
        provider = AnthropicSemanticProvider(
            api_key="test-secret", transport=transport, sleep=lambda _: None)
        provider.detect_batch([{"id": "1", "original": "A", "damaged": "A"}])
        body = json.loads(transport.requests[0][0].data.decode("utf-8"))
        self.assertNotIn("temperature", body)
        self.assertNotIn("top_p", body)
        self.assertNotIn("top_k", body)

    def test_request_allows_room_for_batch_json_output(self):
        payload = {
            "content": [{"type": "text", "text": json.dumps({"results": [{
                "id": "1", "has_semantic_error": False, "issue_type": "none",
                "confidence": 1.0, "evidence": "none",
                "correction_instruction": "No correction required.", "preserve": [],
            }]})}],
            "usage": {},
        }
        transport = MockTransport([payload])
        provider = AnthropicSemanticProvider(
            api_key="test-secret", transport=transport, sleep=lambda _: None,
            max_tokens=8192)
        provider.detect_batch([{"id": "1", "original": "A", "damaged": "A"}])
        body = json.loads(transport.requests[0][0].data.decode("utf-8"))
        # A single case can use ~740 output tokens, so a batch of 8 needs far
        # more than the old 2048 cap or responses truncate and silently fall back.
        self.assertGreaterEqual(body["max_tokens"], 4096 * 2)
        self.assertEqual(provider.max_tokens, 8192)

    def test_incomplete_stop_reason_is_rejected_for_safe_fallback(self):
        payload = {
            "content": [{"type": "text", "text": "{\"results\": []}"}],
            "stop_reason": "max_tokens",
            "usage": {},
        }
        provider = AnthropicSemanticProvider(
            api_key="test-secret", transport=MockTransport([payload]),
            sleep=lambda _: None)
        with self.assertRaisesRegex(RuntimeError, "incomplete response"):
            provider.detect_batch([{"id": "1", "original": "A", "damaged": "B"}])


class MinimalEditTests(unittest.TestCase):
    def test_apply_minimal_edits_requires_unique_exact_matches(self):
        self.assertEqual(
            apply_minimal_edits("The cost is $20 million.",
                                [{"find": "$20", "replace": "£20"}]),
            "The cost is £20 million.")
        self.assertEqual(
            apply_minimal_edits("a b c", [
                {"find": "a", "replace": "x"},
                {"find": "c", "replace": "z"},
            ]),
            "x b z")
        self.assertIsNone(apply_minimal_edits("a a b", [{"find": "a", "replace": "x"}]))
        self.assertIsNone(apply_minimal_edits("abc", [{"find": "zz", "replace": "x"}]))
        self.assertIsNone(apply_minimal_edits("abc", []))
        self.assertIsNone(apply_minimal_edits("abc", None))
        self.assertIsNone(apply_minimal_edits("abc", [{"find": "a", "replace": "a"}]))
        self.assertIsNone(apply_minimal_edits("abc", ["bad"]))
        self.assertIsNone(apply_minimal_edits("", [{"find": "a", "replace": "b"}]))
        self.assertIsNone(apply_minimal_edits(
            "abc", [{"find": "a", "replace": None}]))
        self.assertEqual(
            apply_minimal_edits("abc", [{"find": "a", "replace": ""}]), "bc")

    def test_format_structured_instruction_includes_edits(self):
        text = format_structured_instruction({
            "correction_instruction": "Restore source facts.",
            "edits": [
                {"find": "6", "replace": "24"},
                {"find": "extra", "replace": ""},
            ],
        })
        self.assertIn("Restore source facts.", text)
        self.assertIn('Replace "6" with "24".', text)
        self.assertIn('Remove "extra".', text)
        self.assertEqual(
            format_structured_instruction({"correction_instruction": "Only."}),
            "Only.")

    def test_structured_prompt_carries_evidence_and_completion_cue(self):
        class FakeBackends:
            def __init__(self):
                self.args = None

            def rewrite(self, sentences, prompt, beams=1):
                self.args = (sentences, prompt, beams)
                return ["The cost is £20 million."]

        backends = FakeBackends()
        rewriter = LocalFlanRewriter(backends)
        out = rewriter.rewrite_structured(
            "The cost is £20 million.", "The cost is $20 million.",
            'Replace "$20" with "£20".')
        self.assertEqual(out, "The cost is £20 million.")
        sentences, prompt, beams = backends.args
        self.assertEqual(sentences, [""])
        self.assertEqual(beams, 1)
        self.assertIn("Original: The cost is £20 million.", prompt)
        self.assertIn('Instruction: Replace "$20" with "£20".', prompt)
        self.assertIn("Damaged: The cost is $20 million.", prompt)
        self.assertTrue(prompt.endswith("Corrected sentence:"))
        self.assertIn("{damaged}", TARGET_PROMPT_STRUCTURED)
        rewriter.rewrite_structured("o", "d", "i", retry=True)
        self.assertEqual(backends.args[2], 4)
        self.assertTrue(TARGET_PROMPT_STRUCTURED_RETRY.split("\n")[0] in backends.args[1])


class SemanticPipelineTests(unittest.TestCase):
    def test_local_flan_prompt_carries_source_and_instructions(self):
        class FakeBackends:
            def __init__(self):
                self.args = None

            def rewrite(self, sentences, prompt, beams=1):
                self.args = (sentences, prompt, beams)
                return ["candidate"]

        backends = FakeBackends()
        candidate = LocalFlanRewriter(backends).rewrite(
            "original", "damaged", "restore number")
        self.assertEqual(candidate, "candidate")
        self.assertIn("original", backends.args[1])
        self.assertIn("restore number", backends.args[1])
        self.assertEqual(backends.args[0], ["damaged"])

    def test_retry_then_source_fallback(self):
        class Provider:
            def detect_batch(self, items):
                return [{
                    "id": items[0]["id"],
                    "has_semantic_error": True,
                    "issue_type": "numerical_relationship",
                    "confidence": 0.98,
                    "evidence": "numbers changed",
                    "correction_instruction": "Restore source.",
                    "preserve": [],
                }]

        class Rewriter:
            def __init__(self):
                self.calls = 0

            def rewrite(self, original, damaged, instruction, retry=False):
                self.calls += 1
                return damaged if self.calls == 1 else original

        rewriter = Rewriter()
        pipeline = SemanticRecoveryPipeline(
            Provider(), rewriter, SemanticValidator(), max_rewrites=2)
        result = pipeline.process_pair("x", "The budget is 20 million.", "The budget is 30 million.")
        self.assertEqual(result["outcome"], "corrected")
        self.assertEqual(result["candidate"], "The budget is 20 million.")
        self.assertEqual(rewriter.calls, 2)

    def test_failed_rewrites_use_reliable_source_fallback(self):
        class Provider:
            def detect_batch(self, items):
                return [{
                    "id": items[0]["id"],
                    "has_semantic_error": True,
                    "issue_type": "currency",
                    "confidence": 0.98,
                    "evidence": "currency changed",
                    "correction_instruction": "Restore source.",
                    "preserve": [],
                }]

        class BadRewriter:
            def rewrite(self, original, damaged, instruction, retry=False):
                return damaged

        pipeline = SemanticRecoveryPipeline(
            Provider(), BadRewriter(), SemanticValidator(), max_rewrites=2)
        result = pipeline.process_pair(
            "x", "The cost is £20 million.", "The cost is $20 million.")
        self.assertEqual(result["fallback"], "source")
        self.assertEqual(result["candidate"], "The cost is £20 million.")
        self.assertEqual(pipeline.metrics["source_fallbacks"], 1)

    def test_provider_failure_uses_safe_heuristic_fallback(self):
        class FailedProvider:
            def detect_batch(self, items):
                raise RuntimeError("Anthropic HTTP 401")

        class SourceRewriter:
            def rewrite(self, original, damaged, instruction, retry=False):
                return damaged

        pipeline = SemanticRecoveryPipeline(
            FailedProvider(), SourceRewriter(), SemanticValidator(),
            fallback_provider=HeuristicFallbackProvider(), max_rewrites=2)
        result = pipeline.process_pair(
            "x", "The budget is 20 million.", "The budget is 30 million.")
        self.assertEqual(result["fallback"], "source")
        self.assertEqual(pipeline.metrics["provider_fallbacks"], 1)
        self.assertEqual(pipeline.metrics["source_fallbacks"], 1)

    def test_all_27_feedback_cases_and_clean_controls(self):
        from run_probe27 import load_cases, SourceFallbackRewriter
        cases, controls = load_cases()
        pipeline = SemanticRecoveryPipeline(
            HeuristicFallbackProvider(),
            SourceFallbackRewriter(),
            SemanticValidator(),
            fallback_provider=HeuristicFallbackProvider())
        rows = pipeline.process_batch([
            {"id": cid, "original": o, "damaged": d}
            for cid, o, d in cases
        ])
        control_rows = pipeline.process_batch([
            {"id": cid, "original": o, "damaged": d}
            for cid, o, d in controls
        ])
        self.assertEqual(sum(r["instruction"]["has_semantic_error"] for r in rows), 27)
        self.assertEqual(sum(r["candidate"] == r["original"] for r in rows), 27)
        self.assertTrue(all(r["outcome"] == "preserved" for r in control_rows))
        self.assertEqual(sum(r["outcome"] == "unresolved" for r in rows), 0)

    def test_minimal_edit_path_is_validated_and_counted_separately(self):
        class Provider:
            def detect_batch(self, items):
                return [{
                    "id": items[0]["id"],
                    "has_semantic_error": True,
                    "issue_type": "currency",
                    "confidence": 0.98,
                    "evidence": "currency changed",
                    "correction_instruction": "Restore the original currency.",
                    "preserve": [],
                    "edits": [{"find": "$20 million", "replace": "£20 million"}],
                }]

        class UnusedRewriter:
            def rewrite(self, original, damaged, instruction, retry=False):
                raise AssertionError("local rewriter should not run")

        pipeline = SemanticRecoveryPipeline(
            Provider(), UnusedRewriter(), SemanticValidator(), max_rewrites=2)
        result = pipeline.process_pair(
            "x", "The cost is £20 million.", "The cost is $20 million.")
        self.assertEqual(result["outcome"], "corrected")
        self.assertEqual(result["method"], "minimal_edit")
        self.assertIsNone(result["fallback"])
        self.assertEqual(result["candidate"], "The cost is £20 million.")
        self.assertEqual(pipeline.metrics["minimal_edit_successes"], 1)
        self.assertEqual(pipeline.metrics["local_rewrites"], 0)
        self.assertEqual(pipeline.metrics["source_fallbacks"], 0)

    def test_invalid_minimal_edits_fall_through_to_structured_rewrite(self):
        class Provider:
            def detect_batch(self, items):
                return [{
                    "id": items[0]["id"],
                    "has_semantic_error": True,
                    "issue_type": "currency",
                    "confidence": 0.98,
                    "evidence": "currency changed",
                    "correction_instruction": "Restore the original currency.",
                    "preserve": [],
                    "edits": [{"find": "not present", "replace": "x"}],
                }]

        class StructuredRewriter:
            def __init__(self):
                self.calls = []

            def rewrite(self, original, damaged, instruction, retry=False):
                raise AssertionError("structured path should be used")

            def rewrite_structured(self, original, damaged, instruction, retry=False):
                self.calls.append((original, damaged, instruction, retry))
                return original if retry else damaged

        rewriter = StructuredRewriter()
        pipeline = SemanticRecoveryPipeline(
            Provider(), rewriter, SemanticValidator(), max_rewrites=2)
        result = pipeline.process_pair(
            "x", "The cost is £20 million.", "The cost is $20 million.")
        self.assertEqual(result["outcome"], "corrected")
        self.assertEqual(result["method"], "local_rewrite")
        self.assertEqual(result["candidate"], "The cost is £20 million.")
        self.assertEqual(len(rewriter.calls), 2)
        self.assertEqual(rewriter.calls[0][3], False)
        self.assertEqual(rewriter.calls[1][3], True)
        self.assertIn('Replace "not present" with "x".', rewriter.calls[0][2])
        self.assertEqual(pipeline.metrics["minimal_edit_successes"], 0)
        self.assertEqual(pipeline.metrics["local_rewrites"], 2)
        self.assertEqual(pipeline.metrics["structured_local_rewrites"], 2)
        self.assertEqual(pipeline.metrics["local_successes"], 1)

    def test_validation_covers_relationships_facts_responsibility_and_citations(self):
        validator = SemanticValidator()
        cases = [
            ("The budget is 20 million.", "The budget is 30 million."),
            ("The project starts in 2025.", "The project starts."),
            ("The committee is responsible for approval.",
             "The committee is responsible for rejection."),
            ("The cost is £20 million.", "The cost is $20 million."),
            ("He is a good boy (Arnab, 2026).",
             "He is a good boy Arnab 2026."),
            ("The ransomware protocol uses AES-256 encryption.",
             "The malware protocol uses AES-256 encryption."),
            ("The project completes in 12 months.",
             "The project completes in 18 months."),
        ]
        for original, damaged in cases:
            valid, _ = validator.validate(original, damaged)
            self.assertFalse(valid, (original, damaged))
            valid, _ = validator.validate(original, original)
            self.assertTrue(valid, original)

    def test_redundant_content_is_removed_without_local_rewriter(self):
        class Provider:
            def detect_batch(self, items):
                return [{
                    "id": items[0]["id"],
                    "has_semantic_error": True,
                    "issue_type": "redundant_content",
                    "confidence": 0.99,
                    "evidence": "no source counterpart",
                    "correction_instruction": "Remove the unsupported sentence.",
                    "preserve": [],
                    "edits": [{
                        "find": "There are, however, limitations.",
                        "replace": "",
                    }],
                }]

        class UnusedRewriter:
            def rewrite(self, *args, **kwargs):
                raise AssertionError("local rewriter should not run")

        pipeline = SemanticRecoveryPipeline(
            Provider(), UnusedRewriter(), SemanticValidator(), max_rewrites=2)
        result = pipeline.process_pair(
            "x", "", "There are, however, limitations.")
        self.assertEqual(result["outcome"], "corrected")
        self.assertEqual(result["candidate"], "")
        self.assertEqual(result["method"], "minimal_edit")
        self.assertEqual(pipeline.metrics["local_rewrites"], 0)

    def test_detection_cache_reuses_structured_instruction(self):
        class Provider:
            def __init__(self):
                self.calls = 0

            def detect_batch(self, items):
                self.calls += 1
                return [{
                    "id": items[0]["id"],
                    "has_semantic_error": False,
                    "issue_type": "none",
                    "confidence": 1.0,
                    "evidence": "no issue",
                    "correction_instruction": "No change.",
                    "preserve": [],
                }]

        provider = Provider()
        pipeline = SemanticRecoveryPipeline(
            provider, object(), SemanticValidator(), max_rewrites=0)
        item = {"id": "x", "original": "The policy improves access.",
                "damaged": "The policy improves access."}
        pipeline.process_batch([item])
        pipeline.process_batch([item])
        self.assertEqual(provider.calls, 1)
        self.assertEqual(pipeline.metrics["cache_hits"], 1)
        self.assertEqual(pipeline.metrics["cache_misses"], 1)

    def test_organisational_citation_attribution_change_is_flagged(self):
        issue = DR._semantic_issue_details(
            "Most enquiries were resolved within 24 hours (Home Office, 2026c).",
            "Most enquiries were resolved within 24 hours according to Home Office records (2026c).")
        self.assertIsNotNone(issue)
        self.assertEqual(issue["issue_type"], "citation_attribution_changed")

    def test_deterministic_crosscheck_overrides_provider_no_error_row(self):
        class NegativeProvider:
            def detect_batch(self, items):
                return [{
                    "id": items[0]["id"],
                    "has_semantic_error": False,
                    "issue_type": "none",
                    "confidence": 0.6,
                    "evidence": "provider missed it",
                    "correction_instruction": "No change.",
                    "preserve": [],
                    "edits": [],
                }]

        pipeline = SemanticRecoveryPipeline(
            NegativeProvider(), object(), SemanticValidator(), max_rewrites=0)
        original = "The project costs £20 million and begins in 2025."
        damaged = "The project costs $20 million and begins in 2025."
        first = pipeline.process_pair("x", original, damaged)
        second = pipeline.process_pair("x", original, damaged)
        self.assertEqual(first["outcome"], "corrected")
        self.assertEqual(first["candidate"], original)
        self.assertTrue(first["instruction"].get("cross_checked"))
        self.assertEqual(second["outcome"], "corrected")
        self.assertEqual(second["candidate"], original)

    def test_valid_paraphrases_are_preserved_by_heuristic_path(self):
        pipeline = SemanticRecoveryPipeline(
            HeuristicFallbackProvider(), object(), SemanticValidator(),
            max_rewrites=0)
        paraphrases = [
            ("The committee reduces waste across the region.",
             "The committee decreases waste throughout the region."),
            ("The scheme raises the minimum stipend each autumn.",
             "The scheme increases the minimum stipend each autumn."),
            ("The trust funds small repairs to community halls.",
             "The trust supports small repairs to community halls."),
            ("The board reviews the annual report before the meeting.",
             "The board examines the annual report prior to the meeting."),
        ]
        for original, damaged in paraphrases:
            with self.subTest(damaged=damaged):
                result = pipeline.process_pair("p", original, damaged)
                self.assertEqual(result["outcome"], "preserved")
                self.assertEqual(result["candidate"], damaged)

    def test_recover_document_marks_extra_sentence_for_removal(self):
        class Provider:
            def detect_batch(self, items):
                rows = []
                for item in items:
                    if item["original"]:
                        rows.append({
                            "id": item["id"],
                            "has_semantic_error": False,
                            "issue_type": "none",
                            "confidence": 1.0,
                            "evidence": "no issue",
                            "correction_instruction": "No change.",
                            "preserve": [],
                        })
                    else:
                        rows.append({
                            "id": item["id"],
                            "has_semantic_error": True,
                            "issue_type": "redundant_content",
                            "confidence": 0.99,
                            "evidence": "no source counterpart",
                            "correction_instruction": "Remove the unsupported sentence.",
                            "preserve": [],
                            "edits": [{"find": item["damaged"], "replace": ""}],
                        })
                return rows

        tempdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tempdir, ignore_errors=True)
        original = os.path.join(tempdir, "original.docx")
        humanised = os.path.join(tempdir, "humanised.docx")
        from docx import Document
        d = Document()
        d.add_paragraph("The policy improves access.")
        d.save(original)
        d = Document()
        d.add_paragraph(
            "The policy improves access. There are, however, limitations.")
        d.save(humanised)
        pipeline = SemanticRecoveryPipeline(
            Provider(), object(), SemanticValidator(), max_rewrites=0)
        rows, repairs, metrics = recover_document(
            E.Docx(original), E.Docx(humanised), pipeline)
        self.assertTrue(any(r["issue_type"] == "redundant_content"
                            for r in rows))
        self.assertTrue(repairs["sentence_replace"])
        self.assertIn((0, 1), metrics["protected_locations"])

    def test_post_semantic_grammar_pass_corrects_modal_error(self):
        tempdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tempdir, ignore_errors=True)
        path = os.path.join(tempdir, "grammar.docx")
        from docx import Document
        d = Document()
        d.add_paragraph("A request could feels urgent.")
        d.save(path)
        saved, edits = E.post_semantic_grammar_pass(
            path, E.Config(intensity="strong"),
            iter(range(100)).__next__,
        )
        self.assertEqual(saved.paras[0].text,
                         "A request could feel urgent.")
        self.assertEqual(len(edits), 1)


if __name__ == "__main__":
    unittest.main()
