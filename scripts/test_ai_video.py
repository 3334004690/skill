"""Offline contract and task regression tests. No API token or external calls."""

import contextlib
import copy
import io
import json
import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

import ai_video as video
import video_catalog as catalog
import video_duration as duration
import video_submissions as submissions
from shared_client import AimaxhugClient, AimaxhugError


SOURCE = "https://media.example.com/input.mp4"
OUTPUT = "https://media.example.com/output.mp4"


def fixture(name="test-public-a"):
    return {
        "model_name": name, "display_name": "示例 | 模型", "success_rate": 88.25,
        "notes": ["素材有特殊要求"], "description": "演示模型",
        "capabilities": {"max_prompt_chars": 10, "max_reference_total": 2, "audio_requires": "image_or_video",
                         "max_reference_videos": 0, "resolution_max_seconds": {"high": 6}},
        "resolutions": [
            {"resolution": "low", "billing_unit": "second", "price_cny": 0.015,
             "long_duration": {"min_seconds": 9, "price_cny": 0.03, "billing_unit": "second"}},
            {"resolution": "high", "billing_unit": "request", "price_cny": 2,
             "video_reference": {"price_cny": 3, "billing_unit": "request"}},
        ],
        "docs": {
            "required": [{"name": "model", "type": "string", "values": [name]},
                         {"name": "prompt", "type": "string", "description": "动态文案"}],
            "optional": [
                {"name": "resolution", "type": "enum", "values": ["low", "high"], "default": "low"},
                {"name": "duration", "type": "integer", "min": 4, "max": 10, "step": 2, "default": 6},
                {"name": "custom_effect", "type": "boolean", "default": True},
                {"name": "images", "type": "array", "constraints": {"min_items": 1, "max_items": 2, "url_schemes": ["https"]}},
                {"name": "videos", "type": "array", "constraints": {"max_items": 0}},
                {"name": "audios", "type": "array", "constraints": {"max_items": 1, "url_schemes": ["https"]}},
            ],
        },
    }


class IsolatedSubmissions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = patch.object(submissions, "DIRECTORY", Path(temp.name))
        directory.start()
        self.addCleanup(directory.stop)


class CatalogTests(IsolatedSubmissions):
    def setUp(self):
        super().setUp()
        self.row = fixture()
        self.model = self.row["model_name"]
        self.rows = [self.row, dict(fixture("test-public-b"), success_rate=99)]
        self.params = {"prompt": "晨雾", "custom_effect": False}
        self.args = ["run", "--model", self.model, "--params", json.dumps(self.params), "--json"]
        self.review = video.review_id(self.row, dict(self.params, model=self.model))

    def cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = video.main(list(args))
        text = output.getvalue()
        return code, json.loads(text) if "--json" in args else text

    def test_list_is_public_live_preserves_order_and_shows_only_three_columns(self):
        with patch("requests.get") as get, patch.object(video, "AimaxhugClient") as paid:
            get.return_value.status_code = 200
            get.return_value.json.return_value = self.rows
            code, table = self.cli("list-models")
            self.assertEqual(code, 0)
            self.assertLess(table.index(self.model), table.index("test-public-b"))
            self.assertEqual(table.strip(), catalog.menu(self.rows))
            self.assertEqual(table.splitlines()[0], "| 模型名称 | 模型 ID | 备注 |")
            self.assertIn(r"| 示例 \| 模型 | test-public-a | 演示模型 素材有特殊要求 |", table)
            self.assertEqual(table.count("https://docs.aimaxhug.cloud/#video-models"), 1)
            for term in ("88.25%", "计费方式", "¥", "按秒", "按次", "预估总价", "近期平均耗时"):
                self.assertNotIn(term, table)
            get.assert_called_once_with("https://apis.aimaxhug.cloud/v1/video-models", timeout=25,
                                        allow_redirects=False, auth=catalog.anonymous)
            code, model = self.cli("list-models", "--model", self.model, "--json")
            self.assertEqual(model, self.row)
            self.assertEqual(self.cli("list-models", "--json")[1], self.rows)
            detail = self.cli("list-models", "--model", self.model)[1]
            self.assertEqual(detail.strip(), catalog.menu([self.row]))
            self.assertNotIn("动态文案", detail)
            self.assertEqual(model["docs"]["required"][1]["description"], "动态文案")
            paid.assert_not_called()

    def test_notes_fallback_and_price_page(self):
        self.row.update(description=None, notes=[])
        self.assertIn("| test-public-a | — |", catalog.menu(self.rows))
        self.row.update(description="清晨场景，各档单价见 resolutions，支持参考图。", notes=["素材限制", "素材限制"])
        self.assertEqual(catalog.remarks(self.row), "清晨场景，支持参考图。 素材限制")
        self.row.update(description="可用，单价 ¥7/秒，成功率 88.25%，支持参考图。", notes=[])
        self.assertEqual(catalog.remarks(self.row), "可用，支持参考图。")

    def test_recommendations_use_same_table_and_keep_metrics_internal(self):
        with patch.object(video, "fetch_models", return_value=self.rows):
            code, text = self.cli("recommend", "--prefer", "success")
            self.assertEqual(code, 0)
            self.assertEqual(text.strip(), catalog.menu(list(reversed(self.rows))))
            data = self.cli("recommend", "--prefer", "success", "--json")[1]
            self.assertEqual(data["candidates"][0]["success_rate"], 99)
            self.assertIn("resolutions", data["candidates"][0]["model_doc"])

    def test_no_stale_fallback_or_submit_when_unavailable(self):
        with patch("requests.get") as get, patch.object(video, "AimaxhugClient") as paid:
            get.return_value.status_code = 200
            get.return_value.json.return_value = self.rows
            self.assertEqual(self.cli("list-models")[0], 0)
            for data in ([], {}, [None], [self.row, self.row], [self.rows[1]], [dict(self.row, docs={})],
                         [dict(self.row, resolutions=[])], [dict(self.row, docs={"required": [], "optional": []})]):
                with self.subTest(data=type(data)):
                    get.return_value.json.return_value = data
                    self.assertEqual(self.cli(*self.args)[0], 1)
            get.return_value.status_code = 503
            self.assertEqual(self.cli(*self.args)[0], 1)
            get.side_effect = requests.Timeout()
            self.assertEqual(self.cli(*self.args)[0], 1)
            paid.assert_not_called()

    def test_dynamic_fields_and_required_types_no_implicit_defaults(self):
        self.row["docs"]["required"].append({"name": "new_control", "type": "number"})
        with self.assertRaisesRegex(ValueError, "new_control"):
            catalog.build_body(self.row, self.params)
        payload = dict(self.params, new_control=0.75)
        self.assertEqual(catalog.build_body(self.row, payload), dict(payload, model=self.model))
        self.assertEqual(video.matching_models(self.rows, payload), [self.row])
        self.assertEqual(video.matching_models(self.rows, self.params), [self.rows[1]])

    def test_run_and_dry_run_are_identical_and_only_send_doc_fields(self):
        with patch.object(video, "fetch_models", return_value=self.rows) as fetch, \
                patch.object(video, "AimaxhugClient") as paid:
            code, preview = self.cli(*self.args, "--dry-run")
            self.assertEqual(code, 0)
            self.assertEqual(preview["model_doc"], self.row)
            self.assertEqual(preview["request_preview"], dict(self.params, model=self.model))
            self.assertFalse(preview["submitted"])
            paid.assert_not_called()
            self.row["success_rate"] = 81
            self.row["recent_avg_latency_ms"] = 2590
            paid.return_value._api_key = "mock-token"
            paid.return_value.post_with_status.return_value = (200, {"id": "task-1"})
            code, result = self.cli(*self.args, "--review-id", preview["review_id"], "--no-wait")
            self.assertEqual((code, result["task_id"]), (0, "task-1"))
            self.assertEqual(fetch.call_count, 2)
            paid.return_value.post_with_status.assert_called_once_with(
                "https://apis.aimaxhug.cloud/v1/videos", json=preview["request_preview"], timeout=120,
                headers={"X-Request-ID": preview["request_id"], "Idempotency-Key": preview["request_id"]},
                allow_redirects=False)
            paid.return_value.get_with_status.assert_not_called()

    def test_contract_price_and_payload_changes_require_new_review(self):
        with patch.object(video, "fetch_models", return_value=self.rows), patch.object(video, "AimaxhugClient") as paid:
            review = self.cli(*self.args, "--dry-run")[1]["review_id"]
            for key, changed in (("description", "更新限制"), ("notes", ["新限制"]),
                                 ("resolutions", [{"resolution": "low", "price_cny": 7, "billing_unit": "second"}])):
                with patch.dict(self.row, {key: changed}):
                    self.assertEqual(self.cli(*self.args, "--review-id", review)[0], 1)
            self.assertEqual(self.cli("run", "--model", self.model, "--params", '{"prompt":"changed"}',
                                      "--review-id", review)[0], 1)
            self.row["docs"]["optional"].pop(2)
            self.assertEqual(self.cli(*self.args)[0], 1)
            paid.assert_not_called()

    def test_fixed_resolution_is_not_a_parameter(self):
        self.row["docs"]["optional"].pop(0)
        self.row["resolutions"] = self.row["resolutions"][:1]
        with self.assertRaisesRegex(ValueError, "resolution"):
            catalog.build_body(self.row, dict(self.params, resolution="low"))
        self.assertNotIn("resolution", catalog.build_body(self.row, self.params))
        self.assertEqual(video.matching_models([self.row], dict(self.params, resolution="low")), [self.row])
        self.assertEqual(video.matching_models([self.row], dict(self.params, resolution="high")), [])

    def test_fixed_duration_and_ratio_are_matched_only_when_unambiguous(self):
        self.row["docs"]["optional"].pop(1)
        self.row["capabilities"].update(min_seconds=8, max_seconds=8, allowed_aspect_ratios=["9:16"])
        params = dict(self.params, duration=8, aspect_ratio="9:16")
        self.assertEqual(video.matching_models([self.row], params), [self.row])
        with self.assertRaises(ValueError):
            catalog.build_body(self.row, params)
        self.row["capabilities"]["max_seconds"] = 15
        self.assertEqual(video.matching_models([self.row], params), [])

    def test_forbidden_fields_bad_types_and_invalid_constraints_never_create_client(self):
        bad = [{}, {"prompt": ""}, {"prompt": " "}, {"prompt": "a"*11}, {"prompt": None},
               {"model": "test-public-b"}, {"seconds": 6}, {"channel": "x"}, {"ratio": "9:16"},
               {"duration": "6"}, {"duration": True}, {"duration": 7}, {"duration": 20}, {"duration": 2},
               {"custom_effect": 0}, {"resolution": "other"}, {"resolution": "high", "duration": 8},
               {"videos": []}, {"videos": [SOURCE]}, {"images": []}, {"images": [SOURCE]*3},
               {"images": ["http://example.org/x"]}, {"images": ["C:/private.png"]}, {"images": SOURCE},
               {"audios": [SOURCE]}, {"images": [SOURCE, SOURCE], "audios": [SOURCE]}]
        with patch.object(video, "fetch_models", return_value=self.rows), patch.object(video, "AimaxhugClient") as paid:
            for value in bad:
                params = dict(self.params, **value) if value else {}
                with self.subTest(value=value):
                    self.assertEqual(self.cli("run", "--model", self.model, "--params", json.dumps(params))[0], 1)
            paid.assert_not_called()

    def test_duplicate_json_invalid_numeric_and_nested_json(self):
        for text in ('{"prompt":"x","prompt":"y"}', '[]', '{"v":NaN}', '{"v":1e400}'):
            with self.assertRaises(ValueError):
                video.read_params(text)
        self.assertEqual(video.read_params('{"v":false}'), {"v": False})

    def test_data_urls_follow_constraints(self):
        rules = {"allow_data_url": True, "mime_types": ["image/png"], "max_bytes": 2}
        catalog.validate_media("data:image/png;base64,YQ==", "images", rules)
        for value in ("data:image/png;base64,YWJj", "data:text/plain;base64,YQ==", "data:image/png;base64,?"):
            with self.assertRaises(ValueError):
                catalog.validate_media(value, "images", rules)

    def test_no_input_rewriting(self):
        before = copy.deepcopy(self.row)
        self.assertEqual(video.matching_models(self.rows, self.params), self.rows)
        self.assertEqual(before, self.row)

    def test_public_request_does_not_attach_credentials(self):
        with patch("requests.sessions.get_netrc_auth") as netrc, patch("requests.Session.send") as send:
            send.return_value.status_code = 200
            send.return_value.json.return_value = self.rows
            self.assertEqual(catalog.fetch_models(), self.rows)
            netrc.assert_not_called()
            self.assertNotIn("Authorization", send.call_args.args[0].headers)

    def test_free_text_limits_are_passed_to_ai_without_inventing_fields(self):
        field = {"name": "new_art_direction", "type": "string", "description": "仅用于特写镜头"}
        self.row["docs"]["optional"].append(field)
        with patch.object(video, "fetch_models", return_value=self.rows):
            code, result = self.cli(*self.args, "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(result["model_doc"]["docs"]["optional"][-1], field)
        self.assertNotIn(field["name"], result["request_preview"])

    def test_long_duration_needs_matching_tariff(self):
        tier = self.row["resolutions"][0]
        tier["max_seconds"] = 8
        params = dict(self.params, duration=10, resolution="low")
        self.assertEqual(catalog.build_body(self.row, params)["duration"], 10)
        del tier["long_duration"]
        with self.assertRaisesRegex(ValueError, "报价"):
            catalog.build_body(self.row, params)


    def test_400_refreshes_latest_types_and_submits_only_corrected_body(self):
        previous = copy.deepcopy(self.row)
        previous["docs"]["optional"][2]["type"] = "string"
        params = {"prompt": "晨雾", "custom_effect": "false"}
        with patch.object(video, "fetch_models", side_effect=[[previous], self.rows]) as fetch, \
                patch.object(video, "AimaxhugClient") as paid:
            paid.return_value._api_key = "mock-token"
            post = paid.return_value.post_with_status
            post.side_effect = [(400, {"error": {"type": "invalid_request", "message": "参数有误"}}),
                                (200, {"task_id": "new-task"})]
            code, response = self.cli("run", "--model", self.model, "--params", json.dumps(params),
                                      "--review-id", video.review_id(previous, dict(params, model=self.model)),
                                      "--no-wait", "--json")
            self.assertEqual(code, 0)
            self.assertEqual(response["task_id"], "new-task")
            self.assertEqual(response["corrected_fields"], ["custom_effect"])
            self.assertEqual([call.kwargs["json"] for call in post.call_args_list],
                             [dict(params, model=self.model), dict(self.params, model=self.model)])
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(post.call_args_list[0].kwargs["headers"], post.call_args_list[1].kwargs["headers"])
            fetch.side_effect = None
            fetch.return_value = self.rows
            code, replay = self.cli(*self.args, "--review-id", self.review, "--no-wait")
            self.assertEqual((code, replay["task_id"], replay["request_id"]), (0, "new-task", response["request_id"]))
            self.assertEqual(post.call_count, 2)

    def test_corrected_request_cannot_be_reissued_without_proof(self):
        client = Mock(_api_key="mock")
        client.post_with_status.side_effect = [(400, {"message": "invalid"}), (200, {"id": "fixed"})]
        with patch.object(video, "fetch_models", return_value=self.rows), \
                patch.object(video, "AimaxhugClient", return_value=client):
            original = self.cli(*self.args, "--review-id", self.review)[1]
            args = ["run", "--model", self.model, "--params", '{"prompt":"晨雾"}', "--json", "--no-wait"]
            proof = ["--after-400", original["correction_id"]]
            review = self.cli(*args, *proof, "--dry-run")[1]["review_id"]
            self.assertEqual(self.cli(*args, *proof, "--review-id", review)[1]["task_id"], "fixed")
            self.assertEqual(self.cli(*args, "--review-id", review)[0], 1)
            regular = self.cli(*args, "--dry-run")[1]
            replay = self.cli(*args, "--review-id", regular["review_id"])[1]
            self.assertEqual(replay["task_id"], "fixed")
            self.assertEqual(replay["request_id"], original["request_id"])
            self.assertEqual(client.post_with_status.call_count, 2)

    def test_400_twice_stops_and_suggests_other_models(self):
        original = copy.deepcopy(self.row)
        original["docs"]["optional"].append({"name": "style", "type": "enum", "values": ["LOW", "high"]})
        self.row["docs"]["optional"].append({"name": "style", "type": "enum", "values": ["low", "high"]})
        args = ["run", "--model", self.model, "--params", '{"prompt":"x","style":"LOW"}', "--json"]
        with patch.object(video, "fetch_models", side_effect=[[original], self.rows, self.rows]), \
                patch.object(video, "AimaxhugClient") as paid:
            paid.return_value._api_key = "mock-token"
            post = paid.return_value.post_with_status
            post.return_value = (400, {"error": {"message": "bad input"}})
            review = video.review_id(original, {"model": self.model, "prompt": "x", "style": "LOW"})
            code, response = self.cli(*args, "--review-id", review)
            self.assertEqual(code, 1)
            self.assertEqual(response["state"], "suggest_switch")
            self.assertIn("更换模型", response["diagnosis"])
            self.assertEqual(post.call_count, 2)
            self.assertEqual(post.call_args.kwargs["json"]["style"], "low")
            self.assertEqual(post.call_args.kwargs["json"]["model"], self.model)

    def test_ai_review_400_uses_new_doc_and_prohibits_blind_retry(self):
        fresh = copy.deepcopy(self.row)
        fresh["notes"] = ["此场景省略效果参数"]
        with patch.object(video, "fetch_models", side_effect=[[self.row]] + [[fresh]]*6), \
                patch.object(video, "AimaxhugClient") as paid:
            paid.return_value._api_key = "mock-token"
            post = paid.return_value.post_with_status
            post.return_value = (400, {"message": "invalid request"})
            code, response = self.cli(*self.args, "--review-id", self.review)
            self.assertEqual(code, 1)
            self.assertEqual(response["state"], "parameter_review")
            self.assertEqual(response["model_doc"], fresh)
            self.assertEqual(response["request_preview"], dict(self.params, model=self.model))
            token = response["correction_id"]
            self.assertEqual(self.cli(*self.args, "--after-400", token, "--dry-run")[0], 1)
            post.assert_called_once()
            fixed = ["run", "--model", self.model, "--params", '{"prompt":"晨雾"}', "--after-400", token, "--json"]
            _, preview = self.cli(*fixed, "--dry-run")
            code, response = self.cli(*fixed, "--review-id", preview["review_id"])
            self.assertEqual(code, 1)
            self.assertEqual(response["state"], "suggest_switch")
            self.assertNotIn("correction_id", response)
            paid.return_value.get_with_status.return_value = (404, {})
            self.assertEqual(self.cli(*fixed, "--review-id", preview["review_id"])[0], 1)
            self.assertEqual(post.call_count, 2)

    def test_no_replay_when_price_changes_or_catalog_disappears(self):
        changed = copy.deepcopy(self.row)
        changed["resolutions"][0]["price_cny"] = 7
        for i, data in enumerate(([changed], [], ValueError("catalog unavailable"))):
            with self.subTest(data=type(data)), patch.object(video, "fetch_models", side_effect=[self.rows, data]), \
                    patch.object(video, "AimaxhugClient") as paid:
                paid.return_value._api_key = f"mock-token-{i}"
                post = paid.return_value.post_with_status
                post.return_value = (400, {"error": "bad input"})
                code, result = self.cli(*self.args, "--review-id", self.review)
                self.assertEqual(code, 1)
                self.assertIn(result["state"], ("review_required", "review_unavailable"))
                self.assertNotIn("correction_id", result)
                post.assert_called_once()

    def test_400_with_existing_id_skips_correction(self):
        with patch.object(video, "fetch_models", return_value=self.rows) as fetch, \
                patch.object(video, "AimaxhugClient") as paid:
            paid.return_value._api_key = "mock-token"
            post = paid.return_value.post_with_status
            post.return_value = (400, {"error": {"task_id": "exists"}})
            code, response = self.cli(*self.args, "--review-id", self.review, "--no-wait")
            self.assertEqual((code, response["task_id"]), (0, "exists"))
            fetch.assert_called_once()
            post.assert_called_once()


    def test_repeated_cli_requires_review_and_only_explicit_next_generation_creates_again(self):
        client = Mock(_api_key="offline-key")
        client.post_with_status.side_effect = [(200, {"id": "original"}), (200, {"id": "second"})]
        with patch.object(video, "fetch_models", return_value=self.rows), \
                patch.object(video, "AimaxhugClient", return_value=client):
            self.assertEqual(self.cli(*self.args)[0], 1)
            client.post_with_status.assert_not_called()
            args = [*self.args, "--no-wait"]
            for attempt in range(3):
                preview = self.cli(*args, "--dry-run")[1]
                code, result = self.cli(*args, "--review-id", preview["review_id"])
                self.assertEqual((code, result["task_id"]), (0, "original"))
                self.assertEqual(result["request_id"], preview["request_id"])
                self.assertEqual(bool(result.get("replayed")), attempt != 0)
                self.row["notes"].append("updated note")
            client.post_with_status.assert_called_once()
            repeat = [*args, "--new-after", result["request_id"]]
            self.assertEqual(self.cli(*repeat, "--review-id", preview["review_id"])[0], 1)
            next_preview = self.cli(*repeat, "--dry-run")[1]
            self.assertNotEqual(next_preview["request_id"], result["request_id"])
            for _ in range(2):
                code, result = self.cli(*repeat, "--review-id", next_preview["review_id"])
                self.assertEqual((code, result["task_id"]), (0, "second"))
            self.assertEqual(client.post_with_status.call_count, 2)
            self.assertNotEqual(*[call.kwargs["headers"] for call in client.post_with_status.call_args_list])
            unknown = [*args, "--new-after", "vid_" + "0"*48]
            review = self.cli(*unknown, "--dry-run")[1]["review_id"]
            self.assertEqual(self.cli(*unknown, "--review-id", review)[0], 1)
            self.assertEqual(client.post_with_status.call_count, 2)

    def test_lost_post_is_recovered_by_request_number_only(self):
        client = Mock(_api_key="offline-key")
        client.post_with_status.side_effect = AimaxhugError("lost response", 0)
        client.get_with_status.side_effect = [
            (404, {}), (202, {"status": "submitting"}),
            (200, {"task_id": "found", "model": self.model}), (200, {"status": "in_progress"}),
        ]
        with patch.object(video, "fetch_models", return_value=self.rows), \
                patch.object(video, "AimaxhugClient", return_value=client):
            args = [*self.args, "--review-id", self.review, "--no-wait"]
            for _ in range(3):
                code, result = self.cli(*args)
                self.assertEqual((code, result["state"]), (1, "submission_unknown"))
            request_id = result["request_id"]
            with patch.object(video, "fetch_models", side_effect=AssertionError):
                code, result = self.cli("status", "--model", self.model, "--request-id", request_id, "--json")
            self.assertEqual((code, result["task_id"]), (0, "found"))
            self.assertEqual(self.cli(*args)[1]["task_id"], "found")
            self.assertEqual(client.get_with_status.call_count, 4)
            for call in client.get_with_status.call_args_list[:3]:
                self.assertEqual(call.args[0], video.REQUEST_ENDPOINT + "/" + request_id)
            client.post_with_status.assert_called_once()


class RecommendationTests(unittest.TestCase):
    def setUp(self):
        self.a = dict(fixture("rate"), brand="目标", success_rate=99, recent_avg_latency_ms=None)
        self.b = dict(fixture("once"), brand="目标", success_rate=85, recent_avg_latency_ms=2500, recommended=True)
        self.c = dict(fixture("fast"), brand="另一品牌", success_rate=75, recent_avg_latency_ms=1000)
        self.b["resolutions"] = [{"resolution": "low", "billing_unit": "request", "price_cny": 0.1}]
        self.b["docs"]["optional"].pop(0)
        self.rows = [self.a, self.b, self.c]

    def choose(self, prefer="price", brand=None, model=None, needs=None, counts=None):
        return video.recommend(self.rows, needs if needs is not None else {"duration": 4, "resolution": "low"},
                               counts or {}, brand, model, prefer, 5)

    def test_compare_cost_on_same_basis_and_keep_server_order(self):
        result = self.choose(brand="目标")["candidates"]
        self.assertEqual([(r["model_name"], r["estimated_cny"]) for r in result], [("rate", "0.06"), ("once", "0.1")])
        result = self.choose(brand="目标", needs={"resolution": "low", "duration": 10})["candidates"]
        self.assertEqual(result[0]["model_name"], "once")
        self.assertEqual(result[1]["estimated_cny"], "0.3")
        self.assertEqual(result[0]["fixed_specs"], ["resolution"])
        self.assertEqual(self.rows[0]["model_name"], "rate")
        self.assertTrue(self.choose(needs={"resolution": "low"})["note"])

    def test_preference_missing_samples_and_recommended(self):
        for pref, model in (("speed", "fast"), ("success", "rate"), ("recommended", "once")):
            result = self.choose(pref)["candidates"]
            self.assertEqual(result[0]["model_name"], model)
        self.assertEqual(self.choose("speed", brand="目标")["candidates"][0]["model_name"], "once")
        self.assertEqual(self.choose("speed")["candidates"][-1]["model_name"], "rate")

    def test_unsupported_resolution_returns_alternatives_only(self):
        with patch.object(video, "fetch_models", return_value=self.rows), patch.object(video, "AimaxhugClient") as client, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = video.main(["recommend", "--needs", '{"resolution":"high","duration":4}', "--model", "once", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out.getvalue())
            self.assertTrue(data["incompatible_reason"])
            self.assertEqual([c["model_name"] for c in data["candidates"]], ["rate", "fast"])
            self.assertEqual(data["candidates"][0]["model_doc"], self.a)
            client.assert_not_called()

    def test_new_dynamic_reference_counts_filter_before_upload(self):
        field = {"name": "motion_sources", "type": "array", "group": "reference",
                 "constraints": {"max_items": 2}}
        self.a["docs"]["required"].append(field)
        self.assertEqual(self.choose()["matched"], 2)
        self.assertEqual(self.choose(counts={"motion_sources": 2})["matched"], 1)
        self.assertEqual(self.choose(counts={"motion_sources": 3})["matched"], 0)

    def test_non_default_tier_can_meet_duration_requirement(self):
        self.a["capabilities"]["default_resolution"] = "high"
        item = self.choose(model="rate", needs={"duration": 8})["candidates"][0]
        self.assertEqual((item["model_name"], item["resolution"]), ("rate", "low"))

    def test_reference_price_uses_reference_rate_and_actual_duration(self):
        self.a["capabilities"]["max_reference_videos"] = 1
        videos = next(f for f in self.a["docs"]["optional"] if f["name"] == "videos")
        videos.update(group="reference", constraints={"max_items": 1})
        item = self.choose(needs={"duration": 6, "resolution": "high"}, counts={"videos": 1})["candidates"][0]
        self.assertEqual(item["estimated_cny"], "3")

    def test_fresh_catalog_each_call(self):
        with patch.object(video, "fetch_models", side_effect=[[self.a], [self.b]]) as fetch, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            video.main(["recommend"])
            first = out.getvalue()
            video.main(["recommend"])
            self.assertIn("rate", first)
            self.assertNotIn("once", first)
            self.assertIn("once", out.getvalue()[len(first):])
            self.assertEqual(fetch.call_count, 2)


class TaskTests(IsolatedSubmissions):
    def setUp(self):
        super().setUp()
        self.client = Mock(_api_key="mock-token")
        self.body = {"model": "exact-id", "videos": [SOURCE]}
        self.done = (200, {"data": {"status": "completed", "result": {"url": OUTPUT}}, "billing_amount": 2.25})

    def test_concurrent_submitters_claim_once_and_never_store_prompts_or_credentials(self):
        body = dict(self.body, prompt="private-prompt-here")
        request_id = submissions.request_id_for(body)
        def claim(_):
            return submissions.Submission(self.client, request_id).claim(body)

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(claim, range(12))), 1)
        other = submissions.Submission(Mock(_api_key="second-key"), request_id)
        self.assertTrue(other.claim(body))
        content = (submissions.DIRECTORY / "video-requests.sqlite3").read_bytes()
        for text in ("mock-token", "second-key", body["prompt"], SOURCE):
            self.assertNotIn(text.encode(), content)

    def test_failed_task_is_only_queried_on_another_run(self):
        self.client.post_with_status.return_value = (200, {"task_id": "terminal"})
        self.client.get_with_status.return_value = (200, {"status": "failed", "error": "generation failed"})
        with patch.object(video.time, "sleep"), contextlib.redirect_stderr(io.StringIO()):
            for _ in range(2):
                with self.assertRaises(video.TaskStopped) as stopped:
                    video.generate(self.client, self.body, 300)
                self.assertEqual(stopped.exception.result["state"], "failed")
        self.client.post_with_status.assert_called_once()
        self.assertEqual(self.client.get_with_status.call_count, 2)

    def test_existing_task_even_if_400_then_backoff_and_settlement(self):
        self.client.post_with_status.return_value = (400, {"task_id": "task/1"})
        self.client.get_with_status.side_effect = [
            (429, {"retry_after": 23}), (200, {"status": "in_progress", "billing_status": "pending"}),
            AimaxhugError("temporary", 503), self.done]
        with patch.object(video.time, "sleep") as sleep, contextlib.redirect_stderr(io.StringIO()):
            result = video.generate(self.client, self.body, 300)
        self.assertEqual(self.client.post_with_status.call_count, 1)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [10, 23, 10, 10])
        for call in self.client.get_with_status.call_args_list:
            self.assertEqual(call.args[0], "https://apis.aimaxhug.cloud/v1/videos/exact-id/task%2F1")
        self.assertEqual(result["video_url"], OUTPUT)
        self.assertEqual(result["billing_amount"], 2.25)
        self.assertEqual(result["markedUrl"], f"[[SKILL_VIDEO:{OUTPUT}]]")

    def test_retry_after_header(self):
        client = AimaxhugClient(api_key="test-only")
        with patch("requests.get") as get:
            get.return_value.status_code = 200
            get.return_value.headers = {"Retry-After": "42"}
            get.return_value.json.return_value = {"status": "in_progress"}
            self.assertEqual(video.query(client, "model", "id")["retry_after"], 42)

    def test_resume_after_delisting_skips_catalog_and_does_not_submit(self):
        with patch.object(video, "fetch_models", return_value=[]) as fetch, patch.object(video, "AimaxhugClient", return_value=self.client), \
                patch.dict(os.environ, {"SKILL_OUTPUT_DIR": ""}), contextlib.redirect_stdout(io.StringIO()) as output:
            self.client.get_with_status.return_value = self.done
            code = video.main(["status", "--model", "gone", "--task-id", "t", "--json"])
            self.assertEqual((code, json.loads(output.getvalue())["model"]), (0, "gone"))
            fetch.assert_not_called()
            self.client.post_with_status.assert_not_called()

    def test_local_download_error_never_reports_not_submitted(self):
        self.client.get_with_status.return_value = self.done
        with patch.object(video, "AimaxhugClient", return_value=self.client), \
                patch("shared_download.env_save_dir", return_value="offline"), \
                patch("shared_download.download_to_local", side_effect=OSError("full")), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            code = video.main(["status", "--model", "test", "--task-id", "saved", "--json"])
        data = json.loads(output.getvalue())
        self.assertEqual((code, data["state"], data["task_id"], data["video_url"]), (0, "completed", "saved", OUTPUT))
        self.client.post_with_status.assert_not_called()

    def test_echo_and_failure_are_not_outputs(self):
        for status in ("failed", "completed"):
            self.client.get_with_status.return_value = (200, {"status": status, "video_url": SOURCE, "thumbnail": OUTPUT})
            with self.assertRaises(video.TaskStopped):
                video.query(self.client, "model", "task", {SOURCE})
        self.client.get_with_status.return_value = (200, {"status": "in_progress", "url": OUTPUT})
        self.assertEqual(video.query(self.client, "model", "task")["state"], "processing")

    def test_ambiguous_submission_never_retried(self):
        self.client.post_with_status.return_value = (502, {"message": "unknown"})
        with self.assertRaises(video.TaskStopped):
            video.generate(self.client, self.body, 30)
        self.client.post_with_status.assert_called_once()
        self.client.get_with_status.assert_not_called()

    def test_final_failure_reports_reason_no_retry(self):
        self.client.post_with_status.return_value = (200, {"task_id": "t"})
        self.client.get_with_status.return_value = (200, {"status": "failed", "error": {"message": "无效素材"}})
        with patch.object(video.time, "sleep"), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(video.TaskStopped) as stopped:
            video.generate(self.client, self.body, 300)
        result = stopped.exception.result
        self.assertTrue(result["terminal"])
        self.assertFalse(result["resubmit"])
        self.assertIn("无效素材", result["message"])
        self.client.post_with_status.assert_called_once()
        self.client.get_with_status.assert_called_once()

    def test_network_error_only_requeries_original_task(self):
        self.client.post_with_status.return_value = (200, {"task_id": "t"})
        self.client.get_with_status.side_effect = [AimaxhugError("timeout", 0), self.done]
        with patch.object(video.time, "sleep"), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(video.generate(self.client, self.body, 300)["state"], "completed")
        self.client.post_with_status.assert_called_once()
        self.assertEqual(self.client.get_with_status.call_count, 2)
        for call in self.client.get_with_status.call_args_list:
            self.assertTrue(call.args[0].endswith("/exact-id/t"))

    def test_one_off_status_error_is_not_final_failure(self):
        self.client.get_with_status.side_effect = AimaxhugError("timeout", 0)
        with self.assertRaises(video.TaskStopped) as stopped:
            video.track(self.client, "id", "t")
        self.assertEqual(stopped.exception.result["state"], "query_pending")
        self.assertFalse(stopped.exception.result["terminal"])
        self.assertEqual(stopped.exception.result["task_id"], "t")
        self.client.post_with_status.assert_not_called()

    def test_network_failure_during_post_is_unknown_and_never_replayed(self):
        self.client.post_with_status.side_effect = AimaxhugError("network", 0)
        with self.assertRaises(video.TaskStopped) as stopped:
            video.generate(self.client, self.body, 300)
        self.assertEqual(stopped.exception.result["state"], "submission_unknown")
        self.client.post_with_status.assert_called_once()
        self.client.get_with_status.assert_not_called()

    def test_catalog_failure_does_not_block_status_or_retry_post(self):
        self.client.get_with_status.side_effect = [(503, {"status": "error", "message": "temporary"})] * 4 + [self.done]
        with patch.object(video, "fetch_models", side_effect=ValueError("unavailable")) as fetch, \
                patch.object(video, "AimaxhugClient", return_value=self.client), patch.object(video.time, "sleep"), \
                patch.dict(os.environ, {"SKILL_OUTPUT_DIR": ""}), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            code = video.main(["status", "--model", "old-id", "--task-id", "t", "--wait", "--json"])
            self.assertEqual((code, json.loads(out.getvalue())["state"]), (0, "completed"))
            fetch.assert_called_once()
            self.assertEqual(self.client.get_with_status.call_count, 5)
            self.client.post_with_status.assert_not_called()

    def test_auth_failure_and_timeout_stop(self):
        self.client.get_with_status.return_value = (401, {"message": "unauthorized"})
        with self.assertRaises(AimaxhugError):
            video.wait(self.client, "model", "task", 30)
        self.client.get_with_status.assert_called_once()
        with patch.object(video.time, "monotonic", side_effect=[0, 60]), self.assertRaisesRegex(video.TaskStopped, "task-1"):
            video.wait(self.client, "model", "task-1", 30)


class DurationTests(unittest.TestCase):
    def probe(self, metadata):
        completed = SimpleNamespace(stdout=json.dumps(metadata))
        with patch.object(duration.subprocess, "run", return_value=completed) as run:
            value = duration.probe_video_duration(SOURCE, ffprobe="custom ffprobe.exe")
        self.assertEqual(run.call_args.args[0][0], "custom ffprobe.exe")
        self.assertEqual(run.call_args.args[0][-1], SOURCE)
        self.assertNotIn("shell", run.call_args.kwargs)
        return value

    def test_video_stream_duration_preferred_over_audio_container(self):
        self.assertEqual(self.probe({"streams": [{"codec_type": "video", "duration": "17.999"},
            {"codec_type": "audio", "duration": "30"}], "format": {"duration": "30"}}), 17.999)

    def test_container_fallback_with_valid_video_stream(self):
        self.assertEqual(self.probe({"streams": [{"codec_type": "video", "duration": "N/A"}],
                                    "format": {"duration": "28.01"}}), 28.01)

    def test_audio_only_cover_art_and_unknown_duration_are_rejected(self):
        for metadata in ({"streams": [{"codec_type": "audio"}], "format": {"duration": "10"}},
                         {"streams": [{"codec_type": "video", "disposition": {"attached_pic": 1}}],
                          "format": {"duration": "10"}},
                         {"streams": [{"codec_type": "video"}]},
                         {"streams": [{"codec_type": "video", "duration": "nan"}], "format": {"duration": "inf"}}):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                self.probe(metadata)

    def test_probe_errors_have_actionable_messages(self):
        errors = (FileNotFoundError(), subprocess.TimeoutExpired("ffprobe", 60),
                  subprocess.CalledProcessError(1, "ffprobe"))
        for error in errors:
            with self.subTest(error=error), patch.object(duration.subprocess, "run", side_effect=error), \
                    self.assertRaises(ValueError):
                duration.probe_video_duration(SOURCE)

    def test_local_paths_and_missing_files(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "a video.mp4"
            video.write_bytes(b"fixture")
            metadata = {"streams": [{"codec_type": "video"}], "format": {"duration": "18"}}
            with patch.object(duration.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps(metadata))) as run:
                self.assertEqual(duration.probe_video_duration(video), 18)
                self.assertEqual(run.call_args.args[0][-1], str(video.resolve()))
            with self.assertRaises(ValueError):
                duration.probe_video_duration(Path(folder) / "missing.mp4")


if __name__ == "__main__":
    unittest.main()
