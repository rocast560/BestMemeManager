"""left rail: the library views (latest, favorites, recently sent, inbox) and the real folders,
with counts. also a drop target for moves and imports."""

from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QHBoxLayout, QMenu, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QToolButton, QTreeWidget, QTreeWidgetItem, QWidget)

from ..library import is_clip_name
from ..paths import ArchivePaths
from ..sending import RELS_MIME
from . import theme

LATEST, FAVORITES, RECENT, INBOX = "@latest", "@favorites", "@recent", ArchivePaths.INBOX
VIRTUAL = (LATEST, FAVORITES, RECENT)  # views, not folders: a drop on them lands in the inbox
PINNED = [(LATEST, "Latest", "latest"), (FAVORITES, "Favorites", "star"),
          (RECENT, "Recently sent", "sent"), (INBOX, "Inbox", "inbox")]
TITLES = {k: label for k, label, _ in PINNED}
KeyRole = Qt.UserRole + 1
KindRole = Qt.UserRole + 2  # "section", "hint" or None for a real row
CountRole = Qt.UserRole + 3


class _RailDelegate(QStyledItemDelegate):
    """section labels and hints draw themselves; real rows get their count on the right."""

    def sizeHint(self, option, index):
        kind = index.data(KindRole)
        return QSize(option.rect.width(), 36 if kind == "section" else 32)

    def paint(self, p, option, index):
        kind = index.data(KindRole)
        if kind == "section":
            p.save()
            f = theme.font(11, QFont.DemiBold)
            f.setLetterSpacing(QFont.AbsoluteSpacing, 1.0)
            p.setFont(f)
            p.setPen(QColor(theme.MUTED))
            r = option.rect.adjusted(6, 0, 0, -6)
            p.drawText(r, Qt.AlignLeft | Qt.AlignBottom, index.data(Qt.DisplayRole).upper())
            p.restore()
            return
        if kind == "hint":
            p.save()
            p.setFont(theme.font(theme.SMALL_PX))
            p.setPen(QColor(theme.MUTED))
            p.drawText(option.rect.adjusted(8, 0, -8, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data(Qt.DisplayRole))
            p.restore()
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        count = index.data(CountRole)
        text = str(count) if count else ""
        if text:  # keep the name clear of the count
            room = opt.rect.width() - opt.decorationSize.width() - 64
            opt.text = QFontMetrics(opt.font).elidedText(opt.text, Qt.ElideRight, max(24, room))
        w = opt.widget
        (w.style() if w else QApplication.style()).drawControl(QStyle.CE_ItemViewItem, opt, p, w)
        if text:
            p.save()
            p.setFont(theme.font(theme.SMALL_PX))
            sel = opt.state & QStyle.State_Selected
            p.setPen(QColor(theme.FG2 if sel else theme.MUTED))
            p.drawText(QRect(opt.rect.right() - 52, opt.rect.top(), 42, opt.rect.height()),
                       Qt.AlignRight | Qt.AlignVCenter, text)
            p.restore()


class FolderTree(QTreeWidget):
    folder_selected = Signal(str)
    clips_dropped = Signal(list, str)  # rels, dest folder
    files_dropped = Signal(list, str)  # external paths, dest folder
    new_folder = Signal(str)  # parent folder ("" = root)
    rename_folder = Signal(str)
    delete_folder = Signal(str)
    open_folder = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setIndentation(14)
        self.setIconSize(QSize(16, 16))
        self.setItemDelegate(_RailDelegate(self))
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.currentItemChanged.connect(self._changed)
        self.folder_items: dict[str, QTreeWidgetItem] = {}
        self._pinned: dict[str, QTreeWidgetItem] = {}
        self._counts: dict[str, int] = {}

    def drawRow(self, p, option, index):
        # one pill across the whole row (qt would paint the indent and the item as two pieces)
        it = self.itemFromIndex(index)
        if it is not None and it.data(0, KindRole) is None:
            sel = self.selectionModel().isSelected(index)
            pos = self.viewport().mapFromGlobal(QCursor.pos())
            hover = self.viewport().underMouse() and self.indexAt(pos) == index
            if sel or hover:
                p.save()
                p.setRenderHint(QPainter.Antialiasing)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(theme.ACCENT_SOFT_HOVER if sel and hover else theme.ACCENT_SOFT if sel else theme.HOVER))
                p.drawRoundedRect(QRectF(option.rect).adjusted(0, 1, 0, -1), 6, 6)
                p.restore()
        super().drawRow(p, option, index)

    def drawBranches(self, p, rect, index):
        # only the chevron of a folder with subfolders: no selection fill out here, so rows stay clean pills
        it = self.itemFromIndex(index)
        if it is None or not it.childCount():
            return
        size = 12
        x = rect.right() - self.indentation() + (self.indentation() - size) // 2 + 4
        y = rect.top() + (rect.height() - size) // 2
        p.drawPixmap(x, y, theme.pixmap("chevron-down" if it.isExpanded() else "chevron-right", theme.MUTED, size))

    def _changed(self, cur, _prev):
        if cur is not None and cur.data(0, KeyRole):
            self.folder_selected.emit(cur.data(0, KeyRole))

    # ---------- building ----------

    def _section(self, label: str, with_add: bool = False) -> QTreeWidgetItem:
        it = QTreeWidgetItem([label])
        it.setData(0, KindRole, "section")
        it.setFlags(Qt.ItemIsEnabled)
        self.addTopLevelItem(it)
        if with_add:
            w = QWidget()
            row = QHBoxLayout(w)
            row.setContentsMargins(0, 6, 2, 0)
            row.addStretch(1)
            add = QToolButton(objectName="ghost", toolTip="New folder")
            add.setIcon(theme.icon("plus", theme.MUTED, 14))
            add.setFixedSize(24, 24)
            add.clicked.connect(lambda: self.new_folder.emit(""))
            row.addWidget(add)
            self.setItemWidget(it, 0, w)
        return it

    def _row(self, key: str, label: str, icon: str, parent: QTreeWidgetItem | None = None) -> QTreeWidgetItem:
        it = QTreeWidgetItem([label])
        it.setData(0, KeyRole, key)
        it.setData(0, CountRole, self._counts.get(key, 0))
        it.setIcon(0, theme.icon(icon, theme.MUTED, 16, active=theme.ACCENT_TEXT))
        it.setToolTip(0, key if not key.startswith("@") else "")
        if parent is None:
            self.addTopLevelItem(it)
        else:
            parent.addChild(it)
        return it

    def refresh(self, folders: list[str]) -> None:
        current = self.currentItem().data(0, KeyRole) if self.currentItem() else None
        expanded = {k for k, it in self.folder_items.items() if it.isExpanded()}
        self.blockSignals(True)
        self.clear()
        self.folder_items.clear()
        self._pinned.clear()
        self._section("Library")
        for key, label, icon in PINNED:
            self._pinned[key] = self._row(key, label, icon)
        self._section("Folders", with_add=True)
        shown = 0
        for rel in folders:
            if rel == INBOX or rel.startswith(INBOX + "/"):
                continue
            parent_rel, _, name = rel.rpartition("/")
            self.folder_items[rel] = self._row(rel, name, "folder", self.folder_items.get(parent_rel))
            shown += 1
        if not shown:
            hint = QTreeWidgetItem(["Press + to make a folder"])
            hint.setData(0, KindRole, "hint")
            hint.setFlags(Qt.ItemIsEnabled)
            self.addTopLevelItem(hint)
        for k in expanded:
            if k in self.folder_items:
                self.folder_items[k].setExpanded(True)
        self.blockSignals(False)
        keep = current if current in self.folder_items or current in self._pinned else LATEST
        self.select(keep, emit=False)

    def set_counts(self, counts: dict[str, int]) -> None:
        self._counts = dict(counts)
        for key, it in list(self._pinned.items()) + list(self.folder_items.items()):
            it.setData(0, CountRole, self._counts.get(key, 0))
        self.viewport().update()

    def current_key(self) -> str:
        it = self.currentItem()
        key = it.data(0, KeyRole) if it else None
        return key or LATEST

    def title(self, key: str | None = None) -> str:
        key = key or self.current_key()
        return TITLES.get(key, key)

    def select(self, key: str, emit: bool = True) -> None:
        it = self.folder_items.get(key) or self._pinned.get(key)
        if it is None:
            return
        self.blockSignals(not emit)
        self.setCurrentItem(it)
        p = it.parent()
        while p:
            p.setExpanded(True)
            p = p.parent()
        self.blockSignals(False)

    # ---------- drops ----------

    def _key_at(self, pos) -> str | None:
        it = self.itemAt(pos)
        return it.data(0, KeyRole) if it is not None else None

    def _target(self, pos) -> str | None:
        key = self._key_at(pos)
        if key is None:
            return None
        return INBOX if key in VIRTUAL else key

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(RELS_MIME) or e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        key = self._key_at(e.position().toPoint())
        internal = e.mimeData().hasFormat(RELS_MIME)
        if key is None or (internal and key in VIRTUAL):
            e.ignore()
            return
        e.setDropAction(Qt.CopyAction)
        e.accept()

    def dropEvent(self, e):
        dest = self._target(e.position().toPoint())
        if dest is None:
            e.ignore()
            return
        md = e.mimeData()
        if md.hasFormat(RELS_MIME):
            rels = bytes(md.data(RELS_MIME)).decode("utf-8").split("\n")
            self.clips_dropped.emit([r for r in rels if r], dest)
        else:
            files = [Path(u.toLocalFile()) for u in md.urls() if u.isLocalFile()]
            files = [f for f in files if is_clip_name(f.name) and f.is_file()]
            if files:
                self.files_dropped.emit(files, dest)
        e.setDropAction(Qt.CopyAction)
        e.accept()

    # ---------- context menu ----------

    def _menu(self, pos):
        it = self.itemAt(pos)
        key = it.data(0, KeyRole) if it else None
        section = it is not None and it.data(0, KindRole) == "section"
        m = QMenu(self)
        if key is None and not section and it is not None:
            return
        if key is None or key not in VIRTUAL:
            parent = "" if key in (None, INBOX) else key
            m.addAction(theme.icon("folder-plus"), "New folder" if not parent else "New folder inside",
                        lambda: self.new_folder.emit(parent))
        if key and key not in VIRTUAL and key != INBOX:
            m.addAction(theme.icon("pencil"), "Rename", lambda: self.rename_folder.emit(key))
        if key and key not in VIRTUAL:
            m.addAction(theme.icon("explorer"), "Open in Explorer", lambda: self.open_folder.emit(key))
        if key and key not in VIRTUAL and key != INBOX:
            m.addSeparator()
            m.addAction(theme.icon("trash", theme.RED), "Delete folder", lambda: self.delete_folder.emit(key))
        if not m.isEmpty():
            m.exec(self.viewport().mapToGlobal(pos))
