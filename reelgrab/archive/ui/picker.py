"""hotkey quick-picker: type, arrow, enter -> clip is pasted into whatever window you came from."""

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QImageReader, QPainter,
                           QPainterPath, QPixmap)
from PySide6.QtWidgets import (QFrame, QLabel, QLineEdit, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from .. import win32
from ..library import display_name, is_image
from ..sending import copy_to_clipboard
from . import theme

MAX_RESULTS = 8
RelRole = Qt.UserRole + 1
WhereRole = Qt.UserRole + 2
PixRole = Qt.UserRole + 3
ROW_H = 74


class _RowDelegate(QStyledItemDelegate):
    """thumbnail, name and folder; the selected row is a soft purple pill."""

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), ROW_H)

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = option.rect.adjusted(0, 2, 0, -2)
        if option.state & QStyle.State_Selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT_SOFT))
            p.drawRoundedRect(QRectF(r), theme.RADIUS, theme.RADIUS)
        box = QRect(r.left() + 10, r.top() + 4, 40, r.height() - 8)
        path = QPainterPath()
        path.addRoundedRect(QRectF(box), 5, 5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.WELL))
        p.drawPath(path)
        pm = index.data(PixRole)
        if isinstance(pm, QPixmap) and not pm.isNull():
            w, h = pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio()
            p.setClipPath(path)
            p.drawPixmap(QRectF(box.left() + (box.width() - w) / 2, box.top() + (box.height() - h) / 2, w, h),
                         pm, QRectF(pm.rect()))
            p.setClipping(False)
        x = box.right() + 14
        text_w = r.right() - x - 10
        name_f, where_f = theme.font(15, QFont.Medium), theme.font(theme.SMALL_PX)
        p.setFont(name_f)
        p.setPen(QColor(theme.WHITE if option.state & QStyle.State_Selected else theme.FG))
        mid = r.center().y()
        p.drawText(QRect(x, mid - 22, text_w, 22), Qt.AlignLeft | Qt.AlignBottom,
                   QFontMetrics(name_f).elidedText(index.data(Qt.DisplayRole), Qt.ElideRight, text_w))
        p.setFont(where_f)
        p.setPen(QColor(theme.MUTED))
        p.drawText(QRect(x, mid + 2, text_w, 18), Qt.AlignLeft | Qt.AlignTop, index.data(WhereRole))
        p.restore()


class Picker(QWidget):
    def __init__(self, ctx):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.ctx = ctx
        self.prev_hwnd = 0
        self.setObjectName("picker")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(540)
        panel = QFrame(objectName="panel")
        panel.setStyleSheet(f"QFrame#panel {{ border-color: {theme.ACCENT}; }}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)
        self.search = QLineEdit(objectName="hero", placeholderText="Search memes")
        self.search.addAction(theme.icon("search", theme.MUTED), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(lambda _: self.refresh())
        self.search.installEventFilter(self)
        self.list = QListWidget(objectName="results")
        self.list.setItemDelegate(_RowDelegate(self.list))
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemActivated.connect(lambda _: self.send_current(paste=self.ctx.settings.auto_paste))
        self.list.itemClicked.connect(lambda _: self.send_current(paste=self.ctx.settings.auto_paste))
        self.hint = QLabel("Enter paste  ·  Shift+Enter copy only  ·  Esc close", objectName="status")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)
        lay.addWidget(self.search)
        lay.addWidget(self.list)
        lay.addWidget(self.hint)

    def _rels(self) -> list[str]:
        s = self.ctx.store
        text = self.search.text().strip()
        if text:
            return [c.rel_path for c in s.search(text)][:MAX_RESULTS]
        seen, out = set(), []
        for c in s.favorites() + s.recent() + s.latest(MAX_RESULTS):
            if c.rel_path not in seen:
                seen.add(c.rel_path)
                out.append(c.rel_path)
        return out[:MAX_RESULTS]

    def _thumb(self, rel: str) -> QPixmap | None:
        try:
            src = self.ctx.paths.abs(rel) if is_image(rel) else self.ctx.jobs.thumb_path(rel)
        except OSError:
            return None
        if not src.exists():
            return None
        dpr = theme._dpr()
        reader = QImageReader(str(src))
        reader.setAutoTransform(True)
        if reader.size().isValid():
            reader.setScaledSize(reader.size().scaled(QSize(round(40 * dpr), round(62 * dpr)), Qt.KeepAspectRatio))
        img = reader.read()
        if img.isNull():
            return None
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        return pm

    def refresh(self) -> None:
        self.list.clear()
        for rel in self._rels():
            folder = rel.rpartition("/")[0]
            where = "Inbox" if folder in ("", "_inbox") else folder.replace("/", " / ")
            it = QListWidgetItem(display_name(rel))
            it.setData(RelRole, rel)
            it.setData(WhereRole, where)
            it.setData(PixRole, self._thumb(rel))
            it.setSizeHint(QSize(0, ROW_H))
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)
        rows = max(1, self.list.count())
        self.list.setFixedHeight(min(rows, MAX_RESULTS) * ROW_H + 4)
        self.adjustSize()

    def popup(self, prev_hwnd: int = 0) -> None:
        self.prev_hwnd = prev_hwnd
        self.search.clear()
        self.refresh()
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = screen.availableGeometry()
        self.move(g.center().x() - self.width() // 2, g.top() + g.height() // 4)
        self.show()
        self.raise_()
        self.activateWindow()
        win32.focus_window(int(self.winId()))
        self.search.setFocus()

    def send_current(self, paste: bool) -> None:
        it = self.list.currentItem()
        if it is None:
            return
        rel = it.data(RelRole)
        self.ctx.jobs.wait_shrunk(rel)
        path, warn = self.ctx.sender.send_path(rel)
        copy_to_clipboard([path])
        self.ctx.sender.log([rel])
        self.hide()
        if warn:
            self.ctx.notify(warn)
        if paste and self.prev_hwnd:
            win32.focus_window(self.prev_hwnd)
            QTimer.singleShot(150, win32.send_ctrl_v)

    def eventFilter(self, obj, e):
        if obj is self.search and e.type() == QEvent.KeyPress:
            k = e.key()
            if k in (Qt.Key_Down, Qt.Key_Up):
                row = self.list.currentRow() + (1 if k == Qt.Key_Down else -1)
                if 0 <= row < self.list.count():
                    self.list.setCurrentRow(row)
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                shift = bool(e.modifiers() & Qt.ShiftModifier)
                self.send_current(paste=self.ctx.settings.auto_paste and not shift)
                return True
            if k == Qt.Key_Escape:
                self.hide()
                return True
        return super().eventFilter(obj, e)

    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange and not self.isActiveWindow() and self.isVisible():
            self.hide()
        super().changeEvent(e)
