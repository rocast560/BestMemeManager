"""the main window, laid out like kerf: a rail card (library views and folders) beside a toolbar card
(paste a link), a downloads card when something is downloading, and the content card (grid)."""

import os
import subprocess
import uuid
from collections import Counter

from PySide6.QtCore import QEvent, QItemSelectionModel, QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
                               QMenu, QPushButton, QSplitter, QToolButton, QVBoxLayout, QWidget)

from .. import media, win32
from ..library import display_name, is_clip_name, is_image
from ..paths import ArchivePaths
from ..sending import dropped_files
from ...youtube import is_youtube_url
from . import theme
from .grid import ClipGrid, accept_copy
from .icons import app_icon
from .tree import FAVORITES, INBOX, LATEST, RECENT, VIRTUAL, FolderTree

EMPTY = {
    LATEST: ("Nothing here yet", "Paste an Instagram, TikTok or YouTube link above, or drop videos and pictures here."),
    FAVORITES: ("No favorites yet", "Select a meme and press F to star it."),
    RECENT: ("Nothing sent yet", "Copy a meme with Ctrl+C, or drag it into Discord."),
    "search": ("No matches", "Try another name, tag or folder."),
    "folder": ("This folder is empty", "Drop videos and pictures here, or drag memes onto it in the sidebar."),
}
IDLE_HINT = "Ctrl+C copies for Discord  ·  E edit  ·  F favorite  ·  T tags  ·  F2 rename"


def card(name: str = "card") -> QFrame:
    f = QFrame(objectName=name)
    f.setAttribute(Qt.WA_StyledBackground)
    return f


def plural(n: int, word: str = "meme") -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class MainWindow(QMainWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle("BestMemeManager")
        self.setWindowIcon(app_icon())
        self.resize(1240, 800)
        self.setMinimumSize(860, 560)

        # ---- rail: brand, library + folders, settings ----
        rail = card()
        rl = QVBoxLayout(rail)
        rl.setContentsMargins(10, 12, 10, 10)
        rl.setSpacing(4)
        brand = QHBoxLayout()
        brand.setContentsMargins(6, 0, 0, 6)
        brand.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(QSize(26, 26), self.devicePixelRatioF()))
        brand.addWidget(logo)
        brand.addWidget(QLabel("BestMemeManager", objectName="brand"), 1)
        rl.addLayout(brand)
        self.tree = FolderTree()
        rl.addWidget(self.tree, 1)
        rl.addWidget(card("divider"))
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        settings_btn = QPushButton(" Settings", objectName="ghost", clicked=lambda: ctx.open_settings())
        settings_btn.setIcon(theme.icon("settings"))
        foot.addWidget(settings_btn)
        foot.addStretch(1)
        self.hotkey_hint = QLabel(ctx.settings.hotkey, objectName="muted")
        self.hotkey_hint.setToolTip("Press this anywhere to pick a meme and paste it")
        foot.addWidget(self.hotkey_hint)
        rl.addLayout(foot)

        # ---- toolbar: paste a link ----
        bar = card()
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 10, 10, 10)
        bl.setSpacing(8)
        self.link = QLineEdit(objectName="hero", placeholderText="Paste an Instagram, TikTok or YouTube link and press Enter")
        self.link.addAction(theme.icon("link", theme.MUTED), QLineEdit.LeadingPosition)
        self.link.returnPressed.connect(self._download)
        dl = QPushButton(" Download", objectName="primary", clicked=self._download)
        dl.setProperty("hero", True)
        dl.setIcon(theme.icon("download", theme.WHITE))
        bl.addWidget(self.link, 1)
        bl.addWidget(dl)

        # ---- ffmpeg warning ----
        self.banner = card("banner")
        nl = QHBoxLayout(self.banner)
        nl.setContentsMargins(12, 8, 12, 8)
        warn = QLabel()
        warn.setPixmap(theme.pixmap("alert", theme.AMBER, 16))
        nl.addWidget(warn)
        msg = QLabel("ffmpeg isn't installed, so thumbnails, shrinking and phone-friendly conversion are off. "
                     "Install it (winget install Gyan.FFmpeg) and restart.")
        msg.setWordWrap(True)
        nl.addWidget(msg, 1)
        self.banner.setVisible(not media.available())

        # ---- downloads in progress ----
        self.dl_card = card()
        self.downloads = QVBoxLayout(self.dl_card)  # one row per download, newest on top
        self.downloads.setContentsMargins(10, 6, 8, 6)
        self.downloads.setSpacing(0)
        self.dl_card.hide()
        self._dl_items: dict[str, QWidget] = {}

        # ---- content: header, grid, status ----
        content = card()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(18, 12, 12, 8)
        head.setSpacing(10)
        self.title = QLabel(objectName="title")
        self.title.setTextFormat(Qt.RichText)
        self.count = QLabel(objectName="muted")
        head.addWidget(self.title)
        head.addWidget(self.count)
        head.addStretch(1)
        self.search = QLineEdit(placeholderText="Search name, tag or folder")
        self.search.addAction(theme.icon("search", theme.MUTED), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(260)
        self._search_timer = QTimer(self, singleShot=True, interval=150, timeout=self.refresh_grid)
        self.search.textChanged.connect(lambda _: self._search_timer.start())
        head.addWidget(self.search)
        self.sort_box = card("segbox")
        sl = QHBoxLayout(self.sort_box)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(2)
        self._sort_group = QButtonGroup(self)
        self.sort_buttons = {}
        for key, label, tip in (("new", "Newest", "Newest added first"), ("name", "A to Z", "By name")):
            b = QPushButton(label, objectName="seg", checkable=True, toolTip=tip)
            b.setChecked(ctx.settings.sort == key or (key == "new" and ctx.settings.sort not in ("new", "name")))
            b.clicked.connect(lambda _=False, k=key: self._set_sort(k))
            self._sort_group.addButton(b)
            self.sort_buttons[key] = b
            sl.addWidget(b)
        head.addWidget(self.sort_box)
        cl.addLayout(head)
        self.grid = ClipGrid(ctx)
        grid_wrap = QHBoxLayout()
        grid_wrap.setContentsMargins(8, 0, 4, 0)
        grid_wrap.addWidget(self.grid)
        cl.addLayout(grid_wrap, 1)
        status = QHBoxLayout()
        status.setContentsMargins(18, 6, 14, 10)
        self.status = QLabel("", objectName="status")
        self.keys_hint = QLabel(IDLE_HINT, objectName="status")
        status.addWidget(self.status, 1)
        status.addWidget(self.keys_hint)
        cl.addLayout(status)
        self._status_timer = QTimer(self, singleShot=True, interval=6000, timeout=lambda: self.status.setText(""))
        self._busy = 0

        right = QWidget()
        rcol = QVBoxLayout(right)
        rcol.setContentsMargins(0, 0, 0, 0)
        rcol.setSpacing(8)
        rcol.addWidget(bar)
        rcol.addWidget(self.banner)
        rcol.addWidget(self.dl_card)
        rcol.addWidget(content, 1)

        split = QSplitter()
        split.setHandleWidth(8)
        split.setChildrenCollapsible(False)
        split.addWidget(rail)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        rail.setMinimumWidth(210)
        rail.setMaximumWidth(380)
        split.setSizes([256, 976])

        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(split)
        self.setCentralWidget(root)

        if QGuiApplication.platformName() == "windows":
            win32.style_title_bar(int(self.winId()), theme.PAGE, theme.FG, theme.PAGE)

        self.setAcceptDrops(True)
        for box in (self.link, self.search):
            box.installEventFilter(self)

        self._wire()
        self._actions()

    # ---------- wiring ----------

    def _wire(self):
        c = self.ctx
        self.tree.folder_selected.connect(lambda _: self._view_changed())
        self.tree.clips_dropped.connect(self._move_to)
        self.tree.files_dropped.connect(self._import_to)
        self.tree.new_folder.connect(self._new_folder)
        self.tree.rename_folder.connect(self._rename)
        self.tree.delete_folder.connect(lambda rel: self._trash([rel]))
        self.tree.open_folder.connect(lambda rel: os.startfile(c.paths.abs(rel)))
        self.grid.files_dropped.connect(lambda files: self._import_to(files, self._drop_folder()))
        self.grid.model().warn.connect(self.notify)
        self.grid.doubleClicked.connect(lambda idx: os.startfile(c.paths.abs(self.grid.model().rel_at(idx.row()))))
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._grid_menu)
        c.jobs.clip_processed.connect(self.grid.model().refresh_rel)
        c.jobs.download_started.connect(self._dl_started)
        c.jobs.download_progress.connect(self._dl_progress)
        c.jobs.download_done.connect(self._dl_done)
        c.jobs.download_failed.connect(self._dl_failed)
        c.jobs.import_waiting.connect(self._import_waiting)
        c.jobs.import_done.connect(self._imported)
        c.jobs.import_failed.connect(self._dl_failed)
        c.jobs.failed.connect(self.notify)
        c.jobs.busy.connect(self._set_busy)

    def _actions(self):
        def act(text, keys, fn, icon=None, color=theme.FG2, target=None):
            a = QAction(text, target or self.grid)
            if icon:
                a.setIcon(theme.icon(icon, color))
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            a.triggered.connect(fn)
            (target or self.grid).addAction(a)
            return a
        self.a_copy = act("Copy for Discord", ["Ctrl+C"], self.copy_selected, "copy")
        self.a_open = act("Open", ["Return", "Enter"], self._open, "play")
        self.a_edit = act("Edit clip…", ["E"], self._edit_clip, "scissors")
        self.a_show = act("Show in Explorer", [], self._show_in_explorer, "explorer")
        self.a_fav = act("Favorite", ["F"], self._toggle_fav, "star")
        self.a_tags = act("Tags…", ["T"], self._edit_tags, "tag")
        self.a_rename = act("Rename", ["F2"], lambda: self._rename(self._one()), "pencil")
        self.a_delete = act("Delete", ["Del"], lambda: self._trash(self.grid.selected_rels()), "trash", theme.RED)
        for a in (self.a_open, self.a_edit, self.a_show, self.a_fav, self.a_tags, self.a_rename, self.a_delete):
            a.setShortcutVisibleInContextMenu(True)
        self.a_copy.setShortcutVisibleInContextMenu(True)
        undo = QAction("Undo", self, shortcut=QKeySequence("Ctrl+Z"), triggered=self._undo)
        undo.setShortcutContext(Qt.WindowShortcut)
        self.addAction(undo)
        find = QAction("Find", self, shortcut=QKeySequence("Ctrl+F"), triggered=self.search.setFocus)
        self.addAction(find)
        paste = QAction("Link", self, shortcut=QKeySequence("Ctrl+L"), triggered=self.link.setFocus)
        self.addAction(paste)

    # ---------- views ----------

    def show_folder(self, key: str) -> None:
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.tree.select(key, emit=False)
        self.refresh_grid()

    def _view_changed(self) -> None:
        self.grid.selectionModel().clearSelection()
        self.refresh_grid()
        self.grid.scrollToTop()

    def _set_sort(self, key: str) -> None:
        s = self.ctx.settings
        if s.sort != key:
            s.sort = key
            try:
                s.save()
            except OSError:
                pass
        self.refresh_grid()
        self.grid.scrollToTop()

    def refresh_grid(self) -> None:
        s = self.ctx.store
        text = self.search.text().strip()
        key = self.tree.current_key()
        if text:
            rels = [c.rel_path for c in s.search(text)]
            view = "search"
        elif key == LATEST:
            rels = [c.rel_path for c in s.latest()]
            view = key
        elif key == FAVORITES:
            rels = [c.rel_path for c in s.favorites()]
            view = key
        elif key == RECENT:
            rels = [c.rel_path for c in s.recent()]
            view = key
        else:
            order = self.ctx.settings.sort if self.ctx.settings.sort in ("new", "name") else "new"
            rels = self.ctx.library.clips_in(key, order=order)
            view = "folder"
        self.grid.model().set_rels(rels)
        self.grid.empty_text = EMPTY[view]
        self.grid.viewport().update()
        self._set_header(key, text, len(rels))

    def _set_header(self, key: str, text: str, n: int) -> None:
        if text:
            self.title.setText("Search")
            self.count.setText(plural(n, "result"))
        elif key in VIRTUAL or key == INBOX:
            self.title.setText(self.tree.title(key))
            self.count.setText(plural(n))
        else:
            *parents, last = key.split("/")
            crumbs = "".join(f'<span style="color:{theme.MUTED}">{p}&nbsp;/&nbsp;</span>' for p in parents)
            self.title.setText(crumbs + last)
            self.count.setText(plural(n))
        self.sort_box.setVisible(not text and key not in VIRTUAL)

    def update_counts(self) -> None:
        s = self.ctx.store
        clips = s.all()
        per_folder = Counter(c.folder for c in clips)
        counts = dict(per_folder)
        counts[INBOX] = per_folder.get(INBOX, 0) + per_folder.get("", 0)
        counts[LATEST] = len(clips)
        counts[FAVORITES] = sum(1 for c in clips if c.favorite)
        counts[RECENT] = len(s.recent())
        self.tree.set_counts(counts)

    def rescan(self) -> None:
        self.ctx.library.scan()  # new clips reach jobs.process through library.on_added
        self.tree.refresh(self.ctx.library.folders())
        self.update_counts()
        selected = set(self.grid.selected_rels())
        self.refresh_grid()
        m = self.grid.model()
        for row, rel in enumerate(m.rels):
            if rel in selected:
                self.grid.selectionModel().select(m.index(row), QItemSelectionModel.Select)

    def notify(self, msg: str) -> None:
        self.status.setText(msg)
        self._status_timer.start()

    def _set_busy(self, n: int) -> None:
        self._busy = n
        if n:
            self.status.setText(f"Working on {plural(n, 'file')}…")
            self._status_timer.stop()
        elif self.status.text().startswith("Working on"):
            self.status.setText("Ready")
            self._status_timer.start(3000)

    # ---------- clip actions ----------

    def _one(self) -> str | None:
        rels = self.grid.selected_rels()
        return rels[0] if rels else None

    def copy_selected(self) -> None:
        self.ctx.actions.copy(self.grid.selected_rels())

    def on_clips_changed(self, rels: list) -> None:
        self.update_counts()
        if self.tree.current_key() in (FAVORITES, RECENT) and not self.search.text().strip():
            self.refresh_grid()
        else:
            for r in rels:
                self.grid.model().refresh_rel(r)

    def _open(self):
        rel = self._one()
        if rel:
            os.startfile(self.ctx.paths.abs(rel))

    def _edit_clip(self):
        rel = self._one()
        if rel and is_image(rel):
            self.notify("Only videos can be edited")
        elif rel:
            self.ctx.open_editor(rel)

    def _show_in_explorer(self):
        rel = self._one()
        if rel:
            subprocess.Popen(["explorer", "/select,", str(self.ctx.paths.abs(rel))])

    def _toggle_fav(self):
        self.ctx.actions.toggle_favorite(self.grid.selected_rels())

    def _edit_tags(self):
        self.ctx.actions.edit_tags(self.grid.selected_rels(), self)

    def _rename(self, rel: str | None):
        if not rel:
            return
        self.grid._stop_preview()
        old = rel.rpartition("/")[2]
        is_file = self.ctx.paths.abs(rel).is_file()
        shown = display_name(old) if is_file else old
        text, ok = QInputDialog.getText(self, "Rename", "New name:", text=shown)
        if not ok or not text.strip() or text.strip() == shown:
            return
        self.ctx.actions.release()  # again: the editor may have the file open
        try:
            new = self.ctx.library.rename(rel, text)
        except (ValueError, OSError) as e:
            self.notify(f"Rename failed: {e}")
            return
        self.rescan()
        if not is_file:
            self.tree.select(new, emit=False)
            self.refresh_grid()

    def _trash(self, rels: list[str]):
        self.ctx.actions.trash(rels)

    def _undo(self):
        self.ctx.actions.undo()

    def _move_to(self, rels: list[str], dest: str):
        self.grid.internal_drop = True
        self.ctx.actions.move(rels, dest)

    def _drop_folder(self) -> str:
        key = self.tree.current_key()
        return INBOX if key in VIRTUAL else key

    def _import_to(self, files, dest: str):
        ready, skipped = [], []
        for f in files:
            if not (is_clip_name(f.name) and f.is_file()):
                skipped.append(f.name)
            elif self.ctx.jobs.ready(f):
                ready.append(f)
            else:  # still rendering or downloading: a copy made now would never play
                self.ctx.jobs.import_when_ready(f, dest)
        if ready:
            try:
                rels = self.ctx.library.import_files(ready, dest)
            except OSError as e:
                self.notify(f"Import failed: {e}")
                return
            self._imported(uuid.uuid4().hex, rels)
            self.grid.select_rels(rels)
        if skipped:
            more = f" and {len(skipped) - 1} more" if len(skipped) > 1 else ""
            self.notify(f"Can't add {skipped[0]}{more}. Drop mp4 videos, or jpg, png, webp and gif pictures.")

    def _imported(self, job_id: str, rels: list):
        self.rescan()
        self.ctx.jobs.process(rels)
        dest = rels[0].rpartition("/")[0]
        what = display_name(rels[0]) if len(rels) == 1 else plural(len(rels))
        text = f"Added {what} to {self.tree.title(dest)}"
        self.notify(text)
        if dest == INBOX or job_id in self._dl_items:
            self._dl_row(job_id, "check", theme.GREEN, text, show=lambda: self._show_new(rels, job_id),
                         move=rels if dest == INBOX else None)
            QTimer.singleShot(20000, lambda: self._remove_dl(job_id))

    def _import_waiting(self, job_id: str, name: str):
        self._dl_row(job_id, "loader", theme.ACCENT_TEXT, f"Waiting for {name} to finish saving…",
                     cancel=lambda: self.ctx.jobs.cancel(job_id))

    def _pick_folder(self, button: QToolButton, job_id: str, rels: list):
        m = QMenu(self)
        self.ctx.actions.fill_folder_menu(m, lambda dest: self._file_away(job_id, rels, dest), self, inbox=False)
        m.exec(button.mapToGlobal(QPoint(0, button.height())))

    def _file_away(self, job_id: str, rels: list, dest: str):
        self._remove_dl(job_id)
        self._move_to(rels, dest)

    def _new_folder(self, parent: str):
        name, ok = QInputDialog.getText(self, "New folder", "Folder name:")
        if not ok or not name.strip():
            return
        try:
            rel = self.ctx.library.mkdir(parent, name)
        except (ValueError, OSError) as e:
            self.notify(f"Couldn't create folder: {e}")
            return
        self.rescan()
        self.tree.select(rel)

    def _grid_menu(self, pos):
        idx = self.grid.indexAt(pos)
        if not idx.isValid():
            return
        if not self.grid.selectionModel().isSelected(idx):
            self.grid.setCurrentIndex(idx)
        rels = self.grid.selected_rels()
        s = self.ctx.store
        all_fav = bool(rels) and all((s.get(r) and s.get(r).favorite) for r in rels)
        self.a_fav.setText("Unfavorite" if all_fav else "Favorite")
        self.a_open.setVisible(len(rels) == 1)
        self.a_rename.setVisible(len(rels) == 1)
        self.a_edit.setVisible(len(rels) == 1 and not is_image(rels[0]))
        m = QMenu(self)
        for a in (self.a_copy, self.a_edit, self.a_open, self.a_show, None, self.a_fav, self.a_tags, self.a_rename):
            m.addSeparator() if a is None else m.addAction(a)
        self.ctx.actions.fill_folder_menu(m.addMenu(theme.icon("folder"), "Move to"),
                                          lambda dest: self._move_to(self.grid.selected_rels(), dest), self)
        m.addSeparator()
        m.addAction(self.a_delete)
        m.exec(self.grid.viewport().mapToGlobal(pos))
        self.a_open.setVisible(True)
        self.a_edit.setVisible(True)
        self.a_rename.setVisible(True)

    # ---------- downloads and imports ----------

    def _download(self):
        url = self.link.text().strip()
        if not url:
            self.link.setFocus()
            return
        self.link.clear()
        self.ctx.jobs.download(url)

    def _dl_row(self, job_id: str, icon: str, color: str, text: str, tip: str = "", retry=None, show=None,
                move: list | None = None, cancel=None, edit=None):
        w = QWidget()
        w.setFixedHeight(36)
        old = self._dl_items.get(job_id)
        if old is None:
            self.downloads.insertWidget(0, w)
        else:
            self.downloads.replaceWidget(old, w)
            old.deleteLater()
        self._dl_items[job_id] = w
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(theme.pixmap(icon, color, 16))
        row.addWidget(ic)
        label = QLabel(text)
        label.setToolTip(tip or text)
        label.setMinimumWidth(80)
        row.addWidget(label, 1)
        w.label = label

        def tool(icon_name, tip_text, fn, text_label=""):
            b = QToolButton(objectName="ghost", toolTip=tip_text)
            b.setIcon(theme.icon(icon_name))
            if text_label:
                b.setText(" " + text_label)
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.clicked.connect(fn)
            row.addWidget(b)
            return b
        if move:
            put = tool("folder", "Move it to a folder", lambda: self._pick_folder(put, job_id, move), "Put in folder")
        if edit:
            tool("scissors", "Cut a clip out of it", edit, "Edit clip")
        if show:
            tool("latest", "Show it", show, "Show")
        if retry:
            def do_retry():
                self._remove_dl(job_id)
                retry()
            tool("retry", "Try again", do_retry, "Retry")
        if retry or show:
            tool("x", "Dismiss", lambda: self._remove_dl(job_id))
        if cancel:
            def do_cancel():
                cancel()
                self._remove_dl(job_id)
            tool("x", "Cancel", do_cancel)
        self.dl_card.setVisible(True)

    def _remove_dl(self, job_id: str):
        w = self._dl_items.pop(job_id, None)
        if w is not None:
            self.downloads.removeWidget(w)
            w.deleteLater()
        self.dl_card.setVisible(bool(self._dl_items))

    @staticmethod
    def _short_url(url: str) -> str:
        u = url.split("://", 1)[-1].split("?", 1)[0].removeprefix("www.")
        return u if len(u) <= 60 else u[:57] + "…"

    def _dl_started(self, job_id: str, url: str):
        youtube = is_youtube_url(url)
        self._dl_row(job_id, "loader", theme.ACCENT_TEXT, f"Downloading {'YouTube video' if youtube else self._short_url(url)}…",
                     url, cancel=(lambda: self.ctx.jobs.cancel(job_id)) if youtube else None)

    def _dl_progress(self, job_id: str, pct: int):
        w = self._dl_items.get(job_id)
        if w is not None:
            w.label.setText(f"Downloading YouTube video… {pct}%")

    def _dl_done(self, job_id: str, rels: list):
        folder = rels[0].rpartition("/")[0]
        from_youtube = folder == ArchivePaths.YOUTUBE
        kinds = {"photo" if is_image(r) else "video" for r in rels}
        what = plural(len(rels), kinds.pop() if len(kinds) == 1 else "file")
        self._dl_row(job_id, "check", theme.GREEN, f"Saved {what} to {self.tree.title(folder)}",
                     show=lambda: self._show_new(rels, job_id),
                     edit=(lambda: self.ctx.open_editor(rels[0])) if from_youtube else None)
        QTimer.singleShot(8000, lambda: self._remove_dl(job_id))
        self.rescan()
        self.grid.select_rels(rels)
        if from_youtube and self.isActiveWindow():  # it was fetched to be cut; don't pop up over another app
            self.ctx.open_editor(rels[0])

    def _show_new(self, rels: list, job_id: str):
        self._remove_dl(job_id)
        self.show_folder(LATEST)
        self.grid.select_rels(rels)
        self.grid.setFocus()

    def _dl_failed(self, job_id: str, msg: str, retry):
        first = msg.strip().splitlines()[0][:200] if msg.strip() else "Download failed"
        self._dl_row(job_id, "alert", theme.RED, first, msg.strip(), retry)

    # ---------- files dropped outside the grid and sidebar ----------

    def dragEnterEvent(self, e):
        if dropped_files(e.mimeData()):
            accept_copy(e)

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, e):
        files = dropped_files(e.mimeData())
        if files:
            accept_copy(e)
            self._import_to(files, self._drop_folder())

    def eventFilter(self, obj, e):
        # a text box would type a dropped file in as a file:/// address; pass it on to the window
        if e.type() == QEvent.DragEnter and dropped_files(e.mimeData()):
            e.ignore()
            return True
        return super().eventFilter(obj, e)

    # ---------- window ----------

    def closeEvent(self, e):
        if self.ctx.close_to_tray():
            e.ignore()
            self.hide()
        else:
            super().closeEvent(e)
