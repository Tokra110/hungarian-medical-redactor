"""Clinical theme with real tonal zones: dark teal header band, white hero
card on a gray-green canvas, tinted wells for secondary sections, dark log.

The one source of the look. Every colour, radius, font size and layout size
has its name here. Other modules use the names and type no value.
"""

from redactor import Stage

# --- colours (each value once) ---
BG = "#C2CCC7"
SURFACE = "#FFFFFF"
WELL = "#E2E9E6"
ROW_ALT = "#EFF4F2"
BORDER = "#B7C1BD"
BORDER_SOFT = BG
TEXT = "#16211E"
TEXT_MUTED = "#4D5754"  # the lightest tone that people can still read on BG (4.5:1)
ACCENT = "#0F6E56"
ACCENT_HOVER = "#0C5A47"
ACCENT_SOFT = "#DFF2EC"
HEADER_BG = "#14453A"
HEADER_TEXT = "#F2F7F5"
HEADER_OVERLAY = "rgba(255, 255, 255, 0.10)"
HEADER_OVERLAY_HOVER = "rgba(255, 255, 255, 0.14)"
HEADER_OVERLAY_BORDER = "rgba(255, 255, 255, 0.22)"
LOG_BG = "#222A27"
LOG_TEXT = "#A8BCB4"
WARN_BG = "#FAEEDA"
WARN_TEXT = "#854F0B"
OK_TEXT = "#3B6D11"
OK_BG = "#EAF3DE"
FAIL_TEXT = "#A32D2D"

# --- radii (px) ---
RADIUS_S = 4
RADIUS = 6
RADIUS_L = 8
RADIUS_CARD = 10

# --- fonts (pt) ---
FONT_SIZE = 10
FONT_SIZE_TITLE = 14
FONT_SIZE_LOG = 9
WEIGHT_STRONG = 600

# --- sizes for the layouts (px); paddings are left, top, right, bottom ---
GAP_NONE = 0
GAP_XS = 4
GAP_S = 6
GAP = 8
GAP_L = 10
GAP_XL = 16
PAD_NONE = (0, 0, 0, 0)
PAD_TOGGLE = (2, 2, 2, 2)
PAD_CARD = (14, 12, 14, 12)
PAD_CARD_FOOTER = (14, 10, 14, 8)
PAD_HEADER = (16, 10, 16, 10)
PAD_PAGE = (16, 12, 16, 14)
ROW_HEIGHT = 30
PROGRESS_HEIGHT = 8
HEADER_ICON = 28
ANIMATION_MS = 160
LOG_HEIGHT = 160
WINDOW_SIZE = (800, 680)
DIALOG_MIN_WIDTH = 520

_BORDER_WIDTH = 1
_BAR_WIDTH = 4


def state_colors(stage: str, needs_review: bool) -> tuple[str | None, str | None]:
    """The text and background colour for the state of a file. None: no own colour."""
    if needs_review:
        return WARN_TEXT, WARN_BG
    text = {
        Stage.QUEUED: TEXT_MUTED,
        Stage.DONE: OK_TEXT,
        Stage.FAILED: FAIL_TEXT,
    }.get(stage)
    return text, None


# --- style sheet ---
# Every control keeps a border of the same width in all states, so the focus
# border does not move the layout. A control with a filled ground has a border in
# the colour of its ground (Qt paints no ground below a transparent one). On
# focus it is a double line, because one line would melt into the ground.
APP_QSS = f"""
QWidget {{
    font-size: {FONT_SIZE}pt;
    color: {TEXT};
}}
QWidget#rootWindow, QDialog {{ background: {BG}; }}
QFrame#headerBand {{
    background: {HEADER_BG};
    border: none;
}}
QFrame#headerBand QLabel {{
    color: {HEADER_TEXT};
    background: transparent;
}}
QFrame#card {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: {RADIUS_CARD}px;
}}
QFrame#tintedCard {{
    background: {WELL};
    border: 1px solid {BORDER};
    border-radius: {RADIUS_CARD}px;
}}
QFrame#cardFooter {{
    background: {WELL};
    border: none;
    border-top: 1px solid {BORDER};
    border-bottom-left-radius: {RADIUS_CARD - _BORDER_WIDTH}px;
    border-bottom-right-radius: {RADIUS_CARD - _BORDER_WIDTH}px;
}}
QFrame#accentBar {{
    background: {ACCENT};
    border: none;
    border-radius: {_BAR_WIDTH // 2}px;
    min-width: {_BAR_WIDTH}px; max-width: {_BAR_WIDTH}px;
    min-height: 15px; max-height: 15px;
}}
QLabel {{ background: transparent; }}
QLabel#appTitle {{ font-size: {FONT_SIZE_TITLE}pt; font-weight: {WEIGHT_STRONG}; }}
QLabel#sectionTitle {{ font-weight: {WEIGHT_STRONG}; }}
QLabel#mutedLabel {{ color: {TEXT_MUTED}; }}
QToolTip {{
    background: {SURFACE}; color: {TEXT};
    border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 6px 9px;
}}
QLabel#missingBanner {{
    background: {WARN_BG}; color: {WARN_TEXT};
    border: 1px solid {WARN_TEXT}; border-radius: {RADIUS_L}px; padding: 8px 12px;
}}
QPushButton, QToolButton {{
    background: {SURFACE}; border: 1px solid {BORDER};
    border-radius: {RADIUS}px; padding: 6px 14px;
}}
QToolButton {{ padding: 6px 12px; }}
QPushButton:hover, QToolButton:hover {{ background: {WELL}; border-color: {TEXT_MUTED}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {BG}; }}
QPushButton:disabled, QToolButton:disabled {{
    color: {TEXT_MUTED}; background: {WELL}; border-color: {BORDER_SOFT};
}}
QPushButton:focus, QToolButton:focus {{ border-color: {ACCENT}; }}
QPushButton#startButton {{
    background: {ACCENT}; color: {ACCENT_SOFT}; border: 3px solid {ACCENT};
    font-weight: {WEIGHT_STRONG}; padding: 4px 19px;
}}
QPushButton#startButton:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton#startButton:focus {{ border: 3px double {ACCENT}; }}
QPushButton#startButton:disabled {{
    background: {BG}; color: {TEXT_MUTED}; border: 3px solid {BG};
}}
QLabel[state], QPushButton[state] {{
    border: 3px solid; border-radius: {RADIUS_CARD}px;
    padding: 2px 13px; font-weight: {WEIGHT_STRONG};
}}
QLabel[state="ready"], QPushButton[state="ready"] {{
    background: {OK_BG}; color: {OK_TEXT}; border-color: {OK_BG};
}}
QLabel[state="missing"], QPushButton[state="missing"] {{
    background: {WARN_BG}; color: {WARN_TEXT}; border-color: {WARN_BG};
}}
QPushButton[state]:hover {{ background: {SURFACE}; border-color: {SURFACE}; }}
QPushButton[state]:focus {{ border: 3px double {HEADER_TEXT}; }}
QToolButton#sectionToggle {{
    background: transparent; border: 1px solid transparent; border-radius: {RADIUS}px;
    color: {TEXT_MUTED}; font-weight: {WEIGHT_STRONG}; padding: 5px 7px;
}}
QToolButton#sectionToggle:hover {{ background: {WELL}; color: {TEXT}; border-color: {WELL}; }}
QToolButton#sectionToggle:focus {{ border-color: {ACCENT}; }}
QFrame#langToggle {{
    background: {HEADER_OVERLAY};
    border: 1px solid {HEADER_OVERLAY_BORDER};
    border-radius: {RADIUS_L}px;
}}
QToolButton#langOption {{
    background: transparent; border: 3px solid transparent; border-radius: {RADIUS}px;
    color: {HEADER_TEXT}; font-weight: {WEIGHT_STRONG}; padding: 0 9px; min-width: 22px;
}}
QToolButton#langOption:hover {{ background: {HEADER_OVERLAY_HOVER}; }}
QToolButton#langOption:checked {{
    background: {ACCENT_SOFT}; color: {HEADER_BG}; border-color: {ACCENT_SOFT};
}}
QToolButton#langOption:focus {{ border: 3px double {HEADER_TEXT}; }}
QTableView {{
    background: {SURFACE}; border: 1px solid {BORDER_SOFT};
    border-radius: {RADIUS}px; gridline-color: {BORDER_SOFT};
    alternate-background-color: {ROW_ALT};
    selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
    outline: none;
}}
QTableView:focus {{ border-color: {ACCENT}; }}
QTableView::item {{ padding: 2px 6px; }}
QHeaderView::section {{
    background: {WELL}; color: {TEXT}; font-weight: {WEIGHT_STRONG};
    border: none; border-bottom: 1px solid {BORDER}; padding: 7px 8px;
}}
QProgressBar {{
    background: {SURFACE}; border: 1px solid {BORDER};
    border-radius: {RADIUS_S}px;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: {RADIUS_S - _BORDER_WIDTH}px; }}
QLineEdit, QComboBox {{
    background: {SURFACE}; border: 1px solid {BORDER};
    border-radius: {RADIUS}px; padding: 5px 8px;
}}
QLineEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE}; border: 1px solid {BORDER};
    selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
}}
QPlainTextEdit {{
    background: {LOG_BG}; border: 1px solid {HEADER_BG};
    border-radius: {RADIUS_L}px; color: {LOG_TEXT};
    font-family: monospace; font-size: {FONT_SIZE_LOG}pt; padding: 6px;
}}
QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QMenu {{
    background: {SURFACE}; border: 1px solid {BORDER};
    border-radius: {RADIUS}px; padding: 4px;
}}
QMenu::item {{ padding: 6px 18px; border-radius: {RADIUS_S}px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; }}
QScrollBar:vertical {{
    background: transparent; width: 10px; margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {BORDER}; border-radius: {RADIUS_S}px; min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{ background: {TEXT_MUTED}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
"""
