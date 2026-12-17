#!/usr/bin/env python3
"""List live video offers, validate explicit JSON parameters, submit and resume tasks."""

import argparse
import hashlib
import json
import math
import re
import sqlite3
import sys
import time
from decimal import InvalidOperation
from urllib.parse import quote

from shared_client import AimaxhugClient, AimaxhugError
from shared_markers import mark_url
from video_catalog import INVALID_ROW, build_body, corrected_body, fetch_models, matching_models, menu, select_model
from video_recommend import PREFERENCES, recommend, recommendation_table
from video_submissions import Submission, REQUEST_ID, request_id_for


VIDEO_ENDPOINT = "https://apis.aimaxhug.cloud/v1/videos"
REQUEST_ENDPOINT = "https://apis.aimaxhug.cloud/v1/video-requests"
POLL_INTERVAL = 10
DEFAULT_POLL_TIMEOUT = 1800
DONE = {"completed", "complete", "succeeded", "success", "done", "finished"}
FAILED = {"failed", "failure", "error", "cancelled", "canceled", "rejected", "expired"}


def log(message):
    print(message, file=sys.stderr, flush=True)


def read_params(text):
    if text == "-":
        text = sys.stdin.buffer.read().decode("utf-8-sig")
        if not text.strip():
            raise ValueError("未收到标准输入中的参数 JSON。请用环境变量提供密钥，标准输入只传参数。")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"JSON 包含重复字段 {key}")
            result[key] = value
        return result

    params = json.loads(text, object_pairs_hook=unique)
    if not isinstance(params, dict):
        raise ValueError("参数须为一个 JSON 对象")
    json.dumps(params, allow_nan=False)
    return params


def review_id(row, body, new_after=None, correction=None):
    """Identify the exact request and its contract, excluding volatile performance data."""
    contract = {key: row.get(key) for key in ("docs", "capabilities", "description", "notes", "resolutions")}
    data = json.dumps([contract, body, new_after, correction], sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:20]


def nested(response):
    if not isinstance(response, dict):
        return {}
    return response["data"] if isinstance(response.get("data"), dict) else response


def task_id_of(response):
    nodes = [nested(response), response]
    for node in list(nodes):
        nodes.extend(node[k] for k in ("error", "detail", "result") if isinstance(node.get(k), dict))
    for node in nodes:
        for key in ("task_id", "taskId", "id"):
            value = node.get(key)
            if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
                return str(value).strip()
    return ""


def status_of(response):
    for node in (nested(response), response):
        for key in ("task_status", "state", "status"):
            value = node.get(key)
            if isinstance(value, str) and value.strip() and not value.isdigit():
                return value.lower().strip()
    return ""


def message_of(response):
    for node in (nested(response), response):
        for key in ("error", "error_message", "fail_reason", "failure_reason", "reason", "detail", "message", "msg"):
            if node.get(key):
                value = node[key]
                if isinstance(value, dict):
                    return str(value.get("message") or value.get("detail") or value)
                return str(value)
    return "接口未提供详细说明"


def video_url_of(response, inputs=()):
    """Skip input echoes and preview branches."""
    blocked = ("reference", "input", "source", "request", "origin", "upload",
               "cover", "poster", "thumb", "preview", "image", "last_frame", "audio", "callback", "webhook")
    candidates = []

    def visit(node, path=(), depth=0):
        if depth > 10:
            return
        if isinstance(node, dict):
            for key, child in node.items():
                key = str(key).lower()
                if key in ("images", "audios", "videos", "first_frame", "last_frame") or any(token in key for token in blocked):
                    continue
                visit(child, path + (key,), depth + 1)
        elif isinstance(node, list):
            for child in node:
                visit(child, path, depth + 1)
        elif isinstance(node, str) and node.startswith(("http://", "https://")) and node not in inputs:
            if any(token in key for key in path for token in ("video", "output", "result", "download", "file", "url")):
                score = 2 if node.split("?", 1)[0].lower().endswith((".mp4", ".webm", ".mov", ".m4v", ".mkv", ".avi")) else 1
                if any(key in ("output", "outputs", "result", "results") for key in path):
                    score += 4
                candidates.append((score, node))

    visit(response)
    return max(candidates, key=lambda item: item[0])[1] if candidates else ""


def path_part(value):
    if not value.strip() or value in (".", ".."):
        raise ValueError("无效的模型或任务 ID")
    return quote(value, safe="")


def retry_delay(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return POLL_INTERVAL
    return max(POLL_INTERVAL, seconds) if math.isfinite(seconds) else POLL_INTERVAL


class TaskStopped(Exception):
    def __init__(self, state, model, task_id, message):
        super().__init__(message)
        self.result = {"state": state, "model": model, "task_id": task_id,
                       "message": message, "terminal": state == "failed", "resubmit": False}


def query(client, model, task_id, inputs=(), timeout=120):
    url = f"{VIDEO_ENDPOINT}/{path_part(model)}/{path_part(task_id)}"
    headers = {}
    code, response = client.get_with_status(url, timeout=timeout, allow_redirects=False, response_headers=headers)
    if not isinstance(response, dict):
        raise AimaxhugError(f"查询响应格式无效，task_id={task_id}", code)
    data = nested(response)
    status = "in_progress" if code == 429 else status_of(response)
    if status in FAILED and (200 <= code < 300 or status in ("failed", "failure", "rejected", "cancelled", "canceled")):
        raise TaskStopped("failed", model, task_id, f"任务最终失败，{message_of(response)}。未重新提交。")
    if code != 429 and (not 200 <= code < 300 or response.get("success") is False or data.get("success") is False):
        raise AimaxhugError(f"原任务的查询请求失败，{message_of(response)}", code)
    result = {"state": "processing", "task_id": task_id, "model": model, "api_status": status or "unknown"}
    for field in ("progress", "billing_status", "billing_amount", "upgrade_deadline", "upgrade_job_id", "upgrade_of"):
        value = data.get(field, response.get(field))
        if value is not None:
            result[field] = value
    url = video_url_of(response, inputs) if code != 429 else ""
    if status in DONE or (url and not status):
        if not url:
            raise TaskStopped("query_pending", model, task_id, "任务已完成但未找到成品链接，请核查原任务")
        result.update(state="completed", video_url=url, markedUrl=mark_url(url, "video"))
    else:
        result["retry_after"] = max(retry_delay(headers.get("Retry-After")),
                                    retry_delay(data.get("retry_after", response.get("retry_after"))))
    return result


def wait(client, model, task_id, timeout, inputs=(), initial_delay=0):
    deadline = time.monotonic() + timeout
    delay = initial_delay
    consecutive_errors = 0
    diagnosed = False
    while time.monotonic() < deadline:
        if delay:
            time.sleep(max(0, min(delay, deadline - time.monotonic())))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            result = query(client, model, task_id, inputs, min(120, remaining))
        except (AimaxhugError, OSError) as exc:
            consecutive_errors += 1
            if not diagnosed and (consecutive_errors >= 2 or getattr(exc, "status_code", 0) == 400):
                diagnosed = True
                check_listing(model)
            if isinstance(exc, AimaxhugError) and exc.status_code not in (0, 408, 429) and exc.status_code < 500:
                raise
            log(f"任务 {task_id} 暂时查询失败，稍后继续查询原任务。{exc}")
            delay = POLL_INTERVAL
            continue
        consecutive_errors = 0
        if result["state"] == "completed":
            return result
        delay = result["retry_after"]
        log(f"任务 {task_id} {result['api_status']}" + (f" 进度 {result['progress']}" if "progress" in result else ""))
    raise TaskStopped("query_pending", model, task_id, f"等待超时，请用 status 继续查询原任务 {task_id}")


def track(client, model, task_id, timeout=None, inputs=(), delay=0):
    try:
        if timeout is None:
            return query(client, model, task_id)
        return wait(client, model, task_id, timeout, inputs, delay)
    except (AimaxhugError, OSError) as exc:
        if timeout is None and getattr(exc, "status_code", None) == 400:
            check_listing(model)
        raise TaskStopped("query_pending", model, task_id, f"无法确认终态，仅查询原任务。{exc}") from exc


def check_listing(model):
    """Diagnostic only. Never reroute or recreate an accepted task."""
    try:
        select_model(fetch_models(), model)
        log("已复查目录，原模型仍在列，未重新提交。")
    except INVALID_ROW as exc:
        log(f"复查目录未确认原模型，未重新提交。{exc}")


def correction_id(row, body):
    """Bind an AI-assisted correction to the same model, rates and rejected request."""
    def digest(value):
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]
    return digest([row["model_name"], row["resolutions"]]) + "." + digest(body)


def diagnose_400(row, body, reason, already_corrected):
    model = body["model"]
    stop = TaskStopped("parameter_review", model, None, f"创建请求被拒绝（HTTP 400）。{reason}")
    stop.result.update(http_status=400, request_preview=body, corrected_once=already_corrected)
    try:
        fresh = select_model(fetch_models(), model)
        stop.result["model_doc"] = fresh
    except INVALID_ROW as exc:
        stop.result.update(state="suggest_switch" if already_corrected else "review_unavailable",
                           diagnosis=str(exc) + ("。纠正后仍返回 400，是否需要更换模型？" if already_corrected else ""))
        raise stop from exc
    if already_corrected:
        stop.result.update(state="suggest_switch", diagnosis="纠正后仍返回 400。是否需要更换模型？")
        raise stop
    if not row or row.get("resolutions") != fresh.get("resolutions"):
        stop.result.update(state="review_required", diagnosis="报价已改变或缺少原报价，请先重新核对。")
        raise stop
    stop.result["correction_id"] = correction_id(fresh, body)
    try:
        corrected = corrected_body(fresh, body)
    except INVALID_ROW as exc:
        stop.result["diagnosis"] = str(exc)
        raise stop from exc
    if corrected == body:
        stop.result["diagnosis"] = "结构校验通过。请对照完整文档检查条件必填、互斥和素材规则，禁止原样重发。"
        raise stop
    return fresh, corrected


def recover_task(client, model, submission):
    """Only GET is allowed if another process already claimed this request."""
    task_id = submission.task()
    if task_id:
        return task_id
    try:
        code, response = client.get_with_status(
            f"{REQUEST_ENDPOINT}/{submission.request_id}", timeout=30, allow_redirects=False)
        if code == 200 and isinstance(response, dict) and response.get("model") == model:
            task_id = task_id_of(response)
            if task_id:
                submission.remember(task_id)
                return task_id
    except (AimaxhugError, OSError, ValueError):
        pass
    raise TaskStopped("submission_unknown", model, None,
                      "原请求尚未确认，请用 status --request-id 继续查询，禁止补发。")


def generate(client, body, timeout, no_wait=False, row=None, correction=None, new_after=None):
    request_id = correction.split(".", 1)[0] if correction else request_id_for(body, new_after)
    submission = Submission(client, request_id)
    log(f"REQUEST_ID: {request_id}")
    try:
        path_part(body["model"])
        if submission.claim(body, new_after, correction):
            result = _submit(client, submission, body, timeout, no_wait, row, bool(correction))
        else:
            task_id = recover_task(client, body["model"], submission)
            log(f"已拦截重复提交，沿用原 TASK_ID: {task_id}")
            result = _follow(client, body, task_id, timeout, no_wait)
            result["replayed"] = True
        result["request_id"] = submission.request_id
        return result
    except TaskStopped as exc:
        exc.result["request_id"] = submission.request_id
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        stop = TaskStopped("submission_unknown", body["model"], None,
                           f"无法确认本次提交，请按原请求号核对，禁止补发。{exc}")
        stop.result["request_id"] = request_id
        raise stop from exc


def _submit(client, submission, body, timeout, no_wait, row, after_400):
    model = body["model"]
    headers = {"X-Request-ID": submission.request_id, "Idempotency-Key": submission.request_id}
    try:
        code, response = client.post_with_status(VIDEO_ENDPOINT, json=body, headers=headers,
                                                 timeout=120, allow_redirects=False)
    except (AimaxhugError, OSError) as exc:
        if getattr(exc, "status_code", None) == 400:
            check_listing(model)
        raise TaskStopped("submission_unknown", model, None, f"提交结果未知，请核对任务记录，勿重发。{exc}") from exc
    if not isinstance(response, dict):
        raise TaskStopped("submission_unknown", model, None, "提交响应无法识别，请核对任务记录，勿重发")
    task_id = task_id_of(response)
    if not task_id:
        if code == 400:
            reason = message_of(response)
            if (status_of(response) in DONE or status_of(response) in {"queued", "processing", "in_progress"}
                    or re.search(r"\btask_?id\s*[:=：]|任务已创建|已提交任务|视频已提交", reason, re.I)):
                raise TaskStopped("submission_unknown", model, None, f"可能已受理，请核对任务记录，勿重发。{reason}")
            try:
                fresh, corrected = diagnose_400(row, body, reason, after_400)
            except TaskStopped as stop:
                if "correction_id" in stop.result:
                    proof = submission.request_id + "." + stop.result["correction_id"]
                    submission.allow_correction(proof)
                    stop.result["correction_id"] = proof
                raise
            changed = [key for key in body if body[key] != corrected[key]]
            log("HTTP 400，已按最新文档纠正参数格式，仅重试一次。" + "、".join(changed))
            proof = submission.request_id + "." + correction_id(fresh, body)
            submission.allow_correction(proof)
            if not submission.claim(corrected, correction=proof):
                return _follow(client, corrected, recover_task(client, model, submission), timeout, no_wait)
            result = _submit(client, submission, corrected, timeout, no_wait, fresh, True)
            result["corrected_fields"] = changed
            return result
        state = "not_submitted" if 400 <= code < 500 else "submission_unknown"
        raise TaskStopped(state, model, None, f"未获得任务 ID，请核对任务记录，勿重发。{message_of(response)}")
    log(f"TASK_ID: {task_id}")
    try:
        submission.remember(task_id)
    except (OSError, sqlite3.Error):
        log("任务已提交，本地保存失败，请保留任务 ID，仅查询原任务。")
    if status_of(response) in FAILED:
        raise TaskStopped("failed", model, task_id, f"任务最终失败，{message_of(response)}。未重新提交。")
    if not 200 <= code < 300:
        log(f"HTTP {code} 响应含任务 ID，保留原任务。")
    return _follow(client, body, task_id, timeout, no_wait, response.get("retry_after"))


def _follow(client, body, task_id, timeout, no_wait, retry_after=None):
    model = body["model"]
    if no_wait:
        return {"state": "submitted", "model": model, "task_id": task_id}
    inputs = {item for value in body.values() for item in (value if isinstance(value, list) else [value])
              if isinstance(item, str)}
    return track(client, model, task_id, timeout, inputs, retry_delay(retry_after))


def emit(result, as_json):
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        return
    for key, value in result.items():
        if key == "local_path" and value:
            print(f"VIDEO_SAVED: {value}")
        elif key in ("request_preview", "model_doc"):
            print(f"{key}: {json.dumps(value, ensure_ascii=False)}")
        else:
            print(f"{key}: {value}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="动态查询视频模型、校验参数、提交和查询视频任务")
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list-models", help="列出视频模型名称、ID 和备注，无需 API Key")
    choice = listing.add_mutually_exclusive_group()
    choice.add_argument("--model", help="按完整 ID 查看该模型，配合 --json 获取完整参数文档")
    choice.add_argument("--match", help="按完整参数 JSON 筛选可提交的候选模型，- 表示从标准输入读取")
    suggest = sub.add_parser("recommend", help="根据最新文档和需求推荐，绝不提交")
    suggest.add_argument("--needs", default="{}", help="从文档选出的需求参数 JSON，可以只填一部分")
    suggest.add_argument("--counts", default="{}", help="按文档字段给出参考素材数量 JSON，无需先上传")
    suggest.add_argument("--brand", help="当前目录中的品牌名或品牌 ID")
    suggest.add_argument("--model", help="指定的完整 ID，不匹配时只推荐替代方案")
    suggest.add_argument("--prefer", choices=PREFERENCES, default="price", help="总价、成功率、近期耗时或平台推荐")
    suggest.add_argument("--limit", type=int, default=5, help="推荐数量，默认 5")
    run = sub.add_parser("run", help="按实时文档校验并生成视频")
    run.add_argument("--params", required=True, help="文档声明的 JSON 对象，- 表示从标准输入读取 UTF-8 JSON")
    run.add_argument("--dry-run", action="store_true", help="只查目录与校验，不上传、不创建任务")
    run.add_argument("--review-id", help="使用预检返回的 review_id 核对参数、文档与报价是否变化")
    repeat = run.add_mutually_exclusive_group()
    repeat.add_argument("--after-400", help="按文档纠正被拒绝的请求时传入 correction_id，禁止继续重试")
    repeat.add_argument("--new-after", help="仅限用户明确授权再生成一条，传入上一次的 request_id 并重新预检")
    run.add_argument("--no-wait", action="store_true", help="提交后立即返回任务 ID")
    status = sub.add_parser("status", help="用原始模型 ID 与任务 ID 查询，模型下架后也可尝试")
    lookup = status.add_mutually_exclusive_group(required=True)
    lookup.add_argument("--task-id")
    lookup.add_argument("--request-id", help="创建响应丢失时只读找回原任务")
    status.add_argument("--wait", action="store_true", help="持续轮询直至终态或超时")
    for command in (run, status):
        command.add_argument("--model", required=True, help="目录返回的完整 model_name")
        command.add_argument("--poll-timeout", type=int, default=DEFAULT_POLL_TIMEOUT, help="最长等待秒数，默认 1800")
    for command in (listing, suggest, run, status):
        command.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    try:
        if args.command == "recommend":
            if args.limit < 1:
                raise ValueError("推荐数量须大于 0")
            result = recommend(fetch_models(), read_params(args.needs), read_params(args.counts),
                               args.brand, args.model, args.prefer, args.limit)
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else recommendation_table(result))
            return 0
        if args.command == "list-models":
            rows = fetch_models()
            if args.model is not None:
                row = select_model(rows, args.model)
                print(json.dumps(row, ensure_ascii=False, indent=2) if args.json else menu([row]))
            else:
                if args.match is not None:
                    rows = matching_models(rows, read_params(args.match))
                print(json.dumps(rows, ensure_ascii=False, indent=2) if args.json else menu(rows))
            return 0
        if args.poll_timeout <= 0:
            raise ValueError("最长等待秒数须大于 0")
        if args.command == "run":
            row = select_model(fetch_models(), args.model)
            params = read_params(args.params)
            body = build_body(row, params)
            reviewed = review_id(row, body, args.new_after, args.after_400)
            request_id = request_id_for(body, args.new_after)
            if not args.dry_run and not args.review_id:
                raise ValueError("请先 --dry-run 预检，获得用户授权后携带 --review-id 提交一次。")
            if args.review_id is not None and args.review_id != reviewed:
                raise ValueError("模型文档、报价或请求参数已变化，请重新核对并预检。未提交。")
            if args.after_400 is not None:
                request_id, _, proof = args.after_400.partition(".")
                original, sep, rejected = proof.partition(".")
                current, updated = correction_id(row, body).split(".")
                if (not REQUEST_ID.fullmatch(request_id) or not sep or current != original
                        or len(rejected) != 20 or rejected == updated):
                    raise ValueError("纠正请求必须保持模型和报价一致，并修正原参数，不能原样重发。")
            if args.dry_run:
                emit({"state": "validated", "submitted": False, "request_preview": body,
                      "request_id": request_id, "review_id": reviewed, "model_doc": row}, args.json)
                return 0
            result = generate(AimaxhugClient(), body, args.poll_timeout, args.no_wait,
                              row=row, correction=args.after_400, new_after=args.new_after)
        else:
            client = AimaxhugClient()
            task_id = args.task_id
            if args.request_id:
                task_id = recover_task(client, args.model, Submission(client, args.request_id))
            result = track(client, args.model, task_id, args.poll_timeout if args.wait else None)
            if args.request_id:
                result["request_id"] = args.request_id
        if result["state"] == "completed":
            from shared_download import download_to_local, env_save_dir
            try:
                save_dir = env_save_dir()
                if save_dir:
                    result["local_path"] = download_to_local(
                        result["video_url"], save_dir, 1, default_ext=".mp4", timeout=300) or ""
            except (OSError, ValueError, AimaxhugError):
                result["message"] = "视频已完成，本地下载失败，请使用原链接，勿重新生成。"
        emit(result, args.json)
        return 0
    except TaskStopped as exc:
        if args.command == "status" and args.request_id:
            exc.result["request_id"] = args.request_id
        emit(exc.result, args.json)
        return 1
    except sqlite3.Error:
        emit({"state": "query_pending", "message": "本地记录暂不可用，请核对原任务，禁止重发。"}, args.json)
        return 1
    except (ValueError, AimaxhugError, OSError, KeyError, TypeError, AttributeError, InvalidOperation, OverflowError) as exc:
        if args.command == "status":
            emit({"state": "query_pending", "task_id": args.task_id, "request_id": args.request_id,
                  "resubmit": False, "message": f"请仅核对原任务，查询异常。{exc}"}, args.json)
        else:
            emit({"state": "not_submitted", "resubmit": False, "message": str(exc)}, args.json)
        return 1
    except KeyboardInterrupt:
        log("已中断本地操作，服务端任务不会取消。若已提交，请查询原任务。")
        return 130


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    sys.exit(main())
