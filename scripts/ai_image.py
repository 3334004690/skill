#!/usr/bin/env python3
"""Generate images from text or edit existing images using Aimaxhug API.

## AGENT INSTRUCTIONS — READ FIRST
- Default flow: ALWAYS use `run` (generate + show result).
- Use the Chinese creative menu when the user needs options. Reuse an existing
  model choice or authorization to choose; do not ask them to fill every field.
- Technical capabilities are available through list-models --json. Dynamic-size
  models accept auto or a valid pixel size through --resolution.
- Multi-image (--count > 1): tasks run in parallel automatically.
  If user specifies --styles, use those; otherwise auto-generate different styles.
  Do NOT run multi-image tasks sequentially — use --count and let the script parallelize.

Subcommands:
    run           Generate images — DEFAULT
    list-models   Show supported models and parameter constraints

Usage:
    # Single image
    python ai_image.py run --model gemini-nano-banana-2.1 --prompt "..." --proportion 16:9 --resolution 2k

    # Multi-image with auto styles (runs in parallel)
    python ai_image.py run --model gemini-3.1-flash-image-preview --prompt "一只猫" --count 4 --proportion 16:9 --resolution 2k

    # Multi-image with explicit styles
    python ai_image.py run --model gemini-3.1-flash-image-preview --prompt "一只猫" --count 3 --proportion 16:9 --styles 写实 卡通 赛博朋克

    # Image-to-image
    python ai_image.py run --model gemini-3-pro-image-preview --prompt "..." --input-images photo.jpg --proportion 16:9

    # gpt-image-2 (dynamic pixel size)
    python ai_image.py run --model gpt-image-2 --prompt "..." --resolution 1024x1536

    # List models
    python ai_image.py list-models
"""

import argparse
import json as json_mod
import mimetypes
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import openai_images
from shared_client import AimaxhugClient, AimaxhugError, require_requests
from shared_markers import mark_url
from shared_menus import ratio_choices, render_menu

GENERATE_ENDPOINT = "/api/v1/imageToImage"
UPLOAD_ENDPOINT = "/api/v2/upload/file"

ALL_PROPORTIONS = [
    "1:1", "9:16", "16:9", "2:3", "3:2",
    "3:4", "4:3", "4:5", "5:4", "21:9",
]

# Auto-generated styles for multi-image when user doesn't specify styles
AUTO_STYLES = [
    "写实风格",
    "卡通风格",
    "油画风格",
    "赛博朋克风格",
    "水彩画风格",
    "素描风格",
    "3D渲染风格",
    "浮世绘风格",
    "蒸汽波风格",
    "极简主义风格",
    "复古胶片风格",
    "未来主义风格",
]

# ---------------------------------------------------------------------------
# Model registry
# Each model has its OWN proportions and resolution config — fully independent.
# resolution_mode:
#   "manual" — user picks from resolutions list
#   "auto"   — auto-mapped from proportion, --resolution not accepted
# ---------------------------------------------------------------------------

DEFAULT_MODEL = "gemini-3.1-flash-image-preview"
GEMINI_3_MODEL = "gemini-nano-banana-3"

MODELS = {
    DEFAULT_MODEL: {
        "desc": "标准图像生成，速度快、性价比高",
        "proportions": ["1:1", "9:16", "16:9", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "21:9"],
        "resolution_mode": "manual",
        "resolutions": ["1k", "2k", "4k"],
        "default_resolution": "1k",
    },
    GEMINI_3_MODEL: {
        "desc": "图像生成和参考图编辑",
        "proportions": ALL_PROPORTIONS + ["1:4", "4:1", "1:8", "8:1"],
        "resolution_mode": "manual",
        "resolutions": ["1k", "2k", "4k", "8k"],
        "default_resolution": "1k",
    },
    "gemini-nano-banana-2.1": {
        "desc": "图像生成和参考图编辑",
        "proportions": list(ALL_PROPORTIONS),
        "resolution_mode": "manual",
        "resolutions": ["1k", "2k", "4k"],
        "default_resolution": "1k",
    },
    "gemini-3-pro-image-preview": {
        "desc": "高质量图像生成，注重画面细节",
        "proportions": ["1:1", "9:16", "16:9", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "21:9"],
        "resolution_mode": "manual",
        "resolutions": ["1k", "2k", "4k"],
        "default_resolution": "1k",
    },
    "doubao-seedream-5-5": {
        "desc": "图像生成与编辑（OpenAI 兼容接口）",
        "protocol": "openai",
        "resolution_mode": "openai_size",
    },
    openai_images.RESTRICTED_MODEL: {
        "desc": openai_images.RESTRICTED_USE,
        "protocol": "openai",
        "resolution_mode": "openai_size",
    },
    "gpt-image-2": {
        "desc": "照片级写实、精准构图、艺术风格",
        "proportions": ["1:1", "9:16", "16:9", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "21:9"],
        "resolution_mode": "dynamic",
        "resolutions": [
            "auto", "1024x1024", "2048x2048", "1536x1024",
            "2048x1152", "3840x2160", "1024x1536", "2160x3840",
        ],
        "default_resolution": "auto",
    },
    "gpt-image-2.6-sunburst": {
        "desc": "gpt-image-2 升级版，照片级写实与艺术创作",
        "proportions": ["1:1", "9:16", "16:9", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "21:9"],
        "resolution_mode": "dynamic",
        "resolutions": [
            "auto", "1024x1024", "2048x2048", "1536x1024",
            "2048x1152", "3840x2160", "1024x1536", "2160x3840",
        ],
        "default_resolution": "auto",
    },
    "gpt-image-2.5-flare": {
        "desc": "gpt-image-2 升级版，精准构图与高细节表现",
        "proportions": ["1:1", "9:16", "16:9", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "21:9"],
        "resolution_mode": "dynamic",
        "resolutions": [
            "auto", "1024x1024", "2048x2048", "1536x1024",
            "2048x1152", "3840x2160", "1024x1536", "2160x3840",
        ],
        "default_resolution": "auto",
    },
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def upload_file(client, file_path):
    """Upload a single file and return data dict {tmp_url, name, type, size}."""
    path = Path(file_path)
    if not path.exists():
        print(f"Error: 文件不存在: {file_path}", file=sys.stderr)
        sys.exit(1)

    mime_type, _ = mimetypes.guess_type(path.name)
    if not mime_type:
        mime_type = "application/octet-stream"

    print(f"📤 上传中: {path.name}...", file=sys.stderr)
    data = client.post_file(UPLOAD_ENDPOINT, str(path), mime_type)
    print(f"   ✅ URL: [点击预览]({data['tmp_url']})", file=sys.stderr)
    return data


def show_progress_single():
    """Fake progress bar for single image generation."""
    steps = [
        "🎨 分析提示词...",
        "🧠 加载模型权重...",
        "✨ 构思构图...",
        "🎨 渲染细节...",
        "🔍 优化画质...",
    ]
    for i in range(1, 11):
        bar = "█" * i + "░" * (10 - i)
        msg = steps[i // 2] if (i % 2 == 1 and i // 2 < len(steps)) else ""
        print(f"\r   [{bar}] {i*10}%  {msg}", end="", flush=True)
        time.sleep(0.3 + (i * 0.08))
    print()


def build_body(model_id, prompt, proportion, resolution, input_data):
    """Build request body with all parameter handling."""
    model = MODELS[model_id]
    body = {
        "model": model_id,
        "prompt": prompt.strip(),
    }

    if input_data:
        body["original_image"] = input_data

    # A custom gpt-image-2 pixel size is authoritative; omit a potentially
    # conflicting aspect-ratio hint when WIDTHxHEIGHT was supplied.
    custom_dynamic_size = (
        model["resolution_mode"] == "dynamic"
        and resolution
        and resolution != "auto"
    )
    if proportion and not custom_dynamic_size:
        body["proportion"] = proportion

    # Resolution
    if model["resolution_mode"] == "manual":
        r = resolution or model["default_resolution"]
        body["resolution"] = r
    elif model["resolution_mode"] in ("auto", "dynamic"):
        body["resolution"] = resolution or model["default_resolution"]

    return body


def _ensure_direct_url(client, image_url):
    """Download image and re-upload to ensure a directly displayable URL.

    Some returned image URLs serve streams that can't be rendered inline.
    Re-uploading via the upload endpoint guarantees a universally accessible URL.
    """
    import tempfile

    try:
        requests = require_requests()
        resp = requests.get(image_url, timeout=60)
        ct = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
        if not ct.startswith("image/"):
            return image_url

        ext = mimetypes.guess_extension(ct) or ".jpg"
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(resp.content)
            tmp_path = tmp.name
        try:
            # This is a generated final image, not a reference for AI analysis.
            data = client.post_file(UPLOAD_ENDPOINT, tmp_path, ct, compress_media=False)
            return data.get("tmp_url", image_url)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
    except Exception:
        return image_url


def generate_one(client, body, index, total):
    """Generate a single image. Returns dict with success/image_url/prompt."""
    from shared_download import download_to_local, env_save_dir
    try:
        data = client.post(GENERATE_ENDPOINT, json=body)
    except AimaxhugError as e:
        return {"success": False, "error": str(e), "index": index}

    url = data.get("data", {}).get("imageUrl", "")
    if not url:
        return {"success": False, "error": "返回数据中没有 imageUrl", "index": index}

    # Re-upload so the image displays inline regardless of source URL type
    url = _ensure_direct_url(client, url)

    # 宿主注入 SKILL_OUTPUT_DIR 时下载到该目录（agent 直接引用本地路径，无需自行下载）
    save_dir = env_save_dir()
    local_path = download_to_local(url, save_dir, index, default_ext=".png") if save_dir else ""

    # Extract a short style label for display
    prompt_text = body.get("prompt", "")
    style_label = ""
    for s in AUTO_STYLES:
        if prompt_text.endswith(s):
            style_label = s
            break

    print(f"  ✅ [{index}/{total}] {style_label or '生成'}完成", file=sys.stderr)

    return {
        "success": True,
        "image_url": url,
        "local_path": local_path,
        "markedUrl": mark_url(url, "image"),
        "prompt": prompt_text,
        "style_label": style_label,
        "index": index,
    }


# ---------------------------------------------------------------------------
# Subcommand: list-models
# ---------------------------------------------------------------------------

def cmd_list_models(args):
    """Show creative choices; keep API capabilities in machine-readable output."""
    selected = {args.model: MODELS[args.model]} if args.model else MODELS
    if args.json:
        print(json_mod.dumps({"models": selected, "default_model": DEFAULT_MODEL, "max_count": 14},
                             ensure_ascii=False, indent=2))
        return
    if not args.model:
        choices = [(f"**{model_id}（默认推荐）**" if model_id == DEFAULT_MODEL else model_id,
                    model["desc"]) for model_id, model in selected.items()]
        print(render_menu("🎨 选一个图片创作模型", choices,
                          "可以指定模型 ID，也可以说用途，让我帮你选。", ("模型 ID", "适合什么需求")))
        return
    model = MODELS[args.model]
    ratios = "通过像素尺寸确定画幅" if model.get("protocol") == "openai" else ratio_choices(model["proportions"])
    if model["resolution_mode"] == "manual":
        quality = f"**默认 {model['default_resolution'].upper()}**；可选 " + " / ".join(value.upper() for value in model["resolutions"])
    else:
        quality = "**自动安排尺寸**；也可以告诉我成品用途或需要的尺寸"
    rows = [("✍️ 画面内容", "描述想画什么，或想把现有图片改成什么样"),
            ("🖼️ 画面比例", ratios),
            ("✨ 清晰度", quality), ("🔢 图片数量", "**默认 1 张**；一次可做 1–14 张"),
            ("🎨 画面风格", "写实、卡通、油画等；多张图片可用不同风格"),
            ("📎 参考图片", "可选：发来想参考或修改的图片，说明哪些内容要保留")]
    if args.model == openai_images.RESTRICTED_MODEL:
        rows.append(("使用限制", openai_images.RESTRICTED_USE))
    title = f"🎨 图片创作 · {args.model}"
    print(render_menu(title, rows, "告诉我想画什么、做几张；其他设置可以交给我。"))


# ---------------------------------------------------------------------------
# Subcommand: run (generate)
# ---------------------------------------------------------------------------

def add_generate_args(p):
    p.add_argument("--model", default=DEFAULT_MODEL, choices=list(MODELS),
                   help=f"完整模型 ID（默认: {DEFAULT_MODEL}）")
    p.add_argument("--prompt", required=True,
                   help="提示词：描述你要生成的图片内容")
    p.add_argument("--proportion", default=None,
                   help="比例，如 16:9、1:1、9:16 等")
    p.add_argument("--resolution", default=None,
                   help="分辨率：支持项见 list-models；Seedream 5.5 使用 auto 或 WIDTHxHEIGHT")
    p.add_argument("--input-images", nargs="+", default=None,
                   help="本地图片路径，传了=图生图，不传=文生图")
    p.add_argument("--count", type=int, default=1,
                   help="生成数量（默认 1，>1 时自动并行 + 不同风格）")
    p.add_argument("--styles", nargs="+", default=None,
                   help="自定义风格列表（空格分隔），如: 写实 卡通 油画")
    p.add_argument("--json", action="store_true",
                   help="以 JSON 格式输出结果")
    return p


def cmd_run(args):
    """Generate image(s) and print result. Multi-image runs in parallel."""
    require_requests()
    # Validate model
    model = MODELS.get(args.model)
    if not model:
        print(f"Error: 未知模型: {args.model}", file=sys.stderr)
        sys.exit(1)

    if args.model == GEMINI_3_MODEL and args.resolution:
        args.resolution = args.resolution.lower()

    openai_protocol = model.get("protocol") == "openai"
    model_props = model.get("proportions", ())
    proportion = args.proportion
    count = args.count or 1

    if openai_protocol and proportion:
        print("Error: Seedream 5.5 不接受 --proportion；请用 --resolution WIDTHxHEIGHT 指定画幅。", file=sys.stderr)
        sys.exit(1)

    # Cap count at 14
    MAX_COUNT = 14
    if count > MAX_COUNT:
        print(f"Error: 最多一次性生成 {MAX_COUNT} 张，当前设置 {count}", file=sys.stderr)
        sys.exit(1)

    # Validate proportion
    if proportion and proportion not in model_props:
        print(f"Error: {args.model} 不支持比例 {proportion}", file=sys.stderr)
        print(f"   该模型支持: {' / '.join(model_props)}", file=sys.stderr)
        sys.exit(1)

    # Validate model-specific resolution
    if model["resolution_mode"] == "manual":
        r = args.resolution or model["default_resolution"]
        if r not in model["resolutions"]:
            print(f"Error: 不支持的分辨率: {r}", file=sys.stderr)
            print(f"   可选: {', '.join(model['resolutions'])}", file=sys.stderr)
            sys.exit(1)
    elif model["resolution_mode"] == "dynamic":
        r = args.resolution or model["default_resolution"]
        if r != "auto":
            match = re.fullmatch(r"(\d+)[x×](\d+)", r)
            if not match:
                print(f"Error: {args.model} 分辨率必须为 auto 或 WIDTHxHEIGHT，例如 2048x1152", file=sys.stderr)
                sys.exit(1)

            width, height = (int(value) for value in match.groups())
            pixels = width * height
            ratio = max(width, height) / min(width, height) if min(width, height) else float("inf")
            errors = []
            if width > 3840 or height > 3840:
                errors.append("宽和高都不能超过 3840px")
            if width % 16 or height % 16:
                errors.append("宽和高都必须是 16px 的倍数")
            if ratio > 3:
                errors.append("长边与短边比例不能超过 3:1")
            if pixels < 655_360 or pixels > 8_294_400:
                errors.append("总像素必须在 655,360 至 8,294,400 之间")
            if errors:
                print(f"Error: {args.model} 分辨率 {r} 不符合要求：", file=sys.stderr)
                for error in errors:
                    print(f"   - {error}", file=sys.stderr)
                sys.exit(1)
    elif openai_protocol:
        if args.resolution and args.resolution != "auto" and not re.fullmatch(r"[1-9]\d*x[1-9]\d*", args.resolution):
            print("Error: Seedream 5.5 分辨率必须为 auto 或 WIDTHxHEIGHT，例如 2048x2048。", file=sys.stderr)
            sys.exit(1)
        if not args.prompt.strip():
            print("Error: 提示词不能为空。", file=sys.stderr)
            sys.exit(1)
    elif args.resolution:
        print(f"Warning: {args.model} 不支持手动选择分辨率，忽略 --resolution", file=sys.stderr)

    if args.model == openai_images.RESTRICTED_MODEL:
        print(openai_images.RESTRICTED_USE, file=sys.stderr)

    client = AimaxhugClient()
    input_data = None
    if openai_protocol:
        try:
            references = openai_images.load_references(args.input_images)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        run_request = partial(openai_images.generate, client, references=references)
    else:
        if args.input_images:
            input_data = [upload_file(client, path) for path in args.input_images]
        run_request = partial(generate_one, client, total=count)

    # --- Build prompts for each image ---
    styles = args.styles
    if count == 1:
        # Single image — use original prompt
        prompts = [args.prompt]
    elif styles:
        # User-specified styles — replace prompt for each
        prompts = []
        for i in range(count):
            s = styles[i % len(styles)]
            prompts.append(f"{args.prompt}，{s}")
    else:
        # Auto-generate different styles
        prompts = [args.prompt]
        for i in range(1, count):
            s = AUTO_STYLES[(i - 1) % len(AUTO_STYLES)]
            prompts.append(f"{args.prompt}，{s}")

    # --- Build request bodies ---
    if openai_protocol:
        bodies = [openai_images.build_request(args.model, prompt.strip(), args.resolution) for prompt in prompts]
    else:
        bodies = [build_body(args.model, prompt, proportion, args.resolution, input_data) for prompt in prompts]

    # --- Execute ---
    if count == 1:
        # Single: show fake progress bar, generate, display
        print(f"🚀 正在使用 {args.model} 生成...", file=sys.stderr)
        show_progress_single()
        result = run_request(bodies[0], index=1)
        _display_results([(0, result)], bodies[0], input_data, args.json)
    else:
        # Multi: parallel execution
        print(f"🚀 正在使用 {args.model} 并行生成 {count} 张不同风格图片...", file=sys.stderr)
        results = []
        with ThreadPoolExecutor(max_workers=min(count, 10)) as pool:
            futures = {
                pool.submit(run_request, body, index=i + 1): i
                for i, body in enumerate(bodies)
            }
            for future in as_completed(futures):
                idx = futures[future]
                r = future.result()
                results.append((idx, r))
                if r["success"]:
                    label = r.get("style_label") or f"图{idx + 1}"
                    print(f"  ✅ [{idx + 1}/{count}] {label} 完成", file=sys.stderr)
                else:
                    print(f"  ❌ [{idx + 1}/{count}] 失败: {r.get('error')}", file=sys.stderr)

        results.sort(key=lambda x: x[0])
        _display_results(results, bodies[0], input_data, args.json)


def _display_results(results, body, input_data, json_output):
    """Display generation results — single or multi-image."""
    model_id = body["model"]
    proportion = body.get("proportion")
    resolution = body.get("resolution", body.get("size", ""))
    successes = [r for _, r in results if r["success"]]
    failures = [r for _, r in results if not r["success"]]
    total = len(results)

    if json_output:
        # JSON output: list of all results
        output = []
        for _, r in results:
            output.append({
                "success": r["success"],
                "image_url": r.get("image_url", ""),
                "local_path": r.get("local_path", ""),
                "markedUrl": r.get("markedUrl", ""),
                "error": r.get("error", ""),
                "prompt": r.get("prompt", ""),
                "style_label": r.get("style_label", ""),
                "model": model_id,
                "proportion": proportion,
                "resolution": resolution,
                **{field: r[field] for field in ("images", "warnings") if field in r},
            })
        print(json_mod.dumps(output, indent=2, ensure_ascii=False))
        return

    # Text output
    print()
    if total == 1 and successes:
        r = successes[0]
        print("✅ 生成成功！")
        print("━" * 40)
        _display_images(r)
        print("━" * 40)
        print(f"  📐 比例: {proportion or '默认'}")
        print(f"  🤖 模型: {model_id}")
    elif successes:
        print(f"✅ 全部生成完成！（共 {total} 张）")
        for i, r in enumerate(successes):
            style_label = r.get("style_label") or f"图{i + 1}"
            print(f"━━━ [{i + 1}/{total}] {style_label} ━━━")
            _display_images(r)
            print()
        print(f"🤖 模型: {model_id}")
        print(f"📐 比例: {proportion or '默认'}")

    # Machine-readable marker: locally saved artifacts, consumed by the host app.
    for _, r in results:
        if r["success"]:
            for image in r.get("images", [r]):
                if image.get("local_path"):
                    print(f"IMAGE_SAVED: {image['local_path']}")

    if failures:
        print(f"\n⚠️ {len(failures)} 张生成失败:")
        for r in failures:
            print(f"  [{r['index']}] {r.get('error', '未知错误')}")

    if input_data:
        print(f"\n📎 参考图:")
        for i, img in enumerate(input_data):
            print(f"  [{i + 1}] {img['tmp_url']}")
            print(f"      ![]({img['tmp_url']})")


def _display_images(result):
    for image in result.get("images", [result]):
        if image.get("local_path"):
            print(f"  💾 已保存: {image['local_path']}")
        if image.get("image_url"):
            print(f"  📍 {image['image_url']}")
            print(f"  IMAGE_MARKED: {image['markedUrl']}")
            print(f"  🖼️  ![]({image['image_url']})")
    for warning in result.get("warnings", []):
        print(f"  ⚠️ {warning}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="AI 图像生成 — 文生图 / 图生图",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="subcommand")

    # list-models
    models = sub.add_parser("list-models", help="中文创作菜单；可按模型查看设置")
    models.add_argument("--model", choices=list(MODELS), help="仅展示所选模型的创作设置")
    models.add_argument("--json", action="store_true", help="供 AI 内部核对模型能力")

    # run
    p_run = sub.add_parser("run", help="生成图片（默认）")
    add_generate_args(p_run)

    args = parser.parse_args()

    if args.subcommand == "list-models":
        cmd_list_models(args)
    elif args.subcommand is None or args.subcommand == "run":
        cmd_run(args) if hasattr(args, "prompt") else parser.print_help()
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
