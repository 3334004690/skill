# AI Image Module

Generate images from text prompts or edit existing images with reference images.

## 面向用户的创作菜单

遵循 [统一中文菜单与交互](interaction.md)。`list-models` 展示完整模型 ID 和用途；选好后用 `list-models --model <模型 ID>` 展示对应设置。菜单、`--model`、请求和结果的 `model` 字段使用同一个 ID，不接受别名，不自动换模型。动态尺寸模型用“自动安排尺寸”，内部能力用 `list-models --json` 核对。

只补问缺少的创作要求，不要求逐项填写参数。已有本地参考图直接交给生成脚本自动上传，无需重复上传，不把返回地址或元数据展示为用户选项。以下技术参数和命令供 AI 内部调用，用户明确索要时再展示。

## Supported Task Types

| Type | Description |
|------|-------------|
| **Text-to-Image** | Generate images from a text prompt (no `--input-images`) |
| **Image-to-Image** | Edit/generate with reference images (pass `--input-images`) |

## Subcommands

| Subcommand | When to use |
|------------|-------------|
| `run` | **Default.** Generate image and show result |
| `list-models` | Show available models, resolutions, and proportions |

## Usage

```bash
python {baseDir}/scripts/ai_image.py <subcommand> [options]
```

## Examples

### List Models

```bash
# Show a Chinese creative menu when choices are needed
python {baseDir}/scripts/ai_image.py list-models

# Selected-model menu; machine-readable capabilities for internal checks
python {baseDir}/scripts/ai_image.py list-models --model gemini-nano-banana-3
python {baseDir}/scripts/ai_image.py list-models --json
```

### Text-to-Image

```bash
# gemini-nano-banana-2.1 — pick resolution
python {baseDir}/scripts/ai_image.py run \
  --model gemini-nano-banana-2.1 \
  --prompt "一只橘猫在阳光下睡觉" \
  --proportion 16:9 \
  --resolution 2k

# gpt-image-2 — dynamic pixel size (auto or WIDTHxHEIGHT)
python {baseDir}/scripts/ai_image.py run \
  --model gpt-image-2 \
  --prompt "赛博朋克城市夜景" \
  --resolution 2160x3840

# gemini-nano-banana-3 — 8K，沿用原接口
python {baseDir}/scripts/ai_image.py run \
  --model gemini-nano-banana-3 \
  --prompt "雪山与松林全景" \
  --proportion 4:1 \
  --resolution 8k

# doubao-seedream-5-5 — OpenAI-compatible size
python {baseDir}/scripts/ai_image.py run \
  --model doubao-seedream-5-5 \
  --prompt "白底陶瓷香薰产品图" \
  --resolution 2048x2048
```

### Image-to-Image (with reference)

```bash
# gemini-3-pro-image-preview — edit with reference image
python {baseDir}/scripts/ai_image.py run \
  --model gemini-3-pro-image-preview \
  --prompt "换成都市场景" \
  --input-images photo.jpg \
  --proportion 16:9 \
  --resolution 4k

# Multiple reference images
python {baseDir}/scripts/ai_image.py run \
  --model gemini-3.1-flash-image-preview \
  --prompt "把两张图合成一张" \
  --input-images photo1.jpg photo2.jpg \
  --proportion 1:1 \
  --resolution 4k
```

### Multi-Image Generation (Parallel)

```bash
# Generate 5 images with auto styles (runs in parallel!)
python {baseDir}/scripts/ai_image.py run \
  --model gpt-image-2 \
  --prompt "赛博朋克城市" \
  --count 5 \
  --proportion 16:9

# Generate 3 images with specific styles
python {baseDir}/scripts/ai_image.py run \
  --model gemini-3.1-flash-image-preview \
  --prompt "一只猫" \
  --count 3 \
  --styles 写实 卡通 油画 \
  --proportion 1:1 \
  --resolution 4k
```

> ⭐ **Don't run multi-image tasks one by one!** Use `--count N` — the script runs all N tasks in parallel automatically.
> ⚠️ Max `--count` is **14**. Single command at a time — wait for completion before next.

## Options

| Option | Description |
|--------|-------------|
| `--model` | Exact model ID from `list-models`; defaults to `gemini-3.1-flash-image-preview` |
| `--prompt` | Text prompt describing the image (required) |
| `--proportion` | Aspect ratio, e.g. `16:9`, `1:1`, `9:16`. Do not use with Seedream 5.5. |
| `--resolution` | See the model rules below; Seedream 5.5 maps `WIDTHxHEIGHT` to `size`. |
| `--input-images` | Local file path(s) for image-to-image (space-separated) |
| `--count` | Number of images to generate (default: 1, max: 14). **When > 1, all tasks run in parallel** |
| `--styles` | Custom styles for multi-image generation, space-separated. E.g. `--styles 写实 卡通 油画` |
| `--json` | Output result as JSON |

## Resolution Rules

| Model | Mode | Options |
|-------|------|---------|
| `gemini-3.1-flash-image-preview` | Manual | `1k` / `2k` / `4k` (default: `1k`) |
| `gemini-nano-banana-3` | Manual | `1k` / `2k` / `4k` / `8k` (default: `1k`) |
| `gemini-nano-banana-2.1` | Manual | `1k` / `2k` / `4k` (default: `1k`) |
| `gemini-3-pro-image-preview` | Manual | `1k` / `2k` / `4k` (default: `1k`) |
| `doubao-seedream-5-5` | OpenAI-compatible | `WIDTHxHEIGHT`; omitted or `auto` uses the server default |
| `doubao-seedream-5-5-b` | OpenAI-compatible | `WIDTHxHEIGHT`; omitted or `auto` uses the server default |
| **gpt-image-2** | Dynamic | `auto` or custom `WIDTHxHEIGHT`; max edge 3840px, 16px multiples, ratio ≤ 3:1, total 655,360–8,294,400px |
| **gpt-image-2.6-sunburst** | Dynamic | `auto` or custom `WIDTHxHEIGHT`; max edge 3840px, 16px multiples, ratio ≤ 3:1, total 655,360–8,294,400px |
| **gpt-image-2.5-flare** | Dynamic | `auto` or custom `WIDTHxHEIGHT`; max edge 3840px, 16px multiples, ratio ≤ 3:1, total 655,360–8,294,400px |

## Supported Proportions

现有图片接口接受 `1:1`、`9:16`、`16:9`、`2:3`、`3:2`、`3:4`、`4:3`、`4:5`、`5:4`、`21:9`。`gemini-nano-banana-3` 额外接受 `1:4`、`4:1`、`1:8`、`8:1`，仍发往 `/api/v1/imageToImage`，请求字段仍是 `model`、`prompt`、`proportion`、`resolution` 以及可选的 `original_image`。不接入桌面对接文档中的其他参数或路由。动态尺寸模型指定像素尺寸时覆盖比例提示。结果 `resolution` 记的是提交的设置，不是实测尺寸。

## Seedream 5.5：OpenAI 兼容接口

- `doubao-seedream-5-5` 和 `doubao-seedream-5-5-b` 只走 Aimaxhug 的 OpenAI 兼容接口。文生图调用 `POST https://api.aimaxhug.cloud/v1/images/generations`，JSON 提交 `model`、`prompt` 和可选 `size`。参考图编辑调用 `POST https://api.aimaxhug.cloud/v1/images/edits`，使用同名表单字段和 `image[]` 文件字段。不发送旧豆包的比例、分辨率或上传对象字段。
- CLI 用 `--resolution WIDTHxHEIGHT` 指定画幅并映射到 `size`；不传或传 `auto` 时由服务端决定。不套用 GPT 图像的尺寸上限，实际可用尺寸以服务端响应为准。响应兼容 `data[].url` 与 `data[].b64_json`：直链可以直接展示；Base64 原图不重新压缩，保存到 `SKILL_OUTPUT_DIR` 或项目的 `output/imagegen/`。
- 两款 Seedream 5.0 模型已从本技能移除，不做别名映射。`doubao-seedream-5-5-b` 只在用户明确指定且用于合规、非露骨商品展示时调用；禁止色情或露骨内容，违规按平台规则封禁及清退，账户处理由服务端负责。不得把它作为失败后的备用模型。

## Model Recommendation

| Use Case | Recommended Model |
|----------|-------------------|
| **Default** | `gemini-3.1-flash-image-preview` |
| **Higher quality** | `gemini-3-pro-image-preview` |
| **Seedream 5.5 图像生成/编辑** | `doubao-seedream-5-5` |
| **Photo-realistic / art style** | gpt-image-2 |

### gpt-image-2 Dynamic Size Reference

`gpt-image-2` supports `auto` and custom pixel sizes. Common values are `1024x1024`, `2048x2048`, `1536x1024`, `2048x1152`, `3840x2160`, `1024x1536`, and `2160x3840`.

Custom sizes must satisfy all constraints:

- Width and height are at most `3840px`.
- Both dimensions are multiples of `16px`.
- The long-to-short edge ratio is no more than `3:1`.
- Total pixels are between `655,360` and `8,294,400`.

Sizes above `2560x1440` are experimental and should be validated with a small batch first.
