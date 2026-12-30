#!/usr/bin/env python3
"""双引擎语音识别：本地 faster-whisper base + Groq Whisper Large V3（云端）。

用法:
  python speech.py <音频或视频文件> [--engine auto|local|groq]
      [--language zh|en|auto] [--allow-cloud] [--out-dir DIR] [--report report.json]
      [--deep]   # 深度任务标记：auto 模式下优先 Groq（仍需 --allow-cloud）

规则:
- 默认 auto。无 --allow-cloud 时一律本地（私人/未授权内容绝不上传）。
- 有 --allow-cloud 且 (engine=groq 或 auto+--deep) 时优先 Groq；
  无密钥/401/429/网络异常/超限额时自动回退本地 Base，并报告实际引擎。
- 使用 GROQ_API_KEY 或 Muse 的 custom.groq 连接器。
- 限额（本地记录 speech_usage.json）: 10次/分钟、100次/天、
  1800秒/小时、7200秒/天、单文件25MB。超限回退本地。
- 缓存: 按音频内容哈希+引擎+语言缓存结果（speech_cache/），命中不重复提交。
- 仅上传 16kHz 单声道音频；>24MB 按静音分段，保留偏移合并去重。
- 输出到 --out-dir（默认音频同目录）: transcript.txt/.srt/.json、speech_analysis.json
"""
import argparse, hashlib, json, os, re, subprocess, sys, tempfile, time, urllib.request, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
USAGE_FILE = os.path.join(HERE, "speech_usage.json")
CACHE_DIR = os.path.join(HERE, "speech_cache")
GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
LIMITS = dict(per_min=10, per_day=100, sec_per_hour=1800, sec_per_day=7200, max_bytes=25*1024*1024)

def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")

def probe_duration(path):
    r = run(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",path])
    try: return float(r.stdout.strip())
    except Exception: return 0.0

def extract_wav(src, dst):
    """16kHz 单声道 wav（Groq 与本地共用）。"""
    r = run(["ffmpeg","-y","-v","error","-i",src,"-vn","-ar","16000","-ac","1",dst])
    if r.returncode != 0 or not os.path.exists(dst):
        raise RuntimeError("音频提取失败: " + (r.stderr or "")[:200])

# ---------- 限额 ----------
def load_usage():
    try:
        with open(USAGE_FILE) as f: return json.load(f)
    except Exception: return {"calls": []}  # [{ts, seconds}]

def save_usage(u):
    with open(USAGE_FILE, "w") as f: json.dump(u, f)

def check_limits(seconds):
    now = time.time(); calls = load_usage()["calls"]
    def within(span): return [c for c in calls if now - c["ts"] < span]
    if len(within(60)) >= LIMITS["per_min"]: return "超过每分钟10次"
    if len(within(86400)) >= LIMITS["per_day"]: return "超过每天100次"
    if sum(c["seconds"] for c in within(3600)) + seconds > LIMITS["sec_per_hour"]: return "超过每小时1800秒"
    if sum(c["seconds"] for c in within(86400)) + seconds > LIMITS["sec_per_day"]: return "超过每天7200秒"
    return None

def record_call(seconds):
    u = load_usage(); now = time.time()
    u["calls"] = [c for c in u["calls"] if now - c["ts"] < 86400] + [{"ts": now, "seconds": seconds}]
    save_usage(u)

# ---------- 缓存 ----------
def cache_key(wav_path, engine, language):
    h = hashlib.sha256()
    with open(wav_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return hashlib.sha256(f"{h.hexdigest()}|{engine}|{language}".encode()).hexdigest()

def cache_get(key):
    p = os.path.join(CACHE_DIR, key + ".json")
    if os.path.exists(p):
        with open(p) as f: return json.load(f)
    return None

def cache_put(key, data):
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(os.path.join(CACHE_DIR, key + ".json"), "w") as f:
        json.dump(data, f, ensure_ascii=False)

# ---------- 本地引擎 ----------
def transcribe_local(wav_path, language):
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    import numpy as np
    from faster_whisper import WhisperModel
    raw = wav_path + ".raw"
    run(["ffmpeg","-y","-v","error","-i",wav_path,"-ar","16000","-ac","1","-f","f32le",raw])
    try:
        audio = np.fromfile(raw, dtype=np.float32)
        model = WhisperModel("base", device="cpu", compute_type="int8",
                             download_root=os.path.join(HERE, "models"), cpu_threads=2)
        segs, info = model.transcribe(audio, language=None if language == "auto" else language,
                                      beam_size=1, vad_filter=True, word_timestamps=True)
        segments, words = [], []
        for s in segs:
            segments.append({"start": round(s.start,3), "end": round(s.end,3), "text": s.text.strip()})
            for w in (s.words or []):
                words.append({"start": round(w.start,3), "end": round(w.end,3), "word": w.word.strip()})
        return {"segments": segments, "words": words,
                "language": getattr(info, "language", language), "model": "faster-whisper-base-int8"}
    finally:
        if os.path.exists(raw): os.unlink(raw)

# ---------- Groq 引擎 ----------
def groq_request(wav_path, language):
    boundary = "----muse" + uuid.uuid4().hex
    fields = [("model","whisper-large-v3"), ("response_format","verbose_json"),
              ("timestamp_granularities[]","word"), ("timestamp_granularities[]","segment"),
              ("temperature","0")]
    if language in ("zh","en"): fields.append(("language", language))
    body = b""
    for k, v in fields:
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    with open(wav_path, "rb") as f: audio = f.read()
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
             f"filename=\"audio.wav\"\r\nContent-Type: audio/wav\r\n\r\n").encode() + audio + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(GROQ_URL, data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "User-Agent": "Mozilla/5.0"})
    token = os.environ.get("GROQ_API_KEY", "").strip()
    if token:
        req.add_unredirected_header("Authorization", "Bearer " + token)
        read_json_response = json.load
    else:
        connector = os.environ.get("MUSE_CONNECTOR_BIN", "/opt/muse/skills/custom-connector-setup/bin")
        if not os.path.isfile(os.path.join(connector, "dynamic_credentials.py")):
            raise RuntimeError("未配置 Groq")
        sys.path.insert(0, connector)
        from dynamic_credentials import add_surrogate_to_request, read_json_response
        add_surrogate_to_request(req, "custom.groq", allowed_hosts=["api.groq.com"])
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a): raise RuntimeError("redirect refused")
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=300) as resp:
        return read_json_response(resp)

def split_by_silence(wav_path, max_bytes=24*1024*1024):
    """超过上限时按静音切分，返回 [(片段路径, 起始偏移秒)]。16kHz单声道wav约32KB/s。"""
    size = os.path.getsize(wav_path)
    if size <= max_bytes: return [(wav_path, 0.0)]
    dur = probe_duration(wav_path)
    chunk_sec = max_bytes / (size / dur) if dur else 600
    r = run(["ffmpeg","-i",wav_path,"-af","silencedetect=noise=-40dB:d=0.5","-f","null","-"])
    silences = [float(m) for m in re.findall(r"silence_end: ([\d.]+)", r.stderr or "")]
    cuts, t = [], chunk_sec
    while t < dur:
        cand = [s for s in silences if t - 60 < s <= t]
        cut = cand[-1] if cand else t
        cuts.append(cut); t = cut + chunk_sec
    parts, starts = [], [0.0] + cuts
    for i, start in enumerate(starts):
        end = cuts[i] if i < len(cuts) else dur
        part = f"{wav_path}.part{i}.wav"
        run(["ffmpeg","-y","-v","error","-i",wav_path,"-ss",str(start),"-to",str(end),
             "-ar","16000","-ac","1",part])
        parts.append((part, start))
    return parts

def transcribe_groq(wav_path, language):
    segments, words, lang = [], [], language
    for part, offset in split_by_silence(wav_path):
        seconds = probe_duration(part)
        reason = check_limits(seconds)
        if reason: raise RuntimeError("本地限额: " + reason)
        data = groq_request(part, language)
        record_call(seconds)
        lang = data.get("language", lang)
        for s in data.get("segments", []):
            seg = {"start": round(s["start"]+offset,3), "end": round(s["end"]+offset,3),
                   "text": s["text"].strip()}
            if segments and seg["text"] == segments[-1]["text"] and seg["start"] - segments[-1]["end"] < 1:
                continue  # 分段边界去重
            segments.append(seg)
        for w in data.get("words", []):
            words.append({"start": round(w["start"]+offset,3), "end": round(w["end"]+offset,3),
                          "word": w["word"].strip()})
        if part != wav_path and os.path.exists(part): os.unlink(part)
    if not segments and not words:
        raise RuntimeError("Groq 返回为空")
    return {"segments": segments, "words": words, "language": lang, "model": "whisper-large-v3"}

# ---------- 联合分析 ----------
def srt_time(t):
    ms = int(round(t*1000)); h, ms = divmod(ms, 3600000); m, ms = divmod(ms, 60000); s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def speech_analysis(result, duration, cuts):
    segs = result["segments"]
    text = "".join(s["text"] for s in segs)
    speech_sec = sum(s["end"]-s["start"] for s in segs)
    pauses = [{"after": segs[i]["end"], "duration": round(segs[i+1]["start"]-segs[i]["end"],3)}
              for i in range(len(segs)-1) if segs[i+1]["start"]-segs[i]["end"] >= 0.3]
    hook = "".join(s["text"] for s in segs if s["start"] < 3)
    cut_relations = []
    for c in cuts or []:
        near = min(segs, key=lambda s: min(abs(s["start"]-c), abs(s["end"]-c)), default=None)
        if near:
            gap = round(min(abs(near["start"]-c), abs(near["end"]-c)), 3)
            cut_relations.append({"cut_at": c, "nearest_segment": near, "gap_seconds": gap,
                                  "relation": "切点落在句界附近" if gap < 0.5 else "切点落在句中/停顿中"})
    return {
        "engine": result["engine"], "model": result["model"], "language": result["language"],
        "audio_seconds": round(duration,3), "transcribe_seconds": result["elapsed"],
        "chars": len(text), "speech_seconds": round(speech_sec,3),
        "chars_per_minute": round(len(text)/(speech_sec/60),1) if speech_sec else None,
        "segments": len(segs), "words": len(result["words"]),
        "pauses": pauses, "hook_first_3s": hook,
        "cut_relations": cut_relations,
        "note": "语速按有声段计算；停顿为句段间隔>=0.3s；音量变化不等于音乐节拍，未做节拍推断；关键词-画面对应需结合画面分析人工核对，未编造。",
    }

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input"); ap.add_argument("--engine", choices=["auto","local","groq"], default="auto")
    ap.add_argument("--language", choices=["zh","en","auto"], default="zh")
    ap.add_argument("--allow-cloud", action="store_true", help="已获授权的公开视频才可加此标志")
    ap.add_argument("--deep", action="store_true", help="深度任务：auto 时优先 Groq")
    ap.add_argument("--out-dir"); ap.add_argument("--report", help="video.py 的 report.json，用于切点对齐")
    ap.add_argument("--no-cache", action="store_true", help="本次不读写转写缓存")
    a = ap.parse_args()

    out_dir = a.out_dir or os.path.dirname(os.path.abspath(a.input))
    os.makedirs(out_dir, exist_ok=True)
    cuts = []
    if a.report and os.path.exists(a.report):
        try: cuts = json.load(open(a.report)).get("cuts", [])
        except Exception: pass

    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "audio.wav")
        extract_wav(a.input, wav)
        duration = probe_duration(wav)
        want_groq = a.allow_cloud and (a.engine == "groq" or (a.engine == "auto" and a.deep))
        engine, fallback_reason = "local", None
        result = None
        t0 = time.time()
        if want_groq:
            key = cache_key(wav, "groq", a.language)
            cached = None if a.no_cache else cache_get(key)
            if cached:
                result, engine = cached, "groq(cache)"
            else:
                try:
                    result = transcribe_groq(wav, a.language); engine = "groq"
                    if not a.no_cache: cache_put(key, result)
                except Exception as e:
                    fallback_reason = f"Groq 不可用（{type(e).__name__}），已回退本地 Base"
        if result is None:
            key = cache_key(wav, "local", a.language)
            cached = None if a.no_cache else cache_get(key)
            if cached:
                result, engine = cached, "local(cache)"
            else:
                result = transcribe_local(wav, a.language); engine = "local"
                if not a.no_cache: cache_put(key, result)
        result["engine"] = engine
        result["elapsed"] = round(time.time()-t0, 2)
        if fallback_reason: result["fallback_reason"] = fallback_reason

    with open(os.path.join(out_dir,"transcript.txt"),"w") as f:
        for s in result["segments"]: f.write(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}\n")
    with open(os.path.join(out_dir,"transcript.srt"),"w") as f:
        for i, s in enumerate(result["segments"],1):
            f.write(f"{i}\n{srt_time(s['start'])} --> {srt_time(s['end'])}\n{s['text']}\n\n")
    with open(os.path.join(out_dir,"transcript.json"),"w") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    analysis = speech_analysis(result, duration, cuts)
    with open(os.path.join(out_dir,"speech_analysis.json"),"w") as f:
        json.dump(analysis, f, ensure_ascii=False, indent=1)
    print(json.dumps({"engine": engine, "model": result["model"], "language": result["language"],
                      "audio_seconds": round(duration,2), "elapsed": result["elapsed"],
                      "segments": len(result["segments"]), "words": len(result["words"]),
                      "fallback_reason": fallback_reason, "out_dir": out_dir}, ensure_ascii=False))

if __name__ == "__main__":
    main()
