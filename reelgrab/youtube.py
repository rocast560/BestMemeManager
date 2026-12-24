"""youtube downloads for the archive app, done by yt-dlp.

youtube has h.264 up to 1080p for nearly everything, so that's what gets picked: it plays on phones
and in the editor without converting. yt-dlp needs a javascript runtime (node or deno) to get past
youtube's url scrambling.
"""

import os
import re
import tempfile
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

from .downloader import ffmpeg_path, make_compatible
from .extractor import ExtractionError

_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_CLOCK = re.compile(r"^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?$")
UPDATE_HINT = ("If every YouTube link fails, YouTube probably changed something. Update yt-dlp: "
               r".venv\Scripts\python -m pip install -U yt-dlp[default]")


class Cancelled(Exception):
    pass


def _parse(url: str):
    url = url.strip()
    return urlparse(url if "://" in url else "https://" + url)


def is_youtube_url(url: str) -> bool:
    try:
        host = (_parse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in ("youtu.be", "youtube.com", "youtube-nocookie.com") or \
        host.endswith((".youtube.com", ".youtube-nocookie.com"))


def start_time(url: str) -> float:
    """the seconds in a "copy video URL at current time" link (?t=79, ?t=1m19s), else 0."""
    q = parse_qs(_parse(url).query)
    m = _CLOCK.match((q.get("t") or q.get("start") or [""])[0])
    if not m:
        return 0.0
    h, mins, s = (int(x or 0) for x in m.groups())
    return float(h * 3600 + mins * 60 + s)


def file_name(title: str) -> str:
    """a readable windows file name; it's also what the tile shows."""
    name = re.sub(r"\s+", " ", _BAD.sub(" - ", title))
    name = re.sub(r"(?: -)+ ", " - ", name).strip(" .-")
    return name[:90].strip(" .-") or "youtube video"


def _options(folder: str, hook) -> dict:
    class Quiet:  # pythonw has no console to print to; errors arrive as exceptions
        def debug(self, msg): pass
        info = warning = error = debug

    return {
        "format": "bv*+ba/b",
        # h.264 first, then the best up to 1080p ("res" is the short side, so shorts get 1080 too)
        "format_sort": ["vcodec:h264", "res:1080", "acodec:aac", "proto"],
        "merge_output_format": "mp4",
        "outtmpl": os.path.join(folder, "video.%(ext)s"),
        "ffmpeg_location": os.path.dirname(ffmpeg_path()),
        "js_runtimes": {"deno": {}, "node": {}},
        "noplaylist": True,
        "updatetime": False,
        "quiet": True,
        "noprogress": True,
        "logger": Quiet(),
        "progress_hooks": [hook],
    }


def download(url: str, out_dir: str, work_dir: str, progress: Callable[[int, int | None], None] | None = None,
             cancelled: Callable[[], bool] = lambda: False) -> str:
    """saves the video as "<title>.mp4" in out_dir and returns its path. it's built in work_dir (same
    drive, out of the library's sight) and only moved over once it's whole."""
    from .archive.library import unique_path
    if not ffmpeg_path():
        raise ExtractionError("YouTube downloads need ffmpeg. Install it (winget install Gyan.FFmpeg) and restart.")
    try:
        import yt_dlp
    except ImportError as e:
        raise ExtractionError("YouTube downloads need yt-dlp. Close the app and run start-archive.bat, "
                              "which installs it.") from e

    total = 0
    sizes: dict[str, int] = {}  # video and audio come as separate files; add them up

    def hook(d: dict) -> None:
        if cancelled():
            raise yt_dlp.utils.DownloadCancelled()
        sizes[d.get("filename") or ""] = d.get("downloaded_bytes") or 0
        if progress:
            progress(sum(sizes.values()), total or None)

    with tempfile.TemporaryDirectory(dir=work_dir, prefix="yt-", ignore_cleanup_errors=True) as tmp:
        try:
            with yt_dlp.YoutubeDL(_options(tmp, hook)) as ydl:
                info = ydl.extract_info(url.strip(), download=False)
                if info.get("_type") == "playlist":
                    raise ExtractionError("That's a playlist or channel link. Paste the link of one video.")
                if info.get("live_status") in ("is_live", "is_upcoming"):
                    raise ExtractionError("That's a live stream. It can be downloaded once it has ended.")
                parts = info.get("requested_formats") or [info]
                total = sum(f.get("filesize") or f.get("filesize_approx") or 0 for f in parts)
                info = ydl.process_ie_result(info, download=True)
        except yt_dlp.utils.DownloadCancelled as e:
            raise Cancelled() from e
        except yt_dlp.utils.YoutubeDLError as e:
            msg = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*[\w-]+:\s*)?", "", _ANSI.sub("", str(e)))
            raise ExtractionError(f"YouTube: {msg}\n{UPDATE_HINT}") from e
        if cancelled():
            raise Cancelled()
        done = info["requested_downloads"][0]["filepath"]
        make_compatible(done)
        os.makedirs(out_dir, exist_ok=True)
        out = unique_path(Path(out_dir) / f"{file_name(info.get('title') or '')}.mp4")
        os.replace(done, out)
    return str(out)
