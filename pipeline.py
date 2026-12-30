"""个人视频风格库 V2.2 • 统一命令行。"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

BASE = Path(__file__).resolve().parent / "tools" / "muse-video-v1"
sys.path.insert(0, str(BASE))
import av2
import frame_inventory
import library_v22 as library
import video


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def validate_input(args):
    platform = video.route(args.input, args.allow_mto)
    if args.allow_cloud and not args.public:
        raise ValueError("只有确认公开并且另获音频上传授权时才可使用云端转写。")
    if args.engine == "groq" and not args.allow_cloud:
        raise ValueError("Groq 需要本条音频的 --allow-cloud 授权。")
    if args.keep_frames and not args.archive:
        raise ValueError("--keep-frames 需要同时指定 --archive。")
    if args.allow_mto and platform != "wechat":
        raise ValueError("--allow-mto 只用于本条微信视频号短链接。")


def speech(args, folder, report):
    if report["audio"]["status"] != "extracted":
        return report["audio"]["status"]
    if args.engine == "off":
        return "off"
    cmd = [sys.executable, "-X", "utf8", BASE / "speech.py", folder / "evidence/audio.flac",
           "--report", folder / "report.json", "--out-dir", folder / "av2",
           "--language", args.language, "--engine", args.engine]
    if args.allow_cloud:
        cmd.append("--allow-cloud")
    if args.depth == "deep":
        cmd.append("--deep")
    if not (args.archive and args.public):
        cmd.append("--no-cache")
    result = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode:
        return "unavailable"
    return video.read(folder / "av2/transcript.json")["engine"]


def render(source, folder, report, refresh=False):
    av = folder / "av2"
    transcript = av / "transcript.json"
    skip = () if report["audio"]["status"] == "extracted" else ("audio", "beat")
    output = av2.run(
        str(source), str(av), depth=report["depth"], title=report["name"],
        transcript=str(transcript) if transcript.is_file() else {"segments": [], "words": []},
        report=str(folder / "report.json"), duration=report["duration"], skip=skip,
        extract_frames=report["depth"] == "deep" and not refresh, refresh=refresh)
    return output["stats"]


def update_index(key):
    if not key.startswith("V"):
        return
    library.migrate(only=key)
    con = library.db()
    try:
        library.build_html(con)
    finally:
        con.close()


def describe(key, stats):
    d = video.directory(key)
    r = video.read(d / "report.json")
    result = dict(id=key, folder=str(d), archived=key.startswith("V"), depth=r["depth"],
                  cuts=r["cuts"], audio=r["audio"]["status"], speech=r["speech_engine"],
                  report=str(d / "av2/av_analysis.md"), status=stats.get("report_status", "基础测量"),
                  failed_modules=[k for k, v in stats.items() if isinstance(v, dict) and not v.get("ok")])
    if r["depth"] == "deep":
        result["visual_semantics"] = str(d / "av2/visual_semantics.json")
        inventory = d / "av2/frame_inventory.json"
        result["frame_inventory"] = str(inventory)
        result["frame_problems"] = video.read(inventory)["verification"]["problems"]
    if (d / "keyframes/manifest.json").is_file():
        result["keyframes"] = str(d / "keyframes/manifest.json")
    emit(result)


def analyze(args):
    validate_input(args)
    stats = {}

    def process(source, folder, report):
        report.update(depth=args.depth, keep_frames=args.keep_frames)
        if args.depth == "deep":
            frame_inventory.make_evidence_sheet(folder, report)
        report["speech_engine"] = speech(args, folder, report)
        report["audio"]["transcribed"] = (folder / "av2/transcript.json").is_file()
        video.write(folder / "report.json", video.dump(report))
        stats.update(render(source, folder, report))

    result = video.analyze(args.input, name=args.title, allow=args.allow_mto,
                           temporary=not args.archive, process=process)
    key = result["id"]
    update_index(key)
    describe(key, stats)


def finish(key):
    d = video.directory(key)
    r = video.read(d / "report.json")
    if r.get("depth") != "deep":
        raise ValueError("finish 仅接收由本入口生成的 deep 档案。")
    sem = video.read(d / "av2/visual_semantics.json")
    if not sem.get("filled"):
        raise ValueError("请实际看图并填写 visual_semantics.json，当前为部分完成。")
    files = sem.get("viewed_image_files") or sem.get("viewed_frames") or []
    # The shared inventory checks file names and counts against generated evidence.
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        raise ValueError("请按 av2/ 的相对路径列出实际查看过的 JPG 文件。")
    stats = render("", d, r, refresh=True)
    update_index(key)
    describe(key, stats)


def clean(key):
    d = video.directory(key)
    r = video.read(d / "report.json")
    if video.ROOT.is_symlink() or r["id"] != key:
        raise ValueError("档案校验失败")
    if key.startswith("T"):
        shutil.rmtree(d)
    else:
        if r.get("keep_frames"):
            manifest = video.read(d / "keyframes/manifest.json")
            if not manifest["frames"] or not all((d / f["path"]).is_file() for f in manifest["frames"]):
                raise ValueError("请先核查关键帧清单，尚未清理。")
        if (d / "av2").is_symlink():
            raise ValueError("拒绝处理符号链接")
        for path in (d / "evidence", d / "av2/av_frames", d / "av2/contact_sheet.jpg", d / "av2/opening_sheet.jpg"):
            if path.is_symlink():
                raise ValueError("拒绝处理符号链接")
            if path.is_dir():
                shutil.rmtree(path)
            elif path.is_file():
                path.unlink()
    emit({"cleaned": key, "archive_retained": key.startswith("V")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="离线合成视频自检")
    a = sub.add_parser("analyze", help="一次获取媒体、提取证据并分析")
    a.add_argument("input")
    a.add_argument("--title", default="")
    a.add_argument("--depth", choices=("quick", "standard", "deep"), default="standard")
    a.add_argument("--engine", choices=("off", "local", "groq", "auto"), default="auto")
    a.add_argument("--language", choices=("auto", "zh", "en"), default="zh")
    a.add_argument("--public", action="store_true", help="已确认公开来源")
    a.add_argument("--allow-cloud", action="store_true", help="本次授权上传音频给 Groq")
    a.add_argument("--allow-mto", action="store_true", help="本条微信短链接已获单独解析授权")
    a.add_argument("--archive", action="store_true", help="建立持久 V 档案，默认建待清理的 T 临时档案")
    a.add_argument("--keep-frames", action="store_true", help="在持久档案中另存代表帧")
    sub.add_parser("finish", help="看图后本地重新生成 deep 报告").add_argument("id")
    sub.add_parser("clean", help="删除指定 T 临时档案，或清理 V 档案中的过程媒体").add_argument("id")
    sub.add_parser("library", help="检索、评分和多片归纳").add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.cmd == "check":
        import audio_classification
        import numpy
        import PIL
        result = video.check()
        result.update(version=library.VERSION, library_version=library.VERSION, numpy=numpy.__version__, pillow=PIL.__version__,
                      silero_loaded=audio_classification.vad_probs(numpy.zeros(1024, dtype=numpy.float32)) is not None)
        emit(result)
    elif args.cmd == "analyze":
        analyze(args)
    elif args.cmd == "finish":
        finish(args.id)
    elif args.cmd == "clean":
        clean(args.id)
    elif args.cmd == "library":
        cmd = [sys.executable, "-X", "utf8", BASE / "library_v22.py"]
        subprocess.run([*cmd, *args.args], check=True)
        if args.args and args.args[0] in ("migrate", "rate", "unrate"):
            subprocess.run([*cmd, "html"], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    if not sys.flags.utf8_mode:
        raise SystemExit(subprocess.call([sys.executable, "-X", "utf8", *sys.argv]))
    try:
        main()
    except ValueError as error:
        raise SystemExit(str(error))
    except (OSError, subprocess.SubprocessError) as error:
        raise SystemExit(f"操作失败，请检查输入、工具与访问权限（{type(error).__name__}）")
