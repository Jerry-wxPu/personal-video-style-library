"""Create an offline fixture. Three two-second shots, tone bursts every 0.5 s."""
import argparse
import shutil
import subprocess
from pathlib import Path


def make_sample(destination):
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(f"Choose an unused file: {destination.name}")
    if not shutil.which("ffmpeg"):
        raise SystemExit("Missing ffmpeg on PATH")
    destination.parent.mkdir(exist_ok=True, parents=True)
    colors = ["0x163859", "0xF3DC85", "0x931F39"]
    filters = [
        f"color=c={color}:size=360x640:rate=25:duration=2[v{i}]"
        for i, color in enumerate(colors)
    ]
    filters.append("[v0][v1][v2]concat=n=3:v=1:a=0")
    subprocess.run([
        "ffmpeg", "-nostdin", "-n", "-v", "error",
        "-f", "lavfi", "-i", ";".join(filters),
        "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=16000:duration=6",
        "-af", "volume='if(lt(mod(t,0.5),0.13),0.7,0)':eval=frame",
        "-c:v", "mpeg4", "-q:v", "3", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-t", "6", str(destination)
    ], check=True)
    print(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", help="New .mp4 file outside the personal library")
    make_sample(parser.parse_args().output)
