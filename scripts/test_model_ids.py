"""Offline checks for exact model IDs in the CLI, requests, and results."""

import contextlib
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

import ai_audio
import ai_image
import minimax_video
import muse_video
import omni_video


class ModelIdTests(unittest.TestCase):
    def cli(self, module, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", [module.__file__, *args]), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = module.main() or 0
            except SystemExit as exc:
                code = exc.code
        return code, stdout.getvalue(), stderr.getvalue()

    def test_all_model_menus_show_exact_ids(self):
        modules = (ai_image, ai_audio, minimax_video, omni_video, muse_video)
        for module in modules:
            with self.subTest(module=module.__name__):
                code, output, _ = self.cli(module, "list-models", "--json")
                self.assertEqual(code, 0)
                catalog = json.loads(output)
                model_ids = catalog.get("models") or [catalog["model"]]
                code, menu, _ = self.cli(module, "list-models")
                self.assertEqual(code, 0)
                for model_id in model_ids:
                    self.assertIn(model_id, menu)
                    code, settings, _ = self.cli(module, "list-models", "--model", model_id)
                    self.assertEqual(code, 0)
                    self.assertIn(f" · {model_id}**", settings)

    def test_image_registry_contains_four_distinct_gemini_ids(self):
        code, output, _ = self.cli(ai_image, "list-models", "--json")
        self.assertEqual(code, 0)
        catalog = json.loads(output)
        self.assertEqual(catalog["default_model"], "gemini-3.1-flash-image-preview")
        self.assertEqual({model_id for model_id in catalog["models"] if model_id.startswith("gemini-")}, {
            "gemini-3.1-flash-image-preview", "gemini-3-pro-image-preview",
            "gemini-nano-banana-3", "gemini-nano-banana-2.1",
        })

    def test_image_aliases_are_rejected_before_sending(self):
        with patch.object(ai_image, "AimaxhugClient") as client:
            for alias in ("nano-banana", "nano-banana-pro"):
                with self.subTest(alias=alias):
                    code, _, error = self.cli(ai_image, "run", "--model", alias, "--prompt", "Test")
                    self.assertEqual(code, 2)
                    self.assertIn("invalid choice", error)
            client.assert_not_called()

    def test_new_image_ids_are_sent_and_reported_unchanged(self):
        url = "https://media.example.com/image.jpg"
        for model_id in ("gemini-nano-banana-3", "gemini-nano-banana-2.1"):
            with self.subTest(model_id=model_id), \
                    patch.object(ai_image, "AimaxhugClient") as client, \
                    patch.object(ai_image, "show_progress_single"), \
                    patch.object(ai_image, "_ensure_direct_url", return_value=url), \
                    patch.dict(os.environ, {"SKILL_OUTPUT_DIR": ""}):
                post = client.return_value.post
                post.return_value = {"data": {"imageUrl": url}}
                code, output, log = self.cli(ai_image, "run", "--model", model_id, "--prompt", "Test",
                                             "--proportion", "4:5", "--resolution", "2k", "--json")
                self.assertEqual(code, 0)
                post.assert_called_once_with(ai_image.GENERATE_ENDPOINT, json={
                    "model": model_id, "prompt": "Test", "proportion": "4:5", "resolution": "2k",
                })
                result, = json.loads(output)
                self.assertTrue(result["success"])
                self.assertEqual(result["model"], model_id)
                self.assertEqual(result["resolution"], "2k")
                self.assertNotIn("api_model", result)
                self.assertIn(model_id, log)


if __name__ == "__main__":
    unittest.main()
