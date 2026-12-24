"""background work: making clips phone-compatible, probing, thumbnails, pre-shrinking, downloads,
saving clips from the editor and waiting for dropped files that aren't finished. results come back to the ui thread through qt signals."""

import os
import threading
import time
import traceback
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from . import media, win32
from ..downloader import make_compatible
from .library import Library, check_name, is_image, unique_path
from .paths import ArchivePaths
from .sending import Sender
from .store import Store

CHECK_EVERY = 0.5  # seconds between looks at an unfinished file
LONG = 180.0  # seconds. longer videos are there to be cut, so they're only shrunk for discord when asked
GIVE_UP_AFTER = 15.0  # seconds an unfinished file may sit untouched before we call it broken


class _Task(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        self.fn()


class Jobs(QObject):
    clip_processed = Signal(str)
    download_started = Signal(str, str)  # job id, url
    download_progress = Signal(str, int)  # job id, percent
    download_done = Signal(str, list)  # job id, new rels
    download_failed = Signal(str, str, object)  # job id, message, retry callable
    import_waiting = Signal(str, str)  # job id, file name
    import_done = Signal(str, list)  # job id, new rels
    import_failed = Signal(str, str, object)  # job id, message, retry callable
    strip_ready = Signal(str, str)  # rel, filmstrip file
    export_progress = Signal(str, int)  # job id, percent
    export_done = Signal(str, str)  # job id, new rel
    export_failed = Signal(str, str)  # job id, message (empty when it was cancelled)
    failed = Signal(str)  # message
    busy = Signal(int)

    def __init__(self, paths: ArchivePaths, store: Store, sender: Sender, library: Library, client_factory=None):
        super().__init__()
        self.paths, self.store, self.sender, self.library = paths, store, sender, library
        self._client_factory = client_factory
        self._client = None
        self._client_lock = threading.Lock()
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(2)
        self._dl_pool = QThreadPool()
        self._dl_pool.setMaxThreadCount(1)
        self._import_pool = QThreadPool()
        self._import_pool.setMaxThreadCount(8)  # they mostly sleep
        self._edit_pool = QThreadPool()
        self._edit_pool.setMaxThreadCount(2)
        self._waiting: dict[str, threading.Event] = {}  # job id -> set to cancel
        self.start_at: dict[str, float] = {}  # rel -> second its youtube link pointed at
        self._asked: set[str] = set()  # long clips someone wants to send after all
        self._lock = threading.Lock()
        self._inflight: set[str] = set()
        self._shrinking: dict[str, threading.Event] = {}
        self._count = 0

    # ---------- bookkeeping ----------

    def _bump(self, n: int) -> None:
        with self._lock:
            self._count += n
            c = self._count
        self.busy.emit(c)

    def thumb_path(self, rel: str) -> Path:
        c = self.store.get(rel)
        if c:
            size, mtime = c.size, c.mtime
        else:
            st = self.paths.abs(rel).stat()
            size, mtime = st.st_size, st.st_mtime
        return self.paths.thumbs / f"{size}-{int(mtime * 1_000_000)}.jpg"

    def shutdown(self) -> None:
        for job_id in list(self._waiting):
            self.cancel(job_id)
        self._import_pool.clear()
        self._edit_pool.clear()
        self._pool.clear()
        self._dl_pool.clear()
        self._import_pool.waitForDone(10000)
        self._edit_pool.waitForDone(10000)
        self._pool.waitForDone(10000)
        self._dl_pool.waitForDone(10000)

    # ---------- clip processing ----------

    def process(self, rels: list[str]) -> None:
        for rel in rels:
            with self._lock:
                if rel in self._inflight:
                    continue
                self._inflight.add(rel)
                if self.sender.needs_shrink(rel) and not self.sender.cache_path(rel).exists():
                    self._shrinking.setdefault(rel, threading.Event())
            self._bump(1)
            self._pool.start(_Task(lambda r=rel: self._process_one(r)))

    def _process_one(self, rel: str) -> None:
        try:
            path = self.paths.abs(rel)
            if not path.exists() or not media.available():
                return
            image = is_image(rel)
            if not image and make_compatible(str(path)):
                self.library.scan()
            c = self.store.get(rel)
            if c and c.duration is None:
                info = media.probe(path)
                self.store.set_probe(rel, info.duration, info.width, info.height, info.vcodec)
            thumb = self.thumb_path(rel)
            if not thumb.exists():
                media.thumbnail(path, thumb)
            self.clip_processed.emit(rel)
            c = self.store.get(rel)
            if not image and (rel in self._asked or not c or (c.duration or 0) <= LONG):
                self.sender.prepare(rel)
        except Exception as e:
            traceback.print_exc()
            self.failed.emit(f"couldn't process {rel}: {e}")
        finally:
            with self._lock:
                self._inflight.discard(rel)
                ev = self._shrinking.pop(rel, None)
            if ev:
                ev.set()
            self._bump(-1)
            self.clip_processed.emit(rel)

    def wait_shrunk(self, rel: str, timeout: float = 3.0) -> bool:
        if not self.sender.needs_shrink(rel) or self.sender.cache_path(rel).exists():
            return True
        with self._lock:
            self._asked.add(rel)
            ev = self._shrinking.get(rel)
        if ev is None:
            self.process([rel])
            with self._lock:
                ev = self._shrinking.get(rel)
        if ev is not None:
            ev.wait(timeout)
        return self.sender.cache_path(rel).exists()

    # ---------- dropped files that aren't finished ----------

    @staticmethod
    def ready(src: Path) -> bool:
        """the file is all there and nothing is still writing it."""
        try:
            return media.is_complete(src) and not win32.being_written(src)
        except OSError:
            return False

    def _wait_ready(self, src: Path, cancel: threading.Event) -> bool:
        last, since = None, time.monotonic()
        while not cancel.is_set():
            if self.ready(src):
                return True
            try:
                st = src.stat()
                now = (st.st_size, st.st_mtime_ns)
            except OSError:
                now = None
            if now != last or win32.being_written(src):
                last, since = now, time.monotonic()
            elif time.monotonic() - since > GIVE_UP_AFTER:
                raise ValueError(f"{src.name} was moved or deleted before it finished saving" if now is None else
                                 f"{src.name} isn't a finished {'picture' if is_image(src.name) else 'video'}. "
                                 "Save or export it again, then retry.")
            cancel.wait(CHECK_EVERY)
        return False

    def import_when_ready(self, src: Path, dest_folder: str) -> str:
        """copies src into the archive once whatever is writing it is done."""
        job_id = uuid.uuid4().hex
        cancel = self._waiting[job_id] = threading.Event()
        self.import_waiting.emit(job_id, src.name)

        def work():
            try:
                if not self._wait_ready(src, cancel):
                    return
                # the folder may have been renamed or deleted meanwhile; don't bring it back
                dest = dest_folder if self.paths.abs(dest_folder).is_dir() else ArchivePaths.INBOX
                self.import_done.emit(job_id, self.library.import_files([src], dest))
            except Exception as e:
                self.import_failed.emit(job_id, str(e) or type(e).__name__,
                                        lambda: self.import_when_ready(src, dest_folder))
            finally:
                self._waiting.pop(job_id, None)

        self._import_pool.start(_Task(work))
        return job_id

    def cancel(self, job_id: str) -> None:
        """stops a waiting import, a youtube download or an export."""
        cancel = self._waiting.get(job_id)
        if cancel:
            cancel.set()

    # ---------- downloads ----------

    def _get_client(self):
        if self._client is None:
            if self._client_factory:
                self._client = self._client_factory()
            else:
                from ..client import IGClient
                self._client = IGClient()
        return self._client

    def download(self, url: str, dest_folder: str = ArchivePaths.INBOX) -> str:
        from .. import youtube
        if youtube.is_youtube_url(url):
            return self._download_youtube(url)
        job_id = uuid.uuid4().hex
        self.download_started.emit(job_id, url)
        self._bump(1)

        def work():
            try:
                from ..downloader import download
                from ..extractor import extract
                with self._client_lock:
                    client = self._get_client()
                    found = extract(url, client)
                    paths = download(found, client, str(self.paths.abs(dest_folder)))
                self.library.scan()
                rels = [self.paths.rel(p) for p in paths]
                self.download_done.emit(job_id, rels)
                self.process(rels)
            except Exception as e:
                self.download_failed.emit(job_id, str(e) or type(e).__name__, lambda: self.download(url, dest_folder))
            finally:
                self._bump(-1)

        self._dl_pool.start(_Task(work))
        return job_id

    def _percent(self, signal, job_id: str):
        """reports each whole percent once; a signal per downloaded chunk would flood the ui thread."""
        last = -1

        def report(fraction: float) -> None:
            nonlocal last
            pct = int(fraction * 100)
            if pct > last:
                last = pct
                signal.emit(job_id, min(pct, 100))
        return report

    def _download_youtube(self, url: str) -> str:
        from .. import youtube
        job_id = uuid.uuid4().hex
        cancel = self._waiting[job_id] = threading.Event()
        self.download_started.emit(job_id, url)
        self._bump(1)
        report = self._percent(self.download_progress, job_id)

        def work():
            try:
                if cancel.is_set():
                    return
                path = youtube.download(url, str(self.paths.abs(ArchivePaths.YOUTUBE)), str(self.paths.data),
                                        lambda done, total: total and report(done / total), cancel.is_set)
                rel = self.paths.rel(path)
                self.start_at[rel] = youtube.start_time(url)
                self.library.scan()
                self.download_done.emit(job_id, [rel])
                self.process([rel])
            except youtube.Cancelled:
                pass
            except Exception as e:
                self.download_failed.emit(job_id, str(e) or type(e).__name__, lambda: self.download(url))
            finally:
                self._waiting.pop(job_id, None)
                self._bump(-1)

        self._dl_pool.start(_Task(work))
        return job_id

    # ---------- editor ----------

    def filmstrip(self, rel: str) -> None:
        def work():
            try:
                strip = self.thumb_path(rel).with_suffix(".strip.jpg")
                if not strip.exists():
                    path = self.paths.abs(rel)
                    media.filmstrip(path, strip, media.probe(path).duration)
                self.strip_ready.emit(rel, str(strip))
            except Exception:  # the timeline works without pictures
                traceback.print_exc()
        self._edit_pool.start(_Task(work))

    def export(self, rel: str, pieces: list[tuple[float, float]], name: str, dest_folder: str,
               sound: bool = True) -> str:
        """cuts the pieces out of rel into a new clip, and its copy for discord if that has to be smaller."""
        name = check_name(name)
        job_id = uuid.uuid4().hex
        cancel = self._waiting[job_id] = threading.Event()
        self._bump(1)
        report = self._percent(self.export_progress, job_id)

        def work():
            folder = self.paths.abs(dest_folder)
            tmp = folder / f"{job_id}.part.mp4"  # scans skip .part files
            try:
                folder.mkdir(parents=True, exist_ok=True)
                media.cut(self.paths.abs(rel), tmp, pieces, sound, report, cancel.is_set)
                with self.library.lock:
                    out = unique_path(folder / f"{name}.mp4")
                    os.replace(tmp, out)
                new = self.paths.rel(out)
                self._asked.add(new)
                self.library.scan()
                self.wait_shrunk(new, timeout=900)
                self.process([new])
                self.export_done.emit(job_id, new)
            except media.Cancelled:
                self.export_failed.emit(job_id, "")
            except Exception as e:
                traceback.print_exc()
                self.export_failed.emit(job_id, str(e) or type(e).__name__)
            finally:
                tmp.unlink(missing_ok=True)
                self._waiting.pop(job_id, None)
                self._bump(-1)

        self._edit_pool.start(_Task(work))
        return job_id
