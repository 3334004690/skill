#!/usr/bin/env python3
"""Generate speech audio with MiniMax speech-2.8 models.

Short text uses /v1/minimax/audio; this CLI routes long text (up to 10,000
characters after strip()) to /v1/minimax/audio/long. Local reference audio files are
uploaded through the shared upload endpoint before voice cloning.
"""

import argparse
import json as json_mod
import mimetypes
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from shared_client import AimaxhugClient, AimaxhugError
from shared_markers import mark_url
from shared_menus import render_menu

AUDIO_ENDPOINT = "https://apis.aimaxhug.cloud/v1/minimax/audio"
AUDIO_LONG_ENDPOINT = "https://apis.aimaxhug.cloud/v1/minimax/audio/long"
UPLOAD_ENDPOINT = "/api/v2/upload/file"
MAX_PROMPT_CHARS = 10_000
AUTO_LONG_THRESHOLD = 5_000
MIN_CLONE_SECONDS = 10
MAX_CLONE_SECONDS = 120

DEFAULT_MODEL = "speech-2.8-turbo"
AUDIO_MODELS = {DEFAULT_MODEL: "速度优先", "speech-2.8-hd": "音质优先"}


def upload_audio(client, file_path):
    """Upload a local reference audio file and return its temporary URL."""
    if file_path.startswith(("http://", "https://")):
        raise ValueError("声音克隆必须上传本地音频文件，以便校验时长")
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        raise ValueError(f"音频文件不存在: {file_path}")

    duration = audio_duration(path)
    if duration <= MIN_CLONE_SECONDS or duration >= MAX_CLONE_SECONDS:
        raise ValueError(
            f"声音样本时长必须大于 {MIN_CLONE_SECONDS} 秒且小于 {MAX_CLONE_SECONDS} 秒，"
            f"当前为 {duration:.2f} 秒"
        )

    mime_type, _ = mimetypes.guess_type(path.name)
    if not mime_type or not mime_type.startswith("audio/"):
        mime_type = "audio/mpeg"

    print(f"📤 上传声音样本: {path.name}...", file=sys.stderr)
    data = client.post_file(UPLOAD_ENDPOINT, str(path), mime_type)
    return data["tmp_url"]


def audio_duration(path):
    """Return audio duration in seconds; fail closed when metadata is unreadable."""
    try:
        if path.suffix.lower() == ".wav":
            with wave.open(str(path), "rb") as wav_file:
                frame_rate = wav_file.getframerate()
                if not frame_rate:
                    raise ValueError("WAV 文件采样率无效")
                return wav_file.getnframes() / float(frame_rate)

        from mutagen import File as mutagen_file
        audio = mutagen_file(str(path))
        duration = getattr(getattr(audio, "info", None), "length", None)
        if duration is not None:
            return float(duration)
    except ImportError:
        raise ValueError("无法读取音频时长，请先安装 mutagen 依赖")
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError(f"无法读取音频时长: {exc}")

    raise ValueError("无法读取音频时长，请使用常见音频格式（MP3/WAV/M4A/OGG）")


def _extract_result(data):
    """Normalize the documented flat response and common wrapped responses."""
    if not isinstance(data, dict):
        raise AimaxhugError("响应格式无效")
    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    url = payload.get("url") or payload.get("audioUrl") or payload.get("audio_url")
    if not url:
        raise AimaxhugError("响应数据中没有音频 URL")
    return {
        "url": url,
        "markedUrl": mark_url(url, "audio"),
        "model": payload.get("model", ""),
        "usage_characters": payload.get("usage_characters", payload.get("usageCharacters", 0)),
    }


def cmd_list_models(args):
    selected = {args.model: AUDIO_MODELS[args.model]} if args.model else AUDIO_MODELS
    if args.json:
        print(json_mod.dumps({"models": selected, "default_model": DEFAULT_MODEL,
                              "max_prompt_chars": MAX_PROMPT_CHARS, "auto_long_threshold": AUTO_LONG_THRESHOLD,
                              "clone_sample_count": 1, "clone_min_seconds_exclusive": MIN_CLONE_SECONDS,
                              "clone_max_seconds_exclusive": MAX_CLONE_SECONDS}, ensure_ascii=False, indent=2))
        return
    if not args.model:
        choices = [(f"**{model_id}（默认推荐）**" if model_id == DEFAULT_MODEL else model_id,
                    purpose) for model_id, purpose in selected.items()]
        print(render_menu("🎙️ 选一个配音模型", choices,
                          "可以指定模型 ID，也可以说更看重速度还是音质。", ("模型 ID", "适合什么需求")))
        return
    rows = [("📝 朗读内容", "把要朗读的完整文案发给我"),
            ("🔊 声音感觉", "**由 AI 安排**，也可以描述温柔女声、沉稳男声、自然解说等"),
            ("🎭 表达方式", "告诉我用于播客、广告、讲故事等，以及希望的情绪"),
            ("🎤 参考声音", "可选：1 段超过 10 秒、不到 2 分钟的声音样本，用于克隆音色")]
    title = f"🎙️ 配音创作 · {args.model}"
    print(render_menu(title, rows, "发来要朗读的内容，告诉我想要什么声音；也可以让我帮你安排。"))


def add_generate_args(parser):
    parser.add_argument("--model", choices=list(AUDIO_MODELS), default=DEFAULT_MODEL,
                        help=f"完整模型 ID（默认: {DEFAULT_MODEL}）")
    parser.add_argument("--prompt", required=True, help="要朗读合成的文本内容")
    parser.add_argument("--sys-prompt", dest="sys_prompt", default=None,
                        help="音色描述，例如：温柔知性的女声，吐字清晰，适合播客解说")
    parser.add_argument("--input-audio", nargs="+", default=None,
                        help="声音克隆样本，只能传一个本地音频文件（时长 >10 秒且 <120 秒）")
    parser.add_argument("--long", action="store_true",
                        help="使用万字长文本接口；文本超过 5000 字时自动启用")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")


def cmd_run(args):
    prompt = args.prompt.strip()
    if not prompt:
        print("Error: prompt 不能为空", file=sys.stderr)
        sys.exit(1)
    if len(prompt) > MAX_PROMPT_CHARS:
        print(f"Error: 文本最多 {MAX_PROMPT_CHARS} 字，当前 {len(prompt)} 字", file=sys.stderr)
        sys.exit(1)

    client = AimaxhugClient()
    file_urls = []
    if args.input_audio:
        if len(args.input_audio) != 1:
            print("Error: 声音克隆只能上传一个音频文件", file=sys.stderr)
            sys.exit(1)
        try:
            file_urls = [upload_audio(client, args.input_audio[0])]
        except (ValueError, AimaxhugError) as exc:
            print(f"Error: 声音样本上传失败: {exc}", file=sys.stderr)
            sys.exit(1)

    body = {
        "model": args.model,
        "prompt": prompt,
    }
    if args.sys_prompt:
        body["sysPrompt"] = args.sys_prompt.strip()
    if file_urls:
        body["file"] = file_urls

    # Voice cloning uses the long endpoint so the uploaded file array is
    # handled consistently, subject to this CLI's 10,000-character validation.
    use_long = args.long or len(prompt) > AUTO_LONG_THRESHOLD or bool(file_urls)
    endpoint = AUDIO_LONG_ENDPOINT if use_long else AUDIO_ENDPOINT
    if use_long:
        print(f"🎙️ 正在使用 {args.model} 生成长文本音频...", file=sys.stderr)
    else:
        print(f"🎙️ 正在使用 {args.model} 生成音频...", file=sys.stderr)

    try:
        result = _extract_result(client.post(endpoint, json=body, timeout=900))
    except AimaxhugError as exc:
        print(f"Error: 音频生成失败: {exc}", file=sys.stderr)
        sys.exit(1)

    if result["model"] and result["model"] != args.model:
        result["reported_model"] = result["model"]
    result["model"] = args.model
    result["endpoint"] = endpoint
    result["usage_characters"] = result["usage_characters"] or len(prompt)
    # 宿主注入 SKILL_OUTPUT_DIR 时下载到该目录（agent 直接引用本地路径，无需自行下载）
    from shared_download import download_to_local, env_save_dir
    save_dir = env_save_dir()
    if save_dir:
        result["local_path"] = download_to_local(
            result["url"], save_dir, 1, default_ext=".mp3"
        ) or ""
    if args.json:
        print(json_mod.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("\n✅ 音频生成成功！")
        if result.get("local_path"):
            print(f"💾 已保存: {result['local_path']}")
            print(f"AUDIO_SAVED: {result['local_path']}")
        print(f"📍 {result['url']}")
        print(f"  AUDIO_MARKED: {result['markedUrl']}")

        print(f"🔊 [点击播放]({result['url']})")
        print(f"🤖 模型: {result['model']}")
        if result.get("reported_model"):
            print(f"⚠️ 服务端报告的模型: {result['reported_model']}")
        print(f"📝 字符数: {result['usage_characters']}")


def main():
    parser = argparse.ArgumentParser(description="文字生音频 / 声音克隆（MiniMax Speech 2.8）")
    sub = parser.add_subparsers(dest="subcommand")
    models = sub.add_parser("list-models", help="中文配音菜单；可按模型查看设置")
    models.add_argument("--model", choices=list(AUDIO_MODELS), help="仅展示所选模型的创作设置")
    models.add_argument("--json", action="store_true", help="供 AI 内部核对模型能力")
    run_parser = sub.add_parser("run", help="生成音频（默认）")
    add_generate_args(run_parser)
    args = parser.parse_args()

    if args.subcommand == "list-models":
        cmd_list_models(args)
    elif args.subcommand in (None, "run"):
        if not hasattr(args, "prompt"):
            parser.print_help()
            sys.exit(1)
        cmd_run(args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
