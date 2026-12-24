"""the clip editor: watch a video, mark one or more pieces on the timeline, and save them joined
together as a new clip that's ready to paste in discord. the original is never changed."""

import re

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from .. import media, win32
from ..library import display_name
from ..paths import ArchivePaths
from . import theme
from .icons import app_icon

MIN_LEN = 0.1  # seconds; shorter than this isn't a clip
NEW_LEN = 10.0  # how long a fresh piece is
GRAB = 8  # px around a handle that still grabs it


def fmt_time(sec: float) -> str:
    tenths = round(max(0.0, sec) * 10)
    m, t = divmod(tenths, 600)
    h, m = divmod(m, 60)
    return (f"{h}:{m:02d}" if h else f"{m}") + f":{t // 10:02d}.{t % 10}"


def parse_time(text: str) -> float | None:
    """"83.5", "1:23.5" or "1:02:03" in seconds; None if it isn't a time."""
    if not re.fullmatch(r"\s*(\d+:){0,2}\d+(\.\d*)?\s*", text):
        return None
    out = 0.0
    for part in text.strip().split(":"):
        out = out * 60 + float(part)
    return out


class Timeline(QWidget):
    """the filmstrip with the pieces marked on it. drag a handle to trim, click to seek, wheel to zoom."""

    seeked = Signal(float)
    changed = Signal()  # pieces or the active one changed

    RULER = 20

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(self.RULER + 66)
        self.setMouseTracking(True)
        self.duration = 0.0
        self.pieces: list[list[float]] = []
        self.active = 0
        self.pos = 0.0
        self.view = [0.0, 1.0]  # the stretch of the video that's on screen
        self.strip: QPixmap | None = None
        self._drag: str | None = None  # "start", "end" or "seek"

    def load(self, duration: float, pieces: list[list[float]]) -> None:
        self.duration = duration
        self.pieces = pieces
        self.active = 0
        self.pos = 0.0
        self.view = [0.0, max(duration, MIN_LEN)]
        self.strip = None
        self._drag = None
        self.update()

    # ---------- time <-> pixels ----------

    def x_of(self, t: float) -> float:
        a, b = self.view
        return (t - a) / (b - a) * self.width()

    def t_of(self, x: float) -> float:
        a, b = self.view
        return min(self.duration, max(0.0, a + x / max(1, self.width()) * (b - a)))

    def zoom(self, factor: float, around: float) -> None:
        a, b = self.view
        span = min(self.duration, max(2.0, (b - a) * factor))
        self._look_at(around - (around - a) / (b - a) * span, span)

    def _look_at(self, start: float, span: float) -> None:
        start = max(0.0, min(start, self.duration - span))
        self.view = [start, start + max(span, MIN_LEN)]
        self.update()

    def set_pos(self, t: float) -> None:
        self.pos = t
        a, b = self.view
        if not self._drag and not a <= t <= b:
            self._look_at(t - (b - a) * 0.1, b - a)
        self.update()

    # ---------- editing ----------

    def piece(self) -> list[float]:
        return self.pieces[self.active]

    def set_edge(self, edge: str, t: float, push: bool = False) -> None:
        """moves one end of the active piece. push: setting it past the other end takes that along."""
        p = self.piece()
        t = min(self.duration, max(0.0, t))
        length = p[1] - p[0]
        if edge == "start":
            if push and t > p[1] - MIN_LEN:
                p[1] = min(self.duration, t + length)
            p[0] = max(0.0, min(t, p[1] - MIN_LEN))
        else:
            if push and t < p[0] + MIN_LEN:
                p[0] = max(0.0, t - length)
            p[1] = min(self.duration, max(t, p[0] + MIN_LEN))
        self.update()
        self.changed.emit()

    def activate(self, i: int) -> None:
        self.active = i
        self.update()
        self.changed.emit()

    # ---------- mouse ----------

    def _handle_at(self, x: float) -> tuple[int, str] | None:
        """the piece edge under the cursor; the active piece wins where two sit on top of each other."""
        best = None
        for i, (start, end) in enumerate(self.pieces):
            for edge, t in (("start", start), ("end", end)):
                d = abs(self.x_of(t) - x)
                if d <= GRAB and (best is None or (i != self.active, d) < best[0]):
                    best = ((i != self.active, d), (i, edge))
        return best[1] if best else None

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or not self.duration:
            return
        x = e.position().x()
        hit = self._handle_at(x)
        if hit:
            self._drag = hit[1]
            self.activate(hit[0])
            return
        self._drag = "seek"
        t = self.t_of(x)
        inside = next((i for i, (a, b) in enumerate(self.pieces) if a <= t <= b), None)
        if inside is not None and not self.piece()[0] <= t <= self.piece()[1]:
            self.activate(inside)
        self.seeked.emit(t)

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if self._drag is None:
            self.setCursor(Qt.SizeHorCursor if self._handle_at(x) else Qt.ArrowCursor)
            return
        t = self.t_of(x)
        if self._drag == "seek":
            self.seeked.emit(t)
        else:
            self.set_edge(self._drag, t)
            self.seeked.emit(self.piece()[self._drag == "end"])  # show the frame it'll cut on

    def mouseReleaseEvent(self, e):
        self._drag = None

    def wheelEvent(self, e):
        if not self.duration:
            return
        d = e.angleDelta()
        a, b = self.view
        if d.x() or e.modifiers() & Qt.ShiftModifier:
            self._look_at(a - (d.x() or d.y()) / 120 * (b - a) * 0.1, b - a)
        else:
            self.zoom(0.8 ** (d.y() / 120), self.t_of(e.position().x()))
        e.accept()

    # ---------- painting ----------

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        w, top = self.width(), self.RULER
        box = QRectF(0, top, w, self.height() - top)
        path = QPainterPath()
        path.addRoundedRect(box, 6, 6)
        p.fillPath(path, QColor(theme.WELL))
        if not self.duration:
            return
        self._paint_ruler(p)

        p.save()
        p.setClipPath(path)
        if self.strip and not self.strip.isNull():
            fw = self.strip.width() / media.STRIP_FRAMES
            shown = max(8.0, fw * box.height() / self.strip.height())
            x = 0.0
            while x < w:
                i = min(media.STRIP_FRAMES - 1, int(self.t_of(x + shown / 2) / self.duration * media.STRIP_FRAMES))
                p.drawPixmap(QRectF(x, top, shown, box.height()), self.strip, QRectF(i * fw, 0, fw, self.strip.height()))
                x += shown
        kept = QPainterPath()
        for start, end in self.pieces:
            kept.addRect(QRectF(self.x_of(start), top, self.x_of(end) - self.x_of(start), box.height()))
        p.fillPath(path.subtracted(kept), QColor(20, 20, 20, 175))  # what won't be in the clip
        p.restore()

        order = [i for i in range(len(self.pieces)) if i != self.active] + [self.active]
        for i in order:
            start, end = self.pieces[i]
            r = QRectF(QPointF(self.x_of(start), top + 1), QPointF(self.x_of(end), self.height() - 1))
            on = i == self.active
            color = QColor(theme.ACCENT_HOVER if on else theme.MUTED)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(color, 2))
            p.drawRoundedRect(r, 3, 3)
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            for x in (r.left(), r.right()):
                p.drawRoundedRect(QRectF(x - 4, top, 8, box.height()), 3, 3)
                p.fillRect(QRectF(x - 0.75, box.center().y() - 8, 1.5, 16), QColor(theme.WHITE))
            if len(self.pieces) > 1 and r.width() > 34:
                p.setFont(theme.font(11, QFont.Medium))
                badge = QRectF(r.left() + 8, top + 5, 18, 18)
                p.drawRoundedRect(badge, 5, 5)
                p.setPen(QColor(theme.WHITE if on else theme.PAGE))
                p.drawText(badge, Qt.AlignCenter, str(i + 1))

        x = self.x_of(self.pos)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.WHITE))
        p.drawRect(QRectF(x - 1, top - 4, 2, box.height() + 4))
        p.drawEllipse(QPointF(x, top - 5), 4, 4)

    def _paint_ruler(self, p: QPainter) -> None:
        a, b = self.view
        step = next((s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800) if self.width() * s / (b - a) >= 70), 3600)
        p.setFont(theme.font(11))
        t = int(a / step) * step
        while t <= b:
            x = self.x_of(t)
            p.setPen(QColor(theme.MUTED))
            if x >= 0 and x + 40 < self.width():
                p.drawText(QPointF(x + 4, 12), fmt_time(t) if step < 1 else fmt_time(t)[:-2])
            p.setPen(QColor(theme.BORDER_STRONG))
            p.drawLine(QPointF(x, 4), QPointF(x, self.RULER - 4))
            t += step


class Editor(QWidget):
    """one window, reused. closing it keeps the pieces, so opening the same video picks up where it was."""

    def __init__(self, ctx):
        super().__init__(None, Qt.Window)
        self.ctx = ctx
        self.rel: str | None = None
        self.setObjectName("editor")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(f"QWidget#editor {{ background: {theme.PAGE}; }}")
        self.setWindowIcon(app_icon())
        self.resize(1080, 780)
        self.setMinimumSize(760, 560)
        self._first: float | None = None  # where to stand once the video has loaded
        self._playing_piece: int | None = None  # set while previewing the finished clip
        self._job: str | None = None
        self._copy = True

        self.video = QVideoWidget()
        self.video.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.audio = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.positionChanged.connect(self._position)
        self.player.playbackStateChanged.connect(lambda _: self._show_playing())
        self.player.errorOccurred.connect(lambda _e, msg: self.say(f"Can't play this video: {msg}", theme.RED))
        # positionChanged comes a few times a second; this keeps the playhead smooth and the cuts tight
        self._tick = QTimer(self, interval=30, timeout=lambda: self._position(self.player.position()))

        def tool(icon, tip, fn, text="", name="ghost"):
            b = QToolButton(objectName=name, toolTip=tip)
            b.setIcon(theme.icon(icon))
            if text:
                b.setText(" " + text)
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setFocusPolicy(Qt.NoFocus)  # or space would press it
            b.clicked.connect(lambda: fn())
            return b

        # ---- playback and trim row ----
        row = QHBoxLayout()
        row.setSpacing(6)
        self.play_btn = tool("play", "Play or pause (Space)", self.toggle_play)
        self.time = QLabel()
        self.time.setMinimumWidth(130)
        self.start_box, self.end_box = QLineEdit(), QLineEdit()
        for box, edge, tip in ((self.start_box, "start", "Where this piece starts"), (self.end_box, "end", "Where this piece ends")):
            box.setFixedWidth(84)
            box.setToolTip(tip + ". Type a time like 1:23.4")
            box.editingFinished.connect(lambda b=box, e=edge: self._typed(b, e))
        self.length = QLabel(objectName="muted")
        row.addWidget(self.play_btn)
        row.addWidget(self.time)
        row.addWidget(tool("retry", "Play what the finished clip will look like (P)", self.preview, "Preview clip"))
        row.addStretch(1)
        row.addWidget(tool("mark-in", "Start the piece at the playhead (I)", lambda: self.mark("start"), "Set start"))
        row.addWidget(self.start_box)
        row.addWidget(self.end_box)
        row.addWidget(tool("mark-out", "End the piece at the playhead (O)", lambda: self.mark("end"), "Set end"))

        # ---- timeline ----
        self.timeline = Timeline()
        self.timeline.seeked.connect(self._scrub)
        self.timeline.changed.connect(self._pieces_changed)

        # ---- pieces ----
        self.chips = QHBoxLayout()
        self.chips.setSpacing(6)
        pieces = QHBoxLayout()
        pieces.setSpacing(6)
        pieces.addLayout(self.chips)
        pieces.addWidget(tool("plus", "Add another piece at the playhead. Pieces are joined in this order (A)",
                              self.add_piece, "Add piece"))
        pieces.addStretch(1)
        pieces.addWidget(self.length)

        # ---- save ----
        self.name = QLineEdit(placeholderText="Clip name")
        self.name.setToolTip("The file name people see in Discord")
        self.sound = tool("volume", "Sound in the saved clip (M)", self.toggle_sound, "Sound on")
        self.cancel_btn = QPushButton("Cancel", clicked=lambda: self._job and self.ctx.jobs.cancel(self._job))
        self.cancel_btn.hide()
        self.save_btn = QPushButton("Save", clicked=lambda: self.save(copy=False))
        self.save_btn.setToolTip("Save the clip without copying it (Ctrl+S)")
        self.copy_btn = QPushButton(" Save and copy", objectName="primary", clicked=lambda: self.save(copy=True))
        self.copy_btn.setIcon(theme.icon("copy", theme.WHITE))
        self.copy_btn.setToolTip("Save the clip and copy it, ready to paste in Discord (Ctrl+Enter)")
        for b in (self.cancel_btn, self.save_btn, self.copy_btn):
            b.setFocusPolicy(Qt.NoFocus)
        save = QHBoxLayout()
        save.setSpacing(8)
        save.addWidget(self.name, 1)
        save.addWidget(self.sound)
        save.addWidget(self.cancel_btn)
        save.addWidget(self.save_btn)
        save.addWidget(self.copy_btn)
        self.status = QLabel(objectName="status")

        panel = QFrame(objectName="card")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(12, 10, 12, 10)
        pl.setSpacing(10)
        pl.addLayout(row)
        pl.addWidget(self.timeline)
        pl.addLayout(pieces)
        pl.addLayout(save)
        pl.addWidget(self.status)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        lay.addWidget(self.video, 1)
        lay.addWidget(panel)

        for keys, fn in (("Space", self.toggle_play), ("I", lambda: self.mark("start")), ("O", lambda: self.mark("end")),
                         ("P", self.preview), ("A", self.add_piece), ("M", self.toggle_sound),
                         ("Left", lambda: self.step(-1)), ("Right", lambda: self.step(1)),
                         ("Shift+Left", lambda: self.step(-5)), ("Shift+Right", lambda: self.step(5)),
                         (",", lambda: self.step(-1 / 30)), (".", lambda: self.step(1 / 30)),
                         ("Ctrl+S", lambda: self.save(copy=False)), ("Ctrl+Return", lambda: self.save(copy=True)),
                         ("Ctrl+Enter", lambda: self.save(copy=True)), ("Esc", self.timeline.setFocus)):
            QShortcut(QKeySequence(keys), self, activated=fn)
        self.timeline.setFocusPolicy(Qt.ClickFocus)

        j = ctx.jobs
        j.strip_ready.connect(self._strip_ready)
        j.export_progress.connect(self._export_progress)
        j.export_done.connect(self._export_done)
        j.export_failed.connect(self._export_failed)
        if QGuiApplication.platformName() == "windows":
            win32.style_title_bar(int(self.winId()), theme.PAGE, theme.FG, theme.PAGE)

    # ---------- opening and closing ----------

    def open(self, rel: str) -> None:
        if rel != self.rel:
            try:
                duration = media.probe(self.ctx.paths.abs(rel)).duration
            except Exception as e:
                self.ctx.notify(f"Can't edit {display_name(rel)}: {e}")
                return
            if duration < MIN_LEN:
                self.ctx.notify(f"{display_name(rel)} is too short to edit")
                return
            self.rel = rel
            first = self._first = min(self.ctx.jobs.start_at.pop(rel, 0.0), max(0.0, duration - 1))
            end = duration if duration <= 30 else min(duration, first + NEW_LEN)
            self.timeline.load(duration, [[first, end]])
            self.setWindowTitle(f"{display_name(rel)} – Edit clip")
            self.name.setText(f"{display_name(rel)} clip")
            self.say("Drag the purple handles, or play and press I and O. Scroll on the timeline to zoom.")
            self.player.setSource(QUrl.fromLocalFile(str(self.ctx.paths.abs(rel))))
            self.ctx.jobs.filmstrip(rel)
            self._pieces_changed()
        elif self.player.source().isEmpty():
            self._reload()
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()
        self.timeline.setFocus()

    def release(self) -> None:
        """lets go of the file, so windows allows it to be moved, renamed or deleted."""
        if self.rel and not self.player.source().isEmpty():
            self._first = self.timeline.pos
            self.player.stop()
            self.player.setSource(QUrl())
            QTimer.singleShot(500, self.files_changed)  # back to the video if it's still there after all

    def files_changed(self) -> None:
        """after a move, rename or delete."""
        if self.rel and self.isVisible() and self.player.source().isEmpty():
            self._reload()

    def _reload(self) -> None:
        path = self.ctx.paths.abs(self.rel)
        if path.exists():
            self.player.setSource(QUrl.fromLocalFile(str(path)))
        else:
            self.rel = None
            self.hide()
            self.ctx.notify("The video in the editor was moved or deleted, so the editor closed")

    def closeEvent(self, e):
        self.release()
        super().closeEvent(e)

    # ---------- playback ----------

    def _media_status(self, status) -> None:
        if status == QMediaPlayer.LoadedMedia and self._first is not None:
            first, self._first = self._first, None  # seeking reports "loaded" again, so only once
            self.player.pause()  # shows the frame; a stopped player shows nothing
            self.seek(first)
        elif status == QMediaPlayer.EndOfMedia:
            self._playing_piece = None
            QTimer.singleShot(0, self._rest_at_end)

    def _rest_at_end(self) -> None:
        """the player stops at the end, which blanks nothing but ignores seeks; pause it there instead."""
        if not self.player.source().isEmpty():
            self.player.pause()
            self.seek(self.timeline.duration - 0.05)

    def _show_playing(self) -> None:
        on = self.player.playbackState() == QMediaPlayer.PlayingState
        self._tick.start() if on else self._tick.stop()
        self.play_btn.setIcon(theme.icon("pause" if on else "play"))

    def _position(self, ms: int) -> None:
        t = ms / 1000
        i = self._playing_piece
        if i is not None and self.player.playbackState() == QMediaPlayer.PlayingState:
            if i >= len(self.timeline.pieces):
                self._playing_piece = None
            elif t >= self.timeline.pieces[i][1]:
                if i + 1 < len(self.timeline.pieces):
                    self._playing_piece = i + 1
                    t = self.timeline.pieces[i + 1][0]
                    self.player.setPosition(round(t * 1000))
                else:
                    self._playing_piece = None
                    self.player.pause()
        self._show_time(t)

    def _show_time(self, t: float) -> None:
        self.timeline.set_pos(t)
        self.time.setText(f"{fmt_time(t)} / {fmt_time(self.timeline.duration)}")

    def seek(self, t: float) -> None:
        t = min(self.timeline.duration, max(0.0, t))
        self.player.setPosition(round(t * 1000))
        self._show_time(t)

    def _scrub(self, t: float) -> None:
        self._playing_piece = None
        self.seek(t)

    def step(self, sec: float) -> None:
        if abs(sec) < 1:
            self.player.pause()
        self._scrub(self.timeline.pos + sec)

    def toggle_play(self) -> None:
        self._playing_piece = None
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            if self.timeline.pos >= self.timeline.duration - 0.1:
                self.seek(0)
            self.player.play()

    def preview(self) -> None:
        self.seek(self.timeline.pieces[0][0])
        self._playing_piece = 0
        self.player.play()

    # ---------- pieces ----------

    def mark(self, edge: str) -> None:
        self.timeline.set_edge(edge, self.timeline.pos, push=True)

    def add_piece(self) -> None:
        tl = self.timeline
        start = min(tl.pos, max(0.0, tl.duration - 1))
        tl.pieces.append([start, min(tl.duration, start + NEW_LEN)])
        tl.activate(len(tl.pieces) - 1)

    def remove_piece(self, i: int) -> None:
        tl = self.timeline
        del tl.pieces[i]
        tl.activate(max(0, tl.active - (tl.active >= i)))

    def _go_to_piece(self, i: int) -> None:
        self.timeline.activate(i)
        self._scrub(self.timeline.pieces[i][0])

    def _typed(self, box: QLineEdit, edge: str) -> None:
        if not box.isModified() or not self.timeline.pieces:
            return
        t = parse_time(box.text())
        if t is None:
            self.say("Type a time like 1:23.4", theme.AMBER)
            self._pieces_changed()
        else:
            self.timeline.set_edge(edge, t, push=True)
            self.seek(self.timeline.piece()[edge == "end"])

    def _pieces_changed(self) -> None:
        tl = self.timeline
        start, end = tl.piece()
        self.start_box.setText(fmt_time(start))
        self.end_box.setText(fmt_time(end))

        while self.chips.count():
            w = self.chips.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        if len(tl.pieces) > 1:
            for i, (a, b) in enumerate(tl.pieces):
                chip = QPushButton(f"{i + 1}   {fmt_time(b - a)}", objectName="chip", checkable=True)
                chip.setChecked(i == tl.active)
                chip.setFocusPolicy(Qt.NoFocus)
                chip.setToolTip(f"{fmt_time(a)} to {fmt_time(b)}")
                chip.clicked.connect(lambda _=False, n=i: self._go_to_piece(n))
                self.chips.addWidget(chip)
            x = QToolButton(objectName="ghost", toolTip=f"Remove piece {tl.active + 1}")
            x.setIcon(theme.icon("x"))
            x.setFocusPolicy(Qt.NoFocus)
            x.clicked.connect(lambda: self.remove_piece(self.timeline.active))
            self.chips.addWidget(x)

        total = sum(b - a for a, b in tl.pieces)
        limit = self.ctx.sender.limit_bytes
        note, color = {
            "good": ("", theme.MUTED),
            "720p": ("  ·  720p at most in Discord", theme.MUTED),
            "rough": (f"  ·  will look rough under {limit / 1024 / 1024:g} MB", theme.AMBER),
        }[media.discord_quality(total, limit)]
        self.length.setText(f"Clip length {fmt_time(total)}{note}")
        self.length.setStyleSheet(f"color: {color};")

    def _strip_ready(self, rel: str, path: str) -> None:
        if rel == self.rel:
            self.timeline.strip = QPixmap(path)
            self.timeline.update()

    # ---------- saving ----------

    def toggle_sound(self) -> None:
        on = self.audio.isMuted()
        self.audio.setMuted(not on)  # the preview sounds like the clip will
        self.sound.setIcon(theme.icon("volume" if on else "mute"))
        self.sound.setText(" Sound on" if on else " No sound")

    def dest_folder(self) -> str:
        folder = self.rel.rpartition("/")[0]
        return ArchivePaths.INBOX if folder in ("", ArchivePaths.YOUTUBE) else folder

    def save(self, copy: bool) -> None:
        if self._job or not self.rel:
            return
        self.player.pause()
        try:
            self._job = self.ctx.jobs.export(self.rel, [tuple(p) for p in self.timeline.pieces], self.name.text(),
                                             self.dest_folder(), sound=not self.audio.isMuted())
        except ValueError:
            self.say('Give the clip a name without any of these: / \\ : * ? " < > |', theme.RED)
            self.name.setFocus()
            return
        self._copy = copy
        self._saving(True)
        self.say("Saving…")

    def _saving(self, on: bool) -> None:
        self.save_btn.setEnabled(not on)
        self.copy_btn.setEnabled(not on)
        self.cancel_btn.setVisible(on)

    def _export_progress(self, job_id: str, pct: int) -> None:
        if job_id == self._job:
            self.say(f"Saving… {pct}%" if pct < 100 else "Getting it ready for Discord…")

    def _export_done(self, job_id: str, rel: str) -> None:
        if job_id != self._job:
            return
        self._job = None
        self._saving(False)
        self.ctx.window.rescan()
        self.ctx.window.grid.select_rels([rel])
        self.ctx.flyout.files_changed()
        folder = "Inbox" if rel.startswith(ArchivePaths.INBOX + "/") else rel.rpartition("/")[0]
        msg = f"Saved {display_name(rel)} to {folder}"
        if self._copy:
            self.ctx.actions.copy([rel])
            msg += " and copied it. Paste it in Discord with Ctrl+V"
        self.say(msg, theme.GREEN)
        self.ctx.notify(msg)

    def _export_failed(self, job_id: str, msg: str) -> None:
        if job_id != self._job:
            return
        self._job = None
        self._saving(False)
        self.say(f"Couldn't save the clip: {msg}" if msg else "Cancelled, nothing was saved", theme.RED if msg else theme.MUTED)

    def say(self, msg: str, color: str = theme.MUTED) -> None:
        self.status.setText(msg)
        self.status.setStyleSheet(f"color: {color};")
