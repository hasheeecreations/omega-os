from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from omega_beast import llm


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload

    @property
    def text(self):
        return json.dumps(self._payload)


class HostedLLMTests(unittest.TestCase):
    def test_groq_posts_to_openai_compatible_chat_endpoint(self):
        response = FakeResponse(payload={"choices": [{"message": {"content": '{"ok": true}'}}]})
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-groq"}, clear=False), \
             patch("omega_beast.llm.requests.post", return_value=response) as post:
            result = llm._groq("return JSON")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(post.call_args.args[0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "openai/gpt-oss-120b")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-groq")

    def test_gemini_uses_generate_content_and_api_key_header(self):
        response = FakeResponse(payload={
            "candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}],
        })
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-gemini"}, clear=False), \
             patch("omega_beast.llm.requests.post", return_value=response) as post:
            result = llm._gemini("return JSON")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(
            post.call_args.args[0],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        )
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "test-gemini")
        self.assertEqual(post.call_args.kwargs["json"]["generationConfig"]["responseMimeType"], "application/json")

    def test_429_uses_bounded_exponential_retry(self):
        response = FakeResponse(status_code=429, headers={"Retry-After": "1"})
        with patch("omega_beast.llm.time.sleep") as sleep, \
             self.assertRaises(llm.ProviderRateLimit):
            llm._post_with_backoff(lambda: response, "test-provider", attempts=4)
        self.assertEqual(sleep.call_count, 3)

    def test_503_retries_then_raises_provider_unavailable_with_diagnostics(self):
        response = FakeResponse(
            status_code=503,
            payload={"error": {"message": "temporarily overloaded"}},
            headers={"x-request-id": "req-123"},
        )
        with patch("omega_beast.llm.time.sleep") as sleep, \
             self.assertRaises(llm.ProviderUnavailable) as raised:
            llm._post_with_backoff(lambda: response, "Gemini", attempts=4)
        self.assertEqual(sleep.call_count, 3)
        self.assertIn("HTTP 503", str(raised.exception))
        self.assertIn("req-123", str(raised.exception))
        self.assertIn("temporarily overloaded", str(raised.exception))

    def test_g4f_falls_back_for_mixed_groq_429_and_gemini_503(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}, clear=False), \
             patch("omega_beast.llm._groq", side_effect=llm.ProviderRateLimit("Groq HTTP 429")), \
             patch("omega_beast.llm._gemini", side_effect=llm.ProviderUnavailable("Gemini HTTP 503")), \
             patch("omega_beast.llm._g4f", return_value={"fallback": True}) as fallback:
            result, provider = llm.generate_json("return JSON")
        self.assertEqual(result, {"fallback": True})
        self.assertEqual(provider, "g4f-keyless")
        fallback.assert_called_once()

    def test_g4f_runs_when_both_hosted_keys_hit_rate_limits(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}, clear=False), \
             patch("omega_beast.llm._groq", side_effect=llm.ProviderRateLimit("429")), \
             patch("omega_beast.llm._gemini", side_effect=llm.ProviderRateLimit("429")), \
             patch("omega_beast.llm._g4f", return_value={"fallback": True}) as fallback:
            result, provider = llm.generate_json("return JSON")
        self.assertEqual(result, {"fallback": True})
        self.assertEqual(provider, "g4f-keyless")
        fallback.assert_called_once()

    def test_g4f_is_not_used_for_nontransient_errors(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}, clear=False), \
             patch("omega_beast.llm._groq", side_effect=llm.ProviderRequestError("HTTP 401 invalid API key")), \
             patch("omega_beast.llm._gemini", side_effect=llm.ProviderRequestError("HTTP 403 permission denied")), \
             patch("omega_beast.llm._g4f") as fallback:
            with self.assertRaises(RuntimeError):
                llm.generate_json("return JSON")
        fallback.assert_not_called()

    def test_groq_retry_uses_exact_wait_from_429_error_message(self):
        response = FakeResponse(
            status_code=429,
            payload={"error": {"message": "Please try again in 14.8725s."}},
        )
        with patch("omega_beast.llm.time.sleep") as sleep, \
             self.assertRaises(llm.ProviderRateLimit):
            llm._post_with_backoff(lambda: response, "Groq", attempts=2)
        self.assertAlmostEqual(sleep.call_args.args[0], 14.8725, places=3)

    def test_groq_json_validate_failed_is_retried_and_can_recover(self):
        invalid = FakeResponse(
            status_code=400,
            payload={"error": {"code": "json_validate_failed", "message": "Failed to validate JSON"}},
        )
        success = FakeResponse(payload={"choices": [{"message": {"content": '{"recovered": true}'}}]})
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-groq"}, clear=False), \
             patch("omega_beast.llm.requests.post", side_effect=[invalid, success]) as post, \
             patch("omega_beast.llm.time.sleep"):
            result = llm._groq("return JSON")
        self.assertEqual(result, {"recovered": True})
        self.assertEqual(post.call_count, 2)

    def test_groq_json_validate_failed_exhaustion_is_transient(self):
        invalid = FakeResponse(
            status_code=400,
            payload={"error": {"code": "json_validate_failed", "message": "Failed to validate JSON"}},
        )
        with patch("omega_beast.llm.time.sleep"), \
             self.assertRaises(llm.ProviderUnavailable):
            llm._post_with_backoff(lambda: invalid, "Groq", attempts=3)

    def test_g4f_runs_for_groq_json_validation_failure_and_gemini_503(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}, clear=False), \
             patch("omega_beast.llm._groq", side_effect=llm.ProviderUnavailable("Groq json_validate_failed")), \
             patch("omega_beast.llm._gemini", side_effect=llm.ProviderUnavailable("Gemini HTTP 503")), \
             patch("omega_beast.llm._g4f", return_value={"fallback": True}) as fallback:
            result, provider = llm.generate_json("return JSON")
        self.assertEqual(result, {"fallback": True})
        self.assertEqual(provider, "g4f-keyless")
        fallback.assert_called_once()

    def test_generate_json_can_prefer_gemini_for_quality_retry(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}, clear=False), \
             patch("omega_beast.llm._gemini", return_value={"provider": "gemini"}) as gemini, \
             patch("omega_beast.llm._groq") as groq:
            result, provider = llm.generate_json("return JSON", prefer_secondary=True)
        self.assertEqual(result, {"provider": "gemini"})
        self.assertEqual(provider, "gemini")
        gemini.assert_called_once()
        groq.assert_not_called()


class WorkflowSafetyTests(unittest.TestCase):
    def test_no_github_workflow_installs_or_starts_ollama(self):
        root = Path(__file__).resolve().parents[1]
        workflows = list((root / ".github" / "workflows").glob("*.yml"))
        workflows += list((root / ".github" / "workflows").glob("*.yaml"))
        self.assertTrue(workflows)
        for workflow in workflows:
            source = workflow.read_text(encoding="utf-8").lower()
            self.assertNotIn("ollama", source, f"Ollama reference found in {workflow.name}")

    def test_factory_dispatch_defaults_to_one_bundle_and_supports_ten(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / ".github" / "workflows" / "omega_beast_factory.yml").read_text(encoding="utf-8")
        self.assertIn('default: "1"', source)
        self.assertIn('          - "10"', source)
        self.assertIn("fromJSON(needs.plan.outputs.job_indices)", source)
        self.assertIn("Build worker matrix from the selected bundle count", source)
        self.assertIn("max-parallel: 1", source)
        self.assertIn('OMEGA_MAX_LONG_WORDS: "3700"', source)

    def test_each_factory_job_receives_exact_seven_repository_secrets(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / ".github" / "workflows" / "omega_beast_factory.yml").read_text(encoding="utf-8")
        for name in (
            "GROQ_API_KEY", "GEMINI_API_KEY", "PIXABAY_API_KEY",
            "YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN", "OMEGA_PAT",
        ):
            self.assertGreaterEqual(source.count(f"secrets.{name}"), 3, name)
        self.assertNotIn("YOUTUBE_TOKEN_POOL_JSON", source)

    def test_memory_finalizer_installs_runtime_dependencies_and_always_runs(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / ".github" / "workflows" / "omega_beast_factory.yml").read_text(encoding="utf-8")
        self.assertIn("if: always()", source)
        self.assertIn("Persist published-topic memory", source)
        finalizer = source.split("  finalize-memory:", 1)[1]
        self.assertIn("pip install -r requirements.txt", finalizer)
        self.assertIn("GH_PUSH_TOKEN: ${{ secrets.OMEGA_PAT }}", finalizer)
        self.assertIn("GH_ACTION_TOKEN: ${{ github.token }}", finalizer)
        self.assertIn("push_with_token \"$GH_ACTION_TOKEN\"", finalizer)

    def test_legacy_factory_does_not_run_on_a_competing_schedule(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / ".github" / "workflows" / "omega_swarm.yml").read_text(encoding="utf-8")
        self.assertNotIn("schedule:", source)
        self.assertIn("workflow_dispatch:", source)


if __name__ == "__main__":
    unittest.main()
