"""OpenAI-compatible Seedream image requests on the Aimaxhug gateway."""

import base64
import io
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from shared_client import AimaxhugError
from shared_download import download_to_local, env_save_dir
from shared_markers import mark_url

BASE_URL = "https://api.aimaxhug.cloud"
GENERATE_URL = BASE_URL + "/v1/images/generations"
EDIT_URL = BASE_URL + "/v1/images/edits"
RESTRICTED_MODEL = "doubao-seedream-5-5-b"
RESTRICTED_USE = "仅限合规、非露骨的商品展示；禁止生成色情或露骨内容，违规按平台规则封禁及清退。"
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output" / "imagegen"
IMAGE_SUFFIXES = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


def load_references(paths):
    from PIL import Image

    references = []
    for value in paths or []:
        path = Path(value)
        try:
            data = path.read_bytes()
            with Image.open(io.BytesIO(data)) as image:
                mime = Image.MIME.get(image.format)
                if not mime or not mime.startswith("image/"):
                    raise ValueError("未知图片格式")
            references.append(("image[]", (path.name, data, mime)))
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise ValueError(f"无法读取参考图 {path}: {exc}") from exc
    return references


def build_request(model_id, prompt, size):
    body = {"model": model_id, "prompt": prompt}
    if size and size != "auto":
        body["size"] = size
    return body


def submit(client, body, references):
    options = {"allow_redirects": False}
    if references:
        status, payload = client.post_with_status(EDIT_URL, data=body, files=references, **options)
    else:
        status, payload = client.post_with_status(GENERATE_URL, json=body, **options)
    if not isinstance(payload, dict):
        raise AimaxhugError("响应格式无效", status)
    if not 200 <= status < 300 or payload.get("error"):
        error = payload.get("error") or payload.get("message") or payload.get("msg")
        if isinstance(error, dict):
            error = error.get("message") or error.get("code")
        raise AimaxhugError(str(error or "图像请求失败"), status)
    return payload


def image_url(value):
    if not isinstance(value, str):
        return ""
    try:
        parts = urlsplit(value)
        return value if parts.scheme in ("http", "https") and parts.hostname else ""
    except ValueError:
        return ""


def save_inline(value, directory, index, number):
    from PIL import Image

    data = base64.b64decode(value, validate=True)
    with Image.open(io.BytesIO(data)) as image:
        suffix = IMAGE_SUFFIXES.get(image.format)
        if not suffix:
            raise ValueError(f"不支持的响应图片格式: {image.format}")
    destination = Path(directory or DEFAULT_OUTPUT_DIR)
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination, prefix=f"image_{index}_{number}_",
                                     suffix=suffix, delete=False) as output:
        output.write(data)
    return str(Path(output.name).resolve())


def generate(client, body, references, index):
    from PIL import Image

    result = {"index": index, "prompt": body["prompt"]}
    try:
        payload = submit(client, body, references)
    except AimaxhugError as exc:
        return {**result, "success": False, "error": str(exc)}

    output_dir = env_save_dir()
    images, warnings = [], []
    for number, item in enumerate(payload.get("data") or [], 1):
        if not isinstance(item, dict):
            continue
        url, inline = image_url(item.get("url")), item.get("b64_json")
        local_path = ""
        if inline:
            try:
                local_path = save_inline(inline, output_dir, index, number)
            except (OSError, TypeError, ValueError, Image.DecompressionBombError) as exc:
                warnings.append(f"第 {number} 张图片保存失败: {exc}")
        if not local_path and url and output_dir:
            local_path = download_to_local(url, output_dir, f"{index}_{number}", default_ext=".png") or ""
        if url or local_path:
            images.append({"image_url": url, "local_path": local_path,
                           "markedUrl": mark_url(url, "image") if url else ""})
    if not images:
        return {**result, "success": False, "error": "；".join(warnings) or "响应中没有可用图片"}
    return {**result, "success": True, **images[0], "images": images, "warnings": warnings}
