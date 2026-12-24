"""youtube downloads and the clip editor. offline: yt-dlp itself is faked."""
import shutil
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

from reelgrab import youtube
from reelgrab.archive import media
from reelgrab.archive.paths import ArchivePaths

HAS_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
needs_ff = pytest.mark.skipif(not HAS_FF, reason="ffmpeg not installed")
MB = 1024 * 1024


def make_video(path: Path, seconds=6, audio=True, size="320x240") -> Path:
    """red for the first half, blue for the second, so a cut can be told apart by its colour."""
    path.parent.mkdir(parents=True, exist_ok=True)
    half = seconds / 2
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=red:s={size}:r=30:d={half}",
           "-f", "lavfi", "-i", f"color=blue:s={size}:r=30:d={half}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=d={seconds}"]
    cmd += ["-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]"]
    cmd += ["-map", "2:a", "-c:a", "aac"] if audio else []
    subprocess.run(cmd + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def color_at(path: Path, t: float) -> str:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                          "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    return "red" if raw[0] > raw[2] else "blue"


@pytest.fixture
def ap(tmp_path):
    p = ArchivePaths(tmp_path / "root")
    p.ensure()
    return p


@pytest.fixture
def ctx(qtbot, ap, monkeypatch):
    from reelgrab.archive.app import build
    make_video(ap.abs("YouTube/src.mp4"))
    c = build(ap, limit_bytes=10 * MB, process=False)
    c.copied = []
    monkeypatch.setattr("reelgrab.archive.ui.actions.copy_to_clipboard", c.copied.append)
    yield c
    c.shutdown()


# ---------- youtube ----------

@pytest.mark.parametrize("url,yes", [
    ("https://www.youtube.com/watch?v=BBFLfRRZQag", True), ("youtu.be/BBFLfRRZQag?t=5", True),
    ("https://m.youtube.com/shorts/abc", True), ("https://music.youtube.com/watch?v=x", True),
    ("https://notyoutube.com/watch?v=x", False), ("https://youtube.com.evil.net/x", False),
    ("https://www.tiktok.com/@a/video/1", False), ("DAbc123XyZ_", False), ("http://[bad", False)])
def test_is_youtube_url(url, yes):
    assert youtube.is_youtube_url(url) is yes


def test_start_time():
    base = "https://youtu.be/x"
    got = [youtube.start_time(base + q) for q in ("", "?t=79", "?t=79s", "?t=1m19s", "?t=1h0m2s", "?start=4", "?t=soon")]
    assert got == [0, 79, 79, 79, 3602, 4, 0]


def test_file_name():
    assert youtube.file_name("Kruger Takes Over | Elysium | Now Action") == "Kruger Takes Over - Elysium - Now Action"
    assert youtube.file_name('a/b: "c"?') == "a - b - c"
    assert youtube.file_name("???") == "youtube video" and len(youtube.file_name("x" * 300)) == 90


def fake_yt_dlp(monkeypatch, info: dict, error: str | None = None):
    mod = types.ModuleType("yt_dlp")
    mod.utils = types.SimpleNamespace(YoutubeDLError=type("YoutubeDLError", (Exception,), {}))
    mod.utils.DownloadCancelled = type("DownloadCancelled", (mod.utils.YoutubeDLError,), {})

    class YoutubeDL:
        def __init__(self, opts): self.opts = opts
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def extract_info(self, url, download):
            if error:
                raise mod.utils.YoutubeDLError(error)
            return dict(info)

        def process_ie_result(self, got, download):
            out = Path(self.opts["outtmpl"].replace("%(ext)s", "mp4"))
            for part, n in (("v", 80), ("a", 20)):
                self.opts["progress_hooks"][0]({"filename": part, "downloaded_bytes": n})
            out.write_bytes(b"video")
            return got | {"requested_downloads": [{"filepath": str(out)}]}
    mod.YoutubeDL = YoutubeDL
    monkeypatch.setitem(sys.modules, "yt_dlp", mod)
    monkeypatch.setattr(youtube, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(youtube, "make_compatible", lambda p: False)


INFO = {"title": "A | B", "requested_formats": [{"filesize": 80}, {"filesize_approx": 20}]}


def test_download_names_reports_and_never_overwrites(monkeypatch, ap):
    fake_yt_dlp(monkeypatch, INFO)
    seen = []
    out = ap.root / "YouTube"
    for want in ("A - B.mp4", "A - B (2).mp4"):
        got = youtube.download("https://youtu.be/x", str(out), str(ap.data), lambda d, t: seen.append((d, t)))
        assert Path(got) == out / want
    assert seen[:2] == [(80, 100), (100, 100)] and not list(ap.data.glob("yt-*"))


def test_download_cancel_leaves_nothing(monkeypatch, ap):
    fake_yt_dlp(monkeypatch, INFO)
    with pytest.raises(youtube.Cancelled):
        youtube.download("https://youtu.be/x", str(ap.root / "YouTube"), str(ap.data), cancelled=lambda: True)
    assert not list(ap.root.rglob("*.mp4")) and not list(ap.data.glob("yt-*"))


@pytest.mark.parametrize("info,error,says", [
    ({"live_status": "is_live"}, None, "live stream"), ({"_type": "playlist"}, None, "playlist"),
    ({}, "\x1b[0;31mERROR:\x1b[0m [youtube] BBFLfRRZQag: Video unavailable", "YouTube: Video unavailable")])
def test_download_errors_are_readable(monkeypatch, ap, info, error, says):
    fake_yt_dlp(monkeypatch, info, error)
    with pytest.raises(youtube.ExtractionError) as e:
        youtube.download("https://youtu.be/x", str(ap.root), str(ap.data))
    assert says in str(e.value).splitlines()[0]


def test_job_saves_to_youtube_folder_with_start_time(qtbot, ctx, monkeypatch):
    fake_yt_dlp(monkeypatch, INFO)
    monkeypatch.setattr(ctx.jobs, "process", lambda rels, **k: None)
    with qtbot.waitSignal(ctx.jobs.download_done, timeout=5000) as got:
        ctx.jobs.download("https://youtu.be/x?t=1m2s")
    assert got.args[1] == ["YouTube/A - B.mp4"] and ctx.jobs.start_at["YouTube/A - B.mp4"] == 62


# ---------- cutting ----------

@needs_ff
def test_cut_joins_pieces_in_order_on_exact_frames(tmp_path):
    src, out, pct = make_video(tmp_path / "s.mp4"), tmp_path / "o.mp4", []
    media.cut(src, out, [(3.5, 4.5), (0.5, 2.0)], progress=pct.append)
    info = media.probe(out)
    assert abs(info.duration - 2.5) < 0.15 and (info.vcodec, info.acodec) == ("h264", "aac")
    assert [color_at(out, t) for t in (0.1, 0.9, 1.1, 2.3)] == ["blue", "blue", "red", "red"]
    assert pct and pct[-1] <= 1.0


@needs_ff
@pytest.mark.parametrize("has,want", [(False, True), (True, False)])
def test_cut_without_sound(tmp_path, has, want):
    out = tmp_path / "o.mp4"
    media.cut(make_video(tmp_path / "s.mp4", audio=has), out, [(0, 1), (2, 3)], sound=want)
    assert media.probe(out).acodec is None and abs(media.probe(out).duration - 2) < 0.15


@needs_ff
def test_cut_reports_ffmpeg_errors(tmp_path):
    src = make_video(tmp_path / "s.mp4")
    with pytest.raises(RuntimeError, match="couldn't make the clip"):
        media.cut(src, tmp_path / "no such folder" / "o.mp4", [(0, 1)])


@needs_ff
def test_filmstrip_shows_the_video_in_order(qapp, tmp_path):
    from PySide6.QtGui import QImage
    strip = tmp_path / "x.strip.jpg"
    media.filmstrip(make_video(tmp_path / "s.mp4"), strip, 6)
    img = QImage(str(strip))
    assert img.width() == 128 * media.STRIP_FRAMES and img.height() == 96
    left, right = img.pixelColor(img.width() // 4, 48), img.pixelColor(img.width() * 3 // 4, 48)
    assert left.red() > 200 and right.blue() > 200


def test_discord_quality():
    assert [media.discord_quality(s, 10 * MB) for s in (10, 45, 120, 437)] == ["good", "good", "720p", "rough"]


@needs_ff
def test_long_videos_are_only_shrunk_when_asked(ctx, monkeypatch):
    shrunk = []
    monkeypatch.setattr("reelgrab.archive.jobs.LONG", 3.0)
    monkeypatch.setattr(ctx.sender, "needs_shrink", lambda rel: True)
    monkeypatch.setattr(ctx.sender, "prepare", shrunk.append)
    ctx.jobs._process_one("YouTube/src.mp4")
    assert shrunk == []
    ctx.jobs.wait_shrunk("YouTube/src.mp4", timeout=20)
    assert shrunk == ["YouTube/src.mp4"]


# ---------- timeline ----------

def test_times():
    from reelgrab.archive.ui.editor import fmt_time, parse_time
    assert [fmt_time(t) for t in (0, 59.96, 83.45, 3723.2)] == ["0:00.0", "1:00.0", "1:23.4", "1:02:03.2"]
    assert [parse_time(t) for t in ("83.5", "1:23.5", "1:02:03", "", "abc", "1:2:3:4")] == [83.5, 83.5, 3723, None, None, None]


@pytest.fixture
def tl(qtbot):
    from reelgrab.archive.ui.editor import Timeline
    t = Timeline()
    qtbot.addWidget(t)
    t.resize(1000, 90)
    t.load(100.0, [[10.0, 20.0]])
    return t


def test_edges_stay_in_order_and_inside(tl):
    tl.set_edge("start", 50)
    assert tl.piece() == [19.9, 20.0]  # dragging stops at the other handle
    tl.load(100.0, [[10.0, 20.0]])
    tl.set_edge("start", 50, push=True)
    assert tl.piece() == [50, 60]  # I past the end takes the end along
    tl.set_edge("end", 5, push=True)
    assert tl.piece() == [0, 5]
    tl.set_edge("end", 500)
    assert tl.piece()[1] == 100
    tl.set_edge("start", 100, push=True)
    assert 0 < tl.piece()[1] - tl.piece()[0] and tl.piece()[1] == 100


def test_drag_handle_and_click_to_seek(qtbot, tl):
    from PySide6.QtCore import QPoint, Qt
    tl.show()
    seeks = []
    tl.seeked.connect(seeks.append)
    qtbot.mousePress(tl, Qt.LeftButton, pos=QPoint(200, 50))
    qtbot.mouseMove(tl, QPoint(400, 50))
    qtbot.mouseRelease(tl, Qt.LeftButton, pos=QPoint(400, 50))
    assert tl.piece() == [10, 40] and seeks[-1] == 40
    qtbot.mouseClick(tl, Qt.LeftButton, pos=QPoint(700, 50))
    assert tl.piece() == [10, 40] and seeks[-1] == 70


def test_zoom_keeps_the_spot_under_the_cursor(tl):
    tl.zoom(0.5, 30)
    assert tl.view == [15, 65] and tl.x_of(30) == 300
    for _ in range(20):
        tl.zoom(0.5, 30)
    assert tl.view[1] - tl.view[0] == pytest.approx(2)
    for _ in range(20):
        tl.zoom(2, 30)
    assert tl.view == [0, 100]


# ---------- editor ----------

@needs_ff
def test_editor_cuts_saves_and_copies(qtbot, ctx):
    ctx.open_editor("YouTube/src.mp4")
    ed = ctx._editor
    before = ctx.paths.abs("YouTube/src.mp4").read_bytes()
    assert ed.timeline.pieces == [[0, 6]]
    ed.timeline.set_edge("end", 1)
    ed.seek(4)
    ed.add_piece()
    ed.timeline.set_edge("end", 5)
    assert ed.timeline.pieces == [[0, 1], [4, 5]] and ed.chips.count() == 3
    ed.name.setText("my clip")
    with qtbot.waitSignal(ctx.jobs.export_done, timeout=30000):
        ed.save(copy=True)
    rel = "_inbox/my clip.mp4"
    assert ctx.copied == [[ctx.paths.abs(rel)]] and ctx.store.get(rel).send_count == 1
    assert abs(media.probe(ctx.paths.abs(rel)).duration - 2) < 0.15
    assert "Paste it in Discord" in ed.status.text() and ed.copy_btn.isEnabled()
    assert ctx.paths.abs("YouTube/src.mp4").read_bytes() == before
    with qtbot.waitSignal(ctx.jobs.export_done, timeout=30000) as again:
        ed.save(copy=False)
    assert again.args[1] == "_inbox/my clip (2).mp4" and len(ctx.copied) == 1


@needs_ff
def test_saved_clip_over_the_limit_copies_the_small_one(qtbot, ctx):
    ctx.sender.limit_bytes = 20_000
    ctx.open_editor("YouTube/src.mp4")
    with qtbot.waitSignal(ctx.jobs.export_done, timeout=60000):
        ctx._editor.save(copy=True)
    [[sent]] = ctx.copied
    assert ctx.paths.send in sent.parents and sent.name == "src clip.mp4"


@needs_ff
def test_cancel_save_leaves_nothing(qtbot, ctx, monkeypatch):
    ctx.open_editor("YouTube/src.mp4")
    ed, gate, real = ctx._editor, threading.Event(), media.cut
    monkeypatch.setattr(media, "cut", lambda *a: (gate.wait(5), real(*a)))
    ed.save(copy=True)
    ctx.jobs.cancel(ed._job)
    with qtbot.waitSignal(ctx.jobs.export_failed, timeout=10000):
        gate.set()
    assert "Cancelled" in ed.status.text() and not list(ctx.paths.inbox.iterdir()) and not ctx.copied


@needs_ff
def test_bad_name_is_refused(ctx):
    ctx.open_editor("YouTube/src.mp4")
    ctx._editor.name.setText("a/b")
    ctx._editor.save(copy=True)
    assert ctx._editor._job is None and "name" in ctx._editor.status.text()


@needs_ff
def test_editor_lets_go_of_a_deleted_video_and_starts_at_the_link_time(qtbot, ctx):
    ctx.jobs.start_at["YouTube/src.mp4"] = 2.0
    with qtbot.waitSignal(ctx.jobs.strip_ready, timeout=10000):  # its ffmpeg reads the file too
        ctx.open_editor("YouTube/src.mp4")
    ed = ctx._editor
    qtbot.waitUntil(lambda: ed.timeline.pos == 2, timeout=5000)
    assert ed.timeline.piece() == [2, 6]
    ctx.actions.trash(["YouTube/src.mp4"])  # windows refuses this while a player holds the file
    assert not ctx.paths.abs("YouTube/src.mp4").exists() and not ed.isVisible()


@needs_ff
def test_remove_piece_keeps_the_right_one_active(ctx):
    ctx.open_editor("YouTube/src.mp4")
    ed = ctx._editor
    ed.timeline.pieces[:] = [[0, 1], [1, 2], [2, 3]]
    ed.timeline.activate(2)
    ed.remove_piece(0)
    assert ed.timeline.piece() == [2, 3]
    ed.remove_piece(1)
    assert ed.timeline.pieces == [[1, 2]] and ed.chips.count() == 0
