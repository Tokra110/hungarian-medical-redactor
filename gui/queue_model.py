"""Table model for the PDF queue: one row per file, live status + counts."""

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor

from gui import theme
from gui.i18n import t
from redactor import FileEvent, Stage, pdf_files

_NAME_LABELS = {"NAME"}
# Column -> the types of redactor.PLACEHOLDER_MAP that it counts. The total has them all.
_COUNTED_COLUMNS = {
    "col_names": _NAME_LABELS,
    "col_taj": {"TAJ"},
    "col_dates": {"DATE_OF_BIRTH"},
    "col_addr": {"ADDRESS", "LOCATION"},
}
_COLUMN_KEYS = ("col_file", "col_status", *_COUNTED_COLUMNS, "col_total")
COLUMN_COUNT = len(_COLUMN_KEYS)
_FILE_COLUMN = _COLUMN_KEYS.index("col_file")
_STATUS_COLUMN = _COLUMN_KEYS.index("col_status")


@dataclass(frozen=True)
class _StageRule:
    runs_again: bool = False  # the next start takes this file
    has_counts: bool = False


_STAGE_RULES = {
    Stage.QUEUED: _StageRule(runs_again=True),
    Stage.CONVERTING: _StageRule(),
    Stage.REDACTING: _StageRule(),
    Stage.DONE: _StageRule(has_counts=True),
    # A new run overwrites the incomplete output.
    Stage.PARTIAL: _StageRule(runs_again=True, has_counts=True),
    Stage.FAILED: _StageRule(runs_again=True),
}


def _stage_text(stage: Stage) -> str:
    return t(f"status_{stage}")


def table_tooltip() -> str:
    """What the columns and the states mean, with the same words as the table."""
    return t(
        "table_tooltip",
        file=t("col_file"),
        status=t("col_status"),
        states=", ".join(_stage_text(stage).rstrip("…") for stage in Stage),
        counted=", ".join(t(key) for key in _COUNTED_COLUMNS),
        total=t("col_total"),
    )


@dataclass
class FileRow:
    path: str
    stage: Stage = Stage.QUEUED
    counts: dict = field(default_factory=dict)
    error: str = ""

    @property
    def zero_names(self) -> bool:
        return self.stage == Stage.DONE and self._sum(_NAME_LABELS) == 0

    @property
    def needs_review(self) -> bool:
        return self.zero_names or self.stage == Stage.PARTIAL

    def _sum(self, labels) -> int:
        return sum(v for k, v in self.counts.items() if k in labels)

    def cell(self, col: int) -> str:
        if col == _FILE_COLUMN:
            return Path(self.path).name
        if col == _STATUS_COLUMN:
            return t("zero_names") if self.zero_names else _stage_text(self.stage)
        if not _STAGE_RULES[self.stage].has_counts:
            return "–"
        # The total has no set of its own: it counts every type.
        return str(self._sum(_COUNTED_COLUMNS.get(_COLUMN_KEYS[col], self.counts)))


class QueueModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[FileRow] = []

    # --- queue management ---

    def add_paths(self, paths: list[str]) -> int:
        """Add PDF files, and the PDF files of folders. Returns how many are new."""
        existing = {r.path for r in self._rows}
        new = []
        for path in (pdf for p in paths for pdf in pdf_files(p)):
            if path not in existing:
                existing.add(path)
                new.append(FileRow(path=path))
        if not new:
            return 0
        first = len(self._rows)
        self.beginInsertRows(QModelIndex(), first, first + len(new) - 1)
        self._rows.extend(new)
        self.endInsertRows()
        return len(new)

    def clear(self):
        self.beginResetModel()
        self._rows = []
        self.endResetModel()

    def remove_rows(self, row_indexes: list[int]):
        for row in sorted(row_indexes, reverse=True):
            self.beginRemoveRows(QModelIndex(), row, row)
            del self._rows[row]
            self.endRemoveRows()

    def pending_paths(self) -> list[str]:
        return [r.path for r in self._rows if _STAGE_RULES[r.stage].runs_again]

    def row_count_total(self) -> int:
        return len(self._rows)

    def retranslate(self):
        """Repaint headers and cells after the UI language changed."""
        self.headerDataChanged.emit(Qt.Horizontal, 0, COLUMN_COUNT - 1)
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0), self.index(len(self._rows) - 1, COLUMN_COUNT - 1)
            )

    # --- event application ---

    def apply_event(self, event: FileEvent):
        for i, row in enumerate(self._rows):
            if row.path == event.path:
                row.stage = event.stage
                # Also when there are none: the counts of an earlier run must go.
                row.counts = dict(event.counts or {})
                row.error = event.error or ""
                self.dataChanged.emit(
                    self.index(i, 0), self.index(i, COLUMN_COUNT - 1)
                )
                return

    # --- Qt model interface ---

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return COLUMN_COUNT

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return t(_COLUMN_KEYS[section])
        if orientation == Qt.Horizontal and role == Qt.TextAlignmentRole:
            if section > _STATUS_COLUMN:
                return int(Qt.AlignRight | Qt.AlignVCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        if role == Qt.DisplayRole:
            return row.cell(index.column())
        if role == Qt.ToolTipRole and row.stage == Stage.FAILED:
            return t("failed_tooltip", detail=row.error)
        if role == Qt.ToolTipRole and row.stage == Stage.PARTIAL:
            return t("partial_tooltip", detail=row.error)
        if role in (Qt.ForegroundRole, Qt.BackgroundRole):
            text, ground = theme.state_colors(row.stage, row.needs_review)
            # A good file is green only in the status column.
            good = row.stage == Stage.DONE and not row.needs_review
            if good and index.column() != _STATUS_COLUMN:
                text = None
            colour = text if role == Qt.ForegroundRole else ground
            return QBrush(QColor(colour)) if colour else None
        if role == Qt.TextAlignmentRole and index.column() > _STATUS_COLUMN:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None
