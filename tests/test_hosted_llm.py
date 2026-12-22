from __future__ import annotations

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
        response = FakeResponse(status_code=429)
        with patch("omega_beast.llm.time.sleep") as sleep, \
             self.assertRaises(llm.ProviderRateLimit):
            llm._post_with_backoff(lambda: response, "test-provider", attempts=3)
        self.assertEqual(sleep.call_count, 2)

    def test_g4f_runs_only_when_both_hosted_keys_hit_rate_limits(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}, clear=False), \
             patch("omega_beast.llm._groq", side_effect=llm.ProviderRateLimit("429")), \
             patch("omega_beast.llm._gemini", side_effect=llm.ProviderRateLimit("429")), \
             patch("omega_beast.llm._g4f", return_value={"fallback": True}) as fallback:
            result, provider = llm.generate_json("return JSON")
        self.assertEqual(result, {"fallback": True})
        self.assertEqual(provider, "g4f-keyless")
        fallback.assert_called_once()

    def test_g4f_is_not_used_for_non_rate_limit_errors(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}, clear=False), \
             patch("omega_beast.llm._groq", side_effect=RuntimeError("invalid API key")), \
             patch("omega_beast.llm._gemini", side_effect=RuntimeError("permission denied")), \
             patch("omega_beast.llm._g4f") as fallback:
            with self.assertRaises(RuntimeError):
                llm.generate_json("return JSON")
        fallback.assert_not_called()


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

    def test_each_factory_job_receives_exact_seven_repository_secrets(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / ".github" / "workflows" / "omega_beast_factory.yml").read_text(encoding="utf-8")
        for name in (
            "GROQ_API_KEY", "GEMINI_API_KEY", "PIXABAY_API_KEY",
            "YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN", "OMEGA_PAT",
        ):
            self.assertGreaterEqual(source.count(f"secrets.{name}"), 3, name)
        self.assertNotIn("YOUTUBE_TOKEN_POOL_JSON", source)


if __name__ == "__main__":
    unittest.main()
