---
name: aimaxhug-generation
description: 使用项目内的 Python CLI，通过 Aimaxhug API 生成和编辑图片、查询实时视频模型与价格、生成视频与音频、克隆声音、上传文件、将 HTML 转为图片，并进行百度联网搜索、短视频链接解析及抖音/小红书数据查询。
license: Apache-2.0
metadata:
  version: 1.3.3
  display_name: aimaxhug AI 媒体工具
  display_name_en: aimaxhug AI Media Toolkit
  description_zh: 使用项目内的 Python CLI，通过 Aimaxhug API 生成和编辑图片、查询实时视频模型与价格、生成视频与音频、克隆声音、上传文件、将 HTML 转为图片，并进行百度联网搜索、短视频链接解析及抖音/小红书数据查询。
  description_en: Use the Python CLI in this project with the Aimaxhug API to generate and edit images, list live video models and pricing, generate video and audio, clone voices, upload files, convert HTML to images, search the web with Baidu, parse short-video links, and query Douyin and Xiaohongshu data.
  homepage: https://api.aimaxhug.cloud
  author:
    name: aimaxhug
  tags: ai, image, text2image, image2image, image-edit, upload, video, text2video, video-models, image2video, minimax, gemini, v2v, audio, text2speech, tts, search, web-search, baidu, social-media, douyin, xiaohongshu, xhs, aimaxhug
  requires:
    bins: [python3]
    python: ">=3.8"
    pip:
      - requests>=2.28.0
      - python-dotenv>=1.0.0
      - mutagen>=1.47.0
      - Pillow>=10.4.0
      - imageio-ffmpeg>=0.5.1
  primaryEnv: AIMAXHUG_API_KEY
  envVars:
    - name: AIMAXHUG_API_KEY
      required: false
      description: 生成、上传和任务查询等鉴权操作需要此 Key。公开视频目录与参数预检无需 Key。
  endpoints:
    - https://base-api-2.aimaxhug.com
    - https://apis.aimaxhug.cloud
    - https://api.aimaxhug.cloud
    - https://api.aimaxhug.cloud/social
---

# aimaxhug AI 媒体工具

> 基于 Aimaxhug API 的 AI 媒体生成、文件上传、网页转图片、联网搜索与社交媒体解析能力。
> 所有脚本在 `scripts/` 目录下，AI 直接运行，无需用户写代码。

---

## 视频目录按需读取

用户只问价格或当前模型成功率时，直接提供[查看各模型的实时价格和成功率](https://docs.aimaxhug.cloud/#video-models)链接。查询模型列表、推荐选型、预检和提交时，通过视频脚本读取[当前目录](https://apis.aimaxhug.cloud/v1/video-models)。普通对话、补充创意、解释已有设置及查询进度无需先拉目录。选型或预检已经返回完整模型文档时，直接使用，避免重复查询。目录暂时不可用时不要凭旧清单新建任务，已有任务继续查询原 ID。

**用户授权生成一条视频，只能创建一个付费任务。** 预检后保存 `request_id`，用 `--no-wait` 提交一次，随后只运行 `status`。没有任务 ID 时用 `status --request-id` 找回。输出为空、旧进程报错、工具超时或响应中断，都禁止换命令、改提示词或切换模型补发。只有创建明确被拒绝且没有任务 ID 的 HTTP 400 才允许按[参数纠正流程](references/ai_video.md#提交返回-400)修正一次，沿用原请求号。

## 适用范围与工具选择

本技能通过 Aimaxhug API 提供图像生成与编辑、视频生成、音频生成与声音克隆、百度搜索、短视频解析、文件上传、HTML 转图片及抖音/小红书数据查询。相关请求示例见 [INDEX.md](INDEX.md) 的“触发条件”。

- 根据用户实际意图、明确指定的工具、当前可用能力和 API 配置判断是否使用本技能；关键词匹配仅作为相关性参考。
- 本技能遵循系统和开发者指令，尊重用户的工具选择。与其他技能或内置能力重叠时，根据任务适配程度选择合适工具。
- 选用本技能后，按对应模块的参考文档和工作流程调用 `scripts/` 中的脚本。遇到影响任务完成的能力限制、工具冲突或配置缺失时，如实说明，并给出可行的下一步。

---

## 路径定位

所有命令需在**项目根目录**下执行。AI 通过 SKILL.md 自身路径推导项目根目录：

```
SKILL.md 路径: .../skills/SKILL.md  或  .../SKILL.md
项目根目录:    .../  （SKILL.md 所在目录）

AI 执行任何命令前，先 cd 到项目根目录。
```

交付目录共两层：根目录存放 Markdown 入口与授权说明，`scripts/` 存放脚本及 `shared_*.py` 公共模块，`references/` 存放参考文档。两个子目录内均不再嵌套目录。

## 环境自检与执行依据

首次使用当前环境或出现依赖错误时运行本地自检：

```bash
python scripts/preflight.py
# 缺依赖时，使用同一个 Python 解释器安装项目已声明的依赖，再自检
python scripts/preflight.py --install-deps
```

自检不发送 API 请求、不输出密钥、不创建或改写 `.env`。安装失败时报告具体原因和安装命令；缺 Key 时明确说明 `AIMAXHUG_API_KEY` 未配置，配置方式见 [AUTH.md](AUTH.md)。各模块的 `list-models` 均无需 Key，视频模型表须联网实时获取；缺 Key 只阻塞需要鉴权的调用，仍可整理素材、校验配置和完成不依赖网络的交付。

参数依据分为用户提供的事实、当前 CLI 的本地校验规则、实际查阅的官方接口说明或响应。视频生成每次以 [实时模型目录](https://apis.aimaxhug.cloud/v1/video-models) 中所选模型的参数文档为准。数字和能力结论附实际来源链接；未能核实的部分直接说明，不能假称已联网核实。

---

## 与用户交流风格

> 用户大多为非技术用户，在聊天工具中使用。以下为风格指引，不是硬性规则。

1. **回复简短** — 直接给出结果或下一步，一句话能说清不用三句。
2. **说人话** — 避免 API 术语、终端命令、JSON 等，除非用户主动问。
3. **不需要用户操作终端** — AI 自己运行脚本、修复已声明依赖；密钥由用户或管理员预先配置。
4. **不发浏览器弹窗** — 所有链接直接发给用户点击。
5. **模型统一使用完整 ID** — 图片、视频和配音的菜单、`--model`、请求体与结果均使用后端模型 ID，不提供别名或编号，不互相映射或静默替换。使用 [中文菜单与交互](references/interaction.md) 展示用途和适用默认项；用户可以指定模型 ID 或描述需求并授权代选。视频列表和推荐表只展示模型名称、模型 ID 和备注，缺少完整文档时用 `list-models --model <完整ID> --json` 核对该模型的参数和限制。
6. **无 API Key 时不调用鉴权接口** — 明确报告缺少 `AIMAXHUG_API_KEY`，继续完成本地可做部分；禁止运行时写入 `.env`、提示词文件或临时调用脚本，也不能伪造密钥或提交结果。
7. **结果导向** — 生成完成后直接展示图片链接，中间过程不啰嗦。
8. **不提额外注册** — api.aimaxhug.cloud 注册页面即含登录+注册。
9. **不要问"要不要"** — 明显需要的就去做，比如用户说"生图"直接走流程。
10. **结论和证据清楚** — 先说已完成或当前具体阻塞，需要配置表时用用户听得懂的中文呈现时长、比例和声音等实际选择。区分“已配好设置”“正在生成（任务 ID）”“已完成（产物）”，不把候选方案当作可执行交付。用户主动索要技术配置时再展示参数名、命令和来源。
11. **素材交给 AI 处理** — 用户提供本地图片或视频时，由 AI 调用已有上传脚本并把返回地址填入对应生成参数；已有可用素材链接直接使用，不重复上传。技术菜单、上传返回对象、中间素材地址及 HTTP(S)/URL/Base64、布尔值等实现细节不出现在普通创作菜单、素材要求或确认话术中；对用户说“参考图片”“续写视频”“人物是否出声”。最终作品正常展示，用户明确索要链接或技术说明时按需提供。
12. **参考素材上传前自动压缩** — 公共上传入口会先压缩图片或视频的临时副本，再上传实际压缩文件。图片固定用质量 40，视频固定用 CRF 40；**不设 1MB/2MB 体积门槛，不为体积继续降质、缩小画面、降低帧率或截短视频**。图片保留原尺寸，视频保留分辨率、帧率、时长与声音，原文件保留。压缩失败不上传原文件兜底。生成成品的转存保留成品质量；音频和其他文件按原方式上传。已有素材链接直接使用，不为压缩重新下载上传。该过程内部自动完成，不新增用户菜单选项；细节见 [上传压缩](references/upload.md#上传前压缩)。

---

## 模块

| 模块 | 脚本 | 参考文档 | 说明 |
|------|------|---------|------|
| AI 图像生成 | `scripts/ai_image.py` | [ai_image.md](references/ai_image.md) | 文生图、图生图，接入 9 个模型 |
| AI 视频生成 | `scripts/ai_video.py` | [动态视频生成](references/ai_video.md) | 模型列表、智能推荐、参数校验、生成和任务查询 |
| 视频时长检测 | `scripts/video_duration.py` | [素材检查](references/ai_video.md#素材检查) | 检测源视频时长，按当前模型文档核对限制 |
| 文件上传 | `scripts/upload.py` | [upload.md](references/upload.md) | 上传本地文件，返回临时 URL |
| AI 音频生成 | `scripts/ai_audio.py` | [ai_audio.md](references/ai_audio.md) | 文生音频、音色描述、声音克隆，支持 MiniMax Speech 2.8 |
| 百度 AI 搜索 | `scripts/ai_search.py` | [ai_search.md](references/ai_search.md) | 百度联网搜索，支持 GET / POST，返回可引用网页结果 |
| 短视频解析 | `scripts/video_parse.py` | [video_parse.md](references/video_parse.md) | 解析短视频分享链接，返回标题、平台和可播放直链 |
| HTML 转图片 | `scripts/html2image.py` | [html2image.md](references/html2image.md) | 将 .html 网页文件转换为可直接展示的图片 |
| 社交媒体平台解析 | `scripts/social_media.py` | [social_media.md](references/social_media.md) | 搜索关键词并获取抖音账号，后续可扩展其他平台功能 |
| 小红书平台解析 | `scripts/xhs.py` | [xhs.md](references/xhs.md) | 小红书账号、作品、榜单、评论、AI 作品与视频文案解析 |

> **读参考文档了解具体参数和示例。**

## 音频生成

用户请求文生音频时，调用 `scripts/ai_audio.py`：

```bash
python scripts/ai_audio.py list-models
python scripts/ai_audio.py run --model speech-2.8-turbo --prompt "要朗读的文本" --sys-prompt "温柔知性的女声，吐字清晰"
```

支持模型：`speech-2.8-turbo`、`speech-2.8-hd`。执行前读取 [ai_audio.md](references/ai_audio.md)，同时核对以下规则：

- **文本与路由**：当前 CLI 对实际 `prompt.strip()` 用 Python `len()` 计数，本地上限为 **10000 字符**。超过 **5000 字符**、指定 `--long` 或声音克隆时走 `/v1/minimax/audio/long`；其余走 `/v1/minimax/audio`。这些是当前 CLI 规则，不代表服务端的完整上限；只有用户报出的“字数”或片段时，不能保证全文可提交。
- **样本**：声音克隆只能通过 `--input-audio` 传 **1 个实际存在的本地音频文件**，实测时长须满足 **10 秒 < 时长 < 120 秒**。不得直接拿缺失文件或超长样本提交；如需裁剪/改变样本，应先遵循用户已有授权，不能擅自改变其素材要求。
- **上传顺序**：脚本先调用 `/api/v2/upload/file`（与 `scripts/upload.py` 相同的上传接口），再把返回 URL 放入单元素 `file` 数组，并调用 `/v1/minimax/audio/long`，无需另行重复上传。

字符数、内部路由和上传引用方式由 AI 实际核对，普通用户菜单只展示朗读内容、想要的声音感觉、表达方式及可选参考声音；遇到限制时用实测字数或样本秒数说明影响，不复制内部接口和上传字段。完整文案、样本或必要授权缺失时准确说明，继续处理与该阻塞无关的任务，不得声称已经克隆。复用已有授权：用户明确要求克隆自己的声音即为本次使用授权，不额外索取证明或重复确认。

## 百度搜索

用户需要实时网页信息、百度搜索或联网搜索时，调用 `scripts/ai_search.py`，再根据返回的 `references` 内容回答，并在回答中提供对应来源链接：

```bash
python scripts/ai_search.py run --query "搜索关键词"
python scripts/ai_search.py run --query "搜索关键词" --method get
```

默认使用 POST JSON 请求；`--method get` 使用 query string。接口固定为 `https://apis.aimaxhug.cloud/v1/ai_search`，请求只需 `q` 参数，脚本自动携带 Bearer 鉴权。需要程序化处理时加 `--json` 获取包含 `request_id` 与 `references` 的原始结果。

## 短视频解析

用户提供短视频分享链接并要求解析、提取视频链接时，调用 `scripts/video_parse.py`：

```bash
python scripts/video_parse.py run --url "https://v.douyin.com/3nuNZF203Kw/"
```

接口固定为 `https://apis.aimaxhug.cloud/v1/video-parse`，使用 POST JSON 和 Bearer 鉴权。解析结果中的 `data.url` 是可播放视频直链，`data.title` 和 `data.platform` 用于展示；支持抖音、小红书、快手、B站、微博、皮皮虾、知乎视频、西瓜视频、TikTok、YouTube。

## HTML 转图片

用户提供 `.html` 文件要求转成图片，或生成网页后确认转图片时，调用 `scripts/html2image.py`：

```bash
python scripts/html2image.py <file.html>
```

接口固定为 `https://apis.aimaxhug.cloud/api/convert/file`，multipart 字段 `file`，仅接受 `.html` 文件，返回 `data.url` 为可直接展示的图片链接。转换成功后直接展示该链接。

---

## 工作流程

### 一、图像生成

**按以下流程执行，并复用用户已有选择和授权：**

**第一步 — 获取模型与参数范围**

```bash
cd <项目根目录>
python scripts/ai_image.py list-models
```

用户尚未选择且未授权代选时，用完整模型 ID 和适用需求帮助选择；已指定模型时只展示该模型的创作设置。用户要求直接执行时按已知要求继续，缺少可使用默认值的选项时补齐并说明，不重复确认。菜单只谈想画什么、比例、清晰度、张数和风格，交互方式见 [interaction.md](references/interaction.md)。

**第二步 — 执行生图**

```bash
cd <项目根目录>

# 文生图
python scripts/ai_image.py run --model gemini-nano-banana-3 --prompt "横向长幅的雪山全景" --proportion 4:1 --resolution 8k
python scripts/ai_image.py run --model gemini-nano-banana-2.1 --prompt "提示词" --proportion 4:5 --resolution 1k
python scripts/ai_image.py run --model doubao-seedream-5-5 --prompt "白底陶瓷香薰产品图" --resolution 2048x2048

# 图生图
python scripts/ai_image.py run --model gemini-3-pro-image-preview --prompt "编辑指令" --input-images photo.jpg --proportion 16:9 --resolution 4k

# gpt-image-2 / 2.6-sunburst / 2.5-flare 支持 auto 或自定义 WIDTHxHEIGHT
python scripts/ai_image.py run --model gpt-image-2 --prompt "提示词" --resolution 1024x1536
python scripts/ai_image.py run --model gpt-image-2.6-sunburst --prompt "提示词" --resolution 1024x1536
python scripts/ai_image.py run --model gpt-image-2.5-flare --prompt "提示词" --resolution 1024x1536

# ⭐ 多图生成（并行执行！）— 用 --count 指定数量，--styles 可选指定风格
python scripts/ai_image.py run --model gpt-image-2 --prompt "赛博朋克城市" --count 5 --resolution 2048x1152
python scripts/ai_image.py run --model gemini-3.1-flash-image-preview --prompt "一只猫" --count 3 --proportion 1:1 --resolution 4k
python scripts/ai_image.py run --model gemini-3.1-flash-image-preview --prompt "一只猫" --count 3 --styles 写实 卡通 油画 --proportion 1:1 --resolution 4k
```

`gemini-nano-banana-3` 沿用原生图接口和请求字段，只新增 `8k` 与 `1:4`、`4:1`、`1:8`、`8:1`。`doubao-seedream-5-5` 和 `doubao-seedream-5-5-b` 使用 OpenAI 兼容的图片生成/编辑接口，不走旧豆包格式；用 `--resolution WIDTHxHEIGHT` 指定画幅，不传 `--proportion`。两款旧的 Seedream 5.0 模型已从技能移除，不做别名映射或自动回退。

> ⭐ **多图生成规则**：
> - `--count N` = 一次生成 N 张图，**脚本自动并行执行**，不需要逐张跑
> - `--styles 风格1 风格2 ...` = 可选，指定每张图的风格
> - 不指定 `--styles` → 自动分配不同风格（写实、卡通、油画、赛博朋克等）
> - **AI 不允许一张一张跑！用户说生成多张图时，必须用 `--count` 一次完成**
> - **最多一次性生成 14 张**（`--count` 最大 14）
> - ⚠️ **禁止同时执行多条命令**，每次只能执行一条命令，等上一条完成后才能执行下一条

详细见 [ai_image.md](references/ai_image.md)。

### 二、视频生成与选型

先读 [动态视频生成](references/ai_video.md)。此流程适用于视频创作、查询模型和比较价格。解析分享链接走短视频解析，查询已提交任务直接使用原模型 ID 和任务 ID。

1. **先了解需求。** 如果用户只说想生视频，先问想拍什么、做多长、有什么参考素材，提示可以按预算、成功率、近期耗时或平台推荐帮选。已说清就直接用已有信息。用户查模型时按接口原顺序展示列表，有具体要求时展示匹配的推荐表。所有视频列表、单个模型和替代建议只保留 **模型名称、模型 ID、备注** 三列。表格下方附一次[查看各模型的实时价格和成功率](https://docs.aimaxhug.cloud/#video-models)。价格、成功率、耗时和推荐标记仅用于内部选型，不追加到列表或备注中。
2. **按需求推荐。** 使用 `python scripts/ai_video.py recommend`，详见[推荐选型](references/ai_video.md#推荐选型)。优先满足用户指定品牌、时长、画幅、清晰度、素材及预算。指定品牌并授权代选时默认在品牌内选符合全部条件且本次预计总价最低的模型。明确要求成功率、速度或推荐优先时按相应指标选择。指定完整 ID 必须精确匹配，若下架或不支持目标规格，仅说明冲突和推荐替代模型，等用户选择，绝不自行换模型或降低规格。
3. 将所选行的完整 JSON 交给 AI 核对，逐项阅读 `description`、`notes`、`capabilities` 及参数说明中的条件、互斥和素材限制。请求体仅取该行 `docs.required` 和 `docs.optional` 声明的原字段、原类型。只填必要参数和已选设置。价格表和备注不能增加字段。用 `run --dry-run --json` 预检，对照 `model_doc` 与 `request_preview`。仅浏览、询价或预检不提交。
4. **提交一次，随后只查。** 用户明确要求生成且条件齐备时，将预检的 `request_id` 与本次授权关联。使用相同参数和 `--review-id` 调用一次 `scripts/ai_video.py run --no-wait`，拿到任务 ID 后立即报告，用 `status --task-id` 查询。生成进度不明确时严格按[查询与交付](references/ai_video.md#查询与交付)处理。选型、询价、修改参数、预检、催进度都不授权新建任务。
5. **区分最终失败和网络错误。** 收到任务最终失败时立即停止轮询，报告原模型、任务 ID、失败原因并询问用户是否重新提交。没有用户新的明确授权绝不重新创建、自动换模型重试或重发原请求。网络异常、限流、等待超时只查原任务。创建请求中断且无 ID 时说明结果未知，核对任务记录，绝不补发。
6. **明确要求再生成一条。** 只有用户再次明确授权相同参数的新付费任务，才在预检和提交时使用 `--new-after` 并传入上一次的请求号。不得自行构造编号、删除防重记录或绕过脚本直接 POST。给用户交付成品链接及接口实际返回的扣款金额。

### 内部图片模型匹配指南（不作为用户菜单）

下表用于 AI 将用户需求匹配到已有模型。面向用户按 [中文交互规范](references/interaction.md) 展示完整模型 ID 和当前相关选项，不复制像素约束或全部模型参数。

| 需求 | 推荐模型 |
|------|---------|
| 默认首选 | `gemini-3.1-flash-image-preview` — 标准图像生成 |
| 指定 3 或 2.1 | `gemini-nano-banana-3` 或 `gemini-nano-banana-2.1` — 按所选 ID 提交，不互换 |
| 更高画质 | `gemini-3-pro-image-preview` |
| 使用 Seedream 5.5 生成或编辑 | `doubao-seedream-5-5` 或 `doubao-seedream-5-5-b` — OpenAI 兼容格式 |
| 照片级写实/艺术风格 | **gpt-image-2** — 支持 `auto` 或自定义 `WIDTHxHEIGHT` 动态像素尺寸（最大 3840px，须为16的倍数） |
| gpt-image-2 升级版 | **gpt-image-2.6-sunburst** — `auto` 或自定义 `WIDTHxHEIGHT` 动态像素尺寸 |
| gpt-image-2 升级版 | **gpt-image-2.5-flare** — `auto` 或自定义 `WIDTHxHEIGHT` 动态像素尺寸 |

> 每个模型支持的比例应单独核对，用户选择模型后只展示该模型的画幅选项。
> **gpt-image-2 / 2.6-sunburst / 2.5-flare** 支持 `auto` 或自定义 `WIDTHxHEIGHT` 分辨率；宽高均不超过 3840px、须为 16px 的倍数、长宽比不超过 3:1，总像素范围为 655,360–8,294,400。

---

## 执行前检查清单

1. **核对参数与素材** — 按本次模块参考文档检查模型、实际提示词、时长、比例、分辨率及素材；区分实际检查值与用户口述值。
2. **复用授权并补齐参数** — 用户给定参数优先；已授权自动配参时采用适用默认值并列明。只有无法推断且会改变目标的缺失项才询问，不以首次生成为由重复确认。
3. **按授权执行并处理局部阻塞** — 用户要求直接提交即构成该范围内的执行授权；沙箱/免确认不意味着可以省略真实 Key、必要素材或绕过校验。条件齐全就提交并报告任务 ID、持续轮询；有阻塞就写明具体缺失项，完成可独立执行部分及已核实的参数配置，不只抛回一组待选方案。
4. **交付可复核结果** — 用户要求文件时在 `output/` 或指定目录保存实际参数表、对应 CLI 命令和执行状态（不得含密钥）。未齐备的配置明确列出待补项，不能标为“可直接执行”；文件中的命令需与实际参数一致。

---

## 结果展示格式

**成功模板：**

```text
✅ 生成成功！

📍 URL
🖼️  ![](URL)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📐 比例: 16:9
  🔍 分辨率: 4k
  🤖 模型: gemini-3.1-flash-image-preview

不满意的话告诉我，帮你调整重试。
```

**格式要求：**
1. 图片链接放在最前面（URL 单独一行 + markdown 图片语法各一行，让平台自动展示）
2. 关键元数据：比例、分辨率、模型
3. 提供调整选项
4. **本地保存** — 检测到环境变量 `SKILL_OUTPUT_DIR` 时，脚本会自动把产物下载到该目录并输出
   `IMAGE_SAVED / AUDIO_SAVED / VIDEO_SAVED: <绝对路径>` 标记行；直接引用该本地路径汇报即可，
   **不要自行下载文件到工作区根目录**

---

## 能力边界

| 能力 | 状态 | 命令 |
|------|------|------|
| 文生图 | Available | `scripts/ai_image.py run` (不带 `--input-images`) |
| 图生图 | Available | `scripts/ai_image.py run` (带 `--input-images`) |
| 多图并行生成 | Available | `scripts/ai_image.py run --count N` (自动不同风格) |
| 自定义风格生成 | Available | `scripts/ai_image.py run --count N --styles 写实 卡通 ...` |
| 列出模型 | Available | `scripts/ai_image.py list-models` |
| 文件上传 | Available | `scripts/upload.py run` |
| HTML 转图片 | Available | `scripts/html2image.py <file.html>` |
| 视频模型名称、ID 与备注 | Available | `scripts/ai_video.py list-models` |
| 视频生成 | 按当次模型文档 | `scripts/ai_video.py run --model <完整ID> --params <JSON>` |
| 视频任务查询 | Available | `scripts/ai_video.py status --model <原始ID> --task-id <任务ID>` |
| 视频时长检测 | Available | `scripts/video_duration.py <文件或URL> --json` |
| 文生音频 | Available | `scripts/ai_audio.py run`（短文本 `/v1/minimax/audio`） |
| 长文本音频 | Available | `scripts/ai_audio.py run --long`（`/v1/minimax/audio/long`） |
| 声音克隆 | Available | `scripts/ai_audio.py run --input-audio voice.mp3`（只能一个文件，时长 >10 秒且 <2 分钟，先调用上传接口并使用 `/audio/long`） |
| 列出音频模型 | Available | `scripts/ai_audio.py list-models` |
| 短视频解析 | Available | `scripts/video_parse.py run --url <分享链接>` |
| 抖音账号搜索 | Available | `scripts/social_media.py search-douyin-users --keyword <关键词>` |
| 抖音账号、作品、榜单与用户数据 | Available | `scripts/social_media.py <子命令>` |

| 小红书账号、作品、榜单与评论数据 | Available | `scripts/xhs.py <子命令>` |

## 社交媒体平台解析

当用户请求自媒体平台解析、社交媒体数据、抖音账号搜索或搜索抖音用户时，使用 `scripts/social_media.py`。当前已实现按关键词搜索抖音账号：

```bash
python scripts/social_media.py search-douyin-users --keyword "摄影"
```

接口为 `POST https://api.aimaxhug.cloud/social/story/api/dyData/searchUser`，脚本会自动携带 `Authorization: Bearer <AIMAXHUG_API_KEY>` 和 `Content-Type: application/json`。参数说明和原始 JSON 输出方式见 [references/social_media.md](references/social_media.md)。

当前抖音子命令还包括：`search-douyin-accounts`、`query-douyin-work-list`、`list-douyin-works-by-account`、`search-douyin-articles`、`search-douyin-works`、`query-douyin-work`、`get-douyin-work-detail`、`recommend-douyin-accounts`、`douyin-likes-rank`、`query-douyin-user`、`search-douyin-ai-works`、`douyin-daily-rank`、`douyin-weekly-rank`、`extract-douyin-audio-text`。

小红书功能统一使用 `scripts/xhs.py`，命令和参数见 [references/xhs.md](references/xhs.md)。
