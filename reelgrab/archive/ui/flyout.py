"""compact tray window: click the tray icon, find a clip, click it, paste in discord."""

import time

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QAction, QCursor, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QTabBar,
                               QToolButton, QVBoxLayout, QWidget)

from .. import win32
from ..paths import ArchivePaths
from . import theme
from .grid import ClipGrid
from .icons import app_icon

W, H = 380, 560
TABS = [("latest", "Latest"), ("favorites", "Favorites"), ("recent", "Sent"), ("folder", "Folder")]


def place(anchor: QRect | None, g: QRect) -> QRect:
    """where the panel goes: above (or below) the tray icon, always inside the screen area g."""
    h = min(H, g.height() - 8)
    valid = anchor is not None and anchor.isValid() and not anchor.isEmpty()
    if valid:
        x = anchor.center().x() - W // 2
        y = anchor.top() - h - 8 if anchor.center().y() > g.center().y() else anchor.bottom() + 8
    else:
        x, y = g.right() - W - 12, g.bottom() - h - 12
    x = max(g.left() + 4, min(x, g.right() - W - 4))
    y = max(g.top() + 4, min(y, g.bottom() - h - 4))
    return QRect(x, y, W, h)


class Flyout(QWidget):
    def __init__(self, ctx):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.ctx = ctx
        self.setObjectName("flyout")
        self.setAttribute(Qt.WA_TranslucentBackground)  # the panel inside draws the rounded card
        self.setFixedSize(W, H)
        self._hidden_at = 0.0

        panel = QFrame(objectName="panel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)

        head = QHBoxLayout()
        head.setContentsMargins(2, 0, 0, 0)
        head.setSpacing(8)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(QSize(20, 20), self.devicePixelRatioF()))
        head.addWidget(logo)
        head.addWidget(QLabel("BestMemeManager", objectName="brand"), 1)
        full = QToolButton(objectName="ghost", toolTip="Open the full window")
        full.setIcon(theme.icon("open"))
        full.clicked.connect(self._open_full)
        head.addWidget(full)

        self.link = QLineEdit(placeholderText="Paste an Instagram, TikTok or YouTube link")
        self.link.addAction(theme.icon("link", theme.MUTED), QLineEdit.LeadingPosition)
        self.link.returnPressed.connect(self._download)
        self.search = QLineEdit(placeholderText="Search memes")
        self.search.addAction(theme.icon("search", theme.MUTED), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.refresh())
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        for _, label in TABS:
            self.tabs.addTab(label)
        self.tabs.currentChanged.connect(lambda _: self._tab_changed())
        self.folder_box = QComboBox()
        self.folder_box.currentIndexChanged.connect(lambda _: self._folder_changed())
        self.grid = ClipGrid(ctx, compact=True)
        self.grid.clicked.connect(lambda idx: self.ctx.actions.copy([self.grid.model().rel_at(idx.row())]))
        self.grid.model().warn.connect(self.show_status)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._menu)
        self.status = QLabel("Click a meme to copy it, or drag it into Discord", objectName="status")
        self.status.setWordWrap(True)

        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)
        lay.addLayout(head)
        lay.addWidget(self.link)
        lay.addWidget(self.search)
        lay.addWidget(self.tabs)
        lay.addWidget(self.folder_box)
        lay.addWidget(self.grid, 1)
        lay.addWidget(self.status)

        undo = QAction(self, shortcut=QKeySequence("Ctrl+Z"), triggered=lambda: self.ctx.actions.undo())
        self.addAction(undo)
        esc = QAction(self, shortcut=QKeySequence("Esc"), triggered=self.hide)
        self.addAction(esc)

        ctx.jobs.download_started.connect(lambda _id, url: self.show_status("Downloading…"))
        ctx.jobs.download_done.connect(self._dl_done)
        ctx.jobs.download_failed.connect(lambda _id, msg, _retry: self.show_status(msg.strip().splitlines()[0][:160]
                                                                                  if msg.strip() else "Download failed"))
        ctx.jobs.clip_processed.connect(self.grid.model().refresh_rel)

        self.reload_folders()
        self._tab_changed()

    # ---------- content ----------

    def current_tab(self) -> str:
        return TABS[max(0, self.tabs.currentIndex())][0]

    def set_tab(self, key: str) -> None:
        self.tabs.setCurrentIndex([k for k, _ in TABS].index(key))
        self._tab_changed()

    def reload_folders(self) -> None:
        want = self.folder_box.currentData() or self.ctx.settings.flyout_folder or ArchivePaths.INBOX
        self.folder_box.blockSignals(True)
        self.folder_box.clear()
        for rel in [ArchivePaths.INBOX] + [f for f in self.ctx.library.folders() if f != ArchivePaths.INBOX]:
            label = "Inbox" if rel == ArchivePaths.INBOX else "    " * rel.count("/") + rel.rpartition("/")[2]
            self.folder_box.addItem(theme.icon("inbox" if rel == ArchivePaths.INBOX else "folder"), label, rel)
        i = self.folder_box.findData(want)
        self.folder_box.setCurrentIndex(i if i >= 0 else 0)
        self.folder_box.blockSignals(False)

    def refresh(self) -> None:
        s = self.ctx.store
        text = self.search.text().strip()
        tab = self.current_tab()
        if text:
            rels = [c.rel_path for c in s.search(text)]
            self.grid.empty_text = ("No matches", "Try another name or tag.")
        elif tab == "latest":
            rels = [c.rel_path for c in s.latest()]
            self.grid.empty_text = ("Nothing here yet", "Paste a link above to grab your first meme.")
        elif tab == "favorites":
            rels = [c.rel_path for c in s.favorites()]
            self.grid.empty_text = ("No favorites yet", "Right-click a meme and pick Favorite.")
        elif tab == "recent":
            rels = [c.rel_path for c in s.recent()]
            self.grid.empty_text = ("Nothing sent yet", "Click a meme to copy it for Discord.")
        else:
            order = self.ctx.settings.sort if self.ctx.settings.sort in ("new", "name") else "new"
            rels = self.ctx.library.clips_in(self.folder_box.currentData() or ArchivePaths.INBOX, order=order)
            self.grid.empty_text = ("This folder is empty", "")
        self.grid.model().set_rels(rels)
        self.grid.viewport().update()

    def files_changed(self) -> None:
        self.reload_folders()
        self.refresh()

    def clips_changed(self, rels: list) -> None:
        if self.current_tab() in ("favorites", "recent") and not self.search.text().strip():
            self.refresh()
        else:
            for r in rels:
                self.grid.model().refresh_rel(r)

    def show_status(self, msg: str) -> None:
        self.status.setText(msg)

    def _tab_changed(self) -> None:
        self.folder_box.setVisible(self.current_tab() == "folder")
        self.refresh()

    def _folder_changed(self) -> None:
        rel = self.folder_box.currentData()
        if rel and rel != self.ctx.settings.flyout_folder:
            self.ctx.settings.flyout_folder = rel
            try:
                self.ctx.settings.save()
            except OSError:
                pass
        self.refresh()

    def _menu(self, pos) -> None:
        idx = self.grid.indexAt(pos)
        if not idx.isValid():
            return
        if not self.grid.selectionModel().isSelected(idx):
            self.grid.setCurrentIndex(idx)
        rels = self.grid.selected_rels()
        self.ctx.actions.menu(rels, self).exec(self.grid.viewport().mapToGlobal(pos))

    def _download(self) -> None:
        url = self.link.text().strip()
        if url:
            self.link.clear()
            self.ctx.jobs.download(url)

    def _dl_done(self, _id: str, rels: list) -> None:
        if rels and rels[0].startswith(ArchivePaths.YOUTUBE + "/"):
            self.show_status("Saved to YouTube. Right-click it and pick Edit clip to cut it.")
        else:
            self.show_status(f"Saved {len(rels)} to Inbox. It's first under Latest.")
        self.files_changed()

    def _open_full(self) -> None:
        self.hide()
        self.ctx.show_window()

    # ---------- showing / hiding ----------

    def toggle(self, anchor: QRect | None) -> None:
        # clicking the tray icon while open first deactivates (hides) us; don't reopen on that click
        if self.isVisible() or time.monotonic() - self._hidden_at < 0.35:
            self.hide()
            return
        self.popup(anchor)

    def popup(self, anchor: QRect | None) -> None:
        valid = anchor is not None and anchor.isValid() and not anchor.isEmpty()
        screen = (QGuiApplication.screenAt(anchor.center()) if valid else None) \
            or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        r = place(anchor, screen.availableGeometry())
        self.setFixedSize(r.size())
        self.move(r.topLeft())
        self.reload_folders()
        self.refresh()
        self.show()
        self.raise_()
        self.activateWindow()
        win32.focus_window(int(self.winId()))
        self.search.setFocus()

    def hideEvent(self, e):
        self._hidden_at = time.monotonic()
        self.grid._stop_preview()
        super().hideEvent(e)

    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange and self.isVisible() and not self.isActiveWindow():
            active = QApplication.activeWindow()
            busy = QApplication.activeModalWidget() or QApplication.activePopupWidget()
            if not busy and not (active is not None and active is not self and self.isAncestorOf(active)):
                self.hide()
        super().changeEvent(e)
