"""dragging files in from explorer: unfinished videos, picking a folder, drops anywhere on the window."""

import json
import struct
import sys
import time

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QLabel, QToolButton

from reelgrab.archive import media
from reelgrab.archive.library import Library
from reelgrab.archive.paths import ArchivePaths
from reelgrab.archive.store import Store


def box(kind: bytes, body: bytes = b"") -> bytes:
    return struct.pack(">I4s", 8 + len(body), kind) + body


FTYP = box(b"ftyp", b"isom0000")
MP4 = FTYP + box(b"mdat", b"v" * 64) + box(b"moov", b"m" * 16)
# what ffmpeg and blender leave on disk mid-render: the frames so far, no index yet
UNFINISHED = FTYP + box(b"free") + struct.pack(">I4s", 0, b"mdat") + b"v" * 64


@pytest.fixture
def ap(tmp_path):
    p = ArchivePaths(tmp_path / "root")
    p.ensure()
    return p


@pytest.fixture
def ctx(qtbot, ap):
    from reelgrab.archive.app import build
    ap.abs("memes/cats").mkdir(parents=True)
    c = build(ap, limit_bytes=10 * 1024 * 1024, process=False)
    c.jobs.process = lambda rels: None  # these aren't real videos
    yield c
    c.shutdown()


def src_file(tmp_path, name, data=MP4):
    p = tmp_path / name
    p.write_bytes(data)
    return p


def file_mime(*paths) -> QMimeData:
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    return md


def send_drop(widget, md, pos=QPoint(5, 5), actions=Qt.CopyAction | Qt.MoveAction):
    """a drag entering and dropping on a widget, going up through its parents like a real one."""
    QApplication.sendEvent(widget, QDragEnterEvent(pos, actions, md, Qt.LeftButton, Qt.NoModifier))
    e = QDropEvent(QPointF(pos), actions, md, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(widget, e)
    return e


def row_text(window) -> str:
    return " | ".join(w.findChildren(QLabel)[1].text() for w in window._dl_items.values())


def row_button(window, text) -> QToolButton:
    return next(b for w in window._dl_items.values() for b in w.findChildren(QToolButton) if b.text().strip() == text)


# ---------- is the video finished? ----------

@pytest.mark.parametrize("data, done", [
    (MP4, True),
    (FTYP + box(b"moov", b"m" * 16) + box(b"mdat", b"v" * 64), True),  # faststart
    (FTYP + box(b"mdat", b"v" * 64) + box(b"moov", b"m" * 16) + b"\0\0\0", True),  # stray bytes at the end
    (FTYP + struct.pack(">I4sQ", 1, b"mdat", 16 + 64) + b"v" * 64 + box(b"moov"), True),  # 64-bit size
    (b"\x1aE\xdf\xa3 a webm someone renamed to mp4", True),  # not ours to judge, ffmpeg converts it
    (UNFINISHED, False),
    (MP4[:60], False),
    ((FTYP + box(b"moov", b"m" * 16) + box(b"mdat", b"v" * 64))[:-10], False),  # half-downloaded faststart
    (FTYP, False),
    (b"", False),
])
def test_is_complete(tmp_path, data, done):
    assert media.is_complete(src_file(tmp_path, "x.mp4", data)) is done


def test_is_complete_pictures_only_need_bytes(tmp_path):
    assert media.is_complete(src_file(tmp_path, "x.png", b"png"))
    assert not media.is_complete(src_file(tmp_path, "y.png", b""))


@pytest.mark.skipif(sys.platform != "win32", reason="windows share modes")
def test_being_written(tmp_path):
    from reelgrab.archive import win32
    p = src_file(tmp_path, "x.mp4")
    assert not win32.being_written(p)
    with open(p, "ab"):
        assert win32.being_written(p)
    with open(p, "rb"):
        assert not win32.being_written(p)
    assert not win32.being_written(tmp_path / "gone.mp4")


# ---------- library ----------

def test_import_never_shows_a_half_copied_file(ap, tmp_path, monkeypatch):
    from reelgrab.archive import library
    lib = Library(ap, Store(ap.db))
    src = src_file(tmp_path, "x.mp4")
    seen = []
    real = library.shutil.copy2

    def copy2(a, b):
        real(a, b)
        seen.append(lib.clips_in("_inbox"))
    monkeypatch.setattr(library.shutil, "copy2", copy2)
    assert lib.import_files([src], "_inbox") == ["_inbox/x.mp4"]
    assert seen == [[]] and [p.name for p in ap.inbox.iterdir()] == ["x.mp4"]


def test_failed_import_leaves_nothing_behind(ap, tmp_path, monkeypatch):
    from reelgrab.archive import library
    lib = Library(ap, Store(ap.db))

    def copy2(a, b):
        b.write_bytes(b"half")
        raise OSError("disk full")
    monkeypatch.setattr(library.shutil, "copy2", copy2)
    with pytest.raises(OSError):
        lib.import_files([src_file(tmp_path, "x.mp4")], "_inbox")
    assert list(ap.inbox.iterdir()) == []


def test_publishes_where_other_apps_can_drop_files(ap, tmp_path):
    from reelgrab.archive.app import publish_location
    publish_location(ap, "some-pipe")
    found = json.loads((tmp_path / "appdata" / "reelgrab" / "connect.json").read_text(encoding="utf-8"))
    assert found == {"inbox": str(ap.inbox), "pipe": "some-pipe"}


# ---------- dropping on the window ----------

def test_drop_on_a_folder_goes_there(ctx, tmp_path):
    w = ctx.window
    w.tree.files_dropped.emit([src_file(tmp_path, "crab.mp4")], "memes/cats")
    assert ctx.paths.abs("memes/cats/crab.mp4").read_bytes() == MP4
    assert not w._dl_items  # the folder was already picked


def test_drop_in_inbox_offers_folders(ctx, tmp_path):
    w = ctx.window
    e = send_drop(w.grid.viewport(), file_mime(src_file(tmp_path, "crab.mp4")))
    assert e.isAccepted() and ctx.paths.abs("_inbox/crab.mp4").exists()
    assert row_text(w) == "Added crab to Inbox" and row_button(w, "Put in folder")
    [job] = w._dl_items
    w._file_away(job, ["_inbox/crab.mp4"], "memes")
    assert ctx.paths.abs("memes/crab.mp4").exists() and not ctx.paths.abs("_inbox/crab.mp4").exists()
    assert not w._dl_items


def test_folder_menu_lists_folders_and_makes_new_ones(ctx, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMenu
    from reelgrab.archive.ui import actions
    picked = []
    m = QMenu()
    ctx.actions.fill_folder_menu(m, picked.append, m)
    labels = [a.text() for a in m.actions() if not a.isSeparator()]
    assert labels == ["Inbox", "memes", "    cats", "New folder…"]
    m.actions()[1].trigger()
    monkeypatch.setattr(actions.QInputDialog, "getText", lambda *a, **k: ("crabs", True))
    m.actions()[-1].trigger()
    assert picked == ["memes", "crabs"] and ctx.paths.abs("crabs").is_dir()
    monkeypatch.setattr(actions.QInputDialog, "getText", lambda *a, **k: ("", False))
    m.actions()[-1].trigger()
    assert len(picked) == 2


def test_drop_anywhere_on_the_window(ctx, tmp_path):
    w = ctx.window
    w.show()
    w.show_folder("memes")
    e = send_drop(w.title, file_mime(src_file(tmp_path, "a.mp4")))
    assert e.isAccepted() and ctx.paths.abs("memes/a.mp4").exists()
    # a file on the link box is an import too, not a file:/// address typed into it
    send_drop(w.link, file_mime(src_file(tmp_path, "b.mp4")))
    assert ctx.paths.abs("memes/b.mp4").exists() and w.link.text() == ""
    # but a web link still lands in it
    md = QMimeData()
    md.setText("https://www.instagram.com/reel/DAbc123XyZ_/")
    send_drop(w.link, md)
    assert "DAbc123XyZ_" in w.link.text()


def test_drop_never_lets_explorer_move_the_original(ctx, tmp_path):
    w = ctx.window
    w.show()
    for target in (w.grid.viewport(), w.title):
        e = send_drop(target, file_mime(src_file(tmp_path, "a.mp4")), actions=Qt.MoveAction | Qt.CopyAction)
        assert e.dropAction() == Qt.CopyAction


def test_drop_of_something_else_says_why(ctx, tmp_path):
    w = ctx.window
    send_drop(w.grid.viewport(), file_mime(src_file(tmp_path, "notes.txt"), src_file(tmp_path, "a.mp4")))
    assert ctx.paths.abs("_inbox/a.mp4").exists() and not ctx.paths.abs("_inbox/notes.txt").exists()
    assert "notes.txt" in w.status.text() and "mp4" in w.status.text()


# ---------- files that aren't finished yet ----------

def test_unfinished_video_waits_then_imports(ctx, qtbot, tmp_path):
    w = ctx.window
    src = src_file(tmp_path, "crab.mp4", UNFINISHED)
    send_drop(w.grid.viewport(), file_mime(src))
    assert "Waiting for crab.mp4" in row_text(w) and not ctx.paths.abs("_inbox/crab.mp4").exists()
    src.write_bytes(MP4)
    qtbot.waitUntil(lambda: "Added crab to Inbox" in row_text(w), timeout=5000)
    assert ctx.paths.abs("_inbox/crab.mp4").read_bytes() == MP4
    assert row_button(w, "Put in folder") and "_inbox/crab.mp4" in w.grid.model().rels


@pytest.mark.skipif(sys.platform != "win32", reason="windows share modes")
def test_video_still_open_in_the_renderer_waits(ctx, qtbot, tmp_path):
    w = ctx.window
    src = src_file(tmp_path, "crab.mp4")
    with open(src, "ab"):
        w.tree.files_dropped.emit([src], "memes")
        qtbot.wait(1200)
        assert not ctx.paths.abs("memes/crab.mp4").exists()
    qtbot.waitUntil(lambda: "Added crab to memes" in row_text(w), timeout=5000)
    assert ctx.paths.abs("memes/crab.mp4").exists()


def test_broken_video_gives_up_with_retry(ctx, qtbot, tmp_path, monkeypatch):
    from reelgrab.archive import jobs
    monkeypatch.setattr(jobs, "GIVE_UP_AFTER", 0.2)
    w = ctx.window
    src = src_file(tmp_path, "crab.mp4", UNFINISHED)
    send_drop(w.grid.viewport(), file_mime(src))
    qtbot.waitUntil(lambda: "isn't a finished video" in row_text(w), timeout=5000)
    assert list(ctx.paths.inbox.iterdir()) == []
    src.write_bytes(MP4)
    row_button(w, "Retry").click()
    qtbot.waitUntil(lambda: row_text(w) == "Added crab to Inbox", timeout=5000)
    assert ctx.paths.abs("_inbox/crab.mp4").exists()


def test_waiting_can_be_cancelled(ctx, qtbot, tmp_path):
    w = ctx.window
    src = src_file(tmp_path, "crab.mp4", UNFINISHED)
    send_drop(w.grid.viewport(), file_mime(src))
    [b] = [b for r in w._dl_items.values() for b in r.findChildren(QToolButton)]
    b.click()
    assert not w._dl_items
    src.write_bytes(MP4)
    qtbot.wait(1500)
    assert not ctx.paths.abs("_inbox/crab.mp4").exists() and not w._dl_items


def test_folder_deleted_while_waiting_falls_back_to_inbox(ctx, qtbot, tmp_path):
    src = src_file(tmp_path, "crab.mp4", UNFINISHED)
    ctx.window.tree.files_dropped.emit([src], "memes/cats")
    ctx.paths.abs("memes/cats").rmdir()
    src.write_bytes(MP4)
    qtbot.waitUntil(lambda: row_text(ctx.window) == "Added crab to Inbox", timeout=5000)
    assert ctx.paths.abs("_inbox/crab.mp4").exists() and not ctx.paths.abs("memes/cats").exists()


def test_quitting_doesnt_hang_on_a_waiting_file(ctx, tmp_path):
    ctx.window.tree.files_dropped.emit([src_file(tmp_path, "crab.mp4", UNFINISHED)], "memes")
    started = time.monotonic()
    ctx.jobs.shutdown()
    assert time.monotonic() - started < 3
