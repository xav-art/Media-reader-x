"""Light, dark, or follow-Windows theme: brand tokens, the palettes and the one application stylesheet.

Brand tokens come from the "Pixel x" icon. Every surface is tinted toward the ink hue instead of Fusion's
neutral grey, so the window and the icon feel like one product. Change values here and in DESIGN.md together.

The stylesheet holds token values, never ``palette(...)``: Qt does not reliably read those again after a live
theme switch. With a Windows contrast theme on, the app adds no colours of its own.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

from mediareaderx.resources import resource_dir

THEMES = {"system": "Same as Windows", "light": "Light", "dark": "Dark"}
_SCHEMES = {"system": Qt.ColorScheme.Unknown, "light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}

INK = "#1C2540"
CORAL = "#FF7A59"
CORAL_HOVER = "#FF8E72"
CORAL_PRESSED = "#F06A49"


@dataclass(frozen=True)
class Tokens:
    canvas: str  # behind the photo, the thumbnail strip
    base: str  # lists, fields
    surface: str  # window, bars
    raised: str  # buttons, menus, tooltips
    hover: str
    pressed: str  # also a tool that is on
    border: str  # dividers
    track: str  # the part of a slider still to come: quieter than its fill
    tile: str  # a thumbnail that still loads
    outline: str  # edges of controls: 3:1 on the surface
    text: str
    muted: str  # 4.5:1 on canvas, base and surface
    disabled: str
    ring: str  # the open thumbnail, focus, slider fill: 3:1 on canvas and surface
    link: str


DARK = Tokens(canvas="#0D1222", base="#11172A", surface="#171E31", raised="#212A42", hover="#2A3450",
              pressed="#34405F", border="#262F4A", track="#4A5675", tile="#2A3450", outline="#6E7A99",
              text="#E8ECF4", muted="#98A2B8", disabled="#6B7590", ring=CORAL, link="#FF9A80")
# Coral is only 2.6:1 on white, so lines and rings use a deeper coral in the light theme.
LIGHT = Tokens(canvas="#E7EAF1", base="#FFFFFF", surface="#F6F7FA", raised="#FFFFFF", hover="#E9ECF3",
               pressed="#DCE1EB", border="#D9DEE8", track="#A9B1C2", tile="#DCE1EB", outline="#78829A",
               text=INK, muted="#566079", disabled="#8E97AA", ring="#D9512D", link="#B23A19")


def _palette(t: Tokens) -> QPalette:
    pal = QPalette()
    role = QPalette.ColorRole
    dark = t is DARK
    for r, color in {
        role.Window: t.surface, role.Base: t.base, role.AlternateBase: t.surface, role.Button: t.raised,
        role.Light: t.hover if dark else "#FFFFFF", role.Midlight: t.border, role.Mid: t.outline,
        role.Dark: "#0D1222" if dark else "#A9B1C2", role.Shadow: "#070A14" if dark else "#7A8398",
        role.Text: t.text, role.WindowText: t.text, role.ButtonText: t.text, role.BrightText: "#FFFFFF",
        role.PlaceholderText: t.muted, role.Highlight: CORAL, role.HighlightedText: INK,  # 6:1 on coral
        role.Accent: t.ring, role.Link: t.link, role.ToolTipBase: t.raised, role.ToolTipText: t.text,
    }.items():
        pal.setColor(r, QColor(color))
    for r in (role.Text, role.WindowText, role.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, r, QColor(t.disabled))
    return pal


def _from_palette(pal: QPalette) -> Tokens:
    """Tokens for the few places that paint for themselves, in the colours of a Windows contrast theme."""
    def c(role) -> str:
        return pal.color(role).name()

    r = QPalette.ColorRole
    return Tokens(canvas=c(r.Window), base=c(r.Base), surface=c(r.Window), raised=c(r.Button), hover=c(r.Button),
                  pressed=c(r.Button), border=c(r.WindowText), track=c(r.WindowText), tile=c(r.Button),
                  outline=c(r.WindowText), text=c(r.WindowText),
                  muted=c(r.WindowText), disabled=pal.color(QPalette.ColorGroup.Disabled, r.WindowText).name(),
                  ring=c(r.Highlight), link=c(r.Link))


def stylesheet(t: Tokens) -> str:
    """The application stylesheet. Rules name a control type or an object name, never a bare QWidget (that would
    reach the video surface). A control that gets a rule gets all its states: Qt stops drawing its own."""
    def art(name: str) -> str:
        return f'url("{(resource_dir() / "ui" / name).as_posix()}")'

    variant = "dark" if t is DARK else "light"
    return f"""
QMenuBar {{ background: {t.surface}; padding: 2px 4px; }}
QMenuBar::item {{ background: transparent; padding: 3px 8px; border-radius: 4px; }}
QMenuBar::item:selected {{ background: {t.hover}; }}
QMenuBar::item:pressed {{ background: {t.pressed}; }}
QMenu {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.outline}; padding: 4px; }}
QMenu::item {{ padding: 5px 24px 5px 8px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t.pressed}; }}
QMenu::item:disabled {{ color: {t.disabled}; }}
QMenu::separator {{ height: 1px; background: {t.border if t is not DARK else t.pressed}; margin: 4px 8px; }}
QMenu::icon:checked {{ background: {t.pressed}; border: 1px solid {t.outline}; border-radius: 4px; }}
QMenu::right-arrow {{ image: {art(f"right-{variant}.svg")}; width: 12px; height: 12px; margin-right: 4px; }}
QMenu::indicator, QCheckBox::indicator, QListView::indicator {{
    width: 14px; height: 14px; background: {t.base}; border: 1px solid {t.outline}; border-radius: 3px; }}
QCheckBox::indicator:hover, QListView::indicator:hover {{ background: {t.hover}; }}
QMenu::indicator:checked, QCheckBox::indicator:checked, QListView::indicator:checked {{
    background: {CORAL}; border-color: {CORAL}; image: {art("check.svg")}; }}
QCheckBox::indicator:disabled {{ background: {t.surface}; border-color: {t.border}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator:focus {{ border: 2px solid {t.text}; width: 12px; height: 12px; }}
QComboBox, QSpinBox {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.outline}; border-radius: 6px;
                       padding: 4px 8px; min-height: 18px; }}
QComboBox:hover, QSpinBox:hover {{ background: {t.hover}; }}
QComboBox:focus, QSpinBox:focus {{ border: 2px solid {t.ring}; padding: 3px 7px; }}
QComboBox:disabled, QSpinBox:disabled {{ color: {t.disabled}; border-color: {t.border}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: {art(f"down-{variant}.svg")}; width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.outline}; }}
QSpinBox::up-button, QSpinBox::down-button {{ border: none; background: transparent; width: 20px; }}
QSpinBox::up-arrow {{ image: {art(f"up-{variant}.svg")}; width: 10px; height: 10px; }}
QSpinBox::down-arrow {{ image: {art(f"down-{variant}.svg")}; width: 10px; height: 10px; }}
QListWidget#pictures {{ background: {t.base}; border: 1px solid {t.outline}; border-radius: 6px; padding: 4px; }}
QListWidget#pictures::item {{ height: 20px; padding: 2px 4px; border: none; border-radius: 4px; }}
QListWidget#pictures::item:selected {{ background: {t.pressed}; color: {t.text}; }}
QToolBar {{ background: {t.surface}; border: none; border-bottom: 1px solid {t.border};
            padding: 2px 8px; spacing: 4px; }}
QToolBar::separator {{ background: {t.border}; width: 1px; margin: 6px 4px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px; }}
QToolButton:hover {{ background: {t.hover}; }}
QToolButton:pressed {{ background: {t.pressed}; }}
QToolButton:checked {{ background: {t.pressed}; border-color: {t.outline}; }}
QToolButton:focus {{ border-color: {t.ring}; }}
QToolButton:disabled {{ color: {t.disabled}; }}
QToolButton#pager {{ border-color: {t.outline}; }}
QToolButton#pager:disabled {{ border-color: {t.border}; }}
QToolButton#pager:focus {{ border-color: {t.ring}; }}

QPushButton {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.outline}; border-radius: 6px;
               padding: 6px 16px; min-height: 18px; }}
QPushButton:hover {{ background: {t.hover}; }}
QPushButton:pressed {{ background: {t.pressed}; }}
QPushButton:focus {{ border: 2px solid {t.ring}; padding: 5px 15px; }}
QPushButton:disabled {{ color: {t.disabled}; border-color: {t.border}; background: {t.surface}; }}
QPushButton#primary {{ background: {CORAL}; color: {INK}; border: 1px solid {CORAL}; font-weight: 600; }}
QPushButton#primary:hover {{ background: {CORAL_HOVER}; border-color: {CORAL_HOVER}; }}
QPushButton#primary:pressed {{ background: {CORAL_PRESSED}; border-color: {CORAL_PRESSED}; }}
QPushButton#primary:focus {{ border: 2px solid {t.text}; padding: 5px 15px; }}
QPushButton#primary:disabled {{ color: {t.disabled}; border-color: {t.border}; background: {t.surface}; }}

QSlider {{ min-height: 24px; }}
QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: {t.track}; }}
QSlider::sub-page:horizontal {{ height: 4px; border-radius: 2px; background: {t.ring}; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: {t.text}; }}
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{ background: {t.ring}; }}
QSlider::sub-page:horizontal:disabled, QSlider::handle:horizontal:disabled {{ background: {t.disabled}; }}

QScrollBar:vertical {{ width: 10px; background: transparent; margin: 0; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; margin: 0; }}
QScrollBar::handle {{ background: {t.outline}; border: 2px solid transparent; border-radius: 5px; }}
QScrollBar::handle:hover {{ background: {t.muted}; }}
QScrollBar::handle:vertical {{ min-height: 32px; margin: 0 2px; border: none; border-radius: 3px; }}
QScrollBar::handle:horizontal {{ min-width: 32px; margin: 2px 0; border: none; border-radius: 3px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QMainWindow::separator {{ background: {t.border}; width: 1px; height: 1px; }}
QMainWindow::separator:hover {{ background: {t.ring}; }}
QStatusBar {{ background: {t.surface}; border-top: 1px solid {t.border}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {t.muted}; padding: 2px 8px; }}
QDockWidget {{ font-weight: 600; titlebar-close-icon: {art(f"close-{variant}.svg")};
                             titlebar-normal-icon: {art(f"float-{variant}.svg")}; }}
QDockWidget::title {{ background: {t.surface}; padding: 8px 12px; }}
QTreeWidget#metadata {{ background: {t.surface}; border: none; padding: 0 4px; }}
QTreeWidget#metadata QHeaderView::section {{ background: {t.surface}; color: {t.muted}; border: none;
    border-bottom: 1px solid {t.border}; padding: 2px 6px; font-weight: 400; }}
QTreeWidget#metadata::item {{ padding: 1px 0; }}
QTreeWidget#metadata::item:selected {{ background: {CORAL}; color: {INK}; }}
QGraphicsView#canvas {{ background: {t.canvas}; border: none; }}
QWidget#videoControls {{ background: {t.surface}; border-top: 1px solid {t.border}; }}
QLabel#muted {{ color: {t.muted}; }}
QLabel#videoTime {{ color: {t.muted}; padding: 0 4px; }}
QToolButton#card {{ background: {t.raised}; border: 1px solid {t.border}; border-radius: 8px;
                    padding: 8px 8px 24px 8px; }}
QToolButton#card:hover {{ background: {t.hover}; border-color: {t.outline}; }}
QToolButton#card:pressed {{ background: {t.pressed}; }}
QToolButton#card:focus {{ border: 2px solid {t.ring}; padding: 7px 7px 23px 7px; }}
QToolTip {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.outline}; padding: 4px 8px; }}
"""


_tokens = DARK


def tokens() -> Tokens:
    """The tokens in use, for widgets that paint for themselves."""
    return _tokens


def high_contrast() -> bool:
    hints = QGuiApplication.styleHints()  # held: PySide deletes accessibility() together with a temporary
    try:
        return hints.accessibility().contrastPreference() == Qt.ContrastPreference.HighContrast
    except AttributeError:  # an older Qt
        return False


def is_dark(name: str) -> bool:
    if name == "dark":
        return True
    if name == "light":
        return False
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def apply_theme(name: str) -> str:
    """Apply ``name`` (system/light/dark) and return the name actually used."""
    global _tokens
    name = name if name in _SCHEMES else "system"
    # Unknown hands control back to Windows, which also tracks later changes.
    QGuiApplication.styleHints().setColorScheme(_SCHEMES[name])
    app = QApplication.instance()
    if app is None:
        return name
    if high_contrast():
        app.setPalette(QPalette())  # none of ours: Qt takes the colours of the Windows contrast theme
        pal = app.palette()
        _tokens, sheet = _from_palette(pal), ""
    else:
        _tokens = DARK if is_dark(name) else LIGHT
        pal, sheet = _palette(_tokens), stylesheet(_tokens)
    app.setPalette(pal)
    if app.styleSheet() != sheet:  # setting it restyles every widget
        app.setStyleSheet(sheet)
    return name
