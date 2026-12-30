# V2.2 音画报告与风格标签

从仓库根目录调用 [pipeline.py](../../pipeline.py)。安装和授权见 [README](../../README.md)。默认语言为中文，可在转写时用 `--language auto` 或 `--language en`。交接时记录项目路径与命令，不记录令牌、历史授权和私人素材。

## 深度分析

1. 运行 `python pipeline.py analyze 文件路径 --depth deep`。按用户需要增加语音、入库和留帧参数。检查返回的 `speech`、`failed_modules` 与档案路径。无音轨、没开转写、识别失败分别记录。
2. 打开 `report.json` 取得 `cuts`、`shots`、`sample_seconds` 和 `visual.palette`。查看 `av2/frame_inventory.json` 的 `sources`，按下表核对图片。联系表按行从左向右读，拼图末尾空格不计为画面。
3. 检查 `av2/transcript_clean.txt`、`av2/av_alignment.json` 以及存在的 `av2/hallucination_flags.json`。ASR 标记的是识别分段，VAD 估计的是发声区间。仅根据看见的字记录字幕，另记视觉变化时间。切点误差以秒表示，负值代表切在节拍前，正值代表在节拍后。音乐与节拍均为候选。检查节拍置信度、与随机平移对照的差异和样本量。
4. 编辑 `av2/visual_semantics.json`。清除模板中的示例项，按观察写入。无法确认的内容留空或写“证据不足”。不凭封面补剧情。最后再设 `filled` 为 `true`。没有亲自看图时保留 `false`。
5. 运行 `python pipeline.py finish ID`。核对 `av_analysis.md`、`style_card.md`、`timeline.html` 和 `report_quality.json`。语义写回会刷新报告文件，手工解读应保存在语义 JSON 中。若检查失败，保留“部分完成”并指出缺失证据。
6. 只在确认交付与留存策略后运行 `python pipeline.py clean ID`。删除过程图后，`finish` 不会从网络重新拉取图片。需要进一步看图时请保留过程图。

## 帧数盘点

| 图片位置 | 内容和上限 | 查看数写入 |
| --- | --- | --- |
| `av2/contact_sheet.jpg` | 短片每秒约 2 帧，长片最多 60 格 | `viewed_contact_frames` |
| `evidence/contact_sheet_evidence.jpg` | 按 `sample_seconds` 时间顺序排列的采样图 | `viewed_contact_frames` |
| `av2/opening_sheet.jpg` | 前 3 秒，每秒 2 帧，最多 6 格 | `viewed_opening_frames` |
| `evidence/opening.jpg` | 前 3 秒，每秒 10 帧，最多 30 格 | `viewed_opening_frames` |
| `av2/av_frames/*.jpg` | 按文件逐张列出，每张 1 帧 | `viewed_extra_frames` |
| `evidence/frame_*.jpg` | 单张采样图，可单独声明 | 计入图片文件数，与补帧分开 |

在 `viewed_image_files` 逐个列出实际查看的图片，可直接使用 `sources[].file`。兼容旧字段 `viewed_frames`。每类查看数填非负整数，不能确定时留空。同类两张拼图可能重叠，填单张中实际查看的最大帧数，不把两张相加。生成数合计所有对应来源的有效格数，不代表实际查看数或唯一画面数。

`finish` 和 `report_quality.py` 依据生成记录及现有文件复核。清理后，`exists=false` 表示只剩档案记录，可复核历史声明，但不能据此声称已重新看图。查看声明不合格时，报告和风格卡标记“部分完成”，本次视觉标签不参与检索。先核实 `frame_problems`，更正声明后再运行 `finish`。请保留原始的 `report.json` 和 `av2/frame_sources.json`。

## 视觉语义约定

以下用仓库自带合成样片说明输入结构。所有帧数、时间和文字均仅用于演示，处理真实作品时按实际观察填写。

```json
{
  "filled": true,
  "viewed_image_files": ["contact_sheet.jpg"],
  "viewed_contact_frames": 12,
  "viewed_opening_frames": 0,
  "viewed_extra_frames": 0,
  "video_type": "纯色节奏练习",
  "narrative_structure": "三个等长色块依次替换",
  "subtitle_segments": [],
  "shots": [
    {"shot": 1, "content": "蓝色满屏", "camera": "固定", "purpose": "建立起始色"},
    {"shot": 2, "content": "黄色满屏", "camera": "固定", "purpose": "提高明度"},
    {"shot": 3, "content": "红色满屏", "camera": "固定", "purpose": "收尾"}
  ],
  "internal_events": [
    {"start": 0, "end": 2, "event": "蓝色保持", "purpose": "建立节奏"},
    {"start": 2, "end": 4, "event": "黄替蓝", "purpose": "强化明暗差异"},
    {"start": 4, "end": 6, "event": "红替黄", "purpose": "完成第三拍"}
  ],
  "line_relations": [],
  "hook_first_3s": {"first_frame": "蓝色", "first_visual_change": "2 秒变黄", "technique": "整屏换色"},
  "style": {"构图与主体布局": "纯色满幅", "剪辑节奏": "每段 2 秒", "可迁移规律": "用明度跳变强调切点"},
  "style_tags": {"色彩": ["冷暖对照"], "剪辑节奏": ["等长切换"]},
  "content_tags": ["色块"],
  "production_guidance": {"拍法": "用三个不同颜色的物件占满同一画面，每两秒换一个。"}
}
```

- 图片路径相对 `av2/`，补帧写作 `av_frames/实际文件名.jpg`，基础证据可写 `../evidence/实际文件名.jpg`。图像文件数量与拼图中的有效帧数量分别统计。视图中相同画面可能重复，不要合计成唯一帧数。
- `shots` 按 `report.json` 中 `shotNo` 从 1 编号，每个镜头至少给出 `content`。可补 `action`、`camera`、`screen_text`、`transition`、`emotion`、`purpose`。即使全片只有一个镜头，也按动作与构图变化填写 `internal_events`，按时间顺序写非重叠区间。
- 有字幕时逐句填写 `subtitle_segments` 的 `start`、`end`、`text`。有校正台词时为每句写 `line_relations`，含起止秒数、`text`、`relation`、`picture`，可加 `fit`、`keyword_trigger`、`contrast`、`emotion`、`intent`、`transfer`。没有对应证据就写明。待复核或被移除的台词保留原稿，不用于标签。
- `style` 的 14 个键依次为艺术表现形式、摄影与镜头语言、色彩搭配及HEX、光影和材质、构图与主体布局、字体和字幕设计、画面运动与动效、声音设计、剪辑节奏、文案结构、情绪曲线、视觉记忆点、标志性手法、可迁移规律。颜色值来自测量，主观判断附对应时刻。
- `style_tags` 用“维度 → 标签列表”。推荐维度为形式、色彩、构图、光影材质、剪辑节奏、运镜、镜头内运动、叙事结构、创作手法、情绪、声音。`content_tags` 只写对象，参与检索，不参与相似度。`production_guidance` 为对象，按手法给出原创、可执行的拍法。

## 模块与兼容入口

| 脚本 | 职责 |
| --- | --- |
| `video.py` | 媒体获取与基础统计，保留 `list`、`show`、`annotate`、`compare`、`brief` 等旧档案命令 |
| `speech.py`、`transcribe_local.py` | 双引擎转写与独立本地转写 |
| `audio_classification.py`、`beat_analysis.py` | 声音占比与时间段、节拍与切镜偏差 |
| `av_alignment.py`、`av2.py` | 台词校验、对齐、时刻补帧和串行编排 |
| `frame_inventory.py` | 生成采样拼图，按文件盘点帧数，核对查看声明 |
| `timeline.py`、`report_quality.py` | 生成和检查报告与风格卡 |
| `library_v22.py` | 持久档案、搜索、评分、标签和相似度 |
| `compare_v2.py` | 传入多个 `av2/style_profile_v2.json` 路径，对比可用的数值特征 |

需要重建索引时，先在档案副本上运行 `python pipeline.py library migrate`。此操作更新可识别的 V 档案，保留评分和人工标签，不会从磁盘删除旧数据。历史档案缺少原图时不得生成虚构关键帧。
