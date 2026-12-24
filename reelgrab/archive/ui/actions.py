"""clip actions shared by the main window and the tray flyout, so both behave the same."""

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QInputDialog, QMenu

from ..library import is_image
from ..paths import ArchivePaths
from ..sending import copy_to_clipboard


class ClipActions(QObject):
    notify = Signal(str)
    files_changed = Signal()  # something moved on disk: views should rescan
    clips_changed = Signal(list)  # metadata (favorite/tags) changed for these rels
    sent = Signal(list)  # copied for discord: repaint tiles, but don't reorder views mid-click

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.before_file_op: list = []  # e.g. stop hover previews, which hold files open on windows

    def release(self) -> None:
        for fn in self.before_file_op:
            fn()

    # ---------- sending ----------

    def copy(self, rels: list[str]) -> None:
        if not rels:
            return
        paths, warns = [], []
        for rel in rels:
            self.ctx.jobs.wait_shrunk(rel)
            p, w = self.ctx.sender.send_path(rel)
            paths.append(p)
            if w:
                warns.append(w)
        copy_to_clipboard(paths)
        self.ctx.sender.log(rels)
        self.sent.emit(rels)
        self.notify.emit(warns[0] if warns else f"Copied {len(rels)} clip(s) – paste in Discord (Ctrl+V)")

    # ---------- metadata ----------

    def toggle_favorite(self, rels: list[str]) -> None:
        if not rels:
            return
        s = self.ctx.store
        fav = not all((s.get(r) and s.get(r).favorite) for r in rels)
        for r in rels:
            s.set_favorite(r, fav)
        self.clips_changed.emit(rels)

    def edit_tags(self, rels: list[str], parent=None) -> None:
        if not rels:
            return
        c = self.ctx.store.get(rels[0])
        text, ok = QInputDialog.getText(parent, "Tags", "Comma-separated tags:", text=", ".join(c.tags) if c else "")
        if ok:
            for r in rels:
                self.ctx.store.set_tags(r, text.split(","))
            self.clips_changed.emit(rels)

    # ---------- files ----------

    def move(self, rels: list[str], dest: str) -> None:
        if not rels:
            return
        self.release()
        try:
            self.ctx.library.move(rels, dest)
        except (ValueError, OSError) as e:
            self.notify.emit(f"Move failed: {e}")
            return
        self.files_changed.emit()
        self.notify.emit(f"Moved {len(rels)} clip(s) to {dest} – Ctrl+Z to undo")

    def trash(self, rels: list[str]) -> None:
        rels = [r for r in rels if r and r != ArchivePaths.INBOX]
        if not rels:
            return
        self.release()
        try:
            self.ctx.library.trash(rels)
        except OSError as e:
            self.notify.emit(f"Delete failed: {e}")
            return
        self.files_changed.emit()
        self.notify.emit(f"Moved {len(rels)} item(s) to trash – Ctrl+Z to undo")

    def undo(self) -> None:
        self.release()
        if self.ctx.library.undo():
            self.files_changed.emit()
            self.notify.emit("Undone")
        else:
            self.notify.emit("Nothing to undo")

    # ---------- menus ----------

    def fill_folder_menu(self, m: QMenu, pick, parent, inbox: bool = True) -> None:
        """every folder and "New folder…"; pick(rel) gets the one that was chosen."""
        from . import theme
        if inbox:
            m.addAction(theme.icon("inbox"), "Inbox", lambda: pick(ArchivePaths.INBOX))
        for rel in self.ctx.library.folders():
            if rel != ArchivePaths.INBOX:
                m.addAction(theme.icon("folder"), "    " * rel.count("/") + rel.rpartition("/")[2],
                            lambda r=rel: pick(r))

        def make():
            name, ok = QInputDialog.getText(parent, "New folder", "Folder name:")
            if not ok or not name.strip():
                return
            try:
                rel = self.ctx.library.mkdir("", name)
            except (ValueError, OSError) as e:
                self.notify.emit(f"Couldn't create folder: {e}")
                return
            pick(rel)
        m.addSeparator()
        m.addAction(theme.icon("folder-plus"), "New folder…", make)

    def menu(self, rels: list[str], parent) -> QMenu:
        from . import theme
        m = QMenu(parent)
        m.addAction(theme.icon("copy"), "Copy for Discord", lambda: self.copy(rels))
        if len(rels) == 1 and not is_image(rels[0]):
            m.addAction(theme.icon("scissors"), "Edit clip…", lambda: self.ctx.open_editor(rels[0]))
        s = self.ctx.store
        fav = all((s.get(r) and s.get(r).favorite) for r in rels)
        m.addAction(theme.icon("star"), "Unfavorite" if fav else "Favorite", lambda: self.toggle_favorite(rels))
        m.addAction(theme.icon("tag"), "Tags…", lambda: self.edit_tags(rels, parent))
        self.fill_folder_menu(m.addMenu(theme.icon("folder"), "Move to"), lambda dest: self.move(rels, dest), parent)
        m.addSeparator()
        m.addAction(theme.icon("trash", theme.RED), "Delete", lambda: self.trash(rels))
        return m
