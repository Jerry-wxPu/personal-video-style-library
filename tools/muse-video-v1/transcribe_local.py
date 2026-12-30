#!/usr/bin/env python3
"""本地语音转写（faster-whisper base int8），不上传任何平台。
用法: python transcribe_local.py <视频或音频文件> [语言, 默认zh]
输出: [开始-结束] 文本，每行一句。
"""
import os, subprocess, sys, tempfile
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
import numpy as np
from faster_whisper import WhisperModel

src = sys.argv[1]
lang = sys.argv[2] if len(sys.argv) > 2 else "zh"
with tempfile.NamedTemporaryFile(suffix=".raw", delete=False) as f:
    raw = f.name
try:
    subprocess.run(["ffmpeg","-y","-v","error","-i",src,"-ar","16000","-ac","1","-f","f32le",raw], check=True)
    audio = np.fromfile(raw, dtype=np.float32)
    here = os.path.dirname(os.path.abspath(__file__))
    model = WhisperModel("base", device="cpu", compute_type="int8",
                         download_root=os.path.join(here,"models"), cpu_threads=2)
    segs, _ = model.transcribe(audio, language=None if lang=="auto" else lang,
                               beam_size=1, vad_filter=True)
    for s in segs:
        print(f"[{s.start:.1f}-{s.end:.1f}] {s.text.strip()}")
finally:
    os.unlink(raw)
