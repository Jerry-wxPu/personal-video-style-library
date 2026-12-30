# 个人视频风格库 · V2.2

把一条视频拆成可回看的镜头、台词和声音时间轴，记录它的画面与剪辑手法，再用标签、相似度和自己的评分找回值得参考的作品。适用于能运行 Python 和 FFmpeg 的个人 Agent，也可以直接在终端使用。完成深度解读还需要能实际查看图片的人或多模态 Agent。

**给下一位 Agent** → 先读 [交接规则](AGENTS.md)，再按本页安装和自检。所有命令从仓库根目录运行。`tools/muse-video-v1/` 是为兼容旧档案保留的目录名。整套风格库为 V2.2，内部测量与音画模块各有自己的版本号。

## 直接交给新 Agent

> 请在持久工作区部署这套个人视频风格库。先阅读 README.md、AGENTS.md 与 tools/muse-video-v1/GUIDE.md。创建独立 Python 环境，确认 ffmpeg、ffprobe，安装 requirements.txt 并运行 pipeline.py check 与全部离线测试。首次验收只用合成样片。分别说明抽帧、Silero、转写、在线来源和持久存储的实际可用状态。保存项目位置和调用方式，支持快速总结、深度拉片、风格检索、相似作品和个人评分。默认临时处理，按我的要求入库。遇到微信第三方解析或 Groq 音频上传，分别核对本条素材的授权。没有亲自看图就将深度分析标为部分完成。不要导入旧凭据或上传私人档案。

## 1. 安装与验证

建议使用 64 位 Python 3.12、可写的持久目录和 CPU 环境。先把 `ffmpeg`、`ffprobe` 加入 PATH。需要能运行 FFmpeg 的 `lavfi`、`tile`、`select`、`ebur128` 等常用滤镜。

```sh
python -m venv .venv
# Linux / macOS
. .venv/bin/activate
# Windows PowerShell 改用下一行
# .\.venv\Scripts\Activate.ps1

python -m pip install -r requirements.txt
python pipeline.py check
python -X utf8 -m unittest discover -s tests -v
```

只做本地抽帧、节奏测量和风格库管理时，可把安装命令改为 `python -m pip install -r requirements-core.txt`。此时没有内置的本地 ASR、Silero 和 yt-dlp。完整依赖会安装 faster-whisper 自带的 Silero VAD。支持旧版独立文件 `tools/muse-video-v1/models-v2/silero_vad.onnx`。

- 自检应返回 `offline_test=passed`，切点在 1、2 秒。核对 `library_version`、`silero_loaded` 和 `yt_dlp`。`online_verified=false` 表示没有访问视频平台或云端语音服务。
- 测试在独立临时目录里生成三段纯色和节奏音，验证 2 秒、4 秒切点、音画分析、模拟语音回退、视觉写回、清理与评分保留。测试不读取既有档案，不下载 Whisper 权重。
- 安装后先运行一次 `python pipeline.py library migrate`，确认能创建空索引。要验证跨会话持久性，需在新会话再次打开同一工作区检查文件。

## 2. 从一条视频到风格卡

```sh
python tools/make_sample.py sample.mp4
python pipeline.py analyze sample.mp4 --engine off --title "三色练习" --depth deep --archive --keep-frames
```

命令返回档案编号、输出目录和报告路径。示例显式保留合成档案。只想临时试用时，去掉 `--archive --keep-frames`。下文的 `ID` 均替换为命令返回的实际编号。

| 分析档位 | 输出重点 |
| --- | --- |
| `--depth quick` | 切点、镜长、主色、抽帧、开头拼图、音轨和基础报告 |
| `--depth standard`（默认） | 增加人声、音乐候选、静音、未知声音区间，配合转写做语句对齐 |
| `--depth deep` | 增加节拍与卡点、联系表、开头拼图、补帧、视觉语义写回和报告质量检查 |

**深度分析分两次运行。** 首次看到“部分完成”是预期行为。先看 `av2/frame_inventory.json` 的 `sources`，按需要打开 `av2/` 和 `evidence/` 中的拼图及补帧。对照 `report.json` 中的时刻，按[视觉填写说明](tools/muse-video-v1/GUIDE.md)编辑 `av2/visual_semantics.json`。实际看图后再执行下面的命令。

```sh
python pipeline.py finish ID
```

`finish` 复用本地证据，不重新下载原片或调用语音 API。它会刷新逐镜表、时间轴、风格卡、检查结果及持久档案的搜索索引。检查 `report_quality.json` 的未通过项。程序只能验证结构与一致性，无法代替实际看图或听音。

**帧数按文件核对。** 例如开头 3 秒可分别生成 6 格的 `opening_sheet.jpg` 和 30 格的 `opening.jpg`。如果只看了第一张，最多可声明查看 6 帧。空白格不计入，重复画面不按唯一帧累加。文件无记录、漏列来源或查看数超限时，`finish` 返回“部分完成”，`frame_problems` 会说明原因。更正后可重跑 `finish`。

| 位置 | 用途 |
| --- | --- |
| `tools/muse-video-v1/style_library.html` | 离线总览，支持标题、标签搜索，须与 `library/` 保持相对位置 |
| `library/ID/report.json` | 时长、尺寸、镜头、色彩、采样时刻、转写实际引擎 |
| `library/ID/av2/av_analysis.md` | 逐镜拉片、音画对应、风格与制作建议 |
| `library/ID/av2/style_card.md` | 用于复用的单片风格卡。旧入口生成的 `style-card.md` 仅供兼容 |
| `library/ID/av2/timeline.html` | 离线时间轴，同时生成 JSON 与 CSV |
| `library/ID/av2/frame_inventory.json` | 各图片来源、有效帧数、查看声明与核验结果。深度分析的生成记录保存在 `frame_sources.json` 和 `report.json` |
| `library/ID/unified_v22.json` | 持久档案的实测、模型候选和看图解读。评分单独保存在数据库 |
| `library/ID/keyframes/manifest.json` | 选存帧的时间、路径、来源和摘要，另有缩略封面 |

表中 `library/` 相对于 `tools/muse-video-v1/`。所有生成文件都可能带有私人内容。

## 3. 视频链接与语音识别

**本地文件**可直接使用。单条公开 HTTPS 作品页可替换命令里的文件名。当前入口识别 YouTube、B 站、抖音、小红书、TikTok、Instagram、X、微博、Vimeo 等域名，由 yt-dlp 尝试读取。部分平台还需 Node.js 或 Deno。平台可能要求登录、限制地区或拒绝访问。失败时请改用有权处理的本地文件。没有解码出画面就不做内容结论。

**微信视频号**仅接受 `https://weixin.qq.com/sph/…` 形式的单条公开短链。需要把该短链发给 v.mtotech.com 经腾讯元宝解析，第三方可能记录链接与 IP。确认用户对本条的同意后才加 `--allow-mto`。不使用登录 Cookie。可参考[视频号说明](skills/wechat_channels_video/SKILL.md)。

| 语音参数 | 行为 |
| --- | --- |
| `--engine off` | 保留声音测量，跳过台词识别 |
| `--engine local` | CPU 运行 faster-whisper Base INT8。首次可能下载模型至 `tools/muse-video-v1/models/` |
| `--engine auto`（默认） | 通常走本地。仅 deep 且具备两项云端标记时优先 Groq |
| `--engine groq` | 需同时提供 `--public --allow-cloud`。Groq 不可用时尝试本地 Base |

```sh
python pipeline.py analyze clip.mp4 --depth deep --engine local --language zh
python pipeline.py analyze clip.mp4 --depth deep --engine auto --language auto --public --allow-cloud --archive
```

第二条仅适用于已确认公开、已获本次音频上传授权且允许归档的素材。Groq 使用 Whisper Large V3，仅上传单声道 16 kHz WAV。由宿主密钥管理器注入 `GROQ_API_KEY`，也可使用 [Muse 连接器](connectors/custom.groq/CONNECTOR.md)。[.env.example](.env.example) 只列变量名，程序不会自动读取 .env。

转写状态以返回的 `speech` 为准。`off`、`unavailable`、`no_audio`、`extraction_failed` 都不能证明没有人说话。需要脱网时先备好模型，设置 `HF_HUB_OFFLINE=1` 并使用本地文件和 `--engine local`。限额是程序的本地保护阈值，实际配额取决于账户。只有公开且入库的任务使用转写缓存。

## 4. 找作品、评分和归纳

```sh
python pipeline.py library search
python pipeline.py library tags
python pipeline.py library search 固定机位 max_dur=30
python pipeline.py library search any=缓推,慢动作 exclude=黑底 min_rating=4 has_kf=1
python pipeline.py library similar ID 综合
python pipeline.py library rate ID overall=5 visual=5 editing=4 creative=5 audio=4 favorite=1 "note=喜欢节奏留白"
python pipeline.py library summarize
python pipeline.py library summarize ID1 ID2 ID3
python pipeline.py library html
```

- 评分示例只用于说明语法。只记录用户明确表达的评分。各项 1–5 分，`liked` 与 `favorite` 接受 0 或 1。未评为空。`library unrate ID` 撤销当前评分，保留历史。
- 相似度按风格标签的交并比计算，综合权重为画面 35%、剪辑 25%、创意 25%、声音 15%。只对双方都有证据的维度计分。综合覆盖低于 40% 时跳过，可指定某一维度单独比较。内容对象不参与。
- `summarize` 统计选中档案的共性与时长中位数。至少 5 个有差异的明确总评分，且某标签的有无两组各有至少 2 个评分时，才展示该标签的分组均分。重复导入同一作品会产生不同编号，归纳前请按作品筛选。单一作品不能代表作者的一贯风格。

## 5. 保留、清理与迁移

默认生成 `T` 开头的临时目录，不进入索引，**不会自动过期**。`--archive` 建立 `V` 开头的持久档案。`--keep-frames` 需与入库同时使用，按时间顺序从样本中均匀选取最多 12 张独立画面和一张封面，不足时以真实样本数为准。未选留帧时仍会生成分析过程图，完成后需清理。

```sh
python pipeline.py clean ID
```

核对编号、交付报告、完成看图和检查关键帧后再清理。对 T 会删除整条临时档案，对 V 只删除证据目录、过程拼图和补帧，保留报告、转写、评分和已归档的关键帧。此后无法重新核对已清掉的图片。源文件不受影响。公开归档的转写缓存独立于档案，另在 `speech_cache/`。

**换 Agent 时，代码和私人数据分开迁移。**

1. 在新环境部署本仓库并通过离线验收。只要一套空库就到此为止。
2. 需要原收藏时，先停掉旧环境的写入。私下备份 `tools/muse-video-v1/library/` 中需要保留的 V 档案，以及同级 `style_library.db`。数据库应在连接关闭后完整复制，存在 SQLite 辅助文件时优先使用 SQLite 备份功能。不要通过 Git 传数据。
3. 在新环境的空目录恢复副本，避免覆盖已有数据。运行 `python pipeline.py library migrate`，再用 `library search` 和网页核对档案数、图片、人工标签、评分和收藏。仅凭报告重建索引无法恢复原数据库里的评分。
4. 新环境独立配置密钥，授权逐条重新确认。旧 Agent、原件和原备份在验收完成前保持不动。

## 范围与来源

联合分析单条最长 600 秒。长视频请先截取，时间从片段起点计算。远程成片大小限制约 300 MiB，实际网络传输和临时空间可能更多。建议串行处理。VAD 判断发声区间，声学特征只给出音乐候选，无法分离人声与伴奏。BPM 存在倍速歧义，零切点时切镜卡点率不适用。

保留 [Open Edits](https://github.com/kevinbadi/open-edits)、[Video Deconstruct](https://github.com/Devinzhou1991/video-deconstruct) 与 [Claude Copy Style](https://github.com/amjadoff/claude-copy-style) 中用于统计、镜头描述和风格提取的 Python 适配逻辑，许可证和原始文件标识见 [NOTICES](tools/muse-video-v1/NOTICES.txt)。视频号接口参考 [weixin-sph-resolver](https://github.com/hanqiusy/weixin-sph-resolver)。[yt-dlp](https://github.com/yt-dlp/yt-dlp) 与 [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 作为独立依赖安装。
