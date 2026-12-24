"""the look every window shares: kerf's studio dark (warm greys, floating cards, bahnschrift)
with a purple accent. colours, the app stylesheet, line icons and the dark title bar live here."""

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

# surfaces (kerf studio dark)
PAGE = "#262626"  # window ground, the gap between cards
CARD = "#2B2B2B"  # floating cards
POP = "#303030"  # tiles, inputs, menus
HOVER = "#363636"
BORDER = "#3B3B3B"
BORDER_STRONG = "#4A4A4A"
WELL = "#1F1F1F"  # behind thumbnails
# text
FG = "#D1D1D1"
FG2 = "#B8B8B8"
MUTED = "#9C9C9C"
WHITE = "#FFFFFF"
# purple accent: a fill white text reads on (5.7:1), a lighter one for text and rings on the greys
ACCENT = "#7C3AED"
ACCENT_HOVER = "#8B5CF6"
ACCENT_TEXT = "#B9A4FB"
ACCENT_SOFT = "#3A3150"  # selected rows and tiles
ACCENT_SOFT_HOVER = "#41375A"
# status
GREEN = "#8DC090"
AMBER = "#E6B04F"
RED = "#EE8379"
CAUTION_TINT = "#4D4331"

FONT = "Bahnschrift"
TEXT_PX = 14
SMALL_PX = 12
RADIUS = 8


def font(px: int = TEXT_PX, weight: QFont.Weight = QFont.Normal) -> QFont:
    f = QFont(FONT)
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


STYLE = f"""
* {{ font-family: "{FONT}"; font-size: {TEXT_PX}px; }}
QMainWindow, QDialog {{ background: {PAGE}; color: {FG}; }}
QLabel {{ color: {FG}; background: transparent; }}
QToolTip {{ background: {POP}; color: {FG}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 8px; }}

QFrame#card {{ background: {CARD}; border-radius: {RADIUS}px; }}
QFrame#banner {{ background: {CAUTION_TINT}; border-radius: {RADIUS}px; }}
QFrame#panel {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#divider {{ background: {BORDER}; max-height: 1px; min-height: 1px; border: none; }}

QLabel#title {{ font-size: 16px; color: {WHITE}; }}
QLabel#brand {{ font-size: 15px; color: {WHITE}; }}
QLabel#muted {{ color: {MUTED}; font-size: {SMALL_PX}px; }}
QLabel#section {{ color: {MUTED}; font-size: 11px; letter-spacing: 1px; }}
QLabel#status {{ color: {MUTED}; font-size: {SMALL_PX}px; }}
QLabel#error {{ color: {RED}; font-size: {SMALL_PX}px; }}
QLabel#ok {{ color: {GREEN}; font-size: {SMALL_PX}px; }}

QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}
QLineEdit, QComboBox, QDoubleSpinBox, QKeySequenceEdit QLineEdit {{
  background: {POP}; color: {FG}; border: 1px solid {BORDER}; border-radius: 6px;
  padding: 0 10px; min-height: 32px; selection-background-color: {ACCENT}; selection-color: {WHITE};
}}
QLineEdit:hover, QComboBox:hover, QDoubleSpinBox:hover {{ border-color: {BORDER_STRONG}; }}
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT_HOVER}; }}
QLineEdit#hero {{ min-height: 38px; font-size: 15px; border-radius: {RADIUS}px; background: {POP}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
  background: {POP}; color: {FG}; border: 1px solid {BORDER}; outline: 0; padding: 4px;
  selection-background-color: {HOVER}; selection-color: {WHITE};
}}

QPushButton {{
  background: {POP}; color: {FG}; border: 1px solid {BORDER}; border-radius: 6px;
  padding: 0 14px; min-height: 32px;
}}
QPushButton:hover {{ background: {HOVER}; border-color: {BORDER_STRONG}; }}
QPushButton:pressed {{ background: {POP}; }}
QPushButton:disabled {{ color: {MUTED}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: {WHITE}; }}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton#primary[hero="true"] {{ min-height: 38px; border-radius: {RADIUS}px; padding: 0 18px; }}
QPushButton#ghost, QToolButton#ghost {{
  background: transparent; border: none; border-radius: 6px; color: {FG2}; padding: 0 8px; min-height: 28px;
}}
QPushButton#ghost:hover, QToolButton#ghost:hover {{ background: {HOVER}; color: {WHITE}; }}
QToolButton#ghost {{ min-width: 28px; }}
QPushButton#seg {{
  background: transparent; border: none; border-radius: 6px; color: {MUTED};
  padding: 0 10px; min-height: 26px; font-size: 13px;
}}
QPushButton#seg:hover {{ color: {FG}; }}
QPushButton#seg:checked {{ background: {HOVER}; color: {WHITE}; }}
QPushButton#chip {{ min-height: 26px; padding: 0 10px; font-size: 13px; color: {FG2}; }}
QPushButton#chip:checked {{ background: {ACCENT_SOFT}; border-color: {ACCENT_HOVER}; color: {WHITE}; }}
QFrame#segbox {{ background: {PAGE}; border-radius: {RADIUS}px; }}

QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{
  background: transparent; color: {MUTED}; border: none; border-radius: 6px;
  padding: 5px 10px; margin-right: 2px; font-size: 13px;
}}
QTabBar::tab:hover {{ color: {FG}; }}
QTabBar::tab:selected {{ background: {HOVER}; color: {WHITE}; }}

QTreeView, QListView {{ background: transparent; border: none; outline: 0; color: {FG}; }}
QTreeView {{ show-decoration-selected: 0; }}
QTreeView::item {{ min-height: 30px; padding-left: 2px; }}
QTreeView::item:hover {{ background: transparent; }}
QTreeView::item:selected {{ background: transparent; color: {WHITE}; }}
QTreeView::branch {{ background: transparent; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER_STRONG}; border-radius: 3px; min-height: 32px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: #5A5A5A; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {BORDER_STRONG}; border-radius: 3px; min-width: 32px; margin: 2px 0; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: transparent; }}

QMenu {{ background: {POP}; color: {FG}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 4px; }}
QMenu::item {{ padding: 6px 28px 6px 10px; border-radius: 5px; background: transparent; }}
QMenu::item:selected {{ background: {HOVER}; color: {WHITE}; }}
QMenu::item:disabled {{ color: {MUTED}; }}
QMenu::icon {{ padding-left: 8px; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 6px; }}

QCheckBox {{ color: {FG}; spacing: 8px; }}
QDialogButtonBox QPushButton {{ min-width: 84px; }}
"""


def _palette() -> QPalette:
    p = QPalette()
    for role, c in ((QPalette.Window, PAGE), (QPalette.WindowText, FG), (QPalette.Base, POP),
                    (QPalette.AlternateBase, CARD), (QPalette.Text, FG), (QPalette.Button, POP),
                    (QPalette.ButtonText, FG), (QPalette.BrightText, WHITE), (QPalette.Highlight, ACCENT),
                    (QPalette.HighlightedText, WHITE), (QPalette.ToolTipBase, POP), (QPalette.ToolTipText, FG),
                    (QPalette.PlaceholderText, MUTED), (QPalette.Link, ACCENT_TEXT), (QPalette.Mid, BORDER),
                    (QPalette.Dark, PAGE), (QPalette.Light, BORDER_STRONG)):
        p.setColor(role, QColor(c))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(MUTED))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(MUTED))
    p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(MUTED))
    return p


def install(app: QApplication | None = None) -> None:
    """fusion + the dark palette + the stylesheet, once per app."""
    app = app or QApplication.instance()
    if app is None or app.property("bmm_theme"):
        return
    app.setStyle("Fusion")
    app.setPalette(_palette())
    app.setFont(font())
    app.setStyleSheet(STYLE)
    app.setProperty("bmm_theme", True)


# ---------- icons (24px line icons, 2px stroke, round caps) ----------

_ICONS = {
    "latest": '<path d="M12 3l1.8 6.2L20 11l-6.2 1.8L12 19l-1.8-6.2L4 11l6.2-1.8z"/><path d="M19 3v4M17 5h4"/>',
    "star": '<path d="M12 2.5l2.9 6.1 6.6.8-4.9 4.6 1.3 6.5L12 17.3l-5.9 3.2 1.3-6.5L2.5 9.4l6.6-.8z"/>',
    "star-fill": '<path fill="currentColor" d="M12 2.5l2.9 6.1 6.6.8-4.9 4.6 1.3 6.5L12 17.3l-5.9 3.2 1.3-6.5L2.5 9.4l6.6-.8z"/>',
    "sent": '<path d="M22 2 15 22l-4-9-9-4z"/><path d="M22 2 11 13"/>',
    "inbox": '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6'
             'l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
    "folder": '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4'
              'a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z"/>',
    "folder-plus": '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4'
                   'a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z"/><path d="M12 10v6M9 13h6"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "settings": '<path d="M20 7h-9M14 17H5"/><circle cx="17" cy="17" r="3"/><circle cx="7" cy="7" r="3"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>'
            '<path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/><path d="M12 15V3"/>',
    "x": '<path d="M18 6 6 18M6 6l12 12"/>',
    "check": '<circle cx="12" cy="12" r="9"/><path d="m8.5 12 2.5 2.5 4.5-5"/>',
    "alert": '<circle cx="12" cy="12" r="9"/><path d="M12 8v4.5M12 16h.01"/>',
    "retry": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>',
    "loader": '<path d="M21 12a9 9 0 1 1-6.22-8.56"/>',
    "open": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/>'
             '<path d="m21 15-3.1-3.1a2 2 0 0 0-2.8 0L6 21"/>',
    "copy": '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M4 16a2 2 0 0 1-1-1.7V5a2 2 0 0 1 2-2h9.3'
            'A2 2 0 0 1 16 4"/>',
    "tag": '<path d="M12.6 2.6A2 2 0 0 0 11.2 2H4a2 2 0 0 0-2 2v7.2a2 2 0 0 0 .6 1.4l8.7 8.7a2.4 2.4 0 0 0 3.4 0'
           'l6.6-6.6a2.4 2.4 0 0 0 0-3.4z"/><circle cx="7.5" cy="7.5" r="1"/>',
    "pencil": '<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/>',
    "trash": '<path d="M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    "explorer": '<path d="M15 3h6v6M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    "play": '<path d="M7 4v16l13-8z"/>',
    "pause": '<path d="M8 5v14M16 5v14"/>',
    "scissors": '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.1 15.9M14.5 14.5 20 20M8.1 8.1 12 12"/>',
    "mark-in": '<path d="M10 4H6v16h4"/><path d="M20 12h-8M15 9l-3 3 3 3"/>',
    "mark-out": '<path d="M14 4h4v16h-4"/><path d="M4 12h8M9 9l3 3-3 3"/>',
    "volume": '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>',
    "mute": '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="m22 9-6 6M16 9l6 6"/>',
    "chevron-right": '<path d="m9 18 6-6-6-6"/>',
    "chevron-down": '<path d="m6 9 6 6 6-6"/>',
}


def _dpr() -> float:
    screen = QGuiApplication.primaryScreen() if QGuiApplication.instance() else None
    return max(1.0, screen.devicePixelRatio()) if screen else 1.0


@lru_cache(maxsize=256)
def pixmap(name: str, color: str = FG2, size: int = 16) -> QPixmap:
    from PySide6.QtSvg import QSvgRenderer
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
           'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + _ICONS[name] + "</svg>")
    renderer = QSvgRenderer(QByteArray(svg.replace("currentColor", color).encode("utf-8")))
    dpr = _dpr()
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    renderer.render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, color: str = FG2, size: int = 16, active: str | None = None) -> QIcon:
    """an icon in one colour; `active` also gives it a colour for selected rows."""
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Normal, QIcon.Off)
    if active:
        ic.addPixmap(pixmap(name, active, size), QIcon.Selected, QIcon.Off)
        ic.addPixmap(pixmap(name, active, size), QIcon.Active, QIcon.Off)
    return ic
