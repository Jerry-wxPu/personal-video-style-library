#!/usr/bin/env python3
"""媒体输入、切镜、抽帧、色彩、音轨与基础档案。完整流程见根目录 pipeline.py。"""
import argparse, datetime, json, math, os, re, shutil, collections
import statistics, subprocess, sys, tempfile
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

BASE = Path(__file__).resolve().parent
VENDOR = BASE/"packages"
ROOT = BASE/"library"
VERSION = "1.0"
def dump(obj):
    return json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)

def write(p,s):
    fd,t=tempfile.mkstemp(dir=p.parent)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        f.write(s)
    os.replace(t,p)

def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))

def run(cmd, timeout=240, env=None):
    p=subprocess.run([str(i) for i in cmd],capture_output=True,stdin=subprocess.DEVNULL,timeout=timeout,env=env)
    if p.returncode:
        raise ValueError(Path(cmd[0]).name+" 处理失败，请检查编解码器、文件完整性及当前环境权限。")
    return p

def media_tools():
    missing=[c for c in ("ffmpeg","ffprobe") if not shutil.which(c)]
    if missing:
        raise ValueError("缺少 "+" / ".join(missing)+"，请在当前环境补齐 FFmpeg 后再运行。")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

opener = build_opener(NoRedirect())
limit = 300 * 1024 * 1024

def resolve(link):
    if not re.fullmatch(r'https://weixin\.qq\.com/sph/[a-zA-Z0-9_-]{1,128}/?', link):
        raise ValueError("请提供单个公开的 https://weixin.qq.com/sph/ 短链接，不要附加参数。")
    req = Request("https://v.mtotech.com/api/resolve", json.dumps({"url":link}).encode(),
                  {"Content-Type":"application/json","Accept":"application/json","User-Agent":"Muse-Public-Video-Check/1.0"})
    with opener.open(req, timeout=35) as resp:
        payload = json.loads(resp.read(2000000))
    if not payload.get("ok") or not isinstance(payload.get("data"),dict):
        raise ValueError("第三方解析未成功。请改用有权提供的 MP4。")
    return payload["data"]

def fetch(data, path):
    for key in ("h264_url","h265_url"):
        url = data.get(key)
        if not isinstance(url,str) or urlsplit(url).scheme != "https" or urlsplit(url).netloc != "finder.video.qq.com":
            continue
        try:
            with opener.open(Request(url,headers={"Accept":"video/*"}), timeout=35) as resp:
                length = int(resp.headers.get("Content-Length",0))
                if length > limit:
                    raise ValueError("视频超过 300 MiB。")
                head = resp.read(64)
                if head[4:8] != b"ftyp":
                    continue
                with path.open("wb") as f:
                    f.write(head)
                    while True:
                        chunk = resp.read(512*1024)
                        if not chunk:
                            break
                        if f.tell()+len(chunk)>limit:
                            raise ValueError("视频超过 300 MiB。")
                        f.write(chunk)
                if not length or path.stat().st_size == length:
                    return
        except (URLError, TimeoutError):
            continue
    raise ValueError("未取得可读取的腾讯 MP4。地址可能已失效或当前网络不可用。")



# Extracts adapted from Open Edits (see NOTICES).
def shot_stats(cuts: list[float], dur: float) -> dict:
    edges = [0.0] + cuts + [dur]
    shots = [(edges[i], edges[i + 1]) for i in range(len(edges) - 1) if edges[i + 1] - edges[i] > 0]
    lens = [b - a for a, b in shots]
    srt = sorted(lens)
    pct = lambda p: srt[min(len(srt) - 1, int(p * (len(srt) - 1)))] if srt else 0
    longest = sorted(range(len(shots)), key=lambda i: -lens[i])[:5]
    return {
        "shots": len(shots), "cuts_per_min": round(len(cuts) / dur * 60, 1),
        "shot_len_median": round(statistics.median(lens), 2) if lens else 0,
        "shot_len_mean": round(statistics.mean(lens), 2) if lens else 0,
        "shot_len_p10": round(pct(0.1), 2), "shot_len_p90": round(pct(0.9), 2),
        "under_1s_pct": round(100 * sum(1 for x in lens if x < 1.0) / max(1, len(lens)), 1),
        "over_3s_pct": round(100 * sum(1 for x in lens if x > 3.0) / max(1, len(lens)), 1),
        "longest_shots": [{"start": round(shots[i][0], 2), "len": round(lens[i], 2)} for i in longest],
        "_shots": shots,
    }


def spikes(diffs,dur,fps):
    if len(diffs) < 3:
        return {}
    med = statistics.median(d for d in diffs if d > 0) if any(diffs) else 0
    thr = max(1.5, 3 * med)
    events, last = [], -1.0
    for i in range(1, len(diffs) - 1):
        if diffs[i] > thr and diffs[i] >= diffs[i - 1] and diffs[i] >= diffs[i + 1] and i / fps - last >= 0.3:
            events.append(round(i / fps, 2))
            last = i / fps
    gaps = [b - a for a, b in zip([0.0] + events, events + [dur])]
    return {"visual_events": len(events), "events_per_min": round(len(events) / dur * 60, 1),
            "event_gap_median": round(statistics.median(gaps), 2) if gaps else 0, "_events": events}

SITES=("youtube.com","youtu.be","bilibili.com","b23.tv","douyin.com","xiaohongshu.com","xhslink.com",
       "tiktok.com","instagram.com","twitter.com","x.com","vimeo.com","weibo.com","weibo.cn")
def route(value,allow=False):
    if "://" not in value:
        if value.startswith(("//","\\\\")) or not Path(value).is_file():
            raise ValueError("需要本地视频文件或 HTTPS 单视频链接。")
        return "local"
    u=urlsplit(value)
    if u.scheme!="https" or not re.fullmatch(r"[a-zA-Z0-9.-]+",u.netloc) or re.search(r"[\s\\\x00-\x1f]",value):
        raise ValueError("需要单条 HTTPS 链接，不含账号或端口。")
    if u.hostname=="weixin.qq.com":
        if not re.fullmatch(r"https://weixin\.qq\.com/sph/[\w-]{1,128}/?",value,re.ASCII):
            raise ValueError("微信仅支持不带查询参数的 /sph/ 公开短链接。")
        if not allow:
            raise ValueError("未提交微信链接。须获得用户对本条提交给 v.mtotech.com 的同意，再加 --allow-mto。")
        return "wechat"
    if not any(u.hostname==d or u.hostname.endswith("."+d) for d in SITES):
        raise ValueError("站点未配置，请提供本地文件。")
    if u.path in ("","/","/playlist") or "/channel/" in u.path:
        raise ValueError("请使用单条视频作品页。")
    return u.hostname

def yt_backend():
    env=dict(os.environ)
    env.pop("PYTHONPATH",None)
    if (VENDOR/"yt_dlp"/"__main__.py").is_file():
        env["PYTHONPATH"]=str(VENDOR)
    elif shutil.which("yt-dlp"):
        return [shutil.which("yt-dlp")],env
    return [sys.executable,"-m","yt_dlp"],env

def yt_version():
    cmd,env=yt_backend()
    try:
        return run(cmd+["--ignore-config","--no-plugin-dirs","--version"],30,env).stdout.decode().strip()
    except (OSError,ValueError,subprocess.SubprocessError):
        return None

def yt_args(folder,url):
    js=["--js-runtimes","node"] if shutil.which("node") else []
    return ["--ignore-config","--no-plugin-dirs","--no-remote-components","--no-cache-dir",
            "--no-playlist","--playlist-items","1","--max-filesize","300M","--no-progress",
            "--socket-timeout","20","--retries","1","--fragment-retries","1",
            "--match-filter","!is_live",
            "-f","bv*[height<=1080]+ba/b[height<=1080]/b","--merge-output-format","mkv",
            "-o",str(folder/"source.%(ext)s"),*js,"--",url]

def obtain(value,kind,folder):
    if kind=="local":
        return Path(value).resolve()
    if kind=="wechat":
        target=folder/"wechat.mp4"
        fetch(resolve(value),target)
        return target
    if not yt_version():
        raise ValueError("缺少 yt-dlp，请执行 video.py setup-yt 或提供本地视频。")
    cmd,env=yt_backend()
    p=subprocess.run(cmd+yt_args(folder,value),env=env,capture_output=True,stdin=subprocess.DEVNULL,timeout=600)
    if p.returncode:
        err=p.stderr.decode(errors="replace").lower()
        msg=next((label for term,label in [("sign in","需要登录"),("cookies","平台需要会话"),("video is unavailable","视频当前不可用"),
                 ("geo-restricted","地区受限"),("unsupported url","网址不支持"),("timed out","连接超时"),
                 ("403","平台拒绝访问"),("javascript","缺少 JS 运行支持"),("no such option","yt-dlp 版本不兼容")] if term in err),"网络或站点解析失败")
        raise ValueError("yt-dlp 未取得视频（"+msg+"），请提供完整作品链接或有权使用的本地视频。")
    files=[p for p in folder.glob("source.*") if p.suffix.lower() in (".mp4",".m4v",".mkv",".webm",".mov",".flv",".avi",".ts") and len(p.suffixes)==1]
    if len(files)!=1 or not 0<files[0].stat().st_size<=limit:
        raise ValueError("没有得到单个有效视频，可能是直播、超出 300 MiB 或站点受限。")
    return files[0]

def setup_yt():
    if sys.version_info<(3,11):
        raise ValueError("当前安装包需要 Python 3.11+。也可在 PATH 提供独立 yt-dlp。")
    if VENDOR.exists():
        raise ValueError("packages 已存在，请在新目录部署以免覆盖。")
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        dest=Path(tmp)/"packages"
        result=subprocess.run([sys.executable,"-m","pip","--isolated","--disable-pip-version-check",
            "install","--no-cache-dir","--only-binary=:all:","--target",str(dest),
            "--index-url","https://pypi.org/simple","yt-dlp==2026.12.12","yt-dlp-ejs==0.9.0"],
            stdin=subprocess.DEVNULL,capture_output=True,timeout=240)
        if result.returncode:
            raise ValueError("私有依赖安装失败，请检查 pip、PyPI 网络和版本可用性；可改用 PATH 中的 yt-dlp。")
        dest.rename(VENDOR)
    if not yt_version():
        raise ValueError("yt-dlp 安装后未通过版本检查。")
    return yt_version()



# Video Deconstruct: retain fast cuts, preserve full timeline, spread the sample budget across the whole span.
def evenly(seq,n):
    if len(seq)<=n: return list(seq)
    if n<=1: return [seq[len(seq)//2]] if n else []
    return [seq[round(i*(len(seq)-1)/(n-1))] for i in range(n)]

def timeline(raw,dur):
    edges=[0.]
    for t in sorted(set(raw)):
        if t-edges[-1]>=.12 and dur-t>=.12:
            edges.append(t)
    stats=shot_stats(edges[1:],dur)
    shots=stats.pop("_shots")
    stats["review_boundaries"]=len(shots)<3 or dur/len(shots)>12 or max(b-a for a,b in shots)>=.6*dur
    return stats,shots,edges[1:]

def sampling(shots,dur,events):
    samples=evenly([(a+b)/2 for a,b in shots],20)
    def add(t,spacing):
        if 0<=t<dur and all(abs(t-x)>=spacing for x in samples):
            samples.append(t)
    for t in evenly(events,4):
        add(t-.13,.065)
        add(t+.13,.065)
    for i in range(12):
        if len(samples)>=28: break
        add((i+.5)*dur/12,max(.04,dur/48))
    return sorted(set(round(t,4) for t in samples))

# Claude Copy Style colors(): RGB bins and nearby-bin merge. Use at most 120 frames.
def copy_colors(frames):
    bins=collections.defaultdict(lambda:[0,0,0,0])
    lum=chroma=count=0
    for raw in frames:
        for r,g,b in zip(raw[::3],raw[1::3],raw[2::3]):
            row=bins[(r>>4,g>>4,b>>4)]
            row[0]+=1
            row[1]+=r
            row[2]+=g
            row[3]+=b
            lum+=.2126*r+.7152*g+.0722*b
            chroma+=(max(r,g,b)-min(r,g,b))/max(r,g,b,1)
            count+=1
    merged=[]
    for n,r,g,b in sorted(bins.values(),reverse=True):
        color=[r/n,g/n,b/n]
        m=next((x for x in merged if math.dist(x[1],color)<38),None)
        if m:
            m[1]=[(a*m[0]+b*n)/(m[0]+n) for a,b in zip(m[1],color)]
            m[0]+=n
        else:
            merged.append([n,color])
    main,accent=[],[]
    for n,c in sorted(merged,reverse=True):
        row={"hex":"#%02X%02X%02X"%tuple(round(k) for k in c),"share_pct":round(100*n/count,2)}
        if n/count>=.01 and len(main)<8:
            main.append(row)
        elif n/count>=.002 and len(accent)<4 and max(c)>89 and min(c)<.55*max(c):
            accent.append(row)
    if not main:
        n,c=sorted(merged,reverse=True)[0]
        main=[dict(hex="#%02X%02X%02X"%tuple(round(k) for k in c),share_pct=round(n/count*100,2))]
    return dict(palette=main,accents=accent,luma_pct=round(lum/count/2.55,1),saturation_pct=round(100*chroma/count,1))

def sound_changes(feed,dt,cuts,start):
    # 50 ms energy windows. Onsets can be speech, effects or percussion.
    pcm=run(feed+["-map","0:a:0","-vn","-ac","1","-ar","8000","-f","u8","-"],240).stdout
    squares=[(x-128)**2 for x in range(256)]
    db=[10*math.log10(max(1,sum(map(squares.__getitem__,pcm[i:i+400]))/400)/16384)
        for i in range(0,len(pcm)-399,400)]
    peaks=[]
    for i in range(3,len(db)):
        t=i*.05
        if db[i]>-35 and db[i]-statistics.median(db[i-3:i])>8 and (not peaks or t-peaks[-1]>.19):
            peaks.append(round(t,3))
    return {"rise_count":len(peaks),"rise_seconds":[round(start+x,3) for x in peaks],
            "cuts_near_rise":[round(start+x,4) for x in cuts if any(abs(x-p)<=.12 for p in peaks)]}

def detect(src,start,length,threshold,out,full_clip=False):
    opts=["-protocol_whitelist","file","-format_whitelist","mov,matroska,webm,avi,flv,mpegts,mpeg,asf,ogg"]
    meta=json.loads(run(["ffprobe","-v","error",*opts,"-show_entries",
        "format=duration:stream=index,codec_type,codec_name,width,height,duration:stream_disposition=attached_pic",
        "-of","json",src],45).stdout)
    streams=meta.get("streams",[])
    v=next((s for s in streams if s.get("codec_type")=="video" and not s.get("disposition",{}).get("attached_pic")),None)
    if not v: raise ValueError("没有可用视频轨。")
    total=float(v.get("duration") or meta["format"].get("duration",0))
    if not (math.isfinite(total) and 0<=start<total and .3<=length<=600 and .02<=threshold<=.95):
        raise ValueError("需要有效起点、0.3 至 600 秒片段和 0.02 至 0.95 阈值。")
    if full_clip and max(total,float(meta["format"].get("duration") or total))>length:
        raise ValueError("联合分析限 600 秒。请先截取片段，避免时间轴与音轨范围不一致。")
    dur=round(min(length,total-start),6)
    if dur<.3: raise ValueError("可分析时长不足 0.3 秒。")
    def ff(t,dt,level="error"):
        return ["ffmpeg","-nostdin","-hide_banner","-nostats","-loglevel",level,"-ss",round(start+t,6),
                "-t",dt,*opts,"-i",src]
    video=["-map","0:"+str(v["index"]),"-an","-sn","-dn"]
    cutrun=run(ff(0,dur,"info")+video+["-vf",
        "scale=256:144,format=rgb24,select='gt(scene,"+str(threshold)+")',showinfo","-f","null","-"],480)
    rawcuts=[round(float(t),4) for t in re.findall(rb"pts_time:\s*([0-9.eE+-]+)",cutrun.stderr)]
    stats,shots,cuts=timeline(rawcuts,dur)
    # ffmpeg stream at 10 Hz, bounded memory even on long footage
    w,h=64,36
    data=run(ff(0,dur)+video+["-vf",f"fps=10,scale={w}:{h}","-frames:v",int(dur*10)+2,
        "-pix_fmt","rgb24","-f","rawvideo","-"],480).stdout
    size=w*h*3
    frames=len(data)//size
    if frames<max(2,.9*dur*10):
        raise ValueError("视频解码不完整，请检查原片，或缩短 --seconds。")
    def frame(i): return data[i*size:(i+1)*size]
    visual=copy_colors(frame(i) for i in evenly(range(0,frames,5),120))
    diffs=[0.]
    def gray(i):
        z=frame(i)
        return [(r+2*g+b)>>2 for r,g,b in zip(z[::12],z[1::12],z[2::12])]
    last=gray(0)
    for i in range(1,frames):
        f=gray(i)
        diffs.append(round(sum(abs(a-b) for a,b in zip(f,last))/len(f),4))
        last=f
    del data
    ev=spikes(diffs,dur,10)
    changes=ev.pop("_events",[])
    internal=[t for t in changes if all(abs(t-c)>.21 for c in cuts)]
    absolute=lambda t:round(start+t,4)
    visual.update(ev)
    visual.update(mean_change=round(statistics.mean(diffs[1:]),3),
                  near_static_pct=round(100*sum(x<1.5 for x in diffs[1:])/(frames-1),1),
                  event_seconds=list(map(absolute,changes)),within_shot_seconds=list(map(absolute,internal)))
    # Periodic full-size stills plus burst samples near cuts / internal changes.
    samples={}
    for i,t in enumerate(sampling(shots,dur,sorted(set(internal+cuts)))):
        name="frame_%02d.jpg"%(i+1)
        run(ff(t,min(dur-t,2))+video+["-frames:v","1","-vf",
            "scale=864:864:force_original_aspect_ratio=decrease","-q:v","3",out/name],60)
        if (out/name).is_file() and (out/name).stat().st_size:
            samples[name]=absolute(t)
    if len(samples)<2: raise ValueError("未能解码多个时间点，请检查视频。")
    try:
        shape="180:240" if v["height"]>v["width"] else "240:160"
        run(ff(0,min(3,dur))+video+["-vf",f"fps=10,scale={shape}:force_original_aspect_ratio=decrease,pad={shape}:(ow-iw)/2:(oh-ih)/2,tile=5x6:padding=3:margin=3:color=gray",
            "-frames:v","1","-q:v","3",out/"opening.jpg"])
        visual["opening_frames"]=min(30,frames) if (out/"opening.jpg").is_file() else 0
    except (OSError,ValueError,subprocess.SubprocessError):
        visual["opening_frames"]=0
    audio={"status":"no_audio"}
    if any(s.get("codec_type")=="audio" for s in streams):
        try:
            a=run(ff(0,dur,"info")+["-map","0:a:0","-vn","-ac","1","-ar","16000","-af",
                "silencedetect=noise=-35dB:d=0.35,ebur128=framelog=verbose","-c:a","flac",out/"audio.flac"],300)
            log=a.stderr.decode(errors="replace")
            levels=re.findall(r"I:\s*(-?\d+(?:\.\d+)?) LUFS",log)
            pauses=[float(d) for d in re.findall(r"silence_duration:\s*([0-9.eE+-]+)",log)]
            if (out/"audio.flac").stat().st_size<100: raise ValueError("空音轨")
            audio=dict(status="extracted",integrated_lufs=float(levels[-1]) if levels else None,
                       quiet_seconds=round(sum(pauses),2),quiet_count=len(pauses),transcribed=False)
            try:
                audio.update(sound_changes(ff(0,dur),dur,cuts,start))
            except (OSError,ValueError,subprocess.SubprocessError):
                pass
        except (OSError,ValueError,subprocess.SubprocessError):
            audio={"status":"extraction_failed"}
    for x in stats["longest_shots"]: x["start"]=absolute(x["start"])
    rows=[]
    for i,(a,b) in enumerate(shots):
        rows.append({"shotNo":i+1,"start":absolute(a),"end":absolute(b),"duration":round(b-a,4),
                     "frames":[k for k,t in samples.items() if absolute(a)<=t<absolute(b)]})
    return dict(version=VERSION,total_seconds=total,start=start,end=absolute(dur),duration=dur,
        dimensions=[v["width"],v["height"]],codec=v["codec_name"],threshold=threshold,
        cuts=list(map(absolute,cuts)),stats=stats,shots=rows,visual=visual,audio=audio,sample_seconds=samples)



# Agent annotations follow Video Deconstruct's shot schema and Copy Style's style card.
FIELDS={"deconstruct":{"summary":"一句话","videoType":"片型","tone":"全片定调","timeline":"镜头衔接与叙事结构",
        "style":"光影与材质","audio":"听感与口播","rhythm":"节奏曲线","shots":"逐镜记录"},
        "card":{"look":"视觉基调","type":"文字与字体","layout":"构图与留白","motion":"进出场动效",
                "camera":"镜头运动","pace":"节奏处理","signature":"标志手法","avoid":"避免项","limits":"证据局限",
                "guide":"原创制作建议","prompt":"生成提示词"}}
def blank():
    return {k:{f:[] if f in ("signature","shots") else "" for f in fields} for k,fields in FIELDS.items()}

def validate(notes,r):
    if not isinstance(notes,dict) or set(notes)!=set(FIELDS):
        raise ValueError("请保留 notes.json 中的两个分组。")
    def string(x):
        return isinstance(x,str) and len(x)<=5000
    for group,fields in FIELDS.items():
        obj=notes[group]
        if not isinstance(obj,dict) or set(obj)!=set(fields): raise ValueError("字段与 notes.json 不一致。")
        for k,v in obj.items():
            if k=="signature":
                if not isinstance(v,list) or len(v)>3 or not all(map(string,v)): raise ValueError("最多三条标志手法。")
            elif k=="shots":
                if not isinstance(v,list): raise ValueError("shots 必须为列表。")
                for x in v:
                    if not isinstance(x,dict) or type(x.get("shotNo"))!=int or not 1<=x["shotNo"]<=len(r["shots"]):
                        raise ValueError("镜号不在范围内。")
                    row=r["shots"][x["shotNo"]-1]
                    if x.get("at") not in [r["sample_seconds"][f] for f in row["frames"]]:
                        raise ValueError("请使用该镜已记录的抽样时间。")
                    if not all(f in ("shotNo","at") or (f in ("content","purpose","camera","lighting","transition","tempo") and string(y)) for f,y in x.items()):
                        raise ValueError("逐镜注释字段错误。")
            elif not string(v):
                raise ValueError("注释必须是简短文本。")

def render(r,notes):
    s,v,a=r["stats"],r["visual"],r["audio"]
    colors=" · ".join(f"{x['hex']} ({x['share_pct']}%)" for x in v["palette"])
    lines=[f"# {r['name']} · {r['id']}",f"{r['platform']}  |  {r['start']}–{r['end']} s / 全长 {r['total_seconds']:.2f} s  |  {len(r['sample_seconds'])} 张样帧",
        "## 画面与剪辑测量",f"- 主色及抽样占比　{colors}",
        f"- 亮度 {v['luma_pct']}% · 饱和度 {v['saturation_pct']}% · 低变化采样 {v['near_static_pct']}%",
        f"- 候选镜头 {s['shots']} 个 · 每分钟切镜 {s['cuts_per_min']} 次 · 镜长均值 {s['shot_len_mean']} s · 中位数 {s['shot_len_median']} s",
        f"- 候选切点阈值 {r['threshold']} · 低于 1 秒的镜头 {s['under_1s_pct']}% · 最长镜头 {s['longest_shots'][0]['len']} s",
        f"- 10 Hz 画面变化峰 {len(v['event_seconds'])} 个，排除切点附近后剩余 {len(v['within_shot_seconds'])} 个。闪光和主体运动也能产生峰值。"]
    if s["review_boundaries"]: lines.append("- 镜头较少或长镜头占比高，需优先核对镜头内部运动。")
    if a["status"]=="extracted":
        lines.append(f"- 综合响度 {a['integrated_lufs'] if a['integrated_lufs'] is not None else '未知'} LUFS · 低于 −35 dB 且持续至少 0.35 秒的片段共 {a['quiet_seconds']} s。")
        if "rise_count" in a:
            lines.append(f"- 检出 {a['rise_count']} 次音量突增，其中有 {len(a['cuts_near_rise'])} 个候选切点靠近音量突增（±0.12 秒）。声音来源需听音核实。")
    else:
        lines.append("- "+("无音轨。" if a["status"]=="no_audio" else "音轨提取失败。"))
    if not any(any(o.values()) for o in notes.values()):
        lines.append("尚未写入 Muse 的视听观察。以下时间轴仅为自动检测结果。")
    for k,fields in FIELDS.items():
        group=[]
        for f,label in fields.items():
            item=notes[k][f]
            if not item or f=="shots": continue
            if isinstance(item,list): item=" / ".join(item)
            group.append(f"**{label}**　{item}")
        if group: lines.extend(["## "+("导演拆解" if k=="deconstruct" else "风格与创作"),*group])
    lines.append("## 候选镜头时间轴")
    table=["| 镜号 | 起止秒 | 时长 | 抽样秒 |","| --- | --- | --- | --- |"]
    for x in r["shots"]:
        times=", ".join(str(r["sample_seconds"][p]) for p in x["frames"]) or "无"
        table.append(f"| {x['shotNo']} | {x['start']}–{x['end']} | {x['duration']} | {times} |")
    lines.append("\n".join(table))
    for x in notes["deconstruct"]["shots"]:
        lines.append("镜 %d · %s s　"%(x['shotNo'],x['at'])+" / ".join(str(m) for k,m in x.items() if k not in ("shotNo","at") and m))
    return "\n\n".join(lines)+"\n"

def save(folder,r,notes):
    validate(notes,r)
    write(folder/"notes.json",dump(notes))
    write(folder/"style-card.md",render(r,notes))

def directory(key):
    if not re.fullmatch(r"[VT][0-9a-f]{12}",key): raise ValueError("请使用 list 返回的编号。")
    p=ROOT/key
    if p.is_symlink() or not (p/"report.json").is_file(): raise ValueError("找不到档案。")
    return p

def load_item(key):
    p=directory(key)
    return read(p/"report.json"),read(p/"notes.json")

def analyze(value,name="",allow=False,start=0.,length=600.,threshold=.2,temporary=False,process=None):
    kind=route(value,allow)
    media_tools()
    if "://" in name or len(name)>100 or any(ord(c)<32 for c in name): raise ValueError("标题请使用不含网址的短文本。")
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    key=("T" if temporary else "V")+os.urandom(6).hex()
    dest=ROOT/key
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        tmp=Path(tmp)
        d=tmp/"result"
        ev=d/"evidence"
        ev.mkdir(parents=True)
        p=obtain(value,kind,tmp)
        r=detect(p,start,length,threshold,ev,full_clip=process is not None)
        r.update(id=key,platform=kind,name=name or kind+" "+key[-5:],created=datetime.datetime.now(datetime.timezone.utc).isoformat())
        write(d/"report.json",dump(r))
        if process is not None:
            process(p,d,r)
            write(d/"report.json",dump(r))
        save(d,r,blank())
        d.rename(dest)
    return dict(id=key,folder=str(dest),evidence=str(dest/"evidence"),duration=r["duration"],total=r["total_seconds"],
                shots=r["stats"]["shots"],images=len(r["sample_seconds"]),audio=r["audio"]["status"],scope="temporary" if temporary else "library")

def compact(key):
    r,n=load_item(key)
    s,v=r["stats"],r["visual"]
    return dict(id=key,name=r["name"],seconds=r["duration"],threshold=r["threshold"],shots=s["shots"],
        cuts_per_min=s["cuts_per_min"],median_seconds=s["shot_len_median"],changes_per_min=v.get("events_per_min",0),
        luma_pct=v["luma_pct"],saturation_pct=v["saturation_pct"],main_color=v["palette"][0]["hex"],
        low_change_pct=v["near_static_pct"],lufs=r["audio"].get("integrated_lufs"),
        style=n["card"],structure=n["deconstruct"]["timeline"],rhythm=n["deconstruct"]["rhythm"])

def compare(keys):
    if len(set(keys))<2: raise ValueError("至少需要两个不同档案。")
    rows=[compact(k) for k in dict.fromkeys(keys)]
    overview={}
    for k in ("cuts_per_min","median_seconds","changes_per_min","luma_pct","saturation_pct","low_change_pct","lufs"):
        vals=[x[k] for x in rows if x[k] is not None]
        if vals: overview[k]=dict(min=min(vals),median=round(statistics.median(vals),2),max=max(vals),n=len(vals))
    return {"references":rows,"summary":overview,"check_thresholds":len(set(x["threshold"] for x in rows))>1}

def brief(look,edit,story,seconds):
    if not 1<=seconds<=3600: raise ValueError("成片时长 1–3600 秒。")
    a,an=load_item(look)
    b,bn=load_item(edit)
    c,cn=load_item(story)
    # Resample measured shot lengths, preserving order and overall density for the requested duration.
    shots=b["shots"]
    n=max(1,round((len(shots)-1)*seconds/b["duration"])+1)
    if n>500: raise ValueError("镜头过多，请按段规划。")
    weights=[shots[int((i+.5)*len(shots)/n)]["duration"] for i in range(n)]
    edges=[round(seconds*sum(weights[:i])/sum(weights),3) for i in range(n+1)]
    return dict(duration=seconds,look={"id":look,"colors":a["visual"]["palette"],"notes":an["card"]},
        edit={"id":edit,"rhythm":bn["deconstruct"]["rhythm"],"pace":bn["card"]["pace"],
              "suggested_cut_seconds":edges[1:-1],"approx_shots":n},
        story={"id":story,"structure":cn["deconstruct"]["timeline"],"summary":cn["deconstruct"]["summary"]},
        instruction="按新主题写原创逐镜方案。空白观察项表示没有证据。建议切点只按实测镜长估算。")



def check():
    media_tools()
    with tempfile.TemporaryDirectory() as t:
        d=Path(t)
        clip=d/"offline.mp4"
        run(["ffmpeg","-nostdin","-v","error","-f","lavfi","-i",
            "color=black:s=160x120:r=10:d=1[a];color=white:s=160x120:r=10:d=1[b];color=black:s=160x120:r=10:d=1[c];[a][b][c]concat=n=3:v=1:a=0",
            "-f","lavfi","-i","sine=frequency=440:duration=3","-c:v","mpeg4","-c:a","aac","-t","3",clip])
        r=detect(clip,0,600,.2,d)
        if r["cuts"]!=[1.,2.] or len(r["sample_seconds"])<10 or r["audio"]["status"]!="extracted" or len(r["visual"]["palette"])<2:
            raise ValueError("自检未通过，切点 "+str(r["cuts"])+"，抽帧 "+str(len(r["sample_seconds"]))+"，音频 "+r["audio"]["status"])
        try:
            route("https://weixin.qq.com/sph/OfflineTest")
        except ValueError as err:
            if "--allow-mto" not in str(err): raise
        else:
            raise ValueError("微信授权检查失败。")
        version=yt_version()
        return dict(media_schema=VERSION,python=sys.version.split()[0],ffmpeg="ok",offline_test="passed",
            cuts=r["cuts"],frames=len(r["sample_seconds"]),audio=r["audio"]["status"],wechat_consent_guard="passed",
            yt_dlp=version or "missing",js_runtime=shutil.which("deno") or shutil.which("node") or "not found",
            online_verified=False)

def cli():
    p=argparse.ArgumentParser(description="Muse 通用视频分析工具 "+VERSION)
    sub=p.add_subparsers(dest="cmd",required=True)
    for k in ("check","list","setup-yt"): sub.add_parser(k)
    ana=sub.add_parser("analyze")
    ana.add_argument("input")
    ana.add_argument("--name",default="")
    ana.add_argument("--start",type=float,default=0.)
    ana.add_argument("--seconds",type=float,default=600.)
    ana.add_argument("--threshold",type=float,default=.20)
    ana.add_argument("--allow-mto",action="store_true",help="同意将本条公开微信链接交给 v.mtotech.com")
    ana.add_argument("--temporary",action="store_true")
    for k in ("show","clean","annotate"):
        item=sub.add_parser(k)
        item.add_argument("id")
        if k=="annotate": item.add_argument("notes")
    sub.add_parser("compare").add_argument("ids",nargs="+")
    b=sub.add_parser("brief")
    for n in ["look","edit","story"]: b.add_argument("--"+n,required=True)
    b.add_argument("--duration",type=float,default=30.)
    a=p.parse_args()
    if a.cmd=="check": output=check()
    elif a.cmd=="setup-yt": output={"yt_dlp":setup_yt()}
    elif a.cmd=="analyze": output=analyze(a.input,a.name,a.allow_mto,a.start,a.seconds,a.threshold,a.temporary)
    elif a.cmd=="list":
        output=[]
        for d in ROOT.glob("V????????????"):
            if (d/"report.json").is_file() and not d.is_symlink():
                r=read(d/"report.json")
                output.append({k:r[k] for k in ("id","created","name","platform","duration")})
        output.sort(key=lambda x:x["created"])
    elif a.cmd=="show":
        pth=directory(a.id)
        print((pth/"style-card.md").read_text(encoding="utf-8"))
        return 0
    elif a.cmd=="clean":
        d=directory(a.id)
        if ROOT.is_symlink() or (d/"evidence").is_symlink() or read(d/"report.json")["id"]!=a.id:
            raise ValueError("拒绝清理非工具生成的路径。")
        target=d if a.id.startswith("T") else d/"evidence"
        if target.exists(): shutil.rmtree(target)
        output={"cleaned":a.id,"archive_retained":a.id.startswith("V")}
    elif a.cmd=="annotate":
        d=directory(a.id)
        save(d,read(d/"report.json"),read(Path(a.notes)))
        output={"style_card":str(d/"style-card.md")}
    elif a.cmd=="compare": output=compare(a.ids)
    elif a.cmd=="brief": output=brief(a.look,a.edit,a.story,a.duration)
    print(dump(output))
    return 0

if __name__=="__main__":
    try:
        raise SystemExit(cli())
    except HTTPError as e:
        raise SystemExit("微信解析服务 HTTP "+str(e.code))
    except subprocess.TimeoutExpired:
        raise SystemExit("步骤超时，请检查网络或缩短片段。")
    except (OSError,KeyError,ValueError,TypeError,AttributeError,subprocess.SubprocessError) as e:
        raise SystemExit(str(e) if type(e) is ValueError else "读取、依赖或文件格式错误："+type(e).__name__)
