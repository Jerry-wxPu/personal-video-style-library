#!/usr/bin/env python3
"""V2 节拍分析：numpy 轻量起音包络+自相关。
无稳定节拍返回 reliable=false,不强行BPM。音量突增≠节拍;普通节拍≠强拍(强拍仅候选)。
用法: python3 beat_analysis.py <audio|video> [--cuts 1.2,3.4] [--out f.json]
"""
import argparse, json, os, subprocess, tempfile
import numpy as np
HERE=os.path.dirname(os.path.abspath(__file__)); SR=16000; HOP=256

def load_audio(src):
    with tempfile.NamedTemporaryFile(suffix=".f32",delete=False,dir=HERE) as f: tmp=f.name
    r=subprocess.run(["ffmpeg","-y","-v","error","-i",src,"-vn","-ar",str(SR),"-ac","1","-f","f32le",tmp],capture_output=True,text=True,encoding="utf-8",errors="replace")
    if r.returncode!=0:
        os.unlink(tmp)
        raise RuntimeError("音频提取失败")
    a=np.fromfile(tmp,dtype=np.float32); os.unlink(tmp); return a

def onset_envelope(audio):
    win=1024; n=max(1,(len(audio)-win)//HOP)
    if len(audio)<win: return np.zeros(1)
    # Bound FFT working memory independently of clip duration.
    windows=np.lib.stride_tricks.sliding_window_view(audio,win)[::HOP][:n]
    taper=np.hanning(win)
    flux=np.zeros(n)
    for i in range(1,n,256):
        mag=np.abs(np.fft.rfft(windows[i-1:i+256]*taper,axis=1))
        flux[i:i+256]=np.maximum(0,np.diff(mag,axis=0)).sum(axis=1)
    if flux.max()>0: flux=flux/flux.max()
    return flux  # hop = 16ms

def pick_peaks(env,dt,min_gap=0.12,thresh=None):
    if thresh is None: thresh=max(0.15,np.median(env)+2.5*np.std(env)*0.5)
    peaks=[]; last=-1e9
    for i in range(1,len(env)-1):
        if env[i]>thresh and env[i]>=env[i-1] and env[i]>=env[i+1] and i*dt-last>=min_gap:
            peaks.append((round(i*dt,3),round(float(env[i]),3))); last=i*dt
    return peaks

def estimate_bpm(env,dt):
    # autocorrelation of onset envelope, lag for 40-200 BPM
    e=env-env.mean()
    ac=np.array([np.sum(e[:len(e)-i]*e[i:]) for i in range(min(len(e),int(60/40/dt)))])
    if ac[0]<=0: return None,0.0,ac
    ac=ac/ac[0]
    lo=int(60/200/dt); hi=int(60/40/dt)
    seg=ac[lo:hi]
    if len(seg)==0: return None,0.0,ac
    lag=lo+int(np.argmax(seg)); conf=float(ac[lag])
    bpm=60/(lag*dt)
    # octave ambiguity note: check half/double strength
    return bpm,conf,ac

def beat_grid(env,dt,bpm,dur):
    period=60/bpm
    # phase search maximizing envelope at grid points
    best=None
    for phase in np.arange(0,period,dt):
        ts=np.arange(phase,dur,period)
        idx=np.minimum((ts/dt).astype(int),len(env)-1)
        score=env[idx].mean()
        if best is None or score>best[0]: best=(score,phase)
    _,phase=best
    beats=np.arange(phase,dur,period)
    # snap each beat to local onset peak within +-60ms
    snapped=[]
    for b in beats:
        lo=max(0,int((b-0.06)/dt)); hi=min(len(env),int((b+0.06)/dt)+1)
        j=lo+int(np.argmax(env[lo:hi])); snapped.append(round(j*dt,3))
    return sorted(set(snapped))

def grade(d):
    a=abs(d)
    return "高度同步" if a<=0.05 else "较同步" if a<=0.10 else "弱同步" if a<=0.20 else "未明显同步"

def analyze(src,cuts=None,motion_peaks=None):
    audio=load_audio(src); dur=len(audio)/SR; dt=HOP/SR
    env=onset_envelope(audio)
    rms=float(np.sqrt((audio**2).mean())) if len(audio) else 0
    onsets=pick_peaks(env,dt)
    result={"version":"2.0","duration":round(dur,3),"engine":"numpy-onset-autocorr",
            "onsets":[t for t,_ in onsets],"reliable":False,"bpm":None,"beats":[],"note":""}
    if rms<1e-4 or dur<4 or len(onsets)<6:
        result["note"]="音频近静音/过短/起音过少,无法可靠判断节拍,不输出BPM。"; return result
    bpm,conf,ac=estimate_bpm(env,dt)
    if bpm is None or conf<0.18:
        result["note"]=f"自相关置信度低({conf:.2f}),无稳定节拍,无法可靠判断,不强行输出BPM。"
        result["autocorr_confidence"]=round(conf,3); return result
    beats=beat_grid(env,dt,bpm,dur)
    # validate: fraction of beats near an onset
    onset_ts=np.array([t for t,_ in onsets])
    hits=sum(1 for b in beats if len(onset_ts) and np.min(np.abs(onset_ts-b))<=0.08)
    hit_ratio=hits/max(1,len(beats))
    if hit_ratio<0.45:
        result["note"]=f"节拍网格与起音吻合率低({hit_ratio:.2f}),无法可靠判断。半速/倍速歧义可能存在。"
        result["bpm_candidate"]=round(bpm,1); result["autocorr_confidence"]=round(conf,3); return result
    result.update({"reliable":True,"bpm":round(bpm,1),"beats":beats,
      "autocorr_confidence":round(conf,3),"beat_onset_hit_ratio":round(hit_ratio,3),
      "octave_ambiguity":f"半速{round(bpm/2,1)}/倍速{round(bpm*2,1)} BPM亦可能,需结合听感确认",
      "strong_beat_candidates":[b for i,b in enumerate(beats) if i%4==0],
      "strong_beat_note":"每4拍取一为强拍候选,非小节强拍实测"})
    # climax candidate: densest/loudest 3s window of onset energy
    w=int(3/dt); csum=np.convolve(env,np.ones(w),mode="valid")
    if len(csum): s=int(np.argmax(csum))*dt; result["climax_candidate"]={"start":round(s,2),"end":round(s+3,2)}
    def sync_stats(points,label):
        if not points: return None
        diffs=[]
        for p in points:
            b=min(beats,key=lambda x:abs(p-x)); diffs.append(round(p-b,3))
        synced=[d for d in diffs if abs(d)<=0.1]
        # random-shift control
        rng=np.random.default_rng(42); rand_rates=[]
        for _ in range(50):
            shift=rng.uniform(0,60/bpm)
            rb=[b+shift for b in beats]
            rand_rates.append(np.mean([min(abs(p-x) for x in rb)<=0.1 for p in points]))
        return {"label":label,"total":len(points),"diffs":diffs,
          "grades":[grade(d) for d in diffs],
          "sync_rate_le100ms":round(len(synced)/len(points),3),
          "mean_abs_deviation":round(float(np.mean(np.abs(diffs))),3),
          "early_ratio":round(float(np.mean([d<0 for d in diffs])),3),
          "late_ratio":round(float(np.mean([d>0 for d in diffs])),3),
          "random_control_rate":round(float(np.mean(rand_rates)),3),
          "above_random":bool(len(synced)/len(points)>np.mean(rand_rates)+0.1)}
    if cuts: result["cut_sync"]=sync_stats(cuts,"镜头切换")
    if motion_peaks: result["motion_sync"]=sync_stats(motion_peaks,"画面运动峰值")
    if cuts and len(cuts)>1:
        spans=np.diff([0]+list(cuts)+[dur]); result["beats_per_shot"]=[round(float(s*bpm/60),2) for s in spans]
    result["note"]="卡点分级:≤50ms高度/≤100ms较/≤200ms弱/>200ms未同步;正差=画面滞后于节拍,负差=提前。随机平移对照用于排除随机重合。证据等级B。"
    return result

if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument("input"); ap.add_argument("--cuts",default=""); ap.add_argument("--out")
    a=ap.parse_args()
    cuts=[float(x) for x in a.cuts.split(",") if x] or None
    r=analyze(a.input,cuts=cuts)
    if a.out: open(a.out,"w").write(json.dumps(r,ensure_ascii=False,indent=1))
    print(json.dumps({k:r.get(k) for k in ("reliable","bpm","autocorr_confidence","note")},ensure_ascii=False))
