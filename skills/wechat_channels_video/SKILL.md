---
name: wechat-channels-video
description: 在用户逐条授权后分析公开微信视频号短链，或直接分析本地视频。
---

优先处理本地文件。只接受微信官方域名下单条、无查询参数的 `https://weixin.qq.com/sph/…` 公开短链。取得本条授权前不将链接交给第三方。

建议询问用户“这条公开短链需要提交给 v.mtotech.com，由它通过腾讯元宝解析，可能记录链接和 IP。是否允许仅解析这条链接？” 未获授权时请用户提供有权处理的本地视频。

获得许可后从仓库根目录执行 `python pipeline.py analyze "公开短链" --allow-mto --depth deep`。该许可不涵盖云端语音、下次链接和长期留档。不收集登录凭据。读取失败时报告原因，不能凭封面推断内容。取得视频后按[视频分析流程](../video_analysis_toolkit/SKILL.md)继续。

只需独立抽帧时可用 `python -X utf8 tools/wechat-video/muse_channels.py "公开短链" --allow-mto`，它在当前目录生成独立的 `frames_` 临时文件夹，不建立风格档案。请勿对同一任务重复提交短链。
