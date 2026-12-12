from __future__ import annotations

TOKENS = {
    "font.primary": "Segoe UI", "font.mono": "Consolas", "font.size.body": 14,
    "font.size.small": 12, "font.size.h1": 26, "font.size.h2": 20, "font.size.h3": 16,
    "radius.sm": 4, "radius.md": 6, "radius.lg": 8,
    "spacing": (4, 8, 12, 16, 24, 32), "motion.fast": 120, "motion.normal": 200,
    "shadow.sm": "none", "shadow.md": "none",
}

COLORS = {
    "bg": "#0A0F16",
    "bg2": "#0F1621",
    "card": "#141E2B",
    "card_hover": "#192536",
    "red": "#4F7CFF",
    "red_hover": "#6D94FF",
    "red_dark": "#253F78",
    "text": "#F3F6FA",
    "muted": "#9AA8BA",
    "dim": "#9AA8BA",
    "border": "#263448",
    "success": "#3CCB98",
    "warning": "#F2B84B",
    "error": "#FF6673",
    "info": "#7C8CFF",
}
COLORS.update(primary=COLORS['red'], surface=COLORS['bg2'], surfaceElevated=COLORS['card'],
              textMuted=COLORS['muted'], danger=COLORS['error'])

APP_QSS = f"""
* {{
    font-family: "Segoe UI";
    font-size: 14px;
    color: {COLORS['text']};
}}
QMainWindow, QDialog, QWidget#workspace {{
    background-color: {COLORS['bg']};
}}
QWidget {{
    background-color: transparent;
}}
QLabel {{
    background-color: transparent;
}}
QLabel[muted="true"] {{
    color: {COLORS['muted']};
}}
QLabel[dim="true"] {{
    color: {COLORS['dim']};
}}
QLabel[heading="true"] {{
    font-size: 27px;
    font-weight: 700;
}}
QLabel[subheading="true"] {{
    font-size: 18px;
    font-weight: 650;
}}
QFrame#card, QWidget#card {{
    background-color: {COLORS['card']};
    border: 1px solid {COLORS['border']};
    border-radius: 9px;
}}
QDialog {{ background-color: {COLORS['bg']}; color: {COLORS['text']}; }}
QFrame#card:hover {{
    border-color: #343D4E;
}}
QPushButton {{
    min-height: 38px;
    padding: 0 16px;
    border-radius: 7px;
    background-color: #192434;
    border: 1px solid #2C3B50;
    color: {COLORS['text']};
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: #202E41;
    border-color: #4A607C;
}}
QPushButton:pressed {{
    background-color: #151A23;
}}
QPushButton:checked {{
    background-color: #1F376B;
    border-color: {COLORS['primary']};
    color: {COLORS['text']};
}}
QPushButton:disabled {{
    color: #626B79;
    background-color: #12161D;
    border-color: #202632;
}}
QPushButton[primary="true"] {{
    background-color: {COLORS['red']};
    border-color: {COLORS['red']};
    color: white;
}}
QPushButton[primary="true"]:hover {{
    background-color: {COLORS['red_hover']};
    border-color: {COLORS['red_hover']};
}}
QPushButton[danger="true"] {{
    background-color: #29171D;
    border-color: #71303A;
    color: #FFB5BC;
}}
QPushButton[danger="true"]:hover {{
    background-color: #351B23;
    border-color: #9A3B48;
}}
QPushButton[ghost="true"] {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {COLORS['muted']};
}}
QPushButton[ghost="true"]:hover {{
    color: {COLORS['text']};
    background-color: #171C25;
}}
QPushButton[nav="true"] {{
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 0 13px;
    color: {COLORS['muted']};
    font-weight: 600;
    min-height: 40px;
    text-align: left;
}}
QPushButton[nav="true"]:hover {{
    color: {COLORS['text']};
    background-color: #121720;
}}
QPushButton[navActive="true"] {{
    color: {COLORS['text']};
    background-color: #121720;
    border-left: 2px solid {COLORS['red']};
}}
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QDateTimeEdit, QComboBox {{
    min-height: 38px;
    background-color: #0C131D;
    border: 1px solid {COLORS['border']};
    border-radius: 7px;
    padding: 0 11px;
    selection-background-color: {COLORS['red_dark']};
}}
QTextEdit, QPlainTextEdit {{
    padding: 10px;
}}
QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QSpinBox:hover,
QDoubleSpinBox:hover, QDateTimeEdit:hover, QComboBox:hover {{
    border-color: #3B4558;
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QDateTimeEdit:focus, QComboBox:focus {{
    border-color: {COLORS['red']};
}}
QComboBox::drop-down {{
    border: none;
    width: 30px;
}}
QComboBox QAbstractItemView {{
    background-color: {COLORS['card']};
    border: 1px solid {COLORS['border']};
    selection-background-color: #1F376B;
    outline: none;
    padding: 4px;
}}
QCheckBox {{
    spacing: 9px;
}}
QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border: 1px solid #3B4558;
    border-radius: 5px;
    background-color: #0F131B;
}}
QCheckBox::indicator:checked {{
    background-color: {COLORS['red']};
    border-color: {COLORS['red']};
}}
QTableWidget, QTableView {{
    background-color: #0C121B;
    alternate-background-color: #101925;
    border: 1px solid {COLORS['border']};
    border-radius: 8px;
    gridline-color: #1B212C;
    selection-background-color: #1F376B;
    selection-color: white;
    outline: none;
}}
QTableWidget::item, QTableView::item {{
    padding: 7px 9px;
    border-bottom: 1px solid #191F29;
}}
QHeaderView {{
    background-color: transparent;
}}
QHeaderView::section {{
    min-height: 38px;
    background-color: #121C29;
    color: {COLORS['muted']};
    border: none;
    border-bottom: 1px solid {COLORS['border']};
    padding: 0 9px;
    font-weight: 600;
}}
QTableCornerButton::section {{
    background-color: #111620;
    border: none;
}}
QListWidget {{
    background-color: #0C121B;
    border: 1px solid {COLORS['border']};
    border-radius: 8px;
    outline: none;
    padding: 5px;
}}
QListWidget::item {{
    background-color: #171C26;
    border: 1px solid #262E3B;
    border-radius: 8px;
    padding: 9px;
    margin: 2px;
}}
QListWidget::item:hover {{
    background-color: #1D2430;
    border-color: #3C4658;
}}
QListWidget::item:selected {{
    background-color: #1F376B;
    border-color: #4F7CFF;
}}
QListWidget[kanban="true"] {{
    background-color: transparent;
    border: none;
    padding: 0;
}}
QScrollArea, QStackedWidget {{
    background-color: transparent;
    border: none;
}}
QScrollBar:vertical {{
    width: 10px;
    background-color: transparent;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background-color: #303847;
    min-height: 32px;
    border-radius: 5px;
}}
QScrollBar::handle:vertical:hover {{
    background-color: #465164;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ height: 10px; background-color: transparent; margin: 2px; }}
QScrollBar::handle:horizontal {{ background-color: #303847; min-width: 32px; border-radius: 5px; }}
QScrollBar::handle:horizontal:hover {{ background-color: #465164; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QTabWidget::pane {{
    border: none;
    background-color: transparent;
}}
QTabBar {{
    background-color: transparent;
}}
QTabBar::tab {{
    background-color: transparent;
    color: {COLORS['muted']};
    padding: 11px 15px;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:hover {{
    color: {COLORS['text']};
    background-color: #121720;
}}
QTabBar::tab:selected {{
    color: {COLORS['text']};
    border-bottom: 2px solid {COLORS['red']};
}}
QProgressBar {{
    min-height: 9px;
    max-height: 9px;
    border: none;
    border-radius: 4px;
    background-color: #242B36;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background-color: {COLORS['red']};
    border-radius: 4px;
}}
QSplitter::handle {{
    background-color: {COLORS['border']};
    width: 1px;
    height: 1px;
}}
QFrame#toast {{
    background-color: #171A1F;
    border: 1px solid #343A43;
    border-radius: 10px;
}}
QFrame#toast QLabel {{
    background-color: transparent;
    border: none;
}}
QToolTip {{
    background-color: #1B202A;
    color: white;
    border: 1px solid #3B4558;
    padding: 6px;
}}
QMenu {{
    background-color: {COLORS['card']};
    border: 1px solid {COLORS['border']};
    border-radius: 9px;
    padding: 5px;
}}
QMenu::item {{ padding: 8px 22px 8px 11px; border-radius: 7px; }}
QMenu::item:selected {{ background-color: #1F376B; }}
QToolButton {{
    background-color: transparent;
    border: none;
    border-radius: 7px;
    padding: 5px;
}}
QToolButton:hover {{ background-color: #1A202A; }}
QPushButton:focus, QToolButton:focus {{ border: 1px solid {COLORS['primary']}; }}
QFrame#sidebar {{ background: {COLORS['bg2']}; border-right: 1px solid {COLORS['border']}; }}
QLabel[sectionLabel="true"] {{ color: {COLORS['muted']}; font-size: 12px; padding: 8px 12px 4px 12px; }}
QLabel[mono="true"] {{ font-family: "Consolas"; }}
"""
