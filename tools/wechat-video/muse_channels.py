"""Single public WeChat Channels link or local MP4. No cookies. No link sharing by default."""
import argparse, json, re, shutil, subprocess, tempfile
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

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

def extract(src,out):
    opts = ["-v","error","-protocol_whitelist","file","-f","mov","-i",str(src.resolve())]
    def run(args):
        return subprocess.run(args, capture_output=True, check=True, timeout=150).stdout
    info = json.loads(run(["ffprobe",*opts,"-show_streams","-show_format","-of","json"]))
    streams = info["streams"]
    v = next((s for s in streams if s["codec_type"]=="video" and not s.get("disposition",{}).get("attached_pic")),None)
    if not v:
        raise ValueError("没有可用的视频轨。")
    seconds = float(v.get("duration") or info["format"]["duration"])
    if not 0 < seconds <= 7200:
        raise ValueError("时长不明或超出两小时。")
    frames = {}
    for i in range(12):
        t = round(seconds*(i+0.5)/12,3)
        name = "frame_%02d.jpg" % (i+1)
        run(["ffmpeg","-nostdin","-ss",str(t),*opts,"-map","0:"+str(v["index"]),"-frames:v","1",
             "-vf","scale=768:768:force_original_aspect_ratio=decrease","-q:v","3",str(out/name)])
        if (out/name).is_file():
            frames[name] = t
    if len(frames)<3:
        raise ValueError("有效画面不足，不能确认视频内容。")
    audio = None
    if any(s["codec_type"]=="audio" for s in streams):
        try:
            run(["ffmpeg","-nostdin",*opts,"-map","0:a:0","-vn","-ac","1","-ar","16000","-t","7200",str(out/"speech.flac")])
            audio = "speech.flac"
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired):
            audio = "提取失败"
    report = dict(duration_seconds=seconds,video_codec=v["codec_name"],width=v["width"],height=v["height"],
                  sample_seconds=frames,audio=audio)
    (out/"index.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    return report

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", help="local MP4 or one public WeChat /sph/ URL")
    p.add_argument("--allow-mto",action="store_true",help="send this public URL to v.mtotech.com for resolution via Yuanbao")
    args = p.parse_args()
    remote = "://" in args.input
    if remote and not args.allow_mto:
        p.error("未向第三方发送链接。仅在用户同意将本条公开链接提交给 v.mtotech.com 后可加 --allow-mto。")
    if not all(shutil.which(cmd) for cmd in ("ffmpeg","ffprobe")):
        p.error("需要 ffmpeg 和 ffprobe。")
    out = Path(tempfile.mkdtemp(prefix="frames_",dir=".")).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        if remote:
            src = Path(tmp)/"clip.mp4"
            fetch(resolve(args.input),src)
        else:
            src = Path(args.input)
            if not src.is_file():
                p.error("找不到输入文件。")
        print(json.dumps({"folder":str(out),**extract(src,out)},ensure_ascii=False))

if __name__=="__main__":
    try:
        main()
    except HTTPError as e:
        raise SystemExit("解析服务返回 HTTP %s" % e.code)
    except (ValueError,OSError,KeyError,subprocess.SubprocessError) as e:
        raise SystemExit(str(e) if type(e) is ValueError else "获取或处理失败：" + type(e).__name__)
