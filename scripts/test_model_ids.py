"""Offline checks for exact model IDs in the CLI, requests, and results."""

import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import ai_audio
import ai_image
import minimax_video
import muse_video
import omni_video
import openai_images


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

    def test_gemini_8k_expanded_ratios_use_existing_wire_fields(self):
        model_id = "gemini-nano-banana-3"
        reference = [{"tmp_url": "https://media.example.com/reference.png"}]
        url = "https://media.example.com/generated.jpg"
        for ratio in ("1:4", "4:1", "1:8", "8:1"):
            with self.subTest(ratio=ratio), \
                    patch.object(ai_image, "AimaxhugClient") as client, \
                    patch.object(ai_image, "upload_file", return_value=reference[0]), \
                    patch.object(ai_image, "show_progress_single"), \
                    patch.object(ai_image, "_ensure_direct_url", return_value=url), \
                    patch.dict(os.environ, {"SKILL_OUTPUT_DIR": ""}):
                post = client.return_value.post
                post.return_value = {"data": {"imageUrl": url}}
                code, output, _ = self.cli(ai_image, "run", "--model", model_id, "--prompt", "Test",
                                           "--proportion", ratio, "--resolution", "8K",
                                           "--input-images", "reference.png", "--json")
                self.assertEqual(code, 0)
                post.assert_called_once_with("/api/v1/imageToImage", json={
                    "model": model_id, "prompt": "Test", "proportion": ratio,
                    "resolution": "8k", "original_image": reference,
                })
                client.return_value.post_with_status.assert_not_called()
                self.assertEqual(json.loads(output)[0]["resolution"], "8k")

    def test_gemini_new_values_are_not_enabled_for_other_models(self):
        with patch.object(ai_image, "AimaxhugClient") as client:
            for option, value in (("--proportion", "1:8"), ("--resolution", "8k")):
                code, _, error = self.cli(ai_image, "run", "--model", "gemini-nano-banana-2.1",
                                          "--prompt", "Test", option, value)
                self.assertEqual(code, 1)
                self.assertIn(value, error)
            client.assert_not_called()

    def test_seedream_models_have_the_same_catalog_and_menu_settings(self):
        standard = "doubao-seedream-5-5"
        variant = "doubao-seedream-5-5-b"
        code, output, _ = self.cli(ai_image, "list-models", "--json")
        self.assertEqual(code, 0)
        models = json.loads(output)["models"]
        self.assertEqual(models[variant], models[standard])
        standard_code, standard_menu, _ = self.cli(ai_image, "list-models", "--model", standard)
        variant_code, variant_menu, _ = self.cli(ai_image, "list-models", "--model", variant)
        self.assertEqual((standard_code, variant_code), (0, 0))
        self.assertEqual(variant_menu, standard_menu.replace(standard, variant))

    def test_seedream_generations_use_openai_json_for_both_models(self):
        logs = {}
        for model_id in ("doubao-seedream-5-5", "doubao-seedream-5-5-b"):
            with self.subTest(model_id=model_id), \
                    patch.object(ai_image, "AimaxhugClient") as client, \
                    patch.object(ai_image, "show_progress_single"), \
                    patch.dict(os.environ, {"SKILL_OUTPUT_DIR": ""}):
                post = client.return_value.post_with_status
                first = "https://media.example.com/first.png"
                second = "https://media.example.com/second.png"
                post.return_value = (200, {"data": [{"url": first}, {"url": second}]})
                code, output, log = self.cli(ai_image, "run", "--model", model_id, "--prompt", "Product box",
                                            "--resolution", "2048x2048", "--json")
                self.assertEqual(code, 0)
                post.assert_called_once_with(openai_images.GENERATE_URL, json={
                    "model": model_id, "prompt": "Product box", "size": "2048x2048",
                }, allow_redirects=False)
                client.return_value.post.assert_not_called()
                result, = json.loads(output)
                self.assertEqual(result["model"], model_id)
                self.assertEqual(result["image_url"], first)
                self.assertEqual([image["image_url"] for image in result["images"]], [first, second])
                logs[model_id] = log.replace(model_id, "<model>")
        self.assertEqual(logs.get("doubao-seedream-5-5-b"), logs.get("doubao-seedream-5-5"))

    def test_seedream_edit_sends_multipart_and_saves_base64_original(self):
        model_id = "doubao-seedream-5-5"
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(ai_image, "AimaxhugClient") as client, \
                patch.object(ai_image, "show_progress_single"), \
                patch.object(ai_image, "upload_file") as legacy_upload, \
                patch.dict(os.environ, {"SKILL_OUTPUT_DIR": directory}):
            image = Path(directory) / "reference.png"
            Image.new("RGBA", (16, 16), (255, 0, 0, 120)).save(image)
            image_bytes = image.read_bytes()
            encoded = base64.b64encode(image_bytes).decode("ascii")
            post = client.return_value.post_with_status
            post.return_value = (200, {"data": [{"b64_json": encoded}]})
            code, output, _ = self.cli(ai_image, "run", "--model", model_id, "--prompt", "Product box",
                                       "--resolution", "auto", "--input-images", str(image), "--json")
            self.assertEqual(code, 0)
            post.assert_called_once_with(openai_images.EDIT_URL, data={"model": model_id, "prompt": "Product box"},
                                         files=[("image[]", ("reference.png", image_bytes, "image/png"))],
                                         allow_redirects=False)
            legacy_upload.assert_not_called()
            result, = json.loads(output)
            self.assertTrue(result["success"])
            saved = Path(result["local_path"])
            self.assertNotEqual(saved, image)
            self.assertEqual(saved.suffix, ".png")
            self.assertEqual(saved.read_bytes(), image_bytes)

    def test_seedream_rejects_old_models_and_proportion_without_mapping(self):
        with patch.object(ai_image, "AimaxhugClient") as client:
            for model_id in ("doubao-seedream-5-0-260128", "doubao-seedream-5-0-pro-260628"):
                code, _, _ = self.cli(ai_image, "run", "--model", model_id, "--prompt", "Product box")
                self.assertEqual(code, 2)
            code, _, log = self.cli(ai_image, "run", "--model", "doubao-seedream-5-5",
                                    "--prompt", "Product box", "--proportion", "16:9")
            self.assertEqual(code, 1)
            self.assertIn("WIDTHxHEIGHT", log)
            client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
