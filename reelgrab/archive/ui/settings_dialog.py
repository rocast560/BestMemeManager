from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QPushButton, QWidget)

from .. import win32, winapp
from ..hotkeyspec import parse_hotkey
from . import theme


class SettingsDialog(QDialog):
    def __init__(self, ctx, parent=None, focus_hotkey: bool = False):
        super().__init__(parent)
        self.ctx = ctx
        s = ctx.settings
        self.setWindowTitle("BestMemeManager settings")
        self.hotkey = QKeySequenceEdit(QKeySequence(s.hotkey))
        self.hotkey.setMaximumSequenceLength(1)
        self.limit = QDoubleSpinBox(minimum=1, maximum=500, decimals=0, suffix=" MB", value=s.limit_mb)
        self.paste = QCheckBox("Enter in the picker pastes straight into the previous window")
        self.paste.setChecked(s.auto_paste)
        self.folder = QLineEdit(s.archive_dir or str(ctx.paths.root))
        browse = QPushButton("Browse…", clicked=self._browse)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.folder, 1)
        rl.addWidget(browse)
        self.startup = QCheckBox("Launch at Windows startup (hidden in the tray)")
        self.startup.setChecked(winapp.is_startup_enabled())
        self.startup.setEnabled(winapp.IS_WIN)
        shortcuts = QPushButton("Create Desktop && Start-menu shortcuts", clicked=self._shortcuts)
        shortcuts.setEnabled(winapp.IS_WIN)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet(f"color: {theme.RED}")
        self.setMinimumWidth(580)
        if QGuiApplication.platformName() == "windows":
            win32.style_title_bar(int(self.winId()), theme.PAGE, theme.FG, theme.PAGE)

        def section(text):
            label = QLabel(text.upper(), objectName="section")
            label.setContentsMargins(0, 10, 0, 0)
            return label

        def note(text):
            label = QLabel(text, objectName="muted")
            label.setWordWrap(True)
            return label

        form = QFormLayout(self)
        form.setContentsMargins(24, 16, 24, 20)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        def lab(text):
            label = QLabel(text)
            label.setMinimumHeight(34)
            label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            return label

        self.limit.setButtonSymbols(QDoubleSpinBox.NoButtons)
        form.addRow(section("Picking memes"))
        form.addRow(lab("Picker hotkey"), self.hotkey)
        form.addRow("", self.paste)
        form.addRow(lab("Discord size limit"), self.limit)
        form.addRow("", note("Videos over the limit get a smaller copy for Discord. Pictures are sent as they are."))
        form.addRow(section("Storage"))
        form.addRow(lab("Archive folder"), row)
        form.addRow("", note("Changing the archive folder takes effect after a restart."))
        form.addRow(section("Windows"))
        form.addRow("", self.startup)
        form.addRow("", shortcuts)
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setObjectName("primary")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        if focus_hotkey:
            self.hotkey.setFocus()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Archive folder", self.folder.text())
        if d:
            self.folder.setText(d)

    def _shortcuts(self):
        try:
            made = winapp.create_shortcuts()
        except OSError as e:
            self.error.setText(f"Shortcuts: {e}")
            return
        self.error.setStyleSheet(f"color: {theme.GREEN}")
        self.error.setText(f"Created {len(made)} shortcut(s) – look for \"BestMemeManager\" on the Desktop and Start menu")

    def _save(self):
        text = self.hotkey.keySequence().toString(QKeySequence.PortableText)
        try:
            parse_hotkey(text)
        except ValueError as e:
            self.error.setText(f"Hotkey: {e}")
            return
        s = self.ctx.settings
        s.hotkey = text
        s.limit_mb = float(self.limit.value())
        s.auto_paste = self.paste.isChecked()
        folder = self.folder.text().strip()
        s.archive_dir = None if folder == str(self.ctx.paths.root) and not s.archive_dir else folder or None
        if self.startup.isChecked() != winapp.is_startup_enabled():
            try:
                winapp.set_startup(self.startup.isChecked())
            except OSError as e:
                self.error.setStyleSheet(f"color: {theme.RED}")
                self.error.setText(f"Startup setting: {e}")
                self.startup.setChecked(winapp.is_startup_enabled())
                return
        s.save()
        self.ctx.apply_settings()
        self.accept()
