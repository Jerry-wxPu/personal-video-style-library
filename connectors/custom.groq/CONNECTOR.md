# Groq 语音转写

仅在 Muse 已注册 `custom.groq` 并安全连接时使用此适配器。`connector.yaml` 是发现服务用的描述文件，不含凭据。普通 Python Agent 可跳过本目录，在进程环境中注入 `GROQ_API_KEY`。

主入口仅在本条公开内容已单独授权上传音频时传入 `--public --allow-cloud`。用 `--engine groq` 明确申请，或在 `--depth deep --engine auto` 下申请。客户端优先读取环境变量，缺失时查找 Muse 的 `dynamic_credentials.py`。如连接器位置不同，设置 `MUSE_CONNECTOR_BIN` 为受信任的模块目录。

目标固定为 `https://api.groq.com/openai/v1/audio/transcriptions`，模型为 `whisper-large-v3`。请求只带转写参数与单声道 16 kHz WAV，不发送原视频、网页、标题和档案。禁止重定向。该接口和限额的可用性需在目标账户下确认。不得打印认证头或把密钥放入项目文件。
