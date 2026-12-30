#!/usr/bin/env python3
"""V2 音频分类：Silero VAD (ONNX) + 声学特征降级层。
用能量、谱平坦度与谐波特征推断音乐候选。
VAD 只能证明语音存在，不能证明音乐；本模块不做音源分离。
用法: python audio_classification.py <audio|video> [--out file.json]
"""
import argparse, json, os, subprocess, sys, tempfile
import numpy as np
HERE=os.path.dirname(os.path.abspath(__file__))
MODEL=os.path.join(HERE,"models-v2","silero_vad.onnx")
if not os.path.isfile(MODEL):
    from importlib.util import find_spec
    spec=find_spec("faster_whisper")
    if spec and spec.origin:
        for filename in ("silero_vad_v6.onnx","silero_vad.onnx"):
            candidate=os.path.join(os.path.dirname(spec.origin),"assets",filename)
            if os.path.isfile(candidate):
                MODEL=candidate
                break
SR=16000

def load_audio(src):
    with tempfile.NamedTemporaryFile(suffix=".f32",delete=False,dir=HERE) as f: tmp=f.name
    r=subprocess.run(["ffmpeg","-y","-v","error","-i",src,"-vn","-ar",str(SR),"-ac","1","-f","f32le",tmp],capture_output=True,text=True,encoding="utf-8",errors="replace")
    if r.returncode!=0:
        os.unlink(tmp)
        raise RuntimeError("音频提取失败")
    a=np.fromfile(tmp,dtype=np.float32); os.unlink(tmp); return a

def vad_probs(audio):
    """Silero VAD, 512-sample windows @16k. Returns per-window prob or None."""
    if not os.path.exists(MODEL): return None
    try:
        import onnxruntime as ort
        so=ort.SessionOptions(); so.intra_op_num_threads=1; so.inter_op_num_threads=1
        sess=ort.InferenceSession(MODEL,sess_options=so,providers=["CPUExecutionProvider"])
        # faster-whisper uses separate recurrent inputs, standalone Silero uses state + sr.
        if {i.name for i in sess.get_inputs()}=={"input","h","c"}:
            h=np.zeros((1,1,128),dtype=np.float32)
            c=np.zeros_like(h)
            ctx=np.zeros(64,dtype=np.float32)
            frames=audio[:len(audio)//512*512].reshape(-1,512)
            probabilities=[]
            for i in range(0,len(frames),256):
                batch=frames[i:i+256]
                prefix=np.vstack([ctx,batch[:-1,-64:]])
                x=np.concatenate((prefix,batch),axis=1)
                output,h,c=sess.run(None,{"input":x,"h":h,"c":c})
                probabilities.extend(output.reshape(-1))
                ctx=batch[-1,-64:]
            return np.asarray(probabilities)
        state=np.zeros((2,1,128),dtype=np.float32); ctx=np.zeros((1,64),dtype=np.float32)
        probs=[]
        for i in range(0,len(audio)-511,512):
            x=np.concatenate([ctx,audio[i:i+512].reshape(1,-1)],axis=1).astype(np.float32)
            out,state=sess.run(None,{"input":x,"state":state,"sr":np.array(SR,dtype=np.int64)})
            probs.append(float(out[0][0])); ctx=audio[i+512-64:i+512].reshape(1,-1).astype(np.float32)
        del sess
        return np.array(probs)
    except Exception as e:
        print(f"VAD unavailable: {e}",file=sys.stderr); return None

def segments_from_mask(mask,dt,min_dur=0.25,merge_gap=0.3):
    segs=[]; i=0; n=len(mask)
    while i<n:
        if mask[i]:
            j=i
            while j<n and mask[j]: j+=1
            segs.append([i*dt,j*dt]); i=j
        else: i+=1
    merged=[]
    for s in segs:
        if merged and s[0]-merged[-1][1]<=merge_gap: merged[-1][1]=s[1]
        else: merged.append(s)
    return [{"start":round(a,3),"end":round(b,3)} for a,b in merged if b-a>=min_dur]

def classify(src):
    audio=load_audio(src); dur=len(audio)/SR
    win=int(0.1*SR); n=max(1,len(audio)//win)
    if len(audio)<win: audio=np.pad(audio,(0,win-len(audio)))
    frames=audio[:n*win].reshape(n,win)
    rms=np.sqrt((frames**2).mean(axis=1)+1e-12)
    db=20*np.log10(rms+1e-9)
    zcr=(np.abs(np.diff(np.sign(frames),axis=1))>0).mean(axis=1)
    # spectral flatness per 0.1s
    spec=np.abs(np.fft.rfft(frames*np.hanning(win),axis=1))+1e-9
    flat=np.exp(np.log(spec).mean(axis=1))/spec.mean(axis=1)
    # tonality: peakiness
    peak=spec.max(axis=1)/(spec.mean(axis=1)+1e-9)
    silent=db<-50
    probs=vad_probs(audio)
    vad_ok=probs is not None
    if vad_ok:
        # map 32ms windows to 0.1s grid
        idx=np.minimum((np.arange(n)*0.1/0.032).astype(int),len(probs)-1)
        speech_p=probs[idx]
    else:
        speech_p=np.where(silent,0.0,0.5)
    speech=(speech_p>0.5)&(~silent)
    # music candidate: non-silent, tonal (low flatness, high peak), sustained energy, not speech-dominant
    music_cand=(~silent)&(flat<0.25)&(peak>8)
    # smooth music mask (median-ish via convolution)
    k=np.ones(min(n,5))/min(n,5)
    music_smooth=np.convolve(music_cand.astype(float),k,mode="same")>0.5
    music=music_smooth&(~silent)
    # V2.1: 未知/未分类 = 非静音且非人声且非音乐候选;多标签可重叠,覆盖率单独核算
    unknown=(~silent)&(~speech)&(~music)
    labels=[]
    sp_ratio=float(speech.mean()); mu_ratio=float(music.mean()); sil_ratio=float(silent.mean())
    unk_ratio=float(unknown.mean()); overlap=float((speech&music).mean())
    union_ratio=float((speech|music|silent).mean())
    if sil_ratio>0.95: labels=["静音"]
    else:
        if sp_ratio>0.05 and mu_ratio>0.15 and overlap>0.03: labels.append("口播与背景音乐候选重叠")
        elif sp_ratio>0.05 and unk_ratio>0.15: labels.append("口播+未分类声音(背景音乐未确认)")
        elif sp_ratio>0.05: labels.append("口播为主")
        if mu_ratio>0.15 and sp_ratio<=0.05 and unk_ratio<=0.15: labels.append("背景音乐候选")
        elif mu_ratio>0.15 and sp_ratio<=0.05: labels.append("背景音乐候选+未分类声音")
        if unk_ratio>0.15 and sp_ratio<=0.05 and mu_ratio<=0.15: labels.append("未分类声音为主(无法确定)")
        if sil_ratio>0.05: labels.append("含静音段")
        if not labels: labels=["无法确定"]
        if not vad_ok: labels.append("未启用人声检测，人声占比不可判定")
    music_segs=segments_from_mask(music,0.1,min_dur=0,merge_gap=0)
    # fade candidates: music seg edges where db slope gradual
    fades=[]
    for s in music_segs:
        fades.append({"type":"music_enter_candidate","at":s["start"]})
        fades.append({"type":"music_exit_candidate","at":s["end"]})
    return {
      "version":"2.1","duration":round(dur,3),"vad_engine":"silero-vad-onnx" if vad_ok else "energy-fallback",
      "music_engine":"acoustic-features",
      "labels":labels,
      "speech_segments":segments_from_mask(speech,0.1),
      "music_segments":music_segs,
      "mixed_segments":segments_from_mask(speech&music,0.1,min_dur=0.5),
      "silence_segments":segments_from_mask(silent,0.1,min_dur=0.5),
      "unknown_segments":segments_from_mask(unknown,0.1,min_dur=0,merge_gap=0),
      "unknown_ratio":round(unk_ratio,4),
      "coverage":{"speech":round(sp_ratio,4),"music_candidate":round(mu_ratio,4),
        "silence":round(sil_ratio,4),"unknown":round(unk_ratio,4),
        "speech_music_overlap":round(overlap,4),"classified_union":round(union_ratio,4),
        "note":"多标签允许重叠(人声与音乐可同时存在),各占比之和可>1;unknown=非静音且非人声且非音乐候选的时间占比,可能是背景音乐/环境音/音效/雨声等未单独分类声音,不能据此断言无音乐。"},
      "tail_unknown":bool(unk_ratio>0.15),
      "speech_ratio":round(sp_ratio,4),"music_coverage":round(mu_ratio,4),
      "silence_ratio":round(sil_ratio,4),"mixed_ratio":round(overlap,4),
      "volume_curve_db":[{"t":round(i*0.5,2),"db":round(float(db[min(i*5,n-1)]),1)} for i in range(int(dur/0.5)+1)],
      "fade_candidates":fades,
      "speech_prob_0p1s":[round(float(x),3) for x in speech_p],
      "note":"VAD仅证明语音存在,不能独立证明音乐;音乐为声学特征候选(低谱平坦度+谐波峰值),歌声/环境音/音效未单独分类(降级边界);非音源分离,不提供人声/音乐各自精确音量。证据等级B(模型/特征推断)。"}

if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument("input"); ap.add_argument("--out")
    a=ap.parse_args(); r=classify(a.input)
    s=json.dumps(r,ensure_ascii=False,indent=1)
    if a.out: open(a.out,"w").write(s)
    print(json.dumps({k:r[k] for k in ("labels","speech_ratio","music_coverage","silence_ratio","unknown_ratio","vad_engine")},ensure_ascii=False))
