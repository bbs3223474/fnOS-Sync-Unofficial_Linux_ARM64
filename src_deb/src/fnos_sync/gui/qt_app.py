"""PyQt5 图形界面（银河麒麟 UKUI / 统信 UOS DDE 均适用）。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QSystemTrayIcon,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, config as cfg, desktop, schedule as sync_schedule, util
from .api import Api, ApiError

ACCENT = "#2F6FED"
ACCENT_DARK = "#1E56C8"
BG = "#F3F5FA"
CARD = "#FFFFFF"
BORDER = "#E3E8F0"
TEXT = "#1F2937"
MUTED = "#6B7280"
GREEN = "#16A34A"
ORANGE = "#EA580C"
RED = "#DC2626"

STYLE = """
* { font-family: "Noto Sans CJK SC", "Source Han Sans CN", "Microsoft YaHei", sans-serif; }
QMainWindow, QWidget#Root { background: %(bg)s; color: %(text)s; }
QDialog { background: %(card)s; }
QMessageBox { background: %(card)s; }
QFrame#Header { background: %(card)s; border-bottom: 1px solid %(border)s; }
QFrame#Sidebar { background: %(card)s; border-right: 1px solid %(border)s; }
QFrame#Detail { background: %(bg)s; }
QFrame#Card { background: %(card)s; border: 1px solid %(border)s; border-radius: 10px; }
QFrame#Card:hover { border: 1px solid #B8CBF5; }
QFrame#Card[selected="true"] { border: 1px solid %(accent)s; background: #EEF4FF; }
QFrame#Panel { background: %(card)s; border: 1px solid %(border)s; border-radius: 12px; }
QLabel#Title { font-size: 18px; font-weight: 700; }
QLabel#Subtitle { color: %(muted)s; font-size: 12px; }
QLabel#Section { font-size: 13px; font-weight: 600; color: %(muted)s; }
QLabel#TaskName { font-size: 14px; font-weight: 600; }
QLabel#Muted { color: %(muted)s; }
QLabel#Badge { background: #E8F0FE; color: %(accent)s; border-radius: 8px; padding: 1px 8px; font-size: 11px; }
QLabel#Chip { background: #F1F5F9; border-radius: 10px; padding: 4px 12px; color: %(muted)s; }
QLabel#ChipOk { background: #ECFDF5; border-radius: 10px; padding: 4px 12px; color: %(green)s; }
QLabel#ChipBad { background: #FEF2F2; border-radius: 10px; padding: 4px 12px; color: %(red)s; }
QPushButton { border-radius: 8px; padding: 7px 14px; background: %(card)s; border: 1px solid %(border)s; color: %(text)s; }
QPushButton:hover { background: #F8FAFC; }
QPushButton:pressed { background: #EEF2F7; }
QPushButton#Primary { background: %(accent)s; color: white; border: 1px solid %(accent)s; font-weight: 600; }
QPushButton#Primary:hover { background: %(accent_dark)s; }
QPushButton#Primary:disabled { background: #9DB8F0; border-color: #9DB8F0; }
QPushButton#Danger { color: %(red)s; }
QPushButton#Link { border: none; background: transparent; color: %(accent)s; padding: 2px 4px; }
QPushButton#Small { padding: 3px 10px; font-size: 12px; }
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit {
    background: white; border: 1px solid %(border)s; border-radius: 8px; padding: 6px 8px;
    selection-background-color: %(accent)s;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus { border: 1px solid %(accent)s; }
QComboBox QAbstractItemView { border: 1px solid %(border)s; selection-background-color: #EEF4FF; selection-color: %(text)s; }
QProgressBar { border: none; background: #E7EBF3; border-radius: 4px; height: 8px; text-align: center; }
QProgressBar::chunk { background: %(accent)s; border-radius: 4px; }
QListWidget { border: none; background: transparent; outline: none; }
QTabWidget::pane { border: 1px solid %(border)s; border-radius: 10px; background: white; }
QTabBar::tab { background: transparent; padding: 8px 18px; color: %(muted)s; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: %(accent)s; border-bottom: 2px solid %(accent)s; font-weight: 600; }
QTableWidget { border: none; background: white; gridline-color: #F1F5F9; }
QHeaderView::section { background: #F8FAFC; border: none; border-bottom: 1px solid %(border)s; padding: 6px; color: %(muted)s; }
QStatusBar { background: %(card)s; border-top: 1px solid %(border)s; color: %(muted)s; }
QMenu { background: white; border: 1px solid %(border)s; border-radius: 8px; padding: 4px; }
QMenu::item { padding: 6px 24px; border-radius: 6px; }
QMenu::item:selected { background: #EEF4FF; color: %(accent)s; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: #CBD5E1; border-radius: 4px; min-height: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
""" % {
    "bg": BG,
    "card": CARD,
    "border": BORDER,
    "text": TEXT,
    "muted": MUTED,
    "accent": ACCENT,
    "accent_dark": ACCENT_DARK,
    "green": GREEN,
    "red": RED,
}


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def make_app_icon(size: int = 128) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    rect = QRectF(0, 0, size, size)
    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor("#3B82F6"))
    gradient.setColorAt(1.0, QColor("#0EA5E9"))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(gradient))
    painter.drawRoundedRect(rect, size * 0.22, size * 0.22)
    painter.setBrush(QBrush(QColor("white")))

    def x(value: float) -> float:
        return value * size / 256.0

    painter.drawRoundedRect(QRectF(x(62), x(91), x(92), x(18)), x(9), x(9))
    painter.drawPolygon(QPolygonF([QPointF(x(192), x(100)), QPointF(x(150), x(68)), QPointF(x(150), x(132))]))
    painter.drawRoundedRect(QRectF(x(102), x(147), x(92), x(18)), x(9), x(9))
    painter.drawPolygon(QPolygonF([QPointF(x(64), x(156)), QPointF(x(106), x(124)), QPointF(x(106), x(188))]))
    painter.end()
    return QIcon(pixmap)


def fmt_ts(ts: Any, empty: str = "—") -> str:
    try:
        value = float(ts or 0)
    except (TypeError, ValueError):
        return empty
    if value <= 0:
        return empty
    return time.strftime("%m-%d %H:%M", time.localtime(value))


def fmt_bytes(value: Any) -> str:
    try:
        return util.human_size(int(value or 0))
    except (TypeError, ValueError):
        return "0 B"


def status_text(task: Dict[str, Any]) -> str:
    if task.get("running"):
        progress = task.get("progress") or {}
        done = progress.get("done_files") or 0
        total = progress.get("total_files") or 0
        if total:
            return "同步中 %d/%d" % (done, total)
        return "同步中…"
    if task.get("paused"):
        return "已暂停"
    result = task.get("last_result") or ""
    if result == "ok":
        return "同步正常"
    if result == "partial":
        return "部分失败"
    if result == "error":
        return "同步失败"
    if result == "canceled":
        return "已取消"
    return "尚未运行"


def status_color(task: Dict[str, Any]) -> str:
    if task.get("running"):
        return ACCENT
    result = task.get("last_result") or ""
    return {"ok": GREEN, "partial": ORANGE, "error": RED, "canceled": MUTED}.get(result, MUTED)


# --------------------------------------------------------------------------
# 后台线程
# --------------------------------------------------------------------------
class Worker(QThread):
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable[[], Any], parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:  # noqa: D401
        try:
            self.done.emit(self._fn())
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


# --------------------------------------------------------------------------
# 任务卡片
# --------------------------------------------------------------------------
class TaskCard(QFrame):
    clicked = pyqtSignal(str)
    pause_toggled = pyqtSignal(str, bool)

    def __init__(self, task: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.setCursor(Qt.PointingHandCursor)
        self._task = task
        self._selected = False
        self._local_path = task.get("local_path") or ""
        self._remote_path = task.get("remote_path") or ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.name_label = QLabel(task.get("name") or "未命名")
        self.name_label.setObjectName("TaskName")
        self.mode_label = QLabel(task.get("mode_label") or "")
        self.mode_label.setObjectName("Badge")
        top.addWidget(self.name_label, 1)
        top.addWidget(self.mode_label, 0)
        layout.addLayout(top)

        self.path_label = QLabel()
        self.path_label.setObjectName("Muted")
        self.path_label.setStyleSheet("font-size: 11px;")
        self.path_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.path_label.setTextInteractionFlags(Qt.NoTextInteraction)
        self.remote_label = QLabel()
        self.remote_label.setObjectName("Muted")
        self.remote_label.setStyleSheet("font-size: 11px;")
        self.remote_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.path_label)
        layout.addWidget(self.remote_label)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.status_label = QLabel()
        self.status_label.setStyleSheet("font-size: 12px;")
        self.detail_label = QLabel()
        self.detail_label.setObjectName("Muted")
        self.detail_label.setStyleSheet("font-size: 11px;")
        bottom.addWidget(self.status_label, 0)
        bottom.addWidget(self.detail_label, 1)
        self.pause_btn = QPushButton("暂停")
        self.pause_btn.setObjectName("Small")
        self.pause_btn.setFixedWidth(56)
        self.pause_btn.clicked.connect(self._emit_pause)
        bottom.addWidget(self.pause_btn, 0)
        layout.addLayout(bottom)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.set_task(task)

    def set_task(self, task: Dict[str, Any]) -> None:
        self._task = task
        self.name_label.setText(task.get("name") or "未命名")
        self.mode_label.setText(task.get("mode_label") or "")
        local_path = task.get("local_path") or ""
        remote_path = task.get("remote_path") or ""
        self._local_path = local_path
        self._remote_path = remote_path
        self._apply_paths()
        self.status_label.setText(status_text(task))
        self.status_label.setStyleSheet("font-size: 12px; color: %s;" % status_color(task))
        paused = bool(task.get("paused"))
        self.pause_btn.setText("继续" if paused else "暂停")
        self.pause_btn.setToolTip("恢复该任务的自动同步" if paused else "暂停该任务的自动同步")
        progress = task.get("progress") or {}
        percent = _percent(progress)
        if task.get("running"):
            self.progress.show()
            self.progress.setValue(percent)
            self.detail_label.setText("%d%%" % percent)
        else:
            self.progress.hide()
            self.detail_label.setText("上次 %s" % fmt_ts(task.get("last_run")))

    def set_selected(self, selected: bool) -> None:
        if self._selected == selected:
            return
        self._selected = selected
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _emit_pause(self) -> None:
        self.pause_toggled.emit(self._task.get("id") or "", not bool(self._task.get("paused")))

    def _apply_paths(self) -> None:
        width = max(140, self.width() - 28)
        metrics = self.path_label.fontMetrics()
        self.path_label.setText(
            metrics.elidedText("本地  " + self._local_path, Qt.ElideMiddle, width)
        )
        self.remote_label.setText(
            metrics.elidedText("WebDAV  " + self._remote_path, Qt.ElideMiddle, width)
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply_paths()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.clicked.emit(self._task.get("id") or "")
        super().mousePressEvent(event)


def _percent(progress: Dict[str, Any]) -> int:
    total_bytes = int(progress.get("total_bytes") or 0)
    done_bytes = int(progress.get("done_bytes") or 0)
    if total_bytes > 0:
        return max(0, min(100, int(done_bytes * 100 / total_bytes)))
    total_files = int(progress.get("total_files") or 0)
    done_files = int(progress.get("done_files") or 0)
    if total_files > 0:
        return max(0, min(100, int(done_files * 100 / total_files)))
    return 0


def _short(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else "…" + text[-(limit - 1) :]


def _elide_middle(text: str, limit: int = 38) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    head = max(4, limit // 2 - 1)
    tail = max(4, limit - head - 1)
    return text[:head] + "…" + text[-tail:]


# --------------------------------------------------------------------------
# 调度规则编辑器
# --------------------------------------------------------------------------
class ScheduleEditor(QWidget):
    """可增删的“空闲 X 分钟后每 Y 分钟”规则列表。"""

    def __init__(self, rules=None, parent=None):
        super().__init__(parent)
        self._rows = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        hint = QLabel(
            "本地空闲达到设定时长后，才按间隔检查远端；手动同步或本地变化会重新计时。"
            "新增规则的空闲/间隔不能短于上一条，默认 5 分钟后每 60 分钟。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size: 11px;")
        layout.addWidget(hint)
        self._rows_layout = QVBoxLayout()
        self._rows_layout.setSpacing(4)
        layout.addLayout(self._rows_layout)
        add_button = QPushButton("＋ 添加规则")
        add_button.setObjectName("Small")
        add_button.clicked.connect(self._add_from_button)
        layout.addWidget(add_button, 0, Qt.AlignLeft)
        for item in sync_schedule.normalize(rules or sync_schedule.default_rules()):
            self._add_row(item["idle_minutes"], item["interval_minutes"])

    def _add_row(self, idle: int = 5, interval: int = 60) -> None:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        idle_spin = QSpinBox()
        idle_spin.setRange(1, 7 * 24 * 60)
        idle_spin.setSuffix(" 分钟")
        idle_spin.setValue(int(idle))
        interval_spin = QSpinBox()
        interval_spin.setRange(1, 7 * 24 * 60)
        interval_spin.setSuffix(" 分钟")
        interval_spin.setValue(int(interval))
        line.addWidget(QLabel("空闲"))
        line.addWidget(idle_spin, 1)
        line.addWidget(QLabel("后每"))
        line.addWidget(interval_spin, 1)
        line.addWidget(QLabel("同步一次"))
        remove = QPushButton("删除")
        remove.setObjectName("Small")
        remove.clicked.connect(lambda _=False, widget=row: self._remove_row(widget))
        line.addWidget(remove)
        self._rows_layout.addWidget(row)
        self._rows.append((row, idle_spin, interval_spin))

    def _remove_row(self, row: QWidget) -> None:
        if len(self._rows) <= 1:
            return
        for item in list(self._rows):
            if item[0] is row:
                self._rows.remove(item)
                row.setParent(None)
                row.deleteLater()
                break

    def _add_from_button(self) -> None:
        if not self._rows:
            self._add_row(5, 60)
            return
        _row, idle_spin, interval_spin = self._rows[-1]
        self._add_row(idle_spin.value() + 5, interval_spin.value() + 30)

    def rules(self):
        return [
            {"idle_minutes": idle.value(), "interval_minutes": interval.value()}
            for _row, idle, interval in self._rows
        ]

    def validate(self):
        return sync_schedule.validate(self.rules())


# --------------------------------------------------------------------------
# 限速编辑器（数值 + 单位）
# --------------------------------------------------------------------------
class LimitEditor(QWidget):
    UNITS = [("KB/s", 1024), ("MB/s", 1024 * 1024), ("kbps", 125), ("Mbps", 125000)]

    def __init__(self, bps: int = 0, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.value = QSpinBox()
        self.value.setRange(0, 1000000)
        self.value.setSpecialValueText("不限")
        self.unit = QComboBox()
        for label, _factor in self.UNITS:
            self.unit.addItem(label)
        row.addWidget(self.value, 1)
        row.addWidget(self.unit)
        self.set_bps(int(bps or 0))

    def set_bps(self, bps: int) -> None:
        bps = max(0, int(bps or 0))
        if bps <= 0:
            self.value.setValue(0)
            self.unit.setCurrentIndex(0)
            return
        for index in (1, 0, 3, 2):
            label, factor = self.UNITS[index]
            if bps % factor == 0:
                self.unit.setCurrentIndex(index)
                self.value.setValue(max(1, bps // factor))
                return
        self.unit.setCurrentIndex(0)
        self.value.setValue(max(1, bps // 1024))

    def bps(self) -> int:
        if self.value.value() <= 0:
            return 0
        return int(self.value.value() * self.UNITS[self.unit.currentIndex()][1])


# --------------------------------------------------------------------------
# 任务编辑对话框
# --------------------------------------------------------------------------
class TaskDialog(QDialog):
    def __init__(self, task: Optional[Dict[str, Any]] = None, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setWindowTitle("编辑同步任务" if task else "新建同步任务")
        self.setMinimumWidth(640)
        self._task = dict(task or {})
        tabs = QTabWidget()

        # ---------------------------------------------------------------- 基本
        basic = QWidget()
        basic_form = QFormLayout(basic)
        basic_form.setLabelAlignment(Qt.AlignRight)
        basic_form.setContentsMargins(16, 14, 16, 10)
        basic_form.setSpacing(9)

        self.name_edit = QLineEdit(self._task.get("name") or "")
        self.name_edit.setPlaceholderText("例如：工作文档")
        basic_form.addRow("任务名称", self.name_edit)

        self.local_edit = QLineEdit(self._task.get("local_path") or "")
        self.local_edit.setPlaceholderText("选择要同步的本地文件夹")
        browse = QPushButton("浏览…")
        browse.setObjectName("Small")
        browse.clicked.connect(self._browse)
        local_row = QHBoxLayout()
        local_row.addWidget(self.local_edit, 1)
        local_row.addWidget(browse, 0)
        basic_form.addRow("本地文件夹", local_row)

        self.remote_edit = QLineEdit(self._task.get("remote_path") or "/")
        self.remote_edit.setPlaceholderText("WebDAV 路径，例如 /我的文件/文档")
        basic_form.addRow("WebDAV 路径", self.remote_edit)

        self.agent_root_edit = QLineEdit(self._task.get("agent_root") or "")
        self.agent_root_edit.setPlaceholderText("可选：NAS 端原始路径，如 /vol1/1002/图片")
        basic_form.addRow("NAS端原始路径", self.agent_root_edit)

        self.mode_combo = QComboBox()
        for mode in cfg.MODES:
            self.mode_combo.addItem(cfg.MODE_LABELS[mode], mode)
        self._select(self.mode_combo, self._task.get("mode") or cfg.MODE_TWO_WAY)
        self.mode_hint = QLabel(cfg.MODE_HINTS.get(self._task.get("mode") or cfg.MODE_TWO_WAY, ""))
        self.mode_hint.setObjectName("Muted")
        self.mode_hint.setWordWrap(True)
        self.mode_hint.setMinimumHeight(26)
        self.mode_hint.setStyleSheet("font-size:11px; padding:0 0 4px 0;")
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        basic_form.addRow("同步模式", self.mode_combo)
        basic_form.addRow("", self.mode_hint)
        basic_form.addRow("", QLabel(""))
        tabs.addTab(basic, "基本")

        # ---------------------------------------------------------------- 同步
        sync = QWidget()
        sync_form = QFormLayout(sync)
        sync_form.setLabelAlignment(Qt.AlignRight)
        sync_form.setContentsMargins(16, 14, 16, 10)
        sync_form.setSpacing(9)

        self.conflict_combo = QComboBox()
        for conflict in cfg.CONFLICTS:
            self.conflict_combo.addItem(cfg.CONFLICT_LABELS[conflict], conflict)
        self._select(self.conflict_combo, self._task.get("conflict") or cfg.CONFLICT_NEWER)
        sync_form.addRow("冲突处理", self.conflict_combo)

        self.delete_check = QCheckBox("把一侧的删除操作同步到另一侧（镜像删除）")
        self.delete_check.setChecked(
            bool(self._task.get("delete_propagation", (self._task.get("mode") or cfg.MODE_TWO_WAY) == cfg.MODE_TWO_WAY))
        )
        sync_form.addRow("", self.delete_check)

        self.version_check = QCheckBox("覆盖或删除本地文件前保留历史版本")
        self.version_check.setChecked(bool(self._task.get("keep_versions", True)))
        sync_form.addRow("", self.version_check)

        legacy_bps = int(self._task.get("bandwidth_kbps") or 0) * 1024
        self.upload_limit = LimitEditor(int(self._task.get("upload_bps") or legacy_bps))
        self.download_limit = LimitEditor(int(self._task.get("download_bps") or legacy_bps))
        sync_form.addRow("上传限速", self.upload_limit)
        sync_form.addRow("下载限速", self.download_limit)

        self.enabled_check = QCheckBox("启用该任务")
        self.enabled_check.setChecked(bool(self._task.get("enabled", True)))
        sync_form.addRow("", self.enabled_check)
        tabs.addTab(sync, "同步")

        # ---------------------------------------------------------------- 过滤
        filters = QWidget()
        filter_form = QFormLayout(filters)
        filter_form.setLabelAlignment(Qt.AlignRight)
        filter_form.setContentsMargins(16, 14, 16, 10)
        filter_form.setSpacing(9)

        self.excludes_edit = QPlainTextEdit()
        self.excludes_edit.setPlaceholderText("每行一条，例如：\n*.tmp\nnode_modules/\n项目缓存/")
        self.excludes_edit.setFixedHeight(96)
        self.excludes_edit.setPlainText("\n".join(self._task.get("excludes") or []))
        filter_form.addRow("过滤规则", self.excludes_edit)

        self.hidden_check = QCheckBox("排除隐藏文件与隐藏文件夹（以 . 开头）")
        self.hidden_check.setChecked(bool(self._task.get("exclude_hidden", False)))
        filter_form.addRow("", self.hidden_check)

        size_row = QHBoxLayout()
        self.min_size_spin = QSpinBox()
        self.min_size_spin.setRange(0, 1048576)
        self.min_size_spin.setSuffix(" MB")
        self.min_size_spin.setSpecialValueText("不限")
        self.min_size_spin.setValue(int(self._task.get("min_size") or 0) // (1024 * 1024))
        self.max_size_spin = QSpinBox()
        self.max_size_spin.setRange(0, 1048576)
        self.max_size_spin.setSuffix(" MB")
        self.max_size_spin.setSpecialValueText("不限")
        self.max_size_spin.setValue(int(self._task.get("max_size") or 0) // (1024 * 1024))
        caption_min = QLabel("最小")
        caption_min.setObjectName("Muted")
        caption_max = QLabel("最大")
        caption_max.setObjectName("Muted")
        size_row.addWidget(caption_min)
        size_row.addWidget(self.min_size_spin, 1)
        size_row.addSpacing(6)
        size_row.addWidget(caption_max)
        size_row.addWidget(self.max_size_spin, 1)
        filter_form.addRow("文件大小过滤", size_row)
        filter_form.addRow("", QLabel(""))
        tabs.addTab(filters, "过滤")

        # ---------------------------------------------------------------- 调度
        schedule_page = QWidget()
        schedule_layout = QVBoxLayout(schedule_page)
        schedule_layout.setContentsMargins(16, 14, 16, 10)
        self.schedule_editor = ScheduleEditor(self._task.get("schedule"))
        schedule_layout.addWidget(self.schedule_editor)
        schedule_layout.addStretch(1)
        tabs.addTab(schedule_page, "调度")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.addWidget(tabs)
        layout.addWidget(buttons)

    @staticmethod
    def _select(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _mode_changed(self) -> None:
        mode = self.mode_combo.currentData()
        self.mode_hint.setText(cfg.MODE_HINTS.get(mode, ""))
        if not self._task.get("id"):
            self.delete_check.setChecked(mode == cfg.MODE_TWO_WAY)

    def _browse(self) -> None:
        start = self.local_edit.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "选择要同步的文件夹", start)
        if chosen:
            self.local_edit.setText(chosen)
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(chosen).name)

    def _save(self) -> None:
        remote = self.remote_edit.text().strip() or "/"
        if not remote.startswith("/"):
            remote = "/" + remote
        data = {
            "id": self._task.get("id") or "",
            "name": self.name_edit.text().strip(),
            "local_path": os.path.abspath(os.path.expanduser(self.local_edit.text().strip())),
            "remote_path": remote,
            "agent_root": self.agent_root_edit.text().strip(),
            "mode": self.mode_combo.currentData(),
            "conflict": self.conflict_combo.currentData(),
            "schedule": self.schedule_editor.rules(),
            "excludes": [line.strip() for line in self.excludes_edit.toPlainText().splitlines() if line.strip()],
            "exclude_hidden": self.hidden_check.isChecked(),
            "min_size": self.min_size_spin.value() * 1024 * 1024,
            "max_size": self.max_size_spin.value() * 1024 * 1024,
            "delete_propagation": self.delete_check.isChecked(),
            "keep_versions": self.version_check.isChecked(),
            "upload_bps": self.upload_limit.bps(),
            "download_bps": self.download_limit.bps(),
            "enabled": self.enabled_check.isChecked(),
        }
        task = cfg.Task.from_dict(data)
        errors = task.validate()
        if errors:
            QMessageBox.warning(self, "请检查填写内容", "\n".join(errors))
            return
        if not Path(task.local_path).exists():
            answer = QMessageBox.question(
                self,
                "本地文件夹不存在",
                "文件夹「%s」还不存在。\n仅下载模式会自动创建；其他模式首次同步会报错。\n仍要保存吗？" % task.local_path,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        self.result_task = task.to_dict()
        self.accept()


# --------------------------------------------------------------------------
# 设置对话框
# --------------------------------------------------------------------------
class SettingsDialog(QDialog):
    def __init__(self, api: Api, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.api = api
        self.setWindowTitle("设置")
        self.setMinimumWidth(600)
        self._status = {}
        self._workers: List[Worker] = []

        tabs = QTabWidget()
        tabs.addTab(self._build_server_tab(), "服务器")
        tabs.addTab(self._build_general_tab(), "通用")

        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("保存")
        self.buttons.button(QDialogButtonBox.Cancel).setText("取消")
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.addWidget(tabs)
        layout.addWidget(self.buttons)
        self._load()

    # ---------------------------------------------------------------- 服务器
    def _build_server_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(14, 16, 14, 12)
        form.setSpacing(10)

        hint = QLabel(
            "在 fnOS 的「设置 → 文件共享协议 → WebDAV」中开启服务，默认端口 5005（HTTP）。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        form.addRow("", hint)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("http://192.168.1.10:5005 或 https://nas.example.com:5006")
        form.addRow("NAS 地址", self.url_edit)

        self.user_edit = QLineEdit()
        form.addRow("用户名", self.user_edit)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.setPlaceholderText("已保存，留空表示不修改")
        show = QCheckBox("显示")
        show.toggled.connect(lambda checked: self.password_edit.setEchoMode(
            QLineEdit.Normal if checked else QLineEdit.Password))
        row = QHBoxLayout()
        row.addWidget(self.password_edit, 1)
        row.addWidget(show, 0)
        form.addRow("密码", row)

        self.verify_check = QCheckBox("校验 HTTPS 证书（自签证书请取消勾选）")
        self.verify_check.setChecked(True)
        form.addRow("", self.verify_check)

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(5, 600)
        self.timeout_spin.setSuffix(" 秒")
        self.timeout_spin.setValue(30)
        form.addRow("连接超时", self.timeout_spin)

        self.root_edit = QLineEdit("/")
        form.addRow("WebDAV 根路径", self.root_edit)

        self.agent_url_edit = QLineEdit()
        self.agent_url_edit.setPlaceholderText("可选：http://192.168.1.10:5123（需安装 fnOS 校验服务）")
        form.addRow("校验服务地址", self.agent_url_edit)

        self.agent_token_edit = QLineEdit()
        self.agent_token_edit.setEchoMode(QLineEdit.Password)
        self.agent_token_edit.setPlaceholderText("已保存，留空表示不修改")
        form.addRow("校验服务令牌", self.agent_token_edit)

        test_row = QHBoxLayout()
        self.test_button = QPushButton("测试连接")
        self.test_button.clicked.connect(self._test_connection)
        self.test_label = QLabel("尚未测试")
        self.test_label.setObjectName("Muted")
        self.test_label.setWordWrap(True)
        test_row.addWidget(self.test_button, 0)
        test_row.addWidget(self.test_label, 1)
        form.addRow("", test_row)
        return page

    # ---------------------------------------------------------------- 通用
    def _build_general_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(14, 16, 14, 12)
        form.setSpacing(10)
        self.notify_check = QCheckBox("同步完成或失败时发送桌面通知")
        form.addRow("", self.notify_check)
        self.autostart_check = QCheckBox("登录系统后自动启动飞牛同步（非官方）")
        form.addRow("", self.autostart_check)
        self.minimized_check = QCheckBox("启动时最小化到系统托盘")
        form.addRow("", self.minimized_check)
        self.max_versions_spin = QSpinBox()
        self.max_versions_spin.setRange(0, 100)
        self.max_versions_spin.setSuffix(" 份")
        form.addRow("历史版本保留数量", self.max_versions_spin)
        self.version_days_spin = QSpinBox()
        self.version_days_spin.setRange(0, 3650)
        self.version_days_spin.setSuffix(" 天")
        form.addRow("历史版本保留天数", self.version_days_spin)
        self.concurrency_spin = QSpinBox()
        self.concurrency_spin.setRange(1, 8)
        self.concurrency_spin.setSuffix(" 个")
        form.addRow("同时同步任务数", self.concurrency_spin)
        self.log_combo = QComboBox()
        for level in ("DEBUG", "INFO", "WARNING", "ERROR"):
            self.log_combo.addItem(level)
        form.addRow("日志级别", self.log_combo)
        tip = QLabel("历史版本保存在 ~/.local/share/fnos-sync/versions/，可随时手动删除。")
        tip.setObjectName("Muted")
        tip.setWordWrap(True)
        form.addRow("", tip)
        return page

    # ---------------------------------------------------------------- 数据
    def _load(self) -> None:
        try:
            data = self.api.call("config.get")
            self._status = data
            server = data.get("server") or {}
            general = data.get("general") or {}
        except Exception:
            config = cfg.AppConfig.load()
            server = config.server.redacted()
            general = config.general.to_dict()
        self.url_edit.setText(server.get("url") or "")
        self.user_edit.setText(server.get("username") or "")
        self.password_edit.clear()
        self.verify_check.setChecked(bool(server.get("verify_tls", True)))
        self.timeout_spin.setValue(int(server.get("timeout") or 30))
        self.root_edit.setText(server.get("root") or "/")
        self.agent_url_edit.setText(server.get("agent_url") or "")
        self.agent_token_edit.clear()
        self.agent_token_edit.setPlaceholderText(
            "已保存，留空表示不修改" if server.get("has_agent_token") else "请填写校验服务令牌"
        )
        self.notify_check.setChecked(bool(general.get("notify", True)))
        self.autostart_check.setChecked(bool(general.get("autostart", desktop.autostart_enabled())))
        self.minimized_check.setChecked(bool(general.get("start_minimized", True)))
        self.max_versions_spin.setValue(int(general.get("max_versions") or 5))
        self.version_days_spin.setValue(int(general.get("version_days") or 30))
        self.concurrency_spin.setValue(int(general.get("concurrency") or 2))
        index = self.log_combo.findText(general.get("log_level") or "INFO")
        self.log_combo.setCurrentIndex(max(0, index))

    def _collect_server(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "url": self.url_edit.text().strip(),
            "username": self.user_edit.text().strip(),
            "verify_tls": self.verify_check.isChecked(),
            "timeout": self.timeout_spin.value(),
            "root": self.root_edit.text().strip() or "/",
            "agent_url": self.agent_url_edit.text().strip(),
        }
        password = self.password_edit.text()
        if password:
            data["password"] = password
        agent_token = self.agent_token_edit.text()
        if agent_token:
            data["agent_token"] = agent_token
        return data

    def _collect_general(self) -> Dict[str, Any]:
        return {
            "notify": self.notify_check.isChecked(),
            "autostart": self.autostart_check.isChecked(),
            "start_minimized": self.minimized_check.isChecked(),
            "max_versions": self.max_versions_spin.value(),
            "version_days": self.version_days_spin.value(),
            "concurrency": self.concurrency_spin.value(),
            "log_level": self.log_combo.currentText(),
        }

    def _save(self) -> None:
        url = self.url_edit.text().strip()
        if not url:
            QMessageBox.warning(self, "缺少地址", "请填写 NAS 地址，例如 http://192.168.1.10:5005")
            return
        if not (url.startswith("http://") or url.startswith("https://")):
            QMessageBox.warning(self, "地址格式", "NAS 地址需要以 http:// 或 https:// 开头")
            return
        try:
            self.api.call("config.set_server", test=False, **self._collect_server())
            self.api.call("config.set_general", general=self._collect_general())
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
            return
        self.accept()

    def _test_connection(self) -> None:
        self.test_button.setEnabled(False)
        self.test_label.setText("正在连接…")
        self.test_label.setStyleSheet("color: %s;" % MUTED)

        def job():
            self.api.call("config.set_server", test=False, **self._collect_server())
            return self.api.call("server.test")

        worker = Worker(job, self)
        self._workers.append(worker)

        def on_done(result: Dict[str, Any]) -> None:
            if result.get("ok"):
                quota = result.get("quota") or {}
                text = "连接成功 · %s" % (result.get("server") or "WebDAV")
                if quota.get("available"):
                    text += " · 可用空间 %s" % fmt_bytes(quota.get("available"))
                self.test_label.setText(text)
                self.test_label.setStyleSheet("color: %s;" % GREEN)
            else:
                self.test_label.setText("连接失败：%s" % (result.get("error") or "未知错误"))
                self.test_label.setStyleSheet("color: %s;" % RED)
            self.test_button.setEnabled(True)

        def on_error(message: str) -> None:
            self.test_label.setText("连接失败：%s" % message)
            self.test_label.setStyleSheet("color: %s;" % RED)
            self.test_button.setEnabled(True)

        worker.done.connect(on_done)
        worker.failed.connect(on_error)
        worker.start()


# --------------------------------------------------------------------------
# 主窗口
# --------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self, api: Api, config_path: Optional[str] = None, daemon_ok: bool = True):
        super().__init__()
        self.api = api
        self.config_path = config_path
        self.status: Dict[str, Any] = {}
        self.tasks: List[Dict[str, Any]] = []
        self.cards: Dict[str, TaskCard] = {}
        self.selected_id: str = ""
        self._workers: List[Worker] = []
        self._quitting = False
        self._tray_hint_shown = False
        self._first_run_checked = False
        self._daemon_ok = daemon_ok

        self.action_pause = QAction("暂停同步", self)
        self.action_pause.triggered.connect(self.toggle_pause)

        self.setWindowTitle("飞牛同步（非官方）")
        self.setWindowIcon(make_app_icon())
        self.resize(1080, 720)
        self.setMinimumSize(900, 600)
        self._build_ui()
        self._build_tray()

        self.fast_timer = QTimer(self)
        self.fast_timer.timeout.connect(self.refresh)
        self.fast_timer.start(1500)
        self.slow_timer = QTimer(self)
        self.slow_timer.timeout.connect(self.refresh_slow)
        self.slow_timer.start(5000)
        QTimer.singleShot(150, self.refresh)
        QTimer.singleShot(300, self.refresh_slow)

    # ---------------------------------------------------------------- 界面
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())

        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(1)
        splitter.addWidget(self._build_sidebar())
        splitter.addWidget(self._build_detail())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 760])
        outer.addWidget(splitter, 1)

        self.status_label = QLabel("正在连接后台服务…")
        self.version_label = QLabel("v%s" % __version__)
        status_bar = self.statusBar()
        status_bar.setSizeGripEnabled(False)
        status_bar.setFixedHeight(30)
        status_bar.setStyleSheet(
            "QStatusBar{background:#FFFFFF;color:#6B7280;border-top:1px solid #E3E8F0;}"
            "QStatusBar::item{border:none;}"
            "QStatusBar QLabel{background:transparent;color:#6B7280;padding:0 10px;}"
        )
        status_bar.addWidget(self.status_label, 1)
        status_bar.addPermanentWidget(self.version_label)

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(72)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(12)

        logo = QLabel()
        logo.setPixmap(make_app_icon().pixmap(40, 40))
        logo.setFixedSize(40, 40)
        layout.addWidget(logo)

        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel("飞牛同步（非官方）")
        title.setObjectName("Title")
        self.header_subtitle = QLabel("正在读取服务器信息…")
        self.header_subtitle.setObjectName("Subtitle")
        titles.addWidget(title)
        titles.addWidget(self.header_subtitle)
        layout.addLayout(titles)
        layout.addStretch(1)

        self.server_chip = QLabel("未连接")
        self.server_chip.setObjectName("Chip")
        layout.addWidget(self.server_chip)

        self.start_button = QPushButton("启动服务")
        self.start_button.setObjectName("Primary")
        self.start_button.clicked.connect(self.start_daemon)
        self.start_button.hide()
        layout.addWidget(self.start_button)

        self.sync_all_button = QPushButton("立即同步全部")
        self.sync_all_button.setObjectName("Primary")
        self.sync_all_button.clicked.connect(self.sync_all)
        layout.addWidget(self.sync_all_button)

        self.pause_button = QPushButton("暂停同步全部")
        self.pause_button.setToolTip("暂停所有任务的自动同步（不影响手动同步）")
        self.pause_button.clicked.connect(self.toggle_pause)
        layout.addWidget(self.pause_button)

        settings_button = QPushButton("设置")
        settings_button.clicked.connect(self.open_settings)
        layout.addWidget(settings_button)
        return header

    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(300)
        sidebar.setMaximumWidth(420)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 16, 14, 14)
        layout.setSpacing(10)

        head = QHBoxLayout()
        section = QLabel("同步任务")
        section.setObjectName("Section")
        head.addWidget(section)
        head.addStretch(1)
        add_button = QPushButton("＋ 新建")
        add_button.setObjectName("Small")
        add_button.clicked.connect(self.new_task)
        head.addWidget(add_button)
        layout.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.card_container = QWidget()
        self.card_layout = QVBoxLayout(self.card_container)
        self.card_layout.setContentsMargins(0, 0, 0, 0)
        self.card_layout.setSpacing(8)
        self.card_layout.addStretch(1)
        self.scroll.setWidget(self.card_container)
        layout.addWidget(self.scroll, 1)

        self.empty_label = QLabel("还没有同步任务\n点击右上角「新建」开始")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setObjectName("Muted")
        self.empty_label.hide()
        layout.addWidget(self.empty_label)
        return sidebar

    def _build_detail(self) -> QWidget:
        detail = QFrame()
        detail.setObjectName("Detail")
        layout = QVBoxLayout(detail)
        layout.setContentsMargins(20, 18, 20, 12)
        layout.setSpacing(14)

        # 标题区
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.detail_name = QLabel("请选择任务")
        self.detail_name.setObjectName("Title")
        self.detail_path = QLabel("")
        self.detail_path.setObjectName("Muted")
        self.detail_path.setWordWrap(True)
        titles.addWidget(self.detail_name)
        titles.addWidget(self.detail_path)
        head.addLayout(titles, 1)
        self.open_button = QPushButton("打开目录")
        self.open_button.clicked.connect(self.open_local)
        self.edit_button = QPushButton("编辑")
        self.edit_button.clicked.connect(self.edit_task)
        self.delete_button = QPushButton("删除")
        self.delete_button.setObjectName("Danger")
        self.delete_button.clicked.connect(self.delete_task)
        self.run_button = QPushButton("立即同步")
        self.run_button.setObjectName("Primary")
        self.run_button.clicked.connect(self.sync_selected)
        self.task_pause_button = QPushButton("暂停同步")
        self.task_pause_button.clicked.connect(self.toggle_selected_task_pause)
        for button in (self.run_button, self.task_pause_button, self.open_button, self.edit_button, self.delete_button):
            head.addWidget(button)
        layout.addLayout(head)

        # 信息面板
        panel = QFrame()
        panel.setObjectName("Panel")
        grid = QGridLayout(panel)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        self.info_labels: Dict[str, QLabel] = {}
        fields = [
            ("local", "本地目录"),
            ("remote", "WebDAV 路径"),
            ("mode", "同步模式"),
            ("conflict", "冲突处理"),
            ("schedule", "调度规则"),
            ("last", "上次同步"),
            ("result", "最近结果"),
            ("excludes", "过滤规则"),
        ]
        for index, (key, label) in enumerate(fields):
            row, column = divmod(index, 2)
            caption = QLabel(label)
            caption.setObjectName("Muted")
            value = QLabel("—")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.info_labels[key] = value
            grid.addWidget(caption, row * 2, column)
            grid.addWidget(value, row * 2 + 1, column)
        layout.addWidget(panel)

        # 进度
        progress_box = QFrame()
        progress_box.setObjectName("Panel")
        progress_layout = QVBoxLayout(progress_box)
        progress_layout.setContentsMargins(16, 12, 16, 12)
        progress_layout.setSpacing(6)
        top = QHBoxLayout()
        self.progress_status = QLabel("空闲")
        self.progress_detail = QLabel("")
        self.progress_detail.setObjectName("Muted")
        top.addWidget(self.progress_status, 0)
        top.addStretch(1)
        top.addWidget(self.progress_detail, 0)
        progress_layout.addLayout(top)
        self.big_progress = QProgressBar()
        self.big_progress.setTextVisible(False)
        self.big_progress.setFixedHeight(8)
        self.big_progress.setRange(0, 100)
        progress_layout.addWidget(self.big_progress)
        layout.addWidget(progress_box)

        # 标签页
        self.tabs = QTabWidget()
        self.tabs.setMinimumHeight(150)
        self.tabs.addTab(self._build_history_tab(), "同步记录")
        self.tabs.addTab(self._build_conflict_tab(), "冲突")
        self.tabs.addTab(self._build_log_tab(), "日志")
        self.tabs.currentChanged.connect(lambda _index: self.refresh_slow())
        layout.addWidget(self.tabs, 1)
        detail.setMinimumHeight(600)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(detail)
        return scroll

    def _build_history_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        self.history_table = QTableWidget(0, 4)
        self.history_table.setHorizontalHeaderLabels(["时间", "操作", "文件", "结果"])
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.history_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.history_table.horizontalHeader().setStretchLastSection(True)
        self.history_table.setColumnWidth(0, 130)
        self.history_table.setColumnWidth(1, 90)
        self.history_table.setColumnWidth(2, 340)
        layout.addWidget(self.history_table)
        return page

    def _build_conflict_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        hint = QLabel("两侧同时修改时，除按设置自动处理外，也可在这里手动选择保留哪一侧。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.conflict_list = QListWidget()
        layout.addWidget(self.conflict_list, 1)
        return page

    def _build_log_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("DejaVu Sans Mono", 9))
        layout.addWidget(self.log_view)
        return page

    # ---------------------------------------------------------------- 托盘
    def _build_tray(self) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(make_app_icon(), self)
        self.tray.setToolTip("飞牛同步（非官方）")
        menu = QMenu()
        action_open = QAction("打开飞牛同步（非官方）", self)
        action_open.triggered.connect(self.show_window)
        action_sync = QAction("立即同步全部", self)
        action_sync.triggered.connect(self.sync_all)
        action_settings = QAction("设置…", self)
        action_settings.triggered.connect(self.open_settings)
        action_quit = QAction("退出界面（同步继续）", self)
        action_quit.triggered.connect(self.quit_ui)
        action_stop = QAction("退出并停止后台同步", self)
        action_stop.triggered.connect(self.stop_daemon_and_quit)
        menu.addAction(action_open)
        menu.addAction(action_sync)
        menu.addAction(self.action_pause)
        menu.addSeparator()
        menu.addAction(action_settings)
        menu.addSeparator()
        menu.addAction(action_quit)
        menu.addAction(action_stop)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ---------------------------------------------------------------- 刷新
    def refresh(self) -> None:
        try:
            status = self.api.call("status")
        except Exception as exc:
            self._set_offline(str(exc))
            return
        self._daemon_ok = True
        self.status = status
        self.tasks = status.get("tasks") or []
        self.start_button.hide()
        self.sync_all_button.setEnabled(True)

        server = status.get("server") or {}
        probe = server.get("status") or {}
        configured = bool(server.get("configured"))
        if configured and probe.get("ok"):
            self.server_chip.setText("● 已连接 %s" % _short(server.get("url") or "", 30))
            self.server_chip.setObjectName("ChipOk")
        elif configured and probe.get("error"):
            self.server_chip.setText("● 连接失败")
            self.server_chip.setObjectName("ChipBad")
        elif configured:
            self.server_chip.setText("● 已配置 · 检测中")
            self.server_chip.setObjectName("Chip")
        else:
            self.server_chip.setText("● 未配置服务器")
            self.server_chip.setObjectName("ChipBad")
        self.server_chip.style().unpolish(self.server_chip)
        self.server_chip.style().polish(self.server_chip)
        self.header_subtitle.setText(
            "后台服务运行中 · %s" % ("已暂停" if status.get("paused") else "自动同步已开启")
        )

        paused = bool(status.get("paused"))
        self.pause_button.setText("恢复同步全部" if paused else "暂停同步全部")
        self.pause_button.setEnabled(True)
        self.pause_button.setToolTip(
            "当前已暂停全部任务的自动同步，点击恢复" if paused else "暂停所有任务的自动同步（不影响手动同步）"
        )
        self.action_pause.setText("恢复全部同步" if paused else "暂停全部同步")
        self.status_label.setText(
            "后台服务 PID %s · 已运行 %s · 未处理冲突 %s"
            % (status.get("pid"), util.human_duration(status.get("uptime", 0)), status.get("conflicts", 0))
        )
        self._rebuild_cards_if_needed()
        for card in self.cards.values():
            card.set_selected(card._task.get("id") == self.selected_id)
        self._update_detail()
        self._maybe_first_run(configured)

    def _set_offline(self, message: str) -> None:
        self._daemon_ok = False
        self.status_label.setText("后台服务未运行：%s" % message)
        self.server_chip.setText("● 后台服务未运行")
        self.server_chip.setObjectName("ChipBad")
        self.server_chip.style().unpolish(self.server_chip)
        self.server_chip.style().polish(self.server_chip)
        self.start_button.show()
        self.sync_all_button.setEnabled(False)
        self.pause_button.setEnabled(False)
        for button in (self.run_button, self.edit_button, self.delete_button, self.task_pause_button):
            button.setEnabled(False)

    def _rebuild_cards_if_needed(self) -> None:
        ids = [task.get("id") for task in self.tasks]
        if ids == list(self.cards.keys()):
            for task in self.tasks:
                card = self.cards.get(task.get("id"))
                if card is not None:
                    card.set_task(task)
            return
        for card in self.cards.values():
            card.setParent(None)
            card.deleteLater()
        self.cards.clear()
        while self.card_layout.count() > 0:
            item = self.card_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.empty_label.setVisible(not self.tasks)
        for task in self.tasks:
            card = TaskCard(task)
            card.clicked.connect(self.select_task)
            card.pause_toggled.connect(self.toggle_task_pause)
            self.cards[task.get("id")] = card
            self.card_layout.addWidget(card)
        self.card_layout.addStretch(1)
        if self.selected_id not in self.cards:
            self.selected_id = self.tasks[0].get("id") if self.tasks else ""
        for card in self.cards.values():
            card.set_selected(card._task.get("id") == self.selected_id)
        self.empty_label.setVisible(not self.tasks)

    def select_task(self, task_id: str) -> None:
        self.selected_id = task_id
        for card in self.cards.values():
            card.set_selected(card._task.get("id") == task_id)
        self._update_detail()

    def _selected_task(self) -> Optional[Dict[str, Any]]:
        for task in self.tasks:
            if task.get("id") == self.selected_id:
                return task
        return None

    def _update_detail(self) -> None:
        task = self._selected_task()
        has_task = task is not None
        for button in (self.run_button, self.edit_button, self.delete_button, self.open_button,
                       self.task_pause_button):
            button.setEnabled(has_task and self._daemon_ok)
        if not has_task:
            self.detail_name.setText("还没有同步任务")
            self.detail_path.setText("点击左侧「新建」创建第一个同步任务")
            for label in self.info_labels.values():
                label.setText("—")
            self.progress_status.setText("空闲")
            self.progress_detail.setText("")
            self.big_progress.setValue(0)
            self.run_button.setEnabled(False)
            self.edit_button.setEnabled(False)
            self.delete_button.setEnabled(False)
            self.open_button.setEnabled(False)
            self.task_pause_button.setEnabled(False)
            return
        self.task_pause_button.setText("继续同步" if task.get("paused") else "暂停同步")
        self.task_pause_button.setToolTip(
            "恢复该任务的自动同步" if task.get("paused") else "暂停该任务的自动同步（手动同步仍可用）"
        )
        self.detail_name.setText(task.get("name") or "")
        self.detail_path.setText("%s  →  %s" % (task.get("local_path") or "", task.get("remote_path") or ""))
        self.info_labels["local"].setText(task.get("local_path") or "—")
        self.info_labels["remote"].setText(task.get("remote_path") or "—")
        self.info_labels["mode"].setText(task.get("mode_label") or "—")
        self.info_labels["conflict"].setText(task.get("conflict_label") or "—")
        self.info_labels["schedule"].setText(sync_schedule.format_rules(task.get("schedule")))
        self.info_labels["last"].setText(fmt_ts(task.get("last_run")))
        self.info_labels["result"].setText(status_text(task))
        excludes = task.get("excludes") or []
        self.info_labels["excludes"].setText("；".join(excludes) if excludes else "仅使用默认规则")
        progress = task.get("progress") or {}
        if task.get("running"):
            self.progress_status.setText("正在同步")
            self.progress_status.setStyleSheet("color: %s; font-weight: 600;" % ACCENT)
            self.progress_detail.setText(
                "%s · %s / %s" % (
                    _short(progress.get("path") or "", 40),
                    fmt_bytes(progress.get("done_bytes")),
                    fmt_bytes(progress.get("total_bytes")),
                )
            )
            self.big_progress.setValue(_percent(progress))
        else:
            self.progress_status.setText(status_text(task))
            self.progress_status.setStyleSheet("color: %s; font-weight: 600;" % status_color(task))
            self.progress_detail.setText(task.get("last_error") or "")
            self.big_progress.setValue(100 if task.get("last_result") == "ok" else 0)

    # ---------------------------------------------------------------- 慢刷新
    def refresh_slow(self) -> None:
        if not self._daemon_ok:
            return
        index = self.tabs.currentIndex()
        if index == 0:
            self._load_history()
        elif index == 1:
            self._load_conflicts()
        elif index == 2:
            self._load_log()

    def _load_history(self) -> None:
        try:
            rows = self.api.call("history.list", limit=40)
        except Exception:
            return
        self.history_table.setRowCount(len(rows))
        labels = {
            "upload": "上传",
            "download": "下载",
            "delete_local": "删除本地",
            "delete_remote": "删除 NAS",
        }
        for row_index, row in enumerate(rows):
            values = [
                fmt_ts(row.get("ts")),
                labels.get(row.get("op"), row.get("op") or ""),
                row.get("path") or "",
                "成功" if row.get("result") == "ok" else (row.get("message") or "失败"),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                if column == 3 and row.get("result") != "ok":
                    item.setForeground(QColor(RED))
                self.history_table.setItem(row_index, column, item)

    def _load_conflicts(self) -> None:
        try:
            rows = self.api.call("conflicts.list", status="open", limit=100)
        except Exception:
            return
        self.conflict_list.clear()
        if not rows:
            item = QListWidgetItem("没有待处理的冲突")
            item.setForeground(QColor(MUTED))
            self.conflict_list.addItem(item)
            return
        for row in rows:
            widget = QFrame()
            widget.setObjectName("Card")
            layout = QHBoxLayout(widget)
            layout.setContentsMargins(12, 8, 12, 8)
            text = QVBoxLayout()
            title = QLabel(row.get("path") or "")
            title.setObjectName("TaskName")
            note = QLabel("%s · %s" % (fmt_ts(row.get("ts")), row.get("note") or ""))
            note.setObjectName("Muted")
            note.setWordWrap(True)
            text.addWidget(title)
            text.addWidget(note)
            layout.addLayout(text, 1)
            keep_local = QPushButton("保留本地")
            keep_local.setObjectName("Small")
            keep_remote = QPushButton("保留 NAS")
            keep_remote.setObjectName("Small")
            conflict_id = row.get("id")
            keep_local.clicked.connect(lambda _=False, cid=conflict_id: self.resolve_conflict(cid, "local"))
            keep_remote.clicked.connect(lambda _=False, cid=conflict_id: self.resolve_conflict(cid, "remote"))
            layout.addWidget(keep_local)
            layout.addWidget(keep_remote)
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 64))
            self.conflict_list.addItem(item)
            self.conflict_list.setItemWidget(item, widget)

    def _load_log(self) -> None:
        try:
            lines = self.api.call("log.tail", lines=300)
        except Exception:
            return
        self.log_view.setPlainText("\n".join(lines))
        scrollbar = self.log_view.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    # ---------------------------------------------------------------- 动作
    def _run_async(self, fn: Callable[[], Any], on_done: Optional[Callable[[Any], None]] = None,
                   on_error: Optional[Callable[[str], None]] = None) -> None:
        worker = Worker(fn, self)
        self._workers.append(worker)

        def finish() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            worker.deleteLater()

        if on_done is not None:
            worker.done.connect(on_done)
        if on_error is not None:
            worker.failed.connect(on_error)
        else:
            worker.failed.connect(self._show_error)
        worker.finished.connect(finish)
        worker.start()

    def _show_error(self, message: str) -> None:
        QMessageBox.critical(self, "操作失败", message)

    def _require_task(self) -> Optional[Dict[str, Any]]:
        task = self._selected_task()
        if task is None:
            QMessageBox.information(self, "提示", "请先在左侧选择一个同步任务")
        return task

    def new_task(self) -> None:
        dialog = TaskDialog(parent=self)
        if dialog.exec_() != QDialog.Accepted:
            return
        data = dialog.result_task
        self._run_async(
            lambda: self.api.call("task.add", task=data),
            lambda _result: self.after_change("已创建任务"),
        )

    def edit_task(self) -> None:
        task = self._require_task()
        if task is None:
            return
        payload = dict(task)
        payload.pop("progress", None)
        payload.pop("running", None)
        dialog = TaskDialog(payload, parent=self)
        if dialog.exec_() != QDialog.Accepted:
            return
        data = dialog.result_task
        self._run_async(
            lambda: self.api.call("task.update", task=data),
            lambda _result: self.after_change("已保存任务"),
        )

    def delete_task(self) -> None:
        task = self._require_task()
        if task is None:
            return
        answer = QMessageBox.question(
            self,
            "删除任务",
            "确定删除任务「%s」吗？\n（不会删除本地文件或 NAS 上的文件，仅移除同步关系）" % (task.get("name") or ""),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._run_async(
            lambda: self.api.call("task.remove", id=task.get("id")),
            lambda _result: self.after_change("已删除任务"),
        )

    def after_change(self, message: str) -> None:
        self.status_label.setText(message)
        self.refresh()

    def sync_selected(self) -> None:
        task = self._require_task()
        if task is None:
            return
        self._run_async(
            lambda: self.api.call("task.run", id=task.get("id")),
            lambda _result: self.status_label.setText("已开始同步「%s」" % task.get("name")),
        )

    def sync_all(self) -> None:
        try:
            self.api.call("task.run", id="")
            self.status_label.setText("已提交全部同步任务")
        except Exception as exc:
            self._show_error(str(exc))

    def open_local(self) -> None:
        task = self._require_task()
        if task is None:
            return
        path = Path(task.get("local_path") or "")
        if not path.exists():
            QMessageBox.information(self, "提示", "本地文件夹不存在：%s" % path)
            return
        desktop.open_path(path)

    def toggle_pause(self) -> None:
        try:
            if self.status.get("paused"):
                self.api.call("resume")
            else:
                self.api.call("pause")
            self.refresh()
        except Exception as exc:
            self._show_error(str(exc))

    def toggle_selected_task_pause(self) -> None:
        task = self._require_task()
        if task is None:
            return
        self.toggle_task_pause(task.get("id") or "", not bool(task.get("paused")))

    def toggle_task_pause(self, task_id: str, paused: bool) -> None:
        command = "task.pause" if paused else "task.resume"
        message = "已暂停该任务的自动同步" if paused else "已恢复该任务的自动同步"
        self._run_async(
            lambda: self.api.call(command, id=task_id),
            lambda _result: self.after_change(message),
        )

    def resolve_conflict(self, conflict_id: Any, action: str) -> None:
        self._run_async(
            lambda: self.api.call("conflicts.resolve", id=conflict_id, action=action),
            lambda result: self.after_conflict(result),
        )

    def after_conflict(self, result: Dict[str, Any]) -> None:
        self.status_label.setText(result.get("note") or "冲突已处理")
        self._load_conflicts()
        self.refresh()

    def open_settings(self, *_args) -> None:
        dialog = SettingsDialog(self.api, self)
        if dialog.exec_() == QDialog.Accepted:
            self.status_label.setText("设置已保存")
            self.refresh()
            self._run_async(lambda: self.api.call("server.test"), self._show_probe, None)

    def _show_probe(self, result: Dict[str, Any]) -> None:
        if result.get("ok"):
            self.header_subtitle.setText("连接 NAS 成功")
        else:
            QMessageBox.warning(self, "无法连接 NAS", result.get("error") or "请检查地址、账号与 WebDAV 服务")

    def start_daemon(self) -> None:
        from .. import client as ipc

        self.start_button.setEnabled(False)
        self.status_label.setText("正在启动后台服务…")
        self._run_async(ipc.spawn_daemon, self._daemon_started, self._daemon_failed)

    def _daemon_started(self, ok: bool) -> None:
        self.start_button.setEnabled(True)
        if ok:
            self.refresh()
        else:
            self._daemon_failed("启动失败，请执行 fnos-sync daemon --foreground 查看原因")

    def _daemon_failed(self, message: str) -> None:
        self.start_button.setEnabled(True)
        QMessageBox.critical(self, "后台服务", message)

    def _maybe_first_run(self, configured: bool) -> None:
        if self._first_run_checked:
            return
        self._first_run_checked = True
        if configured or not self._daemon_ok:
            return
        QTimer.singleShot(300, self.open_settings)

    # ---------------------------------------------------------------- 退出
    def quit_ui(self) -> None:
        self._quitting = True
        if self.tray is not None:
            self.tray.hide()
        QApplication.quit()

    def stop_daemon_and_quit(self) -> None:
        try:
            self.api.call("shutdown")
        except Exception:
            pass
        self.quit_ui()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._quitting or self.tray is None:
            event.accept()
            QApplication.quit()
            return
        event.ignore()
        self.hide()
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.tray.showMessage(
                "飞牛同步（非官方）",
                "程序已最小化到系统托盘，同步会在后台继续。",
                QSystemTrayIcon.Information,
                4000,
            )


# --------------------------------------------------------------------------
# 应用入口
# --------------------------------------------------------------------------
def run_qt(minimized: bool = False, config_path: Optional[str] = None, daemon_ok: bool = True) -> int:
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("fnos-sync")
    app.setApplicationDisplayName("飞牛同步（非官方）")
    app.setOrganizationName("fnOS Sync")
    app.setWindowIcon(make_app_icon())
    app.setStyleSheet(STYLE)
    app.setFont(QFont("Noto Sans CJK SC", 10))
    app.setQuitOnLastWindowClosed(False)

    api = Api()
    window = MainWindow(api, config_path=config_path, daemon_ok=daemon_ok)
    if minimized and window.tray is not None:
        window.hide()
    else:
        window.show()
    if window.tray is not None:
        window.tray.show()
    code = app.exec_()
    api.close()
    return int(code)
