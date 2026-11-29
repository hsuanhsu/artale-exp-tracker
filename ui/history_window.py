"""Records window: past tracking sessions with map, time, EXP and gold."""

from datetime import datetime

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import history

COLUMNS = ["日期", "地圖", "時長", "職業", "等級", "獲得經驗", "10分鐘預估經驗", "獲得金幣", "10分鐘預估金幣", "備註"]
NOTE_COL = len(COLUMNS) - 1

STYLE = """
QWidget { background: #1e2127; color: #e0e0e0; font-size: 13px; }
QTableWidget { background: #23272e; alternate-background-color: #2a2f37; gridline-color: #333a44;
               border: 1px solid #333a44; border-radius: 6px; }
QTableWidget::item:selected { background: #3d5a80; }
QHeaderView::section { background: #2c313a; color: #f0c040; font-weight: bold; padding: 6px;
                       border: none; border-right: 1px solid #333a44; }
QPushButton { background: #2c313a; color: #e0e0e0; border: 1px solid #4a5160; border-radius: 5px;
              padding: 5px 14px; }
QPushButton:hover { background: #363c47; }
QLabel#summary { color: #a0a0a0; font-size: 12px; }
"""


def _wan(n) -> str:
    n = n or 0
    if abs(n) >= 100_000_000:
        return f"{n / 100_000_000:,.2f}e"
    if abs(n) >= 10_000:
        return f"{n / 10_000:,.1f}W"
    return f"{int(round(n)):,}"


def _duration(s: int) -> str:
    h, rem = divmod(int(s or 0), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}時{m:02d}分" if h else f"{m}分{sec:02d}秒"


class _NumItem(QTableWidgetItem):
    """Sorts by the raw number instead of the formatted text."""

    def __init__(self, text: str, value: float):
        super().__init__(text)
        self.setData(Qt.ItemDataRole.UserRole, value)
        self.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def __lt__(self, other):
        a = self.data(Qt.ItemDataRole.UserRole)
        b = other.data(Qt.ItemDataRole.UserRole)
        try:
            return float(a) < float(b)
        except (TypeError, ValueError):
            return super().__lt__(other)


class HistoryWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("歷史紀錄")
        self.resize(1040, 480)
        self.setStyleSheet(STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        title = QLabel("歷史紀錄")
        title.setStyleSheet("color: #f0c040; font-size: 17px; font-weight: bold;")
        layout.addWidget(title)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Only the 備註 column is editable (double-click or start typing)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self.table.itemChanged.connect(self._on_item_changed)
        self._loading = False
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(NOTE_COL, QHeaderView.ResizeMode.Stretch)
        hdr.setMinimumSectionSize(60)
        layout.addWidget(self.table)

        self.summary = QLabel("")
        self.summary.setObjectName("summary")
        layout.addWidget(self.summary)

        row = QHBoxLayout()
        row.addStretch()
        del_btn = QPushButton("刪除選取")
        del_btn.clicked.connect(self._delete_selected)
        row.addWidget(del_btn)
        close_btn = QPushButton("關閉")
        close_btn.clicked.connect(self.close)
        row.addWidget(close_btn)
        layout.addLayout(row)

    def reload(self):
        records = sorted(history.load(), key=lambda r: r.get("start", 0), reverse=True)
        self._loading = True
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(records))
        for i, r in enumerate(records):
            start = r.get("start", 0)
            date = _NumItem(datetime.fromtimestamp(start).strftime("%Y/%m/%d %H:%M"), start)
            date.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            maps = r.get("maps") or []
            map_item = QTableWidgetItem(r.get("map") or "未知")
            if len(maps) > 1:
                map_item.setToolTip("也去過：" + "、".join(maps[1:]))
            exp10 = (r.get("exp_per_min") or 0) * 10
            gold10 = (r.get("gold_per_min") or 0) * 10
            lv_s, lv_e = r.get("level_start"), r.get("level_end")
            if lv_s and lv_e and lv_e != lv_s:
                lv = f"{lv_s}→{lv_e}"
            else:
                lv = str(lv_e or lv_s or "--")
            cells = [
                date,
                map_item,
                _NumItem(_duration(r.get("duration_s", 0)), r.get("duration_s", 0)),
                QTableWidgetItem(r.get("job") or "未知"),
                _NumItem(lv, lv_e or lv_s or 0),
                _NumItem(_wan(r.get("exp_gained")), r.get("exp_gained", 0)),
                _NumItem(_wan(exp10), exp10),
                _NumItem(_wan(r.get("gold_earned")), r.get("gold_earned", 0)),
                _NumItem(_wan(gold10), gold10),
                QTableWidgetItem(r.get("note") or ""),
            ]
            for c, item in enumerate(cells):
                if c != NOTE_COL:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(i, c, item)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, Qt.SortOrder.DescendingOrder)  # newest first
        self._loading = False

        total_s = sum(r.get("duration_s", 0) for r in records)
        total_exp = sum(r.get("exp_gained", 0) for r in records)
        total_gold = sum(r.get("gold_earned", 0) for r in records)
        self.summary.setText(
            f"共 {len(records)} 筆｜總時長 {_duration(total_s)}｜總經驗 {_wan(total_exp)}｜總金幣 {_wan(total_gold)}"
            "　（雙擊「備註」可編輯；停止、重置或關閉時自動存檔，滿 1 分鐘才記錄）"
        )

    def _on_item_changed(self, item: QTableWidgetItem):
        if self._loading or item.column() != NOTE_COL:
            return
        start = self.table.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
        history.update_note(start, item.text().strip())

    def _delete_selected(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        if not rows:
            return
        if QMessageBox.question(self, "刪除紀錄", f"確定刪除 {len(rows)} 筆紀錄？") != QMessageBox.StandardButton.Yes:
            return
        starts = {self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in rows}
        history.delete(starts)
        self.reload()
