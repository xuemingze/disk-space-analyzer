"""Purrge-inspired Warm Light overview dashboard components."""

import os
import shutil
from datetime import datetime
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QCursor, QLinearGradient
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
    QWidget, QSizePolicy, QGraphicsDropShadowEffect
)

from app.ui.icons import get_brand_emblem_pixmap
from app.utils.file_helper import format_size


def _format_gb(num_bytes: int) -> str:
    """Format bytes in crisp GB/MB style matching Purrge (e.g., 37.4 GB, 616 MB)."""
    if num_bytes <= 0:
        return "0 GB"
    gb = num_bytes / (1024 ** 3)
    if gb >= 0.1:
        return f"{gb:.1f} GB"
    mb = num_bytes / (1024 ** 2)
    if mb >= 1:
        return f"{mb:.0f} MB"
    return format_size(num_bytes)


class SegmentedDiskBar(QWidget):
    """Horizontal segmented disk-usage bar with red threshold tick (Purrge style)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(34)
        self.setMaximumHeight(34)
        self._total = 160 * (1024 ** 3)
        self._other_used = 112 * (1024 ** 3)
        self._need_decide = 0
        self._direct_clean = 0
        self._threshold_bytes = 20 * (1024 ** 3)

    def set_segments(
        self,
        total_bytes: int,
        other_used_bytes: int,
        need_decide_bytes: int,
        direct_clean_bytes: int,
        threshold_gb: float = 20.0,
    ):
        self._total = max(1, int(total_bytes))
        self._other_used = max(0, int(other_used_bytes))
        self._need_decide = max(0, int(need_decide_bytes))
        self._direct_clean = max(0, int(direct_clean_bytes))
        self._threshold_bytes = max(0, int(threshold_gb * (1024 ** 3)))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        w = self.width()
        bar_h = 22
        bar_y = (self.height() - bar_h) / 2.0
        radius = 6.0

        bar_rect = QRectF(0, bar_y, w, bar_h)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(bar_rect, radius, radius)

        painter.save()
        painter.setClipPath(clip_path)

        # Free space background track
        painter.fillRect(bar_rect, QColor("#ECECEF"))

        total = float(self._total)
        x = 0.0
        gap = 2.0

        segments = [
            (self._other_used, QColor("#B5B5BC")),
            (self._need_decide, QColor("#F5C28B")),
            (self._direct_clean, QColor("#F08328")),
        ]

        non_zero = [(val, col) for val, col in segments if val > 0]
        for idx, (val, col) in enumerate(non_zero):
            seg_w = (val / total) * w
            if seg_w < 3.0:
                seg_w = 3.0
            if x + seg_w > w:
                seg_w = max(0.0, w - x)
            if seg_w > 0:
                painter.fillRect(QRectF(x, bar_y, seg_w, bar_h), col)
                x += seg_w
                if idx < len(non_zero) - 1 and x < w - gap:
                    painter.fillRect(QRectF(x, bar_y, gap, bar_h), QColor("#FFFFFF"))
                    x += gap

        painter.restore()

        # Red vertical threshold marker line (20 GB from right edge)
        if 0 < self._threshold_bytes < self._total:
            thresh_x = w * (1.0 - (self._threshold_bytes / total))
            thresh_x = max(8.0, min(w - 8.0, thresh_x))
            pen = QPen(QColor("#DC2626"), 1.5)
            painter.setPen(pen)
            painter.drawLine(int(thresh_x), int(bar_y - 4), int(thresh_x), int(bar_y + bar_h + 4))

        painter.end()


class MiniProgressBar(QWidget):
    """Sleek 6px mini horizontal bar used in Top Items rows and sidebar footer."""

    def __init__(self, fill_color: str = "#F08328", track_color: str = "#EFEFF2", height: int = 5, parent=None):
        super().__init__(parent)
        self._ratio = 0.0
        self._secondary_ratio = 0.0
        self._fill_color = QColor(fill_color)
        self._secondary_color = QColor("#F08328")
        self._track_color = QColor(track_color)
        self._bar_h = height
        self.setFixedHeight(max(height + 4, 10))

    def set_ratio(self, ratio: float, secondary_ratio: float = 0.0, fill_color: Optional[str] = None):
        self._ratio = max(0.0, min(1.0, float(ratio)))
        self._secondary_ratio = max(0.0, min(1.0 - self._ratio, float(secondary_ratio)))
        if fill_color:
            self._fill_color = QColor(fill_color)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = self.width()
        y = (self.height() - self._bar_h) / 2.0
        r = self._bar_h / 2.0

        track_rect = QRectF(0, y, w, self._bar_h)
        track_path = QPainterPath()
        track_path.addRoundedRect(track_rect, r, r)
        painter.fillPath(track_path, self._track_color)

        painter.save()
        painter.setClipPath(track_path)
        fill_w = w * self._ratio
        if fill_w > 0:
            fill_w = max(4.0, fill_w)
            painter.fillRect(QRectF(0, y, fill_w, self._bar_h), self._fill_color)
        if self._secondary_ratio > 0:
            sec_w = max(3.0, w * self._secondary_ratio)
            painter.fillRect(QRectF(fill_w, y, sec_w, self._bar_h), self._secondary_color)
        painter.restore()
        painter.end()


class _LegendDot(QWidget):
    def __init__(self, color: str, size: int = 8, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(size, size)

    def set_color(self, color: str):
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setBrush(self._color)
        p.setPen(Qt.NoPen)
        p.drawEllipse(0, 0, self.width(), self.height())
        p.end()


class DiskOverviewCard(QFrame):
    """Top Purrge-style disk availability & segmented usage bar card."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DiskOverviewCard")
        self.setProperty("class", "CardFrame")
        self.setStyleSheet("""
            QFrame#DiskOverviewCard {
                background-color: #FFFFFF;
                border: 1px solid #EAEAEF;
                border-radius: 16px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(12)

        # Top metric row
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.free_value_lbl = QLabel("-- GB")
        self.free_value_lbl.setStyleSheet("font-size: 26px; font-weight: 700; color: #18181B;")
        self.free_suffix_lbl = QLabel("可用")
        self.free_suffix_lbl.setStyleSheet("font-size: 13.5px; color: #71717A; padding-top: 8px;")

        top_row.addWidget(self.free_value_lbl)
        top_row.addWidget(self.free_suffix_lbl)
        top_row.addStretch()

        self.threshold_dot = _LegendDot("#1E9E5A", 8)
        self.threshold_lbl = QLabel("高于提醒线 20 GB")
        self.threshold_lbl.setStyleSheet("font-size: 12.5px; color: #52525B; font-weight: 500;")
        top_row.addWidget(self.threshold_dot, 0, Qt.AlignVCenter)
        top_row.addWidget(self.threshold_lbl, 0, Qt.AlignVCenter)

        layout.addLayout(top_row)

        # Segmented progress bar
        self.disk_bar = SegmentedDiskBar()
        layout.addWidget(self.disk_bar)

        # Legend row
        legend_row = QHBoxLayout()
        legend_row.setSpacing(18)

        self.lbl_direct = self._make_legend_item(legend_row, "#F08328", "可直接清理", "0 GB")
        self.lbl_decide = self._make_legend_item(legend_row, "#F5C28B", "需你决定", "0 GB")
        self.lbl_other = self._make_legend_item(legend_row, "#B5B5BC", "其他已用", "-- GB")
        self.lbl_free = self._make_legend_item(legend_row, "#DCDCE2", "可用", "-- GB")
        legend_row.addStretch()

        layout.addLayout(legend_row)

        # Subtle estimate note aligned right
        self.estimate_lbl = QLabel("按实时磁盘状态估算")
        self.estimate_lbl.setAlignment(Qt.AlignRight)
        self.estimate_lbl.setStyleSheet("font-size: 11.5px; color: #9CA3AF; margin-top: -2px;")
        layout.addWidget(self.estimate_lbl)

    def _make_legend_item(self, parent_layout: QHBoxLayout, color: str, name: str, value: str) -> QLabel:
        box = QHBoxLayout()
        box.setSpacing(6)
        dot = _LegendDot(color, 9)
        name_lbl = QLabel(name)
        name_lbl.setStyleSheet("font-size: 12.5px; color: #52525B;")
        val_lbl = QLabel(value)
        val_lbl.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #18181B;")
        box.addWidget(dot, 0, Qt.AlignVCenter)
        box.addWidget(name_lbl, 0, Qt.AlignVCenter)
        box.addWidget(val_lbl, 0, Qt.AlignVCenter)
        parent_layout.addLayout(box)
        return val_lbl

    def update_disk_metrics(
        self,
        total_bytes: int,
        free_bytes: int,
        direct_clean_bytes: int = 0,
        need_decide_bytes: int = 0,
        estimate_note: Optional[str] = None,
        threshold_gb: float = 20.0,
    ):
        used_bytes = max(0, total_bytes - free_bytes)
        direct_clean_bytes = min(used_bytes, max(0, direct_clean_bytes))
        need_decide_bytes = min(max(0, used_bytes - direct_clean_bytes), max(0, need_decide_bytes))
        other_used_bytes = max(0, used_bytes - direct_clean_bytes - need_decide_bytes)

        self.free_value_lbl.setText(_format_gb(free_bytes))
        free_gb = free_bytes / (1024 ** 3)
        if free_gb >= threshold_gb:
            self.threshold_dot.set_color("#1E9E5A")
            self.threshold_lbl.setText(f"高于提醒线 {int(threshold_gb)} GB")
            self.threshold_lbl.setStyleSheet("font-size: 12.5px; color: #52525B; font-weight: 500;")
        else:
            self.threshold_dot.set_color("#DC2626")
            self.threshold_lbl.setText(f"低于提醒线 {int(threshold_gb)} GB")
            self.threshold_lbl.setStyleSheet("font-size: 12.5px; color: #DC2626; font-weight: 600;")

        self.disk_bar.set_segments(
            total_bytes=total_bytes,
            other_used_bytes=other_used_bytes,
            need_decide_bytes=need_decide_bytes,
            direct_clean_bytes=direct_clean_bytes,
            threshold_gb=threshold_gb,
        )

        self.lbl_direct.setText(_format_gb(direct_clean_bytes))
        self.lbl_decide.setText(_format_gb(need_decide_bytes))
        self.lbl_other.setText(_format_gb(other_used_bytes))
        self.lbl_free.setText(_format_gb(free_bytes))

        if estimate_note:
            self.estimate_lbl.setText(estimate_note)


class AITokenSparklineWidget(QWidget):
    """实时 AI Token 消耗平滑曲线图（带暖橙渐变填充与基准虚线）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._points: List[int] = []
        self.setMinimumHeight(74)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_points(self, points: List[int]):
        self._points = [max(0, int(v)) for v in (points or [])]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        if w <= 12 or h <= 12:
            p.end()
            return

        pad_x, pad_top, pad_bot = 6.0, 8.0, 6.0
        plot_w = max(1.0, w - 2 * pad_x)
        plot_h = max(1.0, h - pad_top - pad_bot)

        # 浅灰基准网格线
        grid_pen = QPen(QColor("#F0F0F4"), 1.0, Qt.DashLine)
        p.setPen(grid_pen)
        for frac in (0.25, 0.5, 0.75):
            gy = pad_top + plot_h * frac
            p.drawLine(int(pad_x), int(gy), int(w - pad_x), int(gy))

        pts = self._points if len(self._points) >= 2 else ([0, self._points[0]] if len(self._points) == 1 else [0, 0])
        max_val = max(max(pts), 1)
        n = len(pts)

        coords = []
        for idx, val in enumerate(pts):
            x = pad_x + (idx / float(max(1, n - 1))) * plot_w
            y = pad_top + (1.0 - (val / float(max_val))) * plot_h
            coords.append((x, y))

        line_path = QPainterPath()
        line_path.moveTo(coords[0][0], coords[0][1])
        for i in range(1, len(coords)):
            px, py = coords[i - 1]
            cx, cy = coords[i]
            mx = (px + cx) * 0.5
            line_path.cubicTo(mx, py, mx, cy, cx, cy)

        fill_path = QPainterPath(line_path)
        fill_path.lineTo(coords[-1][0], h - pad_bot)
        fill_path.lineTo(coords[0][0], h - pad_bot)
        fill_path.closeSubpath()

        grad = QLinearGradient(0, pad_top, 0, h - pad_bot)
        grad.setColorAt(0.0, QColor(240, 131, 40, 72))
        grad.setColorAt(1.0, QColor(240, 131, 40, 4))
        p.fillPath(fill_path, grad)

        p.setPen(QPen(QColor("#F08328"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(line_path)

        # 末点高亮圆点
        lx, ly = coords[-1]
        p.setPen(QPen(QColor("#FFFFFF"), 1.5))
        p.setBrush(QColor("#F08328"))
        p.drawEllipse(QRectF(lx - 3.5, ly - 3.5, 7.0, 7.0))
        p.end()


class AITokenCurveCard(QFrame):
    """概览页右上角：AI Tokens 实时消耗曲线与省 Token 统计卡片。"""

    _snapshot_signal = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AITokenCurveCard")
        self.setProperty("class", "CardFrame")
        self.setStyleSheet("""
            QFrame#AITokenCurveCard {
                background-color: #FFFFFF;
                border: 1px solid #EAEAEF;
                border-radius: 16px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(8)

        head_row = QHBoxLayout()
        head_row.setSpacing(8)
        title_lbl = QLabel("AI Tokens 消耗")
        title_lbl.setStyleSheet("font-size: 13px; font-weight: 600; color: #52525B;")
        self.saved_badge = QLabel("缓存省 0")
        self.saved_badge.setStyleSheet(
            "background-color: #ECFDF3; color: #15803D; border-radius: 9px; "
            "padding: 2px 8px; font-size: 11px; font-weight: 600;"
        )
        head_row.addWidget(title_lbl)
        head_row.addStretch()
        head_row.addWidget(self.saved_badge)
        layout.addLayout(head_row)

        val_row = QHBoxLayout()
        val_row.setSpacing(6)
        self.total_lbl = QLabel("0")
        self.total_lbl.setStyleSheet("font-size: 24px; font-weight: 700; color: #18181B;")
        self.calls_lbl = QLabel("今日 0 次调用")
        self.calls_lbl.setStyleSheet("font-size: 12px; color: #71717A; padding-top: 6px;")
        val_row.addWidget(self.total_lbl)
        val_row.addWidget(self.calls_lbl)
        val_row.addStretch()
        layout.addLayout(val_row)

        self.sparkline = AITokenSparklineWidget()
        layout.addWidget(self.sparkline, 1)

        self.footer_lbl = QLabel("等待 AI 请求以绘制实时曲线")
        self.footer_lbl.setStyleSheet("font-size: 11px; color: #9CA3AF;")
        layout.addWidget(self.footer_lbl)

        self._snapshot_signal.connect(self.update_from_snapshot)
        from app.core.token_tracker import token_usage_tracker
        self._tracker_cb = lambda snap: self._snapshot_signal.emit(snap)
        token_usage_tracker.subscribe(self._tracker_cb)
        self.update_from_snapshot(token_usage_tracker.get_snapshot())

    @staticmethod
    def _fmt_tokens(val: int) -> str:
        if val >= 1_000_000:
            return f"{val / 1_000_000:.2f}M"
        if val >= 1_000:
            return f"{val / 1_000:.1f}K"
        return str(val)

    def update_from_snapshot(self, snap: Dict[str, Any]):
        today_t = int(snap.get("today_tokens", 0) or 0)
        saved_t = int(snap.get("saved_tokens_today", 0) or 0)
        calls = int(snap.get("call_count_today", 0) or 0)
        pts = snap.get("cum_points") or snap.get("points") or []
        self.total_lbl.setText(self._fmt_tokens(today_t))
        self.calls_lbl.setText(f"今日 {calls} 次调用")
        self.saved_badge.setText(f"已省 {self._fmt_tokens(saved_t)}")
        self.sparkline.set_points(pts)
        last_task = snap.get("last_task") or ""
        last_tok = int(snap.get("last_tokens", 0) or 0)
        if last_task and last_tok > 0:
            self.footer_lbl.setText(f"最近: {last_task} (+{last_tok:,} tokens)")
        else:
            self.footer_lbl.setText("19类软件词库 + 家族折叠已开启 0-Token 省流")

    def closeEvent(self, event):
        try:
            from app.core.token_tracker import token_usage_tracker
            token_usage_tracker.unsubscribe(self._tracker_cb)
        except Exception:
            pass
        super().closeEvent(event)


class OverviewMetricCard(QFrame):
    """Single minimalist metric card (matching Purrge's 3-column cards)."""

    clicked = Signal()

    def __init__(
        self,
        title: str,
        value: str,
        subtext: str = "",
        value_color: str = "#18181B",
        clickable: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self._clickable = clickable
        self.setObjectName("OverviewMetricCard")
        self.setStyleSheet("""
            QFrame#OverviewMetricCard {
                background-color: #FFFFFF;
                border: 1px solid #EAEAEF;
                border-radius: 14px;
            }
            QFrame#OverviewMetricCard:hover {
                border-color: #DCDCE4;
            }
        """)
        if clickable:
            self.setCursor(QCursor(Qt.PointingHandCursor))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(6)

        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet("font-size: 12.5px; color: #71717A; font-weight: 500;")

        self.value_lbl = QLabel(value)
        self.value_lbl.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {value_color};")

        self.sub_lbl = QLabel(subtext)
        self.sub_lbl.setStyleSheet("font-size: 12px; color: #8E8E96;")

        layout.addWidget(self.title_lbl)
        layout.addWidget(self.value_lbl)
        layout.addWidget(self.sub_lbl)

    def set_data(self, value: str, subtext: Optional[str] = None, value_color: Optional[str] = None):
        self.value_lbl.setText(value)
        if subtext is not None:
            self.sub_lbl.setText(subtext)
        if value_color is not None:
            self.value_lbl.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {value_color};")

    def mouseReleaseEvent(self, event):
        if self._clickable and event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class TopItemRow(QFrame):
    """Clickable row inside Purrge's '上次扫描的大头' list card (with inline Archive & Delete actions)."""

    item_clicked = Signal(int)      # target tab index in Review Workbench
    archive_clicked = Signal(str)   # item absolute path
    migrate_clicked = Signal(str)   # item absolute path
    delete_clicked = Signal(str)    # item absolute path

    def __init__(
        self,
        title: str,
        path_text: str,
        size_bytes: int,
        ratio: float,
        badge_text: str,
        is_direct: bool,
        target_tab_idx: int,
        show_divider: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self._target_tab_idx = target_tab_idx
        self._path_text = path_text
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setObjectName("TopItemRow")
        border_bottom = "border-bottom: 1px solid #F1F1F5;" if show_divider else "border-bottom: none;"
        self.setStyleSheet(f"""
            QFrame#TopItemRow {{
                background-color: transparent;
                {border_bottom}
            }}
            QFrame#TopItemRow:hover {{
                background-color: #FAFAFC;
            }}
        """)

        row = QHBoxLayout(self)
        row.setContentsMargins(20, 12, 18, 12)
        row.setSpacing(12)

        # Left title + badge + path
        left_col = QVBoxLayout()
        left_col.setSpacing(4)

        title_line = QHBoxLayout()
        title_line.setSpacing(8)
        title_lbl = QLabel(title)
        title_lbl.setStyleSheet("font-size: 13.5px; font-weight: 600; color: #18181B;")
        title_line.addWidget(title_lbl)

        badge = QLabel(badge_text)
        if is_direct:
            badge.setStyleSheet(
                "background-color: #FFF3E6; color: #D96B16; border-radius: 5px; "
                "padding: 2px 7px; font-size: 11px; font-weight: 600;"
            )
        else:
            badge.setStyleSheet(
                "background-color: #F1F1F4; color: #52525B; border-radius: 5px; "
                "padding: 2px 7px; font-size: 11px; font-weight: 500;"
            )
        title_line.addWidget(badge)
        title_line.addStretch()

        # Shorten home prefix nicely like ~\AppData\...
        display_path = path_text
        home_dir = os.path.expanduser("~")
        if display_path and display_path.lower().startswith(home_dir.lower()):
            display_path = "~" + display_path[len(home_dir):]
        if len(display_path) > 64:
            display_path = display_path[:26] + " ... " + display_path[-32:]

        path_lbl = QLabel(display_path)
        path_lbl.setToolTip(path_text)
        path_lbl.setStyleSheet("font-size: 12px; color: #8E8E96;")

        left_col.addLayout(title_line)
        left_col.addWidget(path_lbl)
        row.addLayout(left_col, 1)

        # Right mini proportion bar + size + inline Archive / Delete actions
        bar_color = "#F08328" if is_direct else "#F5C28B"
        mini_bar = MiniProgressBar(fill_color=bar_color, track_color="#EFEFF3", height=5)
        mini_bar.setFixedWidth(96)
        mini_bar.set_ratio(max(0.06, ratio))
        row.addWidget(mini_bar, 0, Qt.AlignVCenter)

        size_lbl = QLabel(_format_gb(size_bytes))
        size_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        size_lbl.setMinimumWidth(68)
        size_lbl.setStyleSheet("font-size: 13.5px; font-weight: 600; color: #18181B;")
        row.addWidget(size_lbl)

        self.btn_migrate = QPushButton("迁移")
        self.btn_migrate.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_migrate.setFixedSize(48, 26)
        self.btn_migrate.setToolTip(f"NTFS 无损迁移至目标盘并保留原位联接:\n{path_text}")
        self.btn_migrate.setStyleSheet(
            "QPushButton { background-color: #EFF6FF; color: #2563EB; border: 1px solid #BFDBFE; "
            "border-radius: 6px; font-size: 11.5px; font-weight: 600; padding: 0 6px; }"
            "QPushButton:hover { background-color: #DBEAFE; border-color: #93C5FD; }"
        )
        self.btn_migrate.clicked.connect(lambda _=False, p=path_text: self.migrate_clicked.emit(p))
        row.addWidget(self.btn_migrate, 0, Qt.AlignVCenter)

        self.btn_archive = QPushButton("归档")
        self.btn_archive.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_archive.setFixedSize(48, 26)
        self.btn_archive.setToolTip(f"安全归档并保留可回滚快照:\n{path_text}")
        self.btn_archive.setStyleSheet(
            "QPushButton { background-color: #ECFDF5; color: #15803D; border: 1px solid #BBF7D0; "
            "border-radius: 6px; font-size: 11.5px; font-weight: 600; padding: 0 6px; }"
            "QPushButton:hover { background-color: #DCFCE7; border-color: #86EFAC; }"
        )
        self.btn_archive.clicked.connect(lambda _=False, p=path_text: self.archive_clicked.emit(p))
        row.addWidget(self.btn_archive, 0, Qt.AlignVCenter)

        self.btn_delete = QPushButton("删除")
        self.btn_delete.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_delete.setFixedSize(48, 26)
        self.btn_delete.setToolTip(f"安全清理（默认移入回收站）:\n{path_text}")
        self.btn_delete.setStyleSheet(
            "QPushButton { background-color: #FEF2F2; color: #DC2626; border: 1px solid #FECACA; "
            "border-radius: 6px; font-size: 11.5px; font-weight: 600; padding: 0 6px; }"
            "QPushButton:hover { background-color: #FEE2E2; border-color: #FCA5A5; }"
        )
        self.btn_delete.clicked.connect(lambda _=False, p=path_text: self.delete_clicked.emit(p))
        row.addWidget(self.btn_delete, 0, Qt.AlignVCenter)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.item_clicked.emit(self._target_tab_idx)
        super().mouseReleaseEvent(event)


class TopReclaimableListCard(QWidget):
    """'上次扫描的大头' section header + white rounded list card."""

    open_review_requested = Signal(int)  # tab index
    migrate_item_requested = Signal(str) # item absolute path
    archive_item_requested = Signal(str) # item absolute path
    delete_item_requested = Signal(str)  # item absolute path

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 0)
        outer.setSpacing(10)

        # Header row
        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 2, 0)
        self.section_title = QLabel("上次扫描的大头")
        self.section_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #18181B;")

        self.hint_lbl = QLabel("点一项打开审查页，或直接点击右侧「迁移 / 归档 / 删除」快捷治理")
        self.hint_lbl.setStyleSheet("font-size: 12px; color: #8E8E96;")

        self.open_all_btn = QPushButton("全部明细 →")
        self.open_all_btn.setProperty("class", "GhostButton")
        self.open_all_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #D96B16; border: none; "
            "font-size: 12px; font-weight: 600; padding: 2px 6px; }"
            "QPushButton:hover { background: #FFF3E6; border-radius: 6px; }"
        )
        self.open_all_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.open_all_btn.clicked.connect(lambda: self.open_review_requested.emit(1))

        header.addWidget(self.section_title)
        header.addStretch()
        header.addWidget(self.hint_lbl)
        header.addWidget(self.open_all_btn)
        outer.addLayout(header)

        # White rounded card container
        self.card = QFrame()
        self.card.setObjectName("TopItemsCard")
        self.card.setStyleSheet("""
            QFrame#TopItemsCard {
                background-color: #FFFFFF;
                border: 1px solid #EAEAEF;
                border-radius: 14px;
            }
        """)
        self.card_layout = QVBoxLayout(self.card)
        self.card_layout.setContentsMargins(0, 4, 0, 4)
        self.card_layout.setSpacing(0)
        outer.addWidget(self.card)

        self.set_items([])

    def _clear_rows(self):
        while self.card_layout.count():
            child = self.card_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def set_items(self, items: List[Dict[str, Any]]):
        self._clear_rows()
        if not items:
            empty_wrap = QWidget()
            empty_layout = QVBoxLayout(empty_wrap)
            empty_layout.setContentsMargins(24, 28, 24, 28)
            empty_layout.setSpacing(6)
            t1 = QLabel("暂无扫描发现的大头项目")
            t1.setAlignment(Qt.AlignCenter)
            t1.setStyleSheet("font-size: 13.5px; font-weight: 600; color: #52525B;")
            t2 = QLabel("点击上方「扫描」开始分析磁盘空间，完成后将在此列出最值得关注的大体积与冗余项。")
            t2.setAlignment(Qt.AlignCenter)
            t2.setWordWrap(True)
            t2.setStyleSheet("font-size: 12px; color: #8E8E96;")
            empty_layout.addWidget(t1)
            empty_layout.addWidget(t2)
            self.card_layout.addWidget(empty_wrap)
            return

        display_items = items[:6]
        max_size = max((int(it.get("size", 0)) for it in display_items), default=1) or 1

        for idx, it in enumerate(display_items):
            size_b = int(it.get("size", 0))
            name = it.get("name") or os.path.basename(it.get("path", "")) or "未命名项"
            path_text = it.get("path", "")
            is_dup = bool(it.get("is_duplicate"))
            is_rec = bool(it.get("is_recommended"))
            is_direct = is_dup or is_rec or bool(it.get("_is_direct_clean"))

            if is_dup:
                badge = "可直接清理 · 重复副本"
                tab_idx = 2
            elif is_direct:
                badge = "可直接清理"
                tab_idx = 3
            else:
                badge = "需你决定"
                tab_idx = 4 if size_b >= 300 * 1024 * 1024 else 1

            row = TopItemRow(
                title=name,
                path_text=path_text,
                size_bytes=size_b,
                ratio=size_b / float(max_size),
                badge_text=badge,
                is_direct=is_direct,
                target_tab_idx=tab_idx,
                show_divider=(idx < len(display_items) - 1),
            )
            row.item_clicked.connect(self.open_review_requested.emit)
            row.migrate_clicked.connect(self.migrate_item_requested.emit)
            row.archive_clicked.connect(self.archive_item_requested.emit)
            row.delete_clicked.connect(self.delete_item_requested.emit)
            self.card_layout.addWidget(row)


class SidebarDiskFooter(QWidget):
    """Purrge-style bottom sidebar status pill + local disk summary bar."""

    tasks_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SidebarDiskFooter")
        self.setStyleSheet("QWidget#SidebarDiskFooter { background-color: transparent; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 14)
        layout.setSpacing(12)

        # Status pill (Task Manager shortcut)
        self.status_btn = QPushButton("●  任务管理器 · 空闲")
        self.status_btn.setObjectName("SidebarStatusPill")
        self.status_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.status_btn.clicked.connect(self.tasks_clicked.emit)
        layout.addWidget(self.status_btn)
        self.set_active_task_count(0)

        # Disk summary block
        disk_box = QVBoxLayout()
        disk_box.setContentsMargins(2, 0, 2, 0)
        disk_box.setSpacing(6)

        info_row = QHBoxLayout()
        info_row.setSpacing(4)
        self.drive_lbl = QLabel("本地磁盘 (C:)")
        self.drive_lbl.setStyleSheet("font-size: 12px; color: #52525B; font-weight: 500;")
        self.avail_lbl = QLabel("-- GB 可用")
        self.avail_lbl.setStyleSheet("font-size: 12px; color: #18181B; font-weight: 600;")
        info_row.addWidget(self.drive_lbl)
        info_row.addStretch()
        info_row.addWidget(self.avail_lbl)

        self.mini_bar = MiniProgressBar(fill_color="#B5B5BC", track_color="#DFDFE5", height=5)
        disk_box.addLayout(info_row)
        disk_box.addWidget(self.mini_bar)
        layout.addLayout(disk_box)

        self.refresh_disk_usage("C:\\")

    def refresh_disk_usage(self, drive_root: str = "C:\\", reclaimable_bytes: object = 0):
        drive_letter = (drive_root[:2] if len(drive_root) >= 2 else "C:").upper()
        self.drive_lbl.setText(f"本地磁盘 ({drive_letter})")
        try:
            usage = shutil.disk_usage(drive_root if os.path.exists(drive_root) else "C:\\")
            total = max(1, usage.total)
            used = max(0, usage.used)
            free = max(0, usage.free)
            clean_b = min(used, max(0, int(reclaimable_bytes or 0)))
            other_used = max(0, used - clean_b)
            self.avail_lbl.setText(f"{_format_gb(free)} 可用")
            self.mini_bar.set_ratio(other_used / float(total), clean_b / float(total))
        except Exception:
            self.avail_lbl.setText("-- GB 可用")
            self.mini_bar.set_ratio(0.0, 0.0)

    def set_active_task_count(self, count: int):
        if count > 0:
            self.status_btn.setText(f"●  后台任务运行中 ({count})")
            self.status_btn.setStyleSheet(
                "QPushButton#SidebarStatusPill { background-color: #ECFDF3; color: #15803D; "
                "border: 1px solid #BBF7D0; border-radius: 10px; padding: 8px 12px; "
                "text-align: left; font-size: 12px; font-weight: 600; }"
                "QPushButton#SidebarStatusPill:hover { background-color: #DCFCE7; }"
            )
        else:
            self.status_btn.setText("●  任务管理器 · 空闲")
            self.status_btn.setStyleSheet(
                "QPushButton#SidebarStatusPill { background-color: #E6E6EA; color: #6E6E77; "
                "border: none; border-radius: 10px; padding: 8px 12px; "
                "text-align: left; font-size: 12px; font-weight: 500; }"
                "QPushButton#SidebarStatusPill:hover { background-color: #DCDCE2; color: #18181B; }"
            )


def create_emblem_label(size: int = 40, with_shadow: bool = True) -> QLabel:
    """Create a crisp brand squircle emblem QLabel with optional soft shadow."""
    lbl = QLabel()
    lbl.setFixedSize(size, size)
    lbl.setPixmap(get_brand_emblem_pixmap(size))
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setStyleSheet("background: transparent;")
    if with_shadow:
        shadow = QGraphicsDropShadowEffect(lbl)
        shadow.setBlurRadius(16)
        shadow.setOffset(0, 3)
        shadow.setColor(QColor(240, 131, 40, 38))
        lbl.setGraphicsEffect(shadow)
    return lbl
