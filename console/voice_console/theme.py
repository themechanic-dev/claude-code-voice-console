"""Look and feel: Qt's Fusion style with our own light and dark palettes and a small stylesheet, so the console looks
the same on Linux and Windows and follows the system's light/dark choice. The colours are the Proxmox Controller's."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Colors:
    window: str
    view: str
    card: str
    card_hover: str
    border: str
    text: str
    dim: str
    accent: str
    accent_text: str
    danger: str
    success: str
    warning: str


DARK = Colors(window="#222226", view="#1d1d20", card="#2e2e32", card_hover="#38383d", border="#3d3d42",
              text="#f2f2f2", dim="#a0a0a8", accent="#3584e4", accent_text="#ffffff", danger="#e5484d",
              success="#3fb950", warning="#e5a50a")
LIGHT = Colors(window="#fafafb", view="#ffffff", card="#ffffff", card_hover="#f0f0f3", border="#dcdce0",
               text="#1d1d20", dim="#5e5e66", accent="#1c71d8", accent_text="#ffffff", danger="#c01c28",
               success="#26a269", warning="#9c6e03")


_OWN_PALETTE = False  # apply() has put the app's own palette in place of the system's
_forced: bool | None = None  # apply(dark=…) chose the theme itself (tests, pictures)
_glass = False  # cards let the window's background (the rain) show through a little


def is_dark() -> bool:
    if _forced is not None:
        return _forced
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme == Qt.ColorScheme.Dark:
        return True
    if scheme == Qt.ColorScheme.Light:
        return False
    # No preference said (GNOME's "default"): the system's palette decides, but only before apply() replaced it with
    # the app's own; read after that, it would be the app's own colour. No preference then means light.
    if _OWN_PALETTE:
        return False
    return QGuiApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128


def colors() -> Colors:
    return DARK if is_dark() else LIGHT


def apply(app: QApplication, dark: bool | None = None, glass: bool | None = None) -> Colors:
    """The theme's palette and stylesheet for the whole app. `glass`: cards and lists see-through a little, for a
    window with a background of its own; left as it was when not given."""
    global _OWN_PALETTE, _forced, _glass
    if dark is not None:
        _forced = dark
    if glass is not None:
        _glass = glass
    c = colors()
    app.setStyle("Fusion")
    pal = QPalette()
    for role, value in ((QPalette.ColorRole.Window, c.window), (QPalette.ColorRole.Base, c.view),
                        (QPalette.ColorRole.AlternateBase, c.card), (QPalette.ColorRole.Button, c.card),
                        (QPalette.ColorRole.Text, c.text), (QPalette.ColorRole.WindowText, c.text),
                        (QPalette.ColorRole.ButtonText, c.text), (QPalette.ColorRole.ToolTipBase, c.card),
                        (QPalette.ColorRole.ToolTipText, c.text), (QPalette.ColorRole.PlaceholderText, c.dim),
                        (QPalette.ColorRole.Highlight, c.accent), (QPalette.ColorRole.HighlightedText, c.accent_text),
                        (QPalette.ColorRole.Accent, c.accent), (QPalette.ColorRole.Link, c.accent)):
        pal.setColor(role, QColor(value))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(c.dim))
    app.setPalette(pal)
    _OWN_PALETTE = True
    app.setStyleSheet(stylesheet(c, _glass))
    return c


def stylesheet(c: Colors, glass: bool = False) -> str:
    card = _alpha(c.card, 0.86) if glass else c.card
    view = _alpha(c.view, 0.80) if glass else c.view
    return f"""
    QWidget {{ font-size: 10.5pt; }}
    QFrame#card {{ background: {card}; border: 1px solid {c.border}; border-radius: 12px; }}
    QLabel#title {{ font-size: 17pt; font-weight: 700; }}
    QLabel#heading {{ font-size: 11.5pt; font-weight: 700; }}
    QLabel#headingNote {{ font-size: 9.5pt; color: {c.dim}; }}  /* beside a heading: the folded routines' line */
    QLabel#big {{ font-size: 19pt; font-weight: 700; }}
    QLabel#dim, QLabel#caption {{ color: {c.dim}; }}
    QLabel#caption {{ font-size: 9pt; }}
    QLabel#signatureMark {{ border: 1px solid {_alpha(c.text, 0.35)}; border-radius: 4px; padding: 2px 10px;
                            letter-spacing: 3px; font-size: 9pt; color: {_alpha(c.text, 0.75)}; }}
    QLabel#signatureLine {{ font-size: 8.5pt; color: {_alpha(c.text, 0.55)}; }}
    QFrame#signatureRule {{ background: {c.border}; border: none; }}
    QLabel[pill="true"] {{ border-radius: 10px; padding: 2px 10px; font-weight: 700; font-size: 9.5pt; }}
    QLabel[pill="true"][state="online"] {{ background: {_alpha(c.success, 0.18)}; color: {c.success}; }}
    QLabel[pill="true"][state="offline"] {{ background: {_alpha(c.dim, 0.18)}; color: {c.dim}; }}
    QLabel[pill="true"][state="unknown"] {{ background: {_alpha(c.warning, 0.18)}; color: {c.warning}; }}
    QLabel[pill="true"][state="error"] {{ background: {_alpha(c.danger, 0.18)}; color: {c.danger}; }}
    QLabel#problem {{ color: {c.danger}; }}
    QLabel#doing {{ font-size: 9.5pt; font-weight: 700; }}  /* what Claude does in a chat (chat_status.py) */
    QLabel#doing[state="thinking"] {{ color: {c.accent}; }}
    QLabel#doing[state="working"] {{ color: {c.success}; }}
    QLabel#doing[state="waiting"] {{ color: {c.dim}; font-weight: 400; }}
    QLabel#tag {{ border: 1px solid {c.border}; border-radius: 7px; padding: 0px 6px; font-size: 8pt; color: {c.dim}; }}
    QLabel#tag[place="terminal"] {{ color: {c.warning}; border-color: {_alpha(c.warning, 0.6)}; }}
    QFrame#lost {{ background: {_alpha(c.warning, 0.12)}; border: 1px solid {_alpha(c.warning, 0.5)};
                   border-radius: 10px; }}
    QFrame#bubble-claude, QFrame#bubble-you {{ background: transparent; border: none; }}  /* no frame: the words alone,
       with a halo of their own (conversation.halo), over the background (his choice, 2026-11-03) */
    QScrollArea#messages, QWidget#messages-content {{ background: transparent; }}
    QPushButton#file {{ text-align: left; }}
    QFrame#waiting-file {{ background: {c.card_hover}; border: 1px solid {c.border}; border-radius: 10px; }}
    QLabel#file-mark {{ background: {c.card}; border-radius: 6px; color: {c.dim}; font-size: 8.5pt; font-weight: 700; }}
    QPushButton {{ background: {c.card_hover}; border: 1px solid {c.border}; border-radius: 8px; padding: 3px 10px;
                   font-size: 10pt; }}  /* 26 pixels high: 32 looked big on a 1080 screen (2026-11-03) */
    QPushButton:hover {{ border-color: {c.dim}; }}
    QPushButton:disabled {{ color: {c.dim}; background: {c.card}; }}
    QPushButton[kind="flat"] {{ background: transparent; border-color: transparent; }}
    QPushButton[kind="flat"]:hover {{ border-color: {c.border}; }}
    QPushButton[kind="primary"] {{ background: {c.accent}; border-color: {c.accent}; color: {c.accent_text};
                                   font-weight: 700; padding: 4px 14px; }}
    QPushButton[kind="primary"]:disabled {{ background: {_alpha(c.accent, 0.35)}; color: {c.dim}; }}
    QPushButton:checked {{ background: {_alpha(c.accent, 0.28)}; border-color: {c.accent}; font-weight: 700; }}
    QPushButton#choice:checked {{ font-weight: 400; }}  /* bold, the choice picked was wider than its button */
    QPushButton#choice:disabled {{ background: {_alpha(c.card, 0.30)}; border-color: {_alpha(c.border, 0.50)}; }}
    QPushButton#choice:checked:disabled {{ background: {_alpha(c.accent, 0.28)}; border-color: {c.accent}; }}
    QToolButton#menuButton {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 0; }}
    QToolButton#menuButton:hover, QToolButton#menuButton:pressed {{ background: {c.card_hover};
                                                                     border-color: {c.border}; }}
    QToolButton#menuButton::menu-indicator {{ image: none; width: 0; }}
    QMenu {{ background: {c.card}; border: 1px solid {c.border}; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px 6px 10px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {c.card_hover}; }}
    QMenu::separator {{ height: 1px; background: {c.border}; margin: 4px 6px; }}
    QListWidget {{ background: {view}; border: 1px solid {c.border}; border-radius: 8px; outline: none; }}
    QListWidget#topics::item {{ padding: 6px 8px; }}
    QListWidget#topics::item:selected {{ background: {_alpha(c.accent, 0.30)}; color: {c.text}; }}
    QScrollArea#page, QWidget#page-content {{ background: transparent; }}
    QListWidget::item {{ padding: 0; border-radius: 6px; }}
    QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
    QScrollBar::handle {{ background: {_alpha(c.text, 0.22)}; border-radius: 4px; }}
    QScrollBar::handle:hover {{ background: {_alpha(c.text, 0.38)}; }}
    QScrollBar::handle:vertical {{ min-height: 32px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
    QWidget#backdrop[overVideo="true"] QLabel#title, QWidget#backdrop[overVideo="true"] QLabel#heading {{ color: #ffffff; }}
    QWidget#backdrop[overVideo="true"] QLabel#headingNote {{ color: rgba(255, 255, 255, 0.85); }}
    QWidget#backdrop[overVideo="true"] QPushButton#titleButton, QWidget#backdrop[overVideo="true"] QToolButton#menuButton {{
        color: #ffffff; }}
    QWidget#backdrop[overVideo="true"] QToolButton#menuButton:hover,
    QWidget#backdrop[overVideo="true"] QToolButton#menuButton:pressed {{
        background: rgba(255, 255, 255, 0.18); border-color: rgba(255, 255, 255, 0.40); }}
    QWidget#backdrop[overVideo="true"] QFrame#bubble-claude QLabel,
    QWidget#backdrop[overVideo="true"] QFrame#bubble-you QLabel {{ color: #ffffff; }}
    QWidget#backdrop[overVideo="true"] QFrame#bubble-claude QLabel#caption,
    QWidget#backdrop[overVideo="true"] QFrame#bubble-you QLabel#caption {{ color: rgba(255, 255, 255, 0.78); }}
    QWidget#backdrop[overVideo="true"] QPushButton#choice:disabled {{ color: rgba(255, 255, 255, 0.60);
        background: rgba(255, 255, 255, 0.10); border-color: rgba(255, 255, 255, 0.28); }}
    QWidget#backdrop[overVideo="true"] QPushButton#choice:checked:disabled {{ color: #ffffff;
        background: {_alpha(c.accent, 0.45)}; border-color: {c.accent}; }}
    QWidget#backdrop[overVideo="true"] QFrame#card {{ background: {_alpha(c.card, 0.84)}; }}
    QWidget#backdrop[overVideo="true"] QListWidget {{ background: {_alpha(c.view, 0.80)}; }}
    QWidget#backdrop[overVideo="true"] QScrollBar::handle {{ background: rgba(255, 255, 255, 0.40); }}
    """


def _alpha(hexcolor: str, alpha: float) -> str:
    col = QColor(hexcolor)
    return f"rgba({col.red()}, {col.green()}, {col.blue()}, {alpha})"


def refresh_widget_style(widget) -> None:
    """Re-apply the stylesheet after changing a dynamic property (pill state…)."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
