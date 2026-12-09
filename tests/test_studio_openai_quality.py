import unittest
from types import SimpleNamespace
from unittest.mock import patch

import studio_script_openai as provider
from studio_editor import repeats_opening
from studio_script_writer import claim_issues
from studio_script_research import analysis_details, values


class WriterRegressionTests(unittest.TestCase):
    def test_spoon_rest_opening_and_claims(self):
        opening = "White ceramic, black outline: looks like evidence, catches drips."
        self.assertTrue(repeats_opening(opening, "[B-ROLL: spoon] " + opening.replace("catches", "instantly catches")))
        self.assertFalse(repeats_opening(opening, "[B-ROLL: spoon] A drop lands inside the outline."))
        self.assertTrue(claim_issues("My countertop stays spotless.", {"facts": "It catches drips."}))

    def test_openai_research_and_writing_transport(self):
        details = analysis_details(values({"topic": "Spoon rest", "analysis_backend": "openai"}))
        self.assertEqual(details["model"], provider.MODEL)
        choice = SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='{"script_body":"test"}'))
        with patch.object(provider, "OpenAI") as factory:
            client = factory.return_value.__enter__.return_value
            create = client.chat.completions.create
            create.return_value = SimpleNamespace(choices=[choice], usage=None)
            result, _ = provider.complete_stage("test", provider.MODEL, "Edit", "Spoon rest", 500, 0, None, "Editor")
            self.assertEqual(result["script_body"], "test")
            self.assertEqual(factory.call_args.kwargs["base_url"], "https://api.openai.com/v1")
            self.assertEqual(create.call_args.kwargs["model"], details["model"])
