"""thumbnail grid: model, tile painter, hover preview and drag-out."""

from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetrics, QImageReader, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate

from ..library import display_name, is_clip_name, is_image, media_ext
from ..sending import RELS_MIME, make_mime
from ..store import Clip
from . import theme

TILE_W, TILE_H = 188, 344
IMG_H = 244
# tray flyout: 3 columns in a 380px window, name only
COMPACT = {"tile_w": 112, "tile_h": 196, "img_h": 150, "tags": False, "preview": False}
FULL = {"tile_w": TILE_W, "tile_h": TILE_H, "img_h": IMG_H, "tags": True, "preview": True}
ClipRole = Qt.UserRole + 1
OUTER, INNER = 5, 6  # gap around a tile, padding inside it


def fmt_duration(sec: float | None) -> str:
    if not sec:
        return ""
    sec = int(round(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def fmt_size(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, n // 1024)} KB"


def kind_label(rel: str) -> str:
    return "GIF" if media_ext(rel) == ".gif" else "Photo"


def image_rect(tile: QRect, size: dict) -> QRect:
    r = tile.adjusted(OUTER, OUTER, -OUTER, -OUTER)
    return QRect(r.left() + INNER, r.top() + INNER, r.width() - 2 * INNER, size["img_h"])


class ClipModel(QAbstractListModel):
    warn = Signal(str)

    def __init__(self, ctx, size: dict = FULL):
        super().__init__()
        self.ctx = ctx
        self.size = size
        self.rels: list[str] = []
        self._clips: dict[str, Clip] = {}
        self._pix: dict[str, QPixmap] = {}

    def set_rels(self, rels: list[str]) -> None:
        self.beginResetModel()
        self.rels = list(rels)
        self._clips.clear()
        self.endResetModel()

    def rel_at(self, row: int) -> str:
        return self.rels[row]

    def clip(self, rel: str) -> Clip:
        c = self._clips.get(rel)
        if c is None:
            c = self.ctx.store.get(rel)
            if c is None:
                try:
                    st = self.ctx.paths.abs(rel).stat()
                    c = Clip(rel, st.st_size, st.st_mtime)
                except OSError:
                    c = Clip(rel, 0, 0)
            self._clips[rel] = c
        return c

    def pixmap(self, rel: str) -> QPixmap | None:
        """the tile picture at the screen's pixel density: a photo itself, a clip's thumbnail."""
        try:
            thumb = self.ctx.jobs.thumb_path(rel)
        except OSError:
            return None
        src = self.ctx.paths.abs(rel) if is_image(rel) else thumb
        key = f"{thumb.name}|{src.suffix}|{self.size['tile_w']}"
        pm = self._pix.get(key)
        if pm is None and src.exists():
            dpr = theme._dpr()
            box = QSize(round((self.size["tile_w"] - 2 * (OUTER + INNER)) * dpr), round(self.size["img_h"] * dpr))
            reader = QImageReader(str(src))
            reader.setAutoTransform(True)
            if reader.size().isValid():
                reader.setScaledSize(reader.size().scaled(box, Qt.KeepAspectRatio))
            img = reader.read()
            if not img.isNull():
                pm = QPixmap.fromImage(img)
                if pm.width() > box.width() or pm.height() > box.height():
                    pm = pm.scaled(box, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                pm.setDevicePixelRatio(dpr)
                self._pix[key] = pm
        return pm

    def refresh_rel(self, rel: str) -> None:
        if rel in self.rels:
            self._clips.pop(rel, None)
            row = self.rels.index(rel)
            self.dataChanged.emit(self.index(row), self.index(row))

    # ---------- qt model api ----------

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rels)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        rel = self.rels[index.row()]
        if role == Qt.DisplayRole:
            return self.clip(rel).name
        if role == ClipRole:
            return self.clip(rel)
        if role == Qt.ToolTipRole:
            c = self.clip(rel)
            tags = f"\ntags: {', '.join(c.tags)}" if c.tags else ""
            sent = f"\nsent {c.send_count}x" if c.send_count else ""
            return f"{rel}\n{fmt_size(c.size)}{sent}{tags}"
        return None

    def flags(self, index):
        base = super().flags(index)
        return base | Qt.ItemIsDragEnabled if index.isValid() else base

    def mimeTypes(self):
        return ["text/uri-list", RELS_MIME]

    def mimeData(self, indexes):
        rels = [self.rels[i.row()] for i in indexes if i.isValid()]
        paths, warns = [], []
        for rel in rels:
            p, w = self.ctx.sender.send_path(rel)
            paths.append(p)
            if w:
                warns.append(w)
        if warns:
            self.warn.emit(warns[0])
        return make_mime(paths, rels)

    def supportedDragActions(self):
        # copy only: a move-drop onto explorer would otherwise take the file out of the archive
        return Qt.CopyAction


class ClipDelegate(QStyledItemDelegate):
    def __init__(self, ctx, parent=None, size: dict = FULL):
        super().__init__(parent)
        self.ctx = ctx
        self.size = size
        self.name_font = theme.font(13, QFont.Medium)
        self.small_font = theme.font(theme.SMALL_PX)
        self.badge_font = theme.font(11, QFont.Medium)

    def sizeHint(self, option, index):
        return QSize(self.size["tile_w"], self.size["tile_h"])

    def _pill(self, p: QPainter, rect: QRect, text: str, bg: QColor, fg: QColor, radius: float) -> None:
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(rect), radius, radius)
        p.setPen(fg)
        p.drawText(rect, Qt.AlignCenter, text)

    def paint(self, p: QPainter, option, index):
        model: ClipModel = index.model()
        rel = model.rel_at(index.row())
        clip: Clip = index.data(ClipRole)
        full = self.size["tags"]
        r = option.rect.adjusted(OUTER, OUTER, -OUTER, -OUTER)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)

        # card
        fill = theme.ACCENT_SOFT if selected else theme.HOVER if hover else theme.POP
        p.setPen(QPen(QColor(theme.ACCENT_HOVER), 2) if selected else Qt.NoPen)
        p.setBrush(QColor(fill))
        p.drawRoundedRect(QRectF(r).adjusted(1, 1, -1, -1) if selected else QRectF(r), theme.RADIUS, theme.RADIUS)

        # picture, letterboxed on the well and clipped to rounded corners
        img = image_rect(option.rect, self.size)
        path = QPainterPath()
        path.addRoundedRect(QRectF(img), 6, 6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.WELL))
        p.drawPath(path)
        pm = model.pixmap(rel)
        if pm:
            w, h = pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio()
            p.save()
            p.setClipPath(path)
            p.drawPixmap(QRectF(img.left() + (img.width() - w) / 2, img.top() + (img.height() - h) / 2, w, h),
                         pm, QRectF(pm.rect()))
            p.restore()
        else:
            p.drawPixmap(img.center().x() - 10, img.center().y() - 10,
                         theme.pixmap("image" if is_image(rel) else "play", theme.BORDER_STRONG, 20))

        # badges on the picture
        p.setFont(self.badge_font)
        fm = QFontMetrics(self.badge_font)
        dark = QColor(0, 0, 0, 170)
        kind = fmt_duration(clip.duration) if not is_image(rel) else kind_label(rel)
        if kind:
            bw = fm.horizontalAdvance(kind) + 12
            self._pill(p, QRect(img.left() + 6, img.bottom() - 26, bw, 20), kind, dark, QColor(theme.WHITE), 6)
        if clip.favorite:
            s = 22 if full else 18
            fr = QRect(img.right() - s - 5, img.top() + 5, s, s)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT))
            p.drawEllipse(fr)
            ip = theme.pixmap("star-fill", theme.WHITE, s - 10)
            p.drawPixmap(fr.left() + 5, fr.top() + 5, ip)

        # name
        name = display_name(clip.name)
        p.setFont(self.name_font)
        nfm = QFontMetrics(self.name_font)
        name_r = QRect(r.left() + INNER + 2, img.bottom() + (10 if full else 7), r.width() - 2 * INNER - 4, nfm.height())
        p.setPen(QColor(theme.WHITE if selected else theme.FG))
        p.drawText(name_r, Qt.AlignLeft | Qt.AlignVCenter, nfm.elidedText(name, Qt.ElideRight, name_r.width()))
        if not full:
            p.restore()
            return

        # meta: what it is and how big; amber when it has to be shrunk for discord
        p.setFont(self.small_font)
        sfm = QFontMetrics(self.small_font)
        meta_r = QRect(name_r.left(), name_r.bottom() + 3, name_r.width(), sfm.height())
        big = not is_image(rel) and clip.size > self.ctx.sender.limit_bytes
        left = "Video" if not is_image(rel) else kind_label(rel)
        p.setPen(QColor(theme.MUTED))
        p.drawText(meta_r, Qt.AlignLeft | Qt.AlignVCenter, left)
        x = meta_r.left() + sfm.horizontalAdvance(left)
        dot = "  ·  "
        p.drawText(QRect(x, meta_r.top(), 40, meta_r.height()), Qt.AlignLeft | Qt.AlignVCenter, dot)
        x += sfm.horizontalAdvance(dot)
        p.setPen(QColor(theme.AMBER if big else theme.MUTED))
        p.drawText(QRect(x, meta_r.top(), meta_r.right() - x, meta_r.height()), Qt.AlignLeft | Qt.AlignVCenter,
                   fmt_size(clip.size))

        # tags
        p.setFont(self.badge_font)
        x, y = name_r.left(), meta_r.bottom() + 8
        for tag in clip.tags[:3]:
            w = fm.horizontalAdvance(tag) + 14
            if x + w > r.right() - INNER:
                break
            self._pill(p, QRect(x, y, w, 20), tag, QColor(theme.ACCENT_SOFT if not selected else theme.ACCENT_SOFT_HOVER),
                       QColor(theme.ACCENT_TEXT), 10)
            x += w + 4
        p.restore()


class ClipGrid(QListView):
    files_dropped = Signal(list)  # external files dropped onto the grid

    def __init__(self, ctx, parent=None, compact: bool = False):
        super().__init__(parent)
        self.ctx = ctx
        self._base = COMPACT if compact else FULL
        self.tile_size = dict(self._base)  # this grid's own copy: it stretches to fill each row
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(False)  # tiles change size with the window; no cached size
        self.setSpacing(0)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)
        self.viewport().setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setItemDelegate(ClipDelegate(ctx, self, self.tile_size))
        self.setModel(ClipModel(ctx, self.tile_size))
        self.empty_text = ("Nothing here yet", "Paste a link above, or drop videos and pictures here.")
        self.internal_drop = False  # set by the folder tree when a drag lands on it
        self._hover_row = -1
        self._hover_timer = QTimer(self, singleShot=True, interval=350, timeout=self._start_preview)
        self._player = None
        self._video = None
        self.verticalScrollBar().valueChanged.connect(lambda _: self._stop_preview())

    # ---------- tiles fill the row ----------

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_tiles()

    def _fit_tiles(self) -> None:
        b = self._base
        sb = self.verticalScrollBar()
        # the same width whether or not the scroll bar shows, so its coming and going can't loop
        avail = self.viewport().width() + (sb.width() if sb.isVisible() else 0) - sb.sizeHint().width() - 2
        if avail <= 0:
            return
        n = max(1, avail // b["tile_w"])
        w = min(avail // n, int(b["tile_w"] * 1.5))
        if w == self.tile_size["tile_w"]:
            return
        img_h = round(b["img_h"] * w / b["tile_w"])
        self.tile_size.update(tile_w=w, img_h=img_h, tile_h=img_h + b["tile_h"] - b["img_h"])
        self.model()._pix.clear()
        self.doItemsLayout()

    # ---------- empty state ----------

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.model().rowCount() or not self.empty_text:
            return
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing)
        c = self.viewport().rect().center()
        compact = self._base is COMPACT
        top = c.y() - (40 if compact else 60)
        p.drawPixmap(c.x() - 16, top, theme.pixmap("image", theme.BORDER_STRONG, 32))
        title, hint = self.empty_text
        p.setFont(theme.font(15 if not compact else 13, QFont.Medium))
        p.setPen(QColor(theme.FG2))
        w = self.viewport().width() - 40
        p.drawText(QRect(20, top + 44, w, 22), Qt.AlignHCenter | Qt.AlignVCenter, title)
        p.setFont(theme.font(theme.SMALL_PX if compact else 13))
        p.setPen(QColor(theme.MUTED))
        p.drawText(QRect(20, top + 68, w, 40), Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, hint)
        p.end()

    # ---------- hover preview ----------

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        idx = self.indexAt(e.position().toPoint())
        row = idx.row() if idx.isValid() else -1
        if row != self._hover_row:
            self._stop_preview()
            self._hover_row = row
            if row >= 0 and not e.buttons() and self.tile_size["preview"]:
                self._hover_timer.start()

    def leaveEvent(self, e):
        self._stop_preview()
        self._hover_row = -1
        super().leaveEvent(e)

    def _ensure_player(self):
        if self._player is None:
            from PySide6.QtMultimedia import QMediaPlayer
            from PySide6.QtMultimediaWidgets import QVideoWidget
            self._video = QVideoWidget(self.viewport())
            self._video.setAttribute(Qt.WA_TransparentForMouseEvents)
            self._video.setStyleSheet(f"background: {theme.WELL};")
            self._video.hide()
            self._player = QMediaPlayer(self)
            self._player.setVideoOutput(self._video)  # no audio output set, so previews are muted
            self._player.setLoops(QMediaPlayer.Infinite)

    def _start_preview(self):
        if self._hover_row < 0 or self._hover_row >= self.model().rowCount():
            return
        rel = self.model().rel_at(self._hover_row)
        if is_image(rel):  # a picture is already all there is to see
            return
        try:
            self._ensure_player()
        except Exception:
            return
        idx = self.model().index(self._hover_row)
        self._video.setGeometry(image_rect(self.visualRect(idx), self.tile_size))
        self._player.setSource(QUrl.fromLocalFile(str(self.ctx.paths.abs(rel))))
        self._video.show()
        self._player.play()

    def _stop_preview(self):
        self._hover_timer.stop()
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())
            self._video.hide()

    # ---------- external drops (import) ----------

    def _external(self, e) -> bool:
        md = e.mimeData()
        return md.hasUrls() and not md.hasFormat(RELS_MIME)

    def dragEnterEvent(self, e):
        if self._external(e):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if self._external(e):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        if self._external(e):
            files = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
            files = [f for f in files if is_clip_name(f.name) and f.is_file()]
            if files:
                self.files_dropped.emit(files)
            e.acceptProposedAction()
        else:
            e.ignore()

    # ---------- drag out ----------

    def startDrag(self, supported):
        indexes = [i for i in self.selectionModel().selectedIndexes() if i.isValid()]
        if not indexes:
            return
        self._stop_preview()
        rels = [self.model().rel_at(i.row()) for i in indexes]
        drag = QDrag(self)
        drag.setMimeData(self.model().mimeData(indexes))
        pm = self.model().pixmap(rels[0])
        if pm:
            drag.setPixmap(pm.scaledToHeight(round(120 * pm.devicePixelRatio()), Qt.SmoothTransformation))
        self.internal_drop = False
        if drag.exec(Qt.CopyAction, Qt.CopyAction) == Qt.CopyAction and not self.internal_drop:
            self.ctx.sender.log(rels)  # dropped outside the app, most likely into discord

    def selected_rels(self) -> list[str]:
        rows = sorted(i.row() for i in self.selectionModel().selectedIndexes())
        return [self.model().rel_at(r) for r in rows]

    def select_rels(self, rels: list[str], scroll: bool = True) -> None:
        """select these clips if the view shows them, and bring the first into view."""
        from PySide6.QtCore import QItemSelectionModel
        m = self.model()
        rows = [m.rels.index(r) for r in rels if r in m.rels]
        if not rows:
            return
        self.selectionModel().clearSelection()
        for row in rows:
            self.selectionModel().select(m.index(row), QItemSelectionModel.Select)
        self.selectionModel().setCurrentIndex(m.index(rows[0]), QItemSelectionModel.NoUpdate)
        if scroll:
            self.scrollTo(m.index(min(rows)))
