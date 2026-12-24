"""ffmpeg helpers for the archive: probe, thumbnails, cutting clips and shrinking them under discord's limit."""

import json
import os
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..downloader import ffmpeg_path, ffprobe_path

# keep ffmpeg from flashing a console window when the app runs under pythonw
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif")
_MP4_BOXES = (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"pnot", b"styp", b"uuid")


def available() -> bool:
    return bool(ffmpeg_path() and ffprobe_path())


def _run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", creationflags=_NO_WINDOW, **kw)


def is_complete(path: Path) -> bool:
    """False for an mp4 that's still being rendered or downloaded. an mp4 is a row of boxes, and a
    finished one has its index (moov) and all of its frames (mdat). needs no ffmpeg."""
    size = os.path.getsize(path)
    if Path(path).suffix.lower() != ".mp4":
        return size > 0
    moov = False
    with open(path, "rb") as f:
        pos = 0
        while pos + 8 <= size:
            f.seek(pos)
            n, kind = struct.unpack(">I4s", f.read(8))
            if pos == 0 and kind not in _MP4_BOXES:
                return True  # another format named .mp4: can't tell, and make_compatible converts it
            if kind == b"moof":
                return moov  # fragmented (obs): plays up to wherever it stops
            if n == 1:  # 64-bit size
                n = int.from_bytes(f.read(8), "big")
            elif n == 0:  # runs to the end of the file
                n = size - pos
            if n < 8:
                break
            if pos + n > size and kind in (b"moov", b"mdat"):
                return False
            moov = moov or kind == b"moov"
            pos += n
    return moov


@dataclass
class ProbeInfo:
    duration: float
    width: int
    height: int
    vcodec: str | None
    acodec: str | None


def probe(path: Path) -> ProbeInfo:
    out = _run([ffprobe_path(), "-v", "error", "-show_entries",
                "format=duration:stream=codec_type,codec_name,width,height", "-of", "json", path]).stdout
    data = json.loads(out)
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    return ProbeInfo(
        duration=float(data.get("format", {}).get("duration") or 0),
        width=int(v.get("width") or 0),
        height=int(v.get("height") or 0),
        vcodec=v.get("codec_name"),
        acodec=a.get("codec_name"),
    )


def thumbnail(src: Path, dest: Path, width: int = 320) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part.jpg")
    base = [ffmpeg_path(), "-y", "-loglevel", "error"]
    tail = ["-i", src, "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", tmp]
    if Path(src).suffix.lower() not in IMAGE_SUFFIXES:  # a still has no 1s mark to seek to
        try:
            _run(base + ["-ss", "1"] + tail)
        except subprocess.CalledProcessError:
            pass
    if not tmp.exists() or tmp.stat().st_size == 0:  # clip shorter than 1s: seek lands past the end
        _run(base + tail)
    os.replace(tmp, dest)


@dataclass
class ShrinkResult:
    path: Path
    size: int
    low_quality: bool


def _even(n: float) -> int:
    return max(2, int(n) // 2 * 2)


def shrink(src: Path, dest: Path, limit_bytes: int) -> ShrinkResult:
    info = probe(src)
    duration = max(info.duration, 0.5)
    total_kbps = limit_bytes * 0.95 * 8 / duration / 1000
    has_audio = info.acodec is not None
    audio_kbps = (128 if total_kbps >= 640 else max(24, total_kbps * 0.2)) if has_audio else 0
    video_kbps = max(total_kbps - audio_kbps, 20)
    low_quality = video_kbps < 300

    vf = []
    short = min(info.width, info.height)
    if video_kbps < 1500 and short > 720:
        f = 720 / short
        vf = ["-vf", f"scale={_even(info.width * f)}:{_even(info.height * f)}"]

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part.mp4")
    size = 0
    try:
        for _ in range(3):  # first try + 2 retries at 85% bitrate
            v = int(video_kbps)
            cmd = [ffmpeg_path(), "-y", "-loglevel", "error", "-i", src, "-map", "0:v:0", "-map", "0:a:0?", *vf,
                   "-c:v", "libx264", "-preset", "medium", "-b:v", f"{v}k", "-maxrate", f"{v}k",
                   "-bufsize", f"{2 * v}k", "-pix_fmt", "yuv420p"]
            cmd += ["-c:a", "aac", "-b:a", f"{int(audio_kbps)}k"] if has_audio else ["-an"]
            _run(cmd + ["-movflags", "+faststart", tmp])
            size = tmp.stat().st_size
            if size <= limit_bytes:
                break
            video_kbps *= 0.85
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()
    return ShrinkResult(dest, size, low_quality)


# ---------- editor ----------

STRIP_FRAMES = 60


def filmstrip(src: Path, dest: Path, duration: float) -> None:
    """STRIP_FRAMES evenly spaced frames side by side in one jpg, for the editor's timeline."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part.jpg")
    # a long video has plenty of keyframes, and decoding only those takes a second instead of a minute
    fast = ["-skip_frame", "nokey"] if duration > 60 else []
    vf = f"fps={STRIP_FRAMES / max(duration, 0.1):.6f},scale=-2:96,tile={STRIP_FRAMES}x1"
    try:
        _run([ffmpeg_path(), "-y", "-loglevel", "error", *fast, "-i", src, "-an", "-vf", vf,
              "-frames:v", "1", "-q:v", "5", tmp])
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def discord_quality(duration: float, limit_bytes: int) -> str:
    """how a clip this long looks once it's under the limit: "good", "720p" or "rough" (see shrink)."""
    kbps = limit_bytes * 0.95 * 8 / max(duration, 0.5) / 1000
    video = kbps - (128 if kbps >= 640 else max(24, kbps * 0.2))
    return "good" if video >= 1500 else "720p" if video >= 300 else "rough"


class Cancelled(Exception):
    pass


def cut(src: Path, dest: Path, pieces: list[tuple[float, float]], sound: bool = True,
        progress: Callable[[float], None] | None = None, cancelled: Callable[[], bool] = lambda: False) -> None:
    """joins the (start, end) pieces of src, in order, into one h264/aac mp4. re-encodes, so cuts land
    on the exact frame and not on the nearest keyframe."""
    has_audio = sound and probe(src).acodec is not None
    cmd = [ffmpeg_path(), "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
    graph, joined = [], ""
    for i, (start, end) in enumerate(pieces):
        cmd += ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", src]
        graph.append(f"[{i}:v:0]setpts=PTS-STARTPTS,scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1[v{i}]")
        joined += f"[v{i}]"
        if has_audio:
            graph.append(f"[{i}:a:0]asetpts=PTS-STARTPTS[a{i}]")
            joined += f"[a{i}]"
    graph.append(f"{joined}concat=n={len(pieces)}:v=1:a={int(has_audio)}[v]" + ("[a]" if has_audio else ""))
    cmd += ["-filter_complex", ";".join(graph), "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "18", "-profile:v", "high", "-pix_fmt", "yuv420p"]
    if has_audio:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k"]
    cmd += ["-movflags", "+faststart", dest]

    total = sum(end - start for start, end in pieces)
    said = []
    with subprocess.Popen([str(c) for c in cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                          creationflags=_NO_WINDOW) as proc:
        for line in proc.stdout:
            if cancelled():
                proc.kill()
                break
            key, eq, value = line.strip().partition("=")
            if key == "out_time_us" and value.isdigit():
                if progress:
                    progress(min(1.0, int(value) / 1e6 / total))
            elif not eq or " " in key:  # an error message, not a progress field
                said.append(line.strip())
    if cancelled():
        raise Cancelled()
    if proc.returncode:
        raise RuntimeError("ffmpeg couldn't make the clip: " + (" ".join(said[-3:]) or f"error {proc.returncode}"))
