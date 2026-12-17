"""三档分层「清理审查」交互视图（首要清理 / 需你决定 / 不推荐清理，含删除解释、子筛选与白名单）。"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from app.ui.components.overview_widgets import (
    MiniProgressBar, SegmentedDiskBar, _LegendDot, _format_gb,
)


def _human_size(size_bytes: int) -> str:
    b = max(0, int(size_bytes or 0))
    if b >= 1024 ** 3:
        return f"{b / (1024 ** 3):.1f} GB"
    if b >= 1024 ** 2:
        return f"{b / (1024 ** 2):.0f} MB"
    if b >= 1024:
        return f"{b / 1024:.0f} KB"
    return f"{b} B"


def _shorten_path(path_text: str, max_len: int = 66) -> str:
    if not path_text or len(path_text) <= max_len:
        return path_text
    head = max_len // 2 - 2
    return f"{path_text[:head]} ... {path_text[-(max_len - head - 5):]}"


def _build_human_explanation(item: Dict[str, Any], tier: str) -> str:
    raw = str(item.get("reason") or item.get("rationale") or "").strip()
    if raw and raw not in ("独立资产项", "标准单项文件") and any(
        k in raw for k in ("缓存", "重建", "不受影响", "版本库", "保护", "白名单", "重复", "安装包", "闲置", "草稿", "正在运行", "确认", "临时", "转储", "副本", "AI")
    ):
        return raw
    cat = str(item.get("category") or "")
    is_coll = bool(item.get("is_directory_collective") or item.get("is_collective"))
    days = item.get("days_since_used")
    if tier == "keep":
        if item.get("protected"):
            return "属于系统核心或高敏个人保护目录（凭据/AI模型/剪辑工程/ProgramData），永久禁止自动清理"
        return "独立应用/活跃工程实体合集，删除可能导致软件无法启动或丢失数据" if is_coll else "受保护或近期活跃资产，为避免数据丢失不会自动清理"
    if tier == "primary":
        if item.get("is_duplicate_copy"):
            return f"哈希确认的完全重复副本（{item.get('duplicate_group_id', '同组')}），删除不会丢失原件数据"
        if item.get("regenerable") or "缓存" in cat or "Temp" in cat:
            return "可自动重建的应用或系统缓存，删除不会丢失用户数据与登录状态"
        return raw or "安全可释放的冗余/临时文件，清理后不影响正常使用"
    idle = f"（已 {days} 天未使用）" if (isinstance(days, int) and days >= 7) else ""
    if item.get("regenerable") or "依赖" in cat or "缓存" in cat:
        return f"重建代价较大的依赖或工具缓存{idle}，删除后下次使用需重新下载"
    return f"{'大体积文件夹/合集' if is_coll else '用户文件'}{idle}，请确认不再需要后再移至回收站或归档"


def _make_pill(text: str, bg: str, fg: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet(f"background-color: {bg}; color: {fg}; border-radius: 5px; padding: 1px 7px; font-size: 11px; font-weight: 600;")
    return lbl


class _OrangeCheckBox(QCheckBox):
    """自绘圆角暖橙勾选框（抗锯齿白色对勾 ✓）。"""

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 18)
        self.setChecked(checked)
        self.setCursor(QCursor(Qt.PointingHandCursor))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(1, 1, -1, -1)
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#F08328"))
            p.drawRoundedRect(rect, 5, 5)
            p.setPen(QPen(QColor("#FFFFFF"), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawLine(5, 9, 8, 12)
            p.drawLine(8, 12, 13, 6)
        else:
            p.setPen(QPen(QColor("#D4D4D8"), 1.5))
            p.setBrush(QColor("#FFFFFF"))
            p.drawRoundedRect(rect, 5, 5)
        p.end()


class _ReclaimPreviewCard(QFrame):
    """顶部「勾选后可腾出」动态空间预估卡。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ReclaimPreviewCard")
        self.setStyleSheet("QFrame#ReclaimPreviewCard { background-color: #FFFFFF; border: 1px solid #EAEAEF; border-radius: 14px; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.lbl_reclaim = QLabel("0 B")
        self.lbl_reclaim.setStyleSheet("font-size: 22px; font-weight: 700; color: #F08328;")
        lbl_suf = QLabel("勾选后可腾出")
        lbl_suf.setStyleSheet("font-size: 13px; color: #71717A; padding-top: 4px;")
        top.addWidget(self.lbl_reclaim)
        top.addWidget(lbl_suf)
        top.addStretch()

        self.threshold_dot = _LegendDot("#1E9E5A", 8)
        self.threshold_lbl = QLabel("高于提醒线 20 GB")
        self.threshold_lbl.setStyleSheet("font-size: 12px; color: #52525B; font-weight: 500;")
        top.addWidget(self.threshold_dot, 0, Qt.AlignVCenter)
        top.addWidget(self.threshold_lbl, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.disk_bar = SegmentedDiskBar()
        layout.addWidget(self.disk_bar)

        legend = QHBoxLayout()
        legend.setSpacing(18)
        self.lbl_leg_reclaim = self._add_legend(legend, "#F08328", "勾选后腾出", "0 B")
        self.lbl_leg_other = self._add_legend(legend, "#B5B5BC", "其他已用", "-- GB")
        self.lbl_leg_free = self._add_legend(legend, "#DCDCE2", "可用", "-- GB")
        legend.addStretch()
        layout.addLayout(legend)

    @staticmethod
    def _add_legend(row: QHBoxLayout, color: str, title: str, val: str) -> QLabel:
        box = QHBoxLayout()
        box.setSpacing(6)
        box.addWidget(_LegendDot(color, 8), 0, Qt.AlignVCenter)
        t_lbl, v_lbl = QLabel(title), QLabel(val)
        t_lbl.setStyleSheet("font-size: 12px; color: #71717A;")
        v_lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #18181B;")
        box.addWidget(t_lbl)
        box.addWidget(v_lbl)
        row.addLayout(box)
        return v_lbl

    def update_preview(self, drive_root: str, selected_bytes: int, threshold_gb: float = 20.0):
        sel_b = max(0, int(selected_bytes or 0))
        self.lbl_reclaim.setText(_human_size(sel_b))
        self.lbl_leg_reclaim.setText(_human_size(sel_b))
        try:
            usage = shutil.disk_usage(drive_root if (drive_root and os.path.exists(drive_root)) else "C:\\")
            total, free, used = max(1, usage.total), usage.free, max(0, usage.used)
            sel_c = min(used, sel_b)
            other, after_free = max(0, used - sel_c), free + sel_c
            self.disk_bar.set_segments(total, other, 0, sel_c, threshold_gb)
            self.lbl_leg_other.setText(_format_gb(other))
            self.lbl_leg_free.setText(f"{_format_gb(free)} → 清理后 {_format_gb(after_free)}" if sel_c > 0 else _format_gb(free))
            ok = (after_free / (1024 ** 3)) >= threshold_gb
            self.threshold_dot.set_color("#1E9E5A" if ok else "#DC2626")
            self.threshold_lbl.setText(f"{'高于' if ok else '低于'}提醒线 {int(threshold_gb)} GB")
            self.threshold_lbl.setStyleSheet(f"font-size: 12px; color: {'#52525B' if ok else '#DC2626'}; font-weight: {500 if ok else 600};")
        except Exception:
            self.lbl_leg_other.setText("-- GB")
            self.lbl_leg_free.setText("-- GB")


class _ReviewItemRow(QFrame):
    """单条清理审查项（勾选框 + 图标 + 名称/徽章 + 删除解释 + 路径/快捷操作 + 占比条/大小）。"""

    toggled = Signal(str, bool)
    open_folder_clicked = Signal(str)
    whitelist_clicked = Signal(str)

    def __init__(self, item: Dict[str, Any], tier: str, checked: bool, ratio: float, show_divider: bool = True, parent=None):
        super().__init__(parent)
        self.item, self.item_path, self.tier = item, str(item.get("path") or ""), tier
        self.setObjectName("ReviewItemRow")
        b_css = "border-bottom: 1px solid #F1F1F5;" if show_divider else "border-bottom: none;"
        self.setStyleSheet(f"QFrame#ReviewItemRow {{ background-color: transparent; {b_css} }} QFrame#ReviewItemRow:hover {{ background-color: #FAFAFC; }}")

        row = QHBoxLayout(self)
        row.setContentsMargins(16, 12, 18, 12)
        row.setSpacing(12)

        self.checkbox: Optional[QCheckBox] = None
        if tier != "keep":
            self.checkbox = _OrangeCheckBox(checked=checked)
            self.checkbox.toggled.connect(lambda st, p=self.item_path: self.toggled.emit(p, st))
            row.addWidget(self.checkbox, 0, Qt.AlignVCenter)
        else:
            lock_lbl = QLabel("🔒")
            lock_lbl.setFixedWidth(20)
            lock_lbl.setAlignment(Qt.AlignCenter)
            lock_lbl.setStyleSheet("font-size: 13px; color: #9CA3AF;")
            row.addWidget(lock_lbl, 0, Qt.AlignVCenter)

        is_coll = bool(item.get("is_directory_collective") or item.get("is_collective"))
        ext = str(item.get("ext") or "").lower()
        glyph = "🛡️" if tier == "keep" else ("🎬" if ext in {".mp4", ".mkv", ".avi", ".mov", ".flv", ".webm"} else ("📦" if (is_coll or item.get("regenerable")) else "📄"))
        icon_box = QLabel(glyph)
        icon_box.setFixedSize(32, 32)
        icon_box.setAlignment(Qt.AlignCenter)
        icon_box.setStyleSheet("background-color: #F4F4F6; border-radius: 8px; font-size: 15px;")
        row.addWidget(icon_box, 0, Qt.AlignVCenter)

        center = QVBoxLayout()
        center.setSpacing(3)

        line1 = QHBoxLayout()
        line1.setSpacing(7)
        lbl_title = QLabel(str(item.get("display_title") or item.get("name") or os.path.basename(self.item_path) or "未命名项"))
        lbl_title.setStyleSheet("font-size: 13.5px; font-weight: 600; color: #18181B;")
        line1.addWidget(lbl_title)

        cat = str(item.get("category") or "")
        if tier == "primary" and (item.get("regenerable") or "缓存" in cat or "Temp" in cat):
            line1.addWidget(_make_pill("可重建", "#DCFCE7", "#15803D"))
        elif tier == "primary" and item.get("is_duplicate_copy"):
            line1.addWidget(_make_pill("重复副本", "#FFF3E6", "#D96B16"))
        days = item.get("days_since_used")
        if isinstance(days, int) and days >= 1 and tier != "primary":
            line1.addWidget(_make_pill(f"{days} 天未使用", "#F4F4F6", "#52525B"))
        if tier == "optional":
            line1.addWidget(_make_pill("移到回收站", "#F4F4F6", "#52525B"))
        if item.get("running_apps"):
            line1.addWidget(_make_pill(f"运行中: {item['running_apps'][0]}", "#FEF3C7", "#B45309"))
        if tier == "keep":
            k_tag = "白名单" if item.get("_whitelisted") else ("受保护" if item.get("protected") else "建议保留")
            line1.addWidget(_make_pill(k_tag, "#F1F5F9", "#475569"))
        line1.addStretch()
        center.addLayout(line1)

        self.lbl_explanation = QLabel(_build_human_explanation(item, tier))
        self.lbl_explanation.setWordWrap(True)
        self.lbl_explanation.setStyleSheet("font-size: 12.2px; color: #52525B;")
        center.addWidget(self.lbl_explanation)

        line3 = QHBoxLayout()
        line3.setSpacing(10)
        lbl_path = QLabel(_shorten_path(self.item_path, 66))
        lbl_path.setToolTip(self.item_path)
        lbl_path.setStyleSheet("font-size: 11.2px; color: #9CA3AF; font-family: Consolas, 'Microsoft YaHei UI', monospace;")
        line3.addWidget(lbl_path)

        for btn_txt, hover_c, sig in (
            ("打开文件夹", "#D96B16", self.open_folder_clicked),
            *([] if tier == "keep" else [("加入白名单", "#15803D", self.whitelist_clicked)]),
        ):
            btn = QPushButton(btn_txt)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setStyleSheet(
                f"QPushButton {{ background: transparent; color: #71717A; border: none; font-size: 11.2px; padding: 0 2px; }}"
                f"QPushButton:hover {{ color: {hover_c}; text-decoration: underline; }}"
            )
            btn.clicked.connect(lambda _=False, p=self.item_path, s=sig: s.emit(p))
            line3.addWidget(btn)
        line3.addStretch()
        center.addLayout(line3)
        row.addLayout(center, 1)

        bar_c = "#F08328" if tier == "primary" else ("#F5B77B" if tier == "optional" else "#CBD5E1")
        mini_bar = MiniProgressBar(fill_color=bar_c, track_color="#EFEFF3", height=5)
        mini_bar.setFixedWidth(98)
        mini_bar.set_ratio(max(0.04, ratio))
        row.addWidget(mini_bar, 0, Qt.AlignVCenter)

        lbl_size = QLabel(_human_size(int(item.get("size", 0))))
        lbl_size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lbl_size.setMinimumWidth(68)
        lbl_size.setStyleSheet("font-size: 13.5px; font-weight: 600; color: #18181B;")
        row.addWidget(lbl_size)

    def set_checked_silently(self, checked: bool):
        if self.checkbox is not None:
            self.checkbox.blockSignals(True)
            self.checkbox.setChecked(checked)
            self.checkbox.blockSignals(False)


class _TierSectionWidget(QWidget):
    """三档中的单个可折叠分组块。"""

    item_toggled = Signal(str, bool)
    bulk_toggle_requested = Signal(str, bool)
    open_folder_requested = Signal(str)
    whitelist_requested = Signal(str)

    def __init__(self, tier: str, title: str, description: str, dot_color: str, enable_subfilter: bool = False, collapsed_by_default: bool = False, parent=None):
        super().__init__(parent)
        self.tier, self._collapsed = tier, collapsed_by_default
        self._all_items: List[Dict[str, Any]] = []
        self._subfilter, self._display_limit = "all", 60
        self._rows: Dict[str, _ReviewItemRow] = {}
        self._checked_ref: Set[str] = set()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 4)
        outer.setSpacing(8)

        hdr_w = QWidget()
        hdr = QHBoxLayout(hdr_w)
        hdr.setContentsMargins(4, 2, 4, 2)
        hdr.setSpacing(8)

        self.btn_toggle_collapse = QPushButton("›" if self._collapsed else "⌄")
        self.btn_toggle_collapse.setFixedSize(20, 20)
        self.btn_toggle_collapse.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_toggle_collapse.setStyleSheet("QPushButton { background: transparent; border: none; color: #71717A; font-size: 14px; font-weight: 700; } QPushButton:hover { color: #18181B; }")
        self.btn_toggle_collapse.clicked.connect(lambda: self.set_collapsed(not self._collapsed))
        hdr.addWidget(self.btn_toggle_collapse)
        hdr.addWidget(_LegendDot(dot_color, 8), 0, Qt.AlignVCenter)

        self.lbl_title, self.lbl_count, self.lbl_desc = QLabel(title), QLabel("0 项"), QLabel(description)
        self.lbl_title.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #18181B;")
        self.lbl_count.setStyleSheet("font-size: 12px; color: #8E8E96; font-weight: 600;")
        self.lbl_desc.setStyleSheet("font-size: 12px; color: #8E8E96;")
        for w in (self.lbl_title, self.lbl_count, self.lbl_desc):
            hdr.addWidget(w)
        hdr.addStretch()

        self.btn_bulk_select: Optional[QPushButton] = None
        if tier != "keep":
            self.btn_bulk_select = QPushButton("全选")
            self.btn_bulk_select.setCursor(QCursor(Qt.PointingHandCursor))
            self.btn_bulk_select.setStyleSheet("QPushButton { background: transparent; border: none; color: #D96B16; font-size: 12px; font-weight: 600; padding: 2px 6px; } QPushButton:hover { background: #FFF3E6; border-radius: 5px; }")
            self.btn_bulk_select.clicked.connect(lambda: self.bulk_toggle_requested.emit(self.tier, self.btn_bulk_select.text() == "全选"))
            hdr.addWidget(self.btn_bulk_select)

        self.lbl_total_size = QLabel("0 B")
        self.lbl_total_size.setStyleSheet("font-size: 13px; font-weight: 700; color: #18181B;")
        hdr.addWidget(self.lbl_total_size)
        outer.addWidget(hdr_w)

        self.body_card = QFrame()
        self.body_card.setObjectName(f"TierCard_{tier}")
        self.body_card.setStyleSheet(f"QFrame#TierCard_{tier} {{ background-color: #FFFFFF; border: 1px solid #EAEAEF; border-radius: 14px; }}")
        self.body_layout = QVBoxLayout(self.body_card)
        self.body_layout.setContentsMargins(0, 6, 0, 6)
        self.body_layout.setSpacing(0)

        self._subfilter_btns: Dict[str, QPushButton] = {}
        if enable_subfilter:
            sf_wrap = QWidget()
            sf_row = QHBoxLayout(sf_wrap)
            sf_row.setContentsMargins(16, 6, 16, 8)
            pill_box = QFrame()
            pill_box.setStyleSheet("background-color: #F4F4F6; border-radius: 8px; padding: 2px;")
            pb = QHBoxLayout(pill_box)
            pb.setContentsMargins(3, 3, 3, 3)
            pb.setSpacing(2)
            for key, label in (("all", "全部"), ("cache", "缓存"), ("large", "大文件")):
                b = QPushButton(label)
                b.setCursor(QCursor(Qt.PointingHandCursor))
                b.setFixedHeight(24)
                b.clicked.connect(lambda _=False, k=key: self.set_subfilter(k))
                self._subfilter_btns[key] = b
                pb.addWidget(b)
            sf_row.addWidget(pill_box)
            sf_row.addStretch()
            self.body_layout.addWidget(sf_wrap)
            self._refresh_subfilter_styles()

        self.rows_container = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(0)
        self.body_layout.addWidget(self.rows_container)

        self.btn_load_more = QPushButton("")
        self.btn_load_more.setVisible(False)
        self.btn_load_more.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_load_more.setStyleSheet("QPushButton { background: transparent; color: #D96B16; border: none; padding: 10px; font-size: 12px; font-weight: 600; } QPushButton:hover { background: #FFF7ED; }")
        self.btn_load_more.clicked.connect(lambda: (setattr(self, "_display_limit", self._display_limit + 60), self._rebuild_rows()))
        self.body_layout.addWidget(self.btn_load_more)

        self.body_card.setVisible(not self._collapsed)
        outer.addWidget(self.body_card)

    def _refresh_subfilter_styles(self):
        for k, btn in self._subfilter_btns.items():
            btn.setStyleSheet(
                "QPushButton { background-color: #FFFFFF; color: #18181B; border: 1px solid #E4E4E8; border-radius: 6px; padding: 2px 12px; font-size: 12px; font-weight: 600; }"
                if k == self._subfilter else
                "QPushButton { background-color: transparent; color: #71717A; border: none; border-radius: 6px; padding: 2px 12px; font-size: 12px; font-weight: 500; } QPushButton:hover { color: #18181B; }"
            )

    def set_subfilter(self, key: str):
        if key in ("all", "cache", "large"):
            self._subfilter, self._display_limit = key, 60
            self._refresh_subfilter_styles()
            self._rebuild_rows()

    def set_collapsed(self, collapsed: bool):
        self._collapsed = collapsed
        self.btn_toggle_collapse.setText("›" if collapsed else "⌄")
        self.body_card.setVisible(not collapsed)

    def set_items(self, items: List[Dict[str, Any]], checked_paths: Set[str]):
        self._all_items, self._checked_ref, self._display_limit = items, checked_paths, 60
        self.lbl_count.setText(f"{len(items)} 项")
        self.lbl_total_size.setText(_human_size(sum(int(it.get("size", 0)) for it in items)))
        self._update_bulk_label()
        self._rebuild_rows()

    def update_checked_visuals(self, checked_paths: Set[str]):
        self._checked_ref = checked_paths
        for p, rw in self._rows.items():
            rw.set_checked_silently(p in checked_paths)
        self._update_bulk_label()

    def _update_bulk_label(self):
        if self.btn_bulk_select is None:
            return
        self.btn_bulk_select.setVisible(bool(self._all_items))
        if self._all_items:
            self.btn_bulk_select.setText("全不选" if all(it.get("path", "") in self._checked_ref for it in self._all_items) else "全选")

    def _rebuild_rows(self):
        while self.rows_layout.count():
            w = self.rows_layout.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._rows.clear()

        filtered = self._all_items if self._subfilter == "all" else [
            it for it in self._all_items if (it.get("_subkind") == "cache") == (self._subfilter == "cache")
        ]
        if not filtered:
            lbl = QLabel("当前分组暂无条目")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("color: #9CA3AF; font-size: 12px; padding: 18px;")
            self.rows_layout.addWidget(lbl)
            self.btn_load_more.setVisible(False)
            return

        shown = filtered[: self._display_limit]
        max_sz = max((int(it.get("size", 0)) for it in shown), default=1) or 1
        for idx, it in enumerate(shown):
            p = str(it.get("path") or "")
            rw = _ReviewItemRow(it, self.tier, p in self._checked_ref, int(it.get("size", 0)) / float(max_sz), idx < len(shown) - 1)
            rw.toggled.connect(self.item_toggled.emit)
            rw.open_folder_clicked.connect(self.open_folder_requested.emit)
            rw.whitelist_clicked.connect(self.whitelist_requested.emit)
            self._rows[p] = rw
            self.rows_layout.addWidget(rw)

        rem = len(filtered) - len(shown)
        self.btn_load_more.setText(f"展开更多（还有 {rem} 项）")
        self.btn_load_more.setVisible(rem > 0)


class CleanupReviewWidget(QWidget):
    """三档分层清理审查工作台（首要清理 / 需你决定 / 不推荐清理）。"""

    selection_changed_signal = Signal(object, object)
    whitelist_added_signal = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drive_root = "C:\\"
        self._tier_items: Dict[str, List[Dict[str, Any]]] = {"primary": [], "optional": [], "keep": []}
        self._path_to_item: Dict[str, Dict[str, Any]] = {}
        self.checked_paths: Set[str] = set()
        self.checked_bytes = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        self.content_layout = QVBoxLayout(container)
        self.content_layout.setContentsMargins(8, 8, 12, 16)
        self.content_layout.setSpacing(14)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        self.lbl_meta = QLabel("等待扫描结果…")
        self.lbl_meta.setStyleSheet("font-size: 12px; color: #71717A;")
        self.lbl_judge_badge = _make_pill("按规则判断", "#F1F1F4", "#52525B")
        meta_row.addWidget(self.lbl_meta)
        meta_row.addWidget(self.lbl_judge_badge)
        meta_row.addStretch()
        self.content_layout.addLayout(meta_row)

        self.preview_card = _ReclaimPreviewCard()
        self.content_layout.addWidget(self.preview_card)

        self.sec_primary = _TierSectionWidget("primary", "首要清理", "可以自动重建的缓存或重复副本，删除不会丢数据，已默认勾选", "#F08328")
        self.sec_optional = _TierSectionWidget("optional", "需你决定", "你的文件或重建代价较大的内容，只处理你勾选的", "#F5B77B", enable_subfilter=True)
        self.sec_keep = _TierSectionWidget("keep", "不推荐清理", "受保护、在你的白名单里、版本库或删除会丢数据的内容", "#A1A1AA", collapsed_by_default=True)

        for sec in (self.sec_primary, self.sec_optional, self.sec_keep):
            sec.item_toggled.connect(self._on_item_toggled)
            sec.bulk_toggle_requested.connect(self._on_bulk_toggle)
            sec.open_folder_requested.connect(self._open_in_explorer)
            sec.whitelist_requested.connect(self._on_whitelist_requested)
            self.content_layout.addWidget(sec)

        self.content_layout.addStretch()
        self.scroll.setWidget(container)
        root.addWidget(self.scroll)

    def populate_from_scan_result(self, result: Dict[str, Any], drive_root: str = "C:\\", judged_by: str = "BFS AI + 离线规则"):
        self._drive_root = drive_root or "C:\\"
        buckets: Dict[str, List[Dict[str, Any]]] = {"primary": [], "optional": [], "keep": []}
        seen: Set[str] = set()

        def _add(it: Dict[str, Any], force_tier: Optional[str] = None):
            p = str(it.get("path") or "").strip()
            if not p:
                return
            nk = os.path.normcase(os.path.normpath(p))
            if nk in seen:
                return
            seen.add(nk)
            entry = dict(it)
            cat, tag = str(entry.get("category") or ""), str(entry.get("tag") or "")
            entry["_subkind"] = "cache" if (entry.get("regenerable") or any(k in cat or k in tag for k in ("缓存", "依赖", "Temp"))) else "large"
            tier = force_tier or (
                "keep" if (entry.get("protected") or entry.get("governance_tier") == "keep")
                else ("primary" if (entry.get("governance_tier") == "primary" or entry.get("is_recommended") or entry.get("is_duplicate_copy")) else "optional")
            )
            buckets[tier].append(entry)

        for rf in sorted(result.get("redundant_files", []) or [], key=lambda x: int(x.get("size", 0)), reverse=True):
            _add(rf)
        for tf in sorted(result.get("top_100_files", []) or [], key=lambda x: int(x.get("size", 0)), reverse=True):
            _add(tf, "keep" if (tf.get("protected") or tf.get("governance_tier") == "keep") else "optional")
        for af in sorted(result.get("all_scanned_files", []) or [], key=lambda x: int(x.get("size", 0)), reverse=True):
            if len(buckets["keep"]) >= 60:
                break
            if af.get("protected") or af.get("governance_tier") == "keep":
                _add(af, "keep")

        for lst in buckets.values():
            lst.sort(key=lambda x: int(x.get("size", 0)), reverse=True)
        self._tier_items = buckets
        self._path_to_item = {str(it["path"]): it for lst in buckets.values() for it in lst if it.get("path")}
        self.checked_paths = {str(it["path"]) for it in buckets["primary"] if it.get("path")}

        tot = sum(len(v) for v in buckets.values())
        self.lbl_meta.setText(f"{result.get('timestamp') or '刚刚'} 扫描 · 审查 {tot:,} 项（首要 {len(buckets['primary'])} / 需决定 {len(buckets['optional'])} / 不推荐 {len(buckets['keep'])}）")
        self.lbl_judge_badge.setText(judged_by)
        self._refresh_all_sections()
        self.sec_keep.set_collapsed(True)

    def _refresh_all_sections(self):
        self.sec_primary.set_items(self._tier_items["primary"], self.checked_paths)
        self.sec_optional.set_items(self._tier_items["optional"], self.checked_paths)
        self.sec_keep.set_items(self._tier_items["keep"], self.checked_paths)
        self._sync_selection_ui(update_rows=False)

    def _sync_selection_ui(self, update_rows: bool = True):
        self.checked_bytes = sum(int(self._path_to_item[p].get("size", 0)) for p in self.checked_paths if p in self._path_to_item)
        if update_rows:
            self.sec_primary.update_checked_visuals(self.checked_paths)
            self.sec_optional.update_checked_visuals(self.checked_paths)
        self.preview_card.update_preview(self._drive_root, self.checked_bytes)
        self.selection_changed_signal.emit(len(self.checked_paths), self.checked_bytes)

    def _on_item_toggled(self, path: str, checked: bool):
        (self.checked_paths.add if checked else self.checked_paths.discard)(path)
        self._sync_selection_ui()

    def _on_bulk_toggle(self, tier: str, select_all: bool):
        for it in self._tier_items.get(tier, []):
            if it.get("path"):
                (self.checked_paths.add if select_all else self.checked_paths.discard)(str(it["path"]))
        self._sync_selection_ui()

    def _on_whitelist_requested(self, path: str):
        if not path:
            return
        self.checked_paths.discard(path)
        moved = None
        for tier in ("primary", "optional"):
            kept = []
            for it in self._tier_items[tier]:
                if it.get("path") == path:
                    moved = dict(it)
                else:
                    kept.append(it)
            self._tier_items[tier] = kept
        if moved is not None:
            moved.update({"protected": True, "_whitelisted": True, "governance_tier": "keep", "reason": "已加入用户保护白名单，今后扫描与清理都将永久跳过"})
            self._tier_items["keep"].insert(0, moved)
            self._path_to_item[path] = moved
        self._refresh_all_sections()
        self.whitelist_added_signal.emit(path)

    @staticmethod
    def _open_in_explorer(path: str):
        norm = os.path.normpath(path)
        if os.path.exists(norm):
            try:
                subprocess.Popen(["explorer.exe", norm] if os.path.isdir(norm) else ["explorer.exe", "/select,", norm])
            except Exception:
                pass

    def get_checked_paths(self) -> List[str]:
        return list(self.checked_paths)

    def select_all(self, checked: bool = True):
        self.checked_paths = {str(it["path"]) for t in ("primary", "optional") for it in self._tier_items[t] if it.get("path")} if checked else set()
        self._sync_selection_ui()

    def invert_selection(self):
        selectable = {str(it["path"]) for t in ("primary", "optional") for it in self._tier_items[t] if it.get("path")}
        self.checked_paths = selectable - self.checked_paths
        self._sync_selection_ui()

    def select_recommended_only(self) -> int:
        self.checked_paths = {str(it["path"]) for it in self._tier_items["primary"] if it.get("path")}
        self._sync_selection_ui()
        return len(self.checked_paths)

    def remove_paths(self, paths_to_remove: List[str]):
        rm = {os.path.normcase(os.path.normpath(p)) for p in paths_to_remove}
        for t in ("primary", "optional", "keep"):
            self._tier_items[t] = [it for it in self._tier_items[t] if os.path.normcase(os.path.normpath(str(it.get("path") or ""))) not in rm]
        self.checked_paths = {p for p in self.checked_paths if os.path.normcase(os.path.normpath(p)) not in rm}
        self._refresh_all_sections()
