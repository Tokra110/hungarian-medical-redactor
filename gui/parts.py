"""Qt parts that more than one window uses, each drawn once."""

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gui import theme


def card(
    name: str = "card",
    padding: tuple[int, int, int, int] = theme.PAD_CARD,
    spacing: int = theme.GAP,
) -> tuple[QFrame, QVBoxLayout]:
    """A framed area and its layout. "tintedCard" is the one for secondary sections."""
    frame = QFrame()
    frame.setObjectName(name)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*padding)
    layout.setSpacing(spacing)
    return frame, layout


def title_row(title: QLabel, *extra: QWidget) -> QHBoxLayout:
    """The accent bar, the title and more widgets. The caller adds the stretch."""
    bar = QFrame()
    bar.setObjectName("accentBar")
    title.setObjectName("sectionTitle")
    row = QHBoxLayout()
    row.setSpacing(theme.GAP)
    for widget in (bar, title, *extra):
        row.addWidget(widget)
    return row


def muted_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("mutedLabel")
    return label


def set_state_chip(widget: QLabel | QPushButton, ready: bool) -> None:
    """Make the widget a chip with the look of its state. The caller sets the text."""
    if isinstance(widget, QPushButton):
        widget.setFlat(True)
    widget.setProperty("state", "ready" if ready else "missing")
    # Qt reads a changed property only when the style is set again.
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def warn(parent: QWidget | None, title: str, text: str) -> None:
    QMessageBox.warning(parent, title, text)


def confirm(parent: QWidget | None, title: str, text: str, yes_text: str, no_text: str) -> bool:
    """Ask before a step. Enter, Escape and the close button all mean no."""
    box = QMessageBox(QMessageBox.Question, title, text, QMessageBox.NoButton, parent)
    yes = box.addButton(yes_text, QMessageBox.AcceptRole)
    no = box.addButton(no_text, QMessageBox.RejectRole)
    box.setDefaultButton(no)
    box.setEscapeButton(no)
    box.exec()
    return box.clickedButton() == yes
