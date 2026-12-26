'''Crod visual identity: modern Kurdish-inspired dark theme for the PySide6 UI.

The palette draws from Kurdistan without turning the interface into a flag: deep
mountain greens form the canvas, warm ivory carries text, the 21-ray sun inspires
the gold accents, and red is reserved for destructive or high-attention actions.
Fonts resolve at runtime with Windows fallbacks.
'''
from __future__ import annotations
from PySide6.QtGui import QColor, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication

TOKENS = {
    'bg': '#07110E',              # deep mountain-night green
    'sidebar': '#0A1712',
    'surface': '#101F19',
    'surface_hi': '#172B22',
    'input': '#081510',
    'border': '#263D31',
    'border_hi': '#3C5947',
    'text': '#F5F1E6',            # warm ivory
    'text_muted': '#AEBCAF',
    'text_faint': '#718176',
    'primary': '#22B86B',         # Kurdistan green, modernized
    'primary_hov': '#35D381',
    'primary_dim': '#123B29',
    'on_primary': '#04130C',
    'danger': '#E63946',          # Kurdistan red, reserved for stop/destructive
    'danger_hov': '#F0525E',
    'danger_dim': '#481B20',
    'success': '#22B86B',
    'warning': '#F4C431',         # 21-ray sun gold
    'gold': '#F4C431',
    'gold_hov': '#FFD95C',
    'gold_dim': '#3C3112',
    'kurd_red': '#E31E24',
    'kurd_green': '#149D55',
    'kurd_white': '#FFF8E7',
    'neutral': '#1B3429',
    'neutral_hov': '#254737',
    'neutral_dark': '#10231B',
    'neutral_dark_hov': '#1B372B' }
SPACING = {
    'xs': 4,
    'sm': 8,
    'md': 12,
    'lg': 16,
    'xl': 24 }
RADIUS = 14
SIDEBAR_WIDTH = 204
WINDOW_DEFAULT = (940, 640)
WINDOW_MIN = (700, 500)

_SANS_CANDIDATES = ('Segoe UI', 'Segoe UI Variable Text', 'Inter')
_MONO_CANDIDATES = ('JetBrains Mono', 'Cascadia Code', 'Cascadia Mono', 'Consolas')
SANS_FONT = 'Segoe UI'
MONO_FONT = 'Consolas'


def _resolve_fonts():
    global SANS_FONT, MONO_FONT
    try:
        families = set(QFontDatabase.families())
    except Exception:
        return
    for name in _SANS_CANDIDATES:
        if name in families:
            SANS_FONT = name
            break
    for name in _MONO_CANDIDATES:
        if name in families:
            MONO_FONT = name
            break


def build_stylesheet():
    t = TOKENS
    return f'''
QWidget {{
    background-color: transparent;
    color: {t['text']};
    font-family: '{SANS_FONT}';
    font-size: 13px;
}}
QMainWindow, QDialog, QMessageBox {{
    background-color: {t['bg']};
}}
QToolTip {{
    background-color: {t['surface_hi']};
    color: {t['text']};
    border: 1px solid {t['border_hi']};
    border-radius: 8px;
    padding: 6px 8px;
}}
QLabel {{
    background-color: transparent;
    padding: 0;
    margin: 0;
}}
QFrame#Card {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {t['surface']}, stop:1 #0C1914);
    border: 1px solid {t['border']};
    border-radius: {RADIUS}px;
}}
QFrame#Card[variant="status"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #12241B, stop:1 #0B1813);
    border: 1px solid {t['gold_dim']};
    border-left: 4px solid {t['gold']};
}}
QWidget#PlayerRow {{
    background-color: {t['surface']};
    border: 1px solid {t['border']};
    border-radius: 11px;
}}
QWidget#SidebarPanel {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #0B1B14, stop:1 {t['sidebar']});
    border-right: 1px solid {t['border']};
}}
QStackedWidget, QScrollArea {{
    background-color: transparent;
    border: none;
}}
QLabel#SectionTitle {{
    color: {t['gold']};
    font-weight: 700;
    font-size: 10px;
    background-color: transparent;
}}
QLabel#SectionTitle:disabled {{
    color: {t['text_faint']};
}}
QLabel#DurationUnit:disabled {{
    color: {t['text_faint']};
}}
QLabel#PageTitle {{
    font-size: 24px;
    font-weight: 700;
    letter-spacing: 0.2px;
    color: {t['text']};
    background-color: transparent;
}}
QLabel#PageSubtitle {{
    color: {t['text_muted']};
    font-size: 12px;
    background-color: transparent;
}}
QLabel#StatValue {{
    font-family: '{MONO_FONT}';
    font-size: 15px;
    font-weight: 700;
    color: {t['text']};
    background-color: transparent;
}}
QLabel#StatTitle {{
    color: {t['text_faint']};
    font-size: 10px;
    font-weight: 700;
    background-color: transparent;
}}
QLabel#Brand {{
    font-family: '{SANS_FONT}';
    font-size: 23px;
    font-weight: 800;
    letter-spacing: 0.4px;
    background-color: transparent;
}}
QLabel#BrandTagline {{
    color: {t['gold']};
    font-family: '{MONO_FONT}';
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1.4px;
    background-color: transparent;
}}
QLabel#SidebarFooter {{
    color: {t['text_muted']};
    font-size: 11px;
    background-color: transparent;
}}
QLabel#SidebarCredit {{
    color: {t['text_muted']};
    font-size: 10px;
    background-color: transparent;
}}
QPushButton {{
    background-color: {t['neutral']};
    border: 1px solid {t['border_hi']};
    border-radius: 10px;
    color: {t['text']};
    padding: 7px 14px;
    min-height: 30px;
}}
QPushButton:hover {{
    background-color: {t['neutral_hov']};
    border-color: {t['text_faint']};
}}
QPushButton:pressed {{
    background-color: {t['neutral_dark_hov']};
}}
QPushButton:disabled {{
    background-color: {t['surface_hi']};
    border-color: {t['border']};
    color: {t['text_faint']};
}}
QPushButton[role="primary"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {t['primary_hov']}, stop:1 {t['primary']});
    border-color: {t['primary_hov']};
    color: {t['on_primary']};
    font-weight: 800;
}}
QPushButton[role="primary"]:hover {{
    background-color: {t['primary_hov']};
    border-color: {t['gold']};
}}
QPushButton[role="primary"]:pressed {{
    background-color: {t['primary']};
}}
QPushButton[role="primary"]:disabled {{
    background-color: {t['primary_dim']};
    border-color: {t['primary_dim']};
    color: {t['text_faint']};
}}
QPushButton[role="danger"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {t['danger_hov']}, stop:1 {t['danger']});
    border-color: {t['danger_hov']};
    color: #ffffff;
    font-weight: 800;
}}
QPushButton[role="danger"]:hover {{
    background-color: {t['danger_hov']};
    border-color: {t['gold']};
}}
QPushButton[role="danger"]:disabled {{
    background-color: {t['danger_dim']};
    border-color: {t['danger_dim']};
    color: {t['text_faint']};
}}
QPushButton[role="neutral"] {{
    background-color: {t['neutral']};
    color: {t['text']};
}}
QPushButton[role="neutral"]:hover {{
    background-color: {t['neutral_hov']};
}}
QPushButton[role="chip"] {{
    background-color: {t['neutral_dark']};
    border-color: {t['border']};
    color: {t['text']};
    padding: 4px 11px;
    min-height: 25px;
    border-radius: 8px;
}}
QPushButton[role="chip"]:hover {{
    background-color: {t['neutral_dark_hov']};
    border-color: {t['gold_dim']};
    color: {t['gold_hov']};
}}
QPushButton[role="chip"]:disabled {{
    background-color: {t['surface_hi']};
    color: {t['text_faint']};
}}
QPushButton[role="segment"] {{
    background-color: {t['input']};
    border: 1px solid {t['border_hi']};
    color: {t['text_muted']};
    padding: 6px 13px;
}}
QPushButton[role="segment"]:hover:!checked {{
    border-color: {t['text_muted']};
    color: {t['text']};
}}
QPushButton[role="segment"]:checked {{
    background-color: rgba(244, 196, 49, 0.14);
    color: {t['gold_hov']};
    border-color: {t['gold']};
    font-weight: 800;
}}
QPushButton[role="segment"][underDevelopment="true"] {{
    color: {t['text_faint']};
    border-color: {t['border']};
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit, QPlainTextEdit {{
    background-color: {t['input']};
    border: 1px solid {t['border_hi']};
    border-radius: 9px;
    padding: 6px 9px;
    selection-background-color: {t['primary_hov']};
    selection-color: {t['on_primary']};
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover,
QTextEdit:hover, QPlainTextEdit:hover {{
    border-color: {t['text_faint']};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QTextEdit:focus, QPlainTextEdit:focus {{
    border-color: {t['gold']};
}}
QComboBox::drop-down {{
    border: none;
    width: 26px;
}}
QComboBox QAbstractItemView {{
    background-color: {t['surface_hi']};
    border: 1px solid {t['border_hi']};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {t['neutral_hov']};
    selection-color: {t['text']};
}}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    background-color: {t['neutral_dark']};
    border: none;
    width: 18px;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: {t['neutral_dark_hov']};
}}
QSpinBox#DurationSpin {{
    font-family: '{MONO_FONT}';
    font-weight: 700;
    min-height: 30px;
    max-height: 30px;
    padding: 2px 6px;
}}
QSpinBox:disabled, QDoubleSpinBox:disabled, QSpinBox#DurationSpin:disabled {{
    color: {t['text_faint']};
    background-color: {t['surface']};
    border-color: {t['border']};
}}
QPushButton[role="stepper"] {{
    background-color: {t['neutral_dark']};
    border-color: {t['border']};
    padding: 0;
    min-height: 13px;
    max-height: 13px;
    min-width: 22px;
    max-width: 22px;
    border-radius: 4px;
}}
QPushButton[role="stepper"]:hover {{
    background-color: {t['neutral_dark_hov']};
    border-color: {t['gold_dim']};
}}
QPushButton[role="stepper"]:pressed {{
    background-color: {t['neutral']};
}}
QPushButton[role="stepper"]:disabled {{
    background-color: {t['surface_hi']};
}}
QPushButton[role="help"] {{
    background-color: transparent;
    color: {t['gold']};
    padding: 0;
    min-height: 18px;
    min-width: 18px;
    max-height: 18px;
    max-width: 18px;
    border-radius: 9px;
    border: 1px solid {t['gold_dim']};
    font-size: 11px;
    font-weight: bold;
}}
QPushButton[role="help"]:hover {{
    color: {t['gold_hov']};
    border-color: {t['gold']};
}}
QPushButton[role="icon"] {{
    background-color: {t['neutral_dark']};
    color: {t['text']};
    padding: 0;
    min-height: 34px;
    min-width: 34px;
    max-height: 34px;
    max-width: 34px;
    border-radius: 8px;
}}
QPushButton[role="icon"]:hover {{
    background-color: {t['neutral_dark_hov']};
    border-color: {t['gold_dim']};
}}
QPushButton[role="icon"]:checked {{
    background-color: {t['neutral']};
}}
QListWidget {{
    background-color: {t['input']};
    border: 1px solid {t['border']};
    border-radius: 10px;
    padding: 5px;
    outline: none;
}}
QListWidget::item {{
    padding: 8px 10px;
    border-radius: 7px;
    color: {t['text']};
}}
QListWidget::item:selected {{
    background-color: {t['neutral_hov']};
    color: {t['text']};
}}
QListWidget#Sidebar {{
    background-color: transparent;
    border: none;
    padding: 4px;
    outline: none;
}}
QListWidget#Sidebar::item {{
    margin: 2px 2px;
    padding: 11px 13px;
    border-radius: 10px;
    border: 1px solid transparent;
    color: {t['text_muted']};
}}
QListWidget#Sidebar::item:selected {{
    background-color: rgba(244, 196, 49, 0.13);
    border: 1px solid rgba(244, 196, 49, 0.38);
    color: {t['text']};
    font-weight: 700;
}}
QListWidget#Sidebar::item:hover:!selected {{
    background-color: rgba(34, 184, 107, 0.10);
    color: {t['text']};
}}
QStatusBar {{
    background-color: {t['sidebar']};
    border-top: 1px solid {t['border']};
    color: {t['text_muted']};
    font-family: '{MONO_FONT}';
    font-size: 11px;
}}
QStatusBar::item {{
    border: none;
}}
QScrollArea {{
    border: none;
    background-color: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 11px;
    margin: 2px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 11px;
    margin: 2px;
}}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background: {t['border_hi']};
    border-radius: 5px;
    min-height: 24px;
    min-width: 24px;
}}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
    background: {t['text_faint']};
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    height: 0;
    width: 0;
}}
QSplitter::handle {{
    background-color: {t['border']};
}}
QSplitter::handle:hover {{
    background-color: {t['gold_dim']};
}}
QCheckBox#ToggleSwitch {{
    spacing: 8px;
    background-color: transparent;
}}
QCheckBox#ToggleSwitch::indicator {{
    width: 0;
    height: 0;
    border: none;
}}
'''


def apply_theme(app):
    app.setStyle('Fusion')
    _resolve_fonts()
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(TOKENS['bg']))
    pal.setColor(QPalette.Base, QColor(TOKENS['input']))
    pal.setColor(QPalette.AlternateBase, QColor(TOKENS['surface']))
    pal.setColor(QPalette.Text, QColor(TOKENS['text']))
    pal.setColor(QPalette.WindowText, QColor(TOKENS['text']))
    pal.setColor(QPalette.Button, QColor(TOKENS['surface']))
    pal.setColor(QPalette.ButtonText, QColor(TOKENS['text']))
    pal.setColor(QPalette.ToolTipBase, QColor(TOKENS['surface_hi']))
    pal.setColor(QPalette.ToolTipText, QColor(TOKENS['text']))
    pal.setColor(QPalette.Highlight, QColor(TOKENS['primary_hov']))
    pal.setColor(QPalette.HighlightedText, QColor(TOKENS['on_primary']))
    app.setPalette(pal)
    app.setStyleSheet(build_stylesheet())


# Back-compat: some call sites import STYLESHEET directly.
STYLESHEET = build_stylesheet()
