"""快速整理子页面：预置高频目录快捷卡片、统一 BFS 逐层 AI 协同扫描、异步进度条与预览确认。"""

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

from app.automation.models import QuickPreset
from app.automation.plan_resolver import AutomationPlanResolver
from app.automation.quick_organizer import QuickOrganizeManager
from app.core.task_manager import TaskStatus, TaskType, global_task_manager
from app.core.unified_scanner import UnifiedScanner
from app.ui.components.organize_dialog import OrganizePreviewDialog
from app.utils.file_helper import format_size


def _run_quick_pipeline(
    target_dir: str, title: str, dest_root: str,
    on_progress: Callable[[int, str, str], None],
    on_log: Optional[Callable[[str, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Tuple[Optional[Any], int]:
    """统一快速整理核心管道（供后台异步 Worker 与同步回归调用共用）。"""
    on_progress(5, f"正在对 [{title}] 启动 BFS 逐层 AI 协同扫描...", target_dir)
    assets = UnifiedScanner.scan_directory_ai_bfs(
        root_paths=[target_dir], prune_collectives=True, skip_system_protected=True,
        max_depth=4, ai_max_depth=4,
        progress_callback=lambda _p, cf, cb: on_progress(-1, "", f"已扫 {cf:,} 个文件 ({format_size(cb)})"),
        phase_progress_callback=lambda pct, txt: on_progress(max(5, min(72, int(round(5 + (float(pct) / 43.0) * 67)))), f"[{title}] {txt}", ""),
        log_callback=on_log, cancel_check=cancel_check,
    )
    if cancel_check and not cancel_check():
        return None, 0

    scanned_files = [
        {
            "path": a.path, "name": a.name, "size": a.size, "mtime": a.mtime, "ext": a.ext,
            "category": a.category, "is_directory_collective": a.is_collective,
            "collective_info": a.collective_info, "umbrella_anchor": a.umbrella_anchor,
            "target_subpath": a.target_subpath, "tag": a.tag, "reason": a.reason, "metadata": a.metadata,
        }
        for a in assets
    ]
    if not scanned_files:
        on_progress(100, f"[{title}] 扫描完成：未发现待整理文件", "0 项资产")
        return None, 0

    on_progress(78, f"[{title}] 扫描提炼 {len(scanned_files)} 项资产，正在生成 AI 整理规划方案...", f"共 {len(scanned_files)} 项")
    if on_log:
        on_log(f"快速整理 [{title}] 扫描完成 ({len(scanned_files)} 项)，正在构建预览归档提案...", "info")

    plan = AutomationPlanResolver.resolve_quick_organize_plan(
        title=title, target_dir=target_dir, dest_root=dest_root,
        scanned_files=scanned_files, organize_mode="comprehensive",
    )
    if cancel_check and not cancel_check():
        return None, 0

    on_progress(100, f"[{title}] 分析完成，已生成 {len(plan.proposed_groups)} 组整理提案", f"{len(plan.proposed_groups)} 组就绪")
    if on_log:
        on_log(f"快速整理 [{title}] 提案生成完毕：共 {len(plan.proposed_groups)} 组待人工复核", "success")
    return plan, len(scanned_files)


class _QuickOrganizeWorker(QThread):
    progress_changed = Signal(int, str, str)
    log_emitted = Signal(str, str)
    finished_plan = Signal(str, str, object, int)
    failed = Signal(str)

    def __init__(self, target_dir: str, title: str, dest_root: str = "D:/归档备份", parent=None):
        super().__init__(parent)
        self.target_dir, self.title, self.dest_root = target_dir, title, dest_root
        self._running = True

    def cancel(self):
        self._running = False

    def run(self):
        try:
            plan, count = _run_quick_pipeline(
                self.target_dir, self.title, self.dest_root,
                on_progress=lambda p, s, d: self.progress_changed.emit(p, s, d) if self._running else None,
                on_log=lambda m, l: self.log_emitted.emit(m, l),
                cancel_check=lambda: self._running,
            )
            if self._running:
                self.finished_plan.emit(self.title, self.dest_root, plan, count)
        except Exception as e:
            self.failed.emit(str(e))


class QuickOrganizePage(QWidget):
    """快速整理视图"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.presets = QuickOrganizeManager.get_default_presets()
        self._run_buttons: List[QPushButton] = []
        self._worker: Optional[_QuickOrganizeWorker] = None
        self._active_task_id: Optional[str] = None
        self.init_ui()

    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(14)

        hdr = QHBoxLayout()
        top_box = QVBoxLayout()
        lbl_title = QLabel("⚡ 快速整理入口 (Quick Organize)")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: bold; color: #D96B16;")
        lbl_desc = QLabel("针对高频杂乱系统目录提供一键分析与整理入口；统一调用 BFS 逐层 AI 协同合集裁决并展示预览确认")
        lbl_desc.setStyleSheet("color: #71717A; font-size: 12px;")
        top_box.addWidget(lbl_title)
        top_box.addWidget(lbl_desc)
        hdr.addLayout(top_box)
        hdr.addStretch()

        btn_routing = QPushButton("🌐 拓扑路由知识库")
        btn_routing.setStyleSheet(
            "QPushButton { background-color: #FFFFFF; color: #18181B; border: 1px solid #EAEAEF; border-radius: 6px; padding: 6px 14px; font-size: 12px; font-weight: 500; }"
            "QPushButton:hover { background-color: #FFF3E6; border-color: #F08328; }"
        )
        btn_routing.clicked.connect(self._open_routing_viewer)
        hdr.addWidget(btn_routing)
        main_layout.addLayout(hdr)

        grid = QGridLayout()
        grid.setSpacing(16)
        for i, preset in enumerate(self.presets):
            grid.addWidget(self._create_preset_card(preset), i // 2, i % 2)
        main_layout.addLayout(grid)
        main_layout.addStretch()

        # 执行进度条区域（预设卡片下方、安全提示条上方）
        self.progress_panel = QFrame()
        self.progress_panel.setObjectName("QuickOrganizeProgressPanel")
        self.progress_panel.setStyleSheet("QFrame#QuickOrganizeProgressPanel { background-color: #FFFFFF; border: 1px solid #EAEAEF; border-radius: 10px; }")
        prog_layout = QVBoxLayout(self.progress_panel)
        prog_layout.setContentsMargins(14, 10, 14, 10)
        prog_layout.setSpacing(6)

        prog_top = QHBoxLayout()
        prog_top.setSpacing(8)
        self.lbl_exec_status = QLabel("就绪 · 点击上方任意快捷卡片启动 BFS 逐层 AI 协同分析")
        self.lbl_exec_status.setStyleSheet("color: #3F3F46; font-size: 12px; font-weight: 600; border: none;")
        self.lbl_exec_detail = QLabel("0%")
        self.lbl_exec_detail.setStyleSheet("color: #D96B16; font-size: 12px; font-weight: 700; border: none;")
        self.btn_cancel_quick = QPushButton("取消")
        self.btn_cancel_quick.setFixedHeight(24)
        self.btn_cancel_quick.setVisible(False)
        self.btn_cancel_quick.setStyleSheet(
            "QPushButton { background-color: #FEF2F2; color: #DC2626; border: 1px solid #FECACA; border-radius: 6px; padding: 2px 10px; font-size: 11.5px; font-weight: 600; }"
            "QPushButton:hover { background-color: #FEE2E2; }"
        )
        self.btn_cancel_quick.clicked.connect(self._cancel_quick_organize)
        prog_top.addWidget(self.lbl_exec_status, 1)
        prog_top.addWidget(self.lbl_exec_detail)
        prog_top.addWidget(self.btn_cancel_quick)
        prog_layout.addLayout(prog_top)

        self.exec_progress_bar = QProgressBar()
        self.exec_progress_bar.setRange(0, 100)
        self.exec_progress_bar.setValue(0)
        self.exec_progress_bar.setTextVisible(False)
        self.exec_progress_bar.setFixedHeight(10)
        self.exec_progress_bar.setStyleSheet(
            "QProgressBar { background-color: #F4F4F6; border: none; border-radius: 5px; }"
            "QProgressBar::chunk { background-color: #F08328; border-radius: 5px; }"
        )
        prog_layout.addWidget(self.exec_progress_bar)
        main_layout.addWidget(self.progress_panel)

        tip = QLabel("🛡️ 快速整理安全规约：一键操作只负责「一键扫描并打开规划预览」，必须经由您的复核与勾选确认后才会落盘执行。")
        tip.setStyleSheet("color: #D96B16; font-size: 12px; background: #FAFAFC; padding: 10px; border-radius: 6px; border: 1px solid #EAEAEF;")
        main_layout.addWidget(tip)

    def _create_preset_card(self, preset: QuickPreset) -> QFrame:
        frame = QFrame()
        frame.setStyleSheet("QFrame { background: #FFFFFF; border: 1px solid #EAEAEF; border-radius: 8px; padding: 14px; } QFrame:hover { border-color: #F08328; }")
        layout = QVBoxLayout(frame)
        layout.setSpacing(10)

        h = QHBoxLayout()
        lbl_icon = QLabel(preset.icon)
        lbl_icon.setStyleSheet("font-size: 24px;")
        lbl_name = QLabel(preset.name)
        lbl_name.setStyleSheet("font-size: 15px; font-weight: bold; color: #18181B;")
        h.addWidget(lbl_icon)
        h.addWidget(lbl_name)
        h.addStretch()
        layout.addLayout(h)

        lbl_desc = QLabel(preset.description)
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("color: #71717A; font-size: 12px; line-height: 140%;")
        layout.addWidget(lbl_desc)

        path_row = QHBoxLayout()
        path_input = QLineEdit(preset.path)
        path_input.setStyleSheet("background: #FAFAFC; color: #52525B; border: 1px solid #EAEAEF; border-radius: 3px; padding: 4px;")
        btn_browse = QPushButton("更改...")
        btn_browse.setStyleSheet("padding: 4px 8px;")
        btn_browse.clicked.connect(lambda _, inp=path_input: self._browse_dir(inp))
        path_row.addWidget(path_input, 1)
        path_row.addWidget(btn_browse)
        layout.addLayout(path_row)
        layout.addSpacing(6)

        btn_run = QPushButton("⚡ 一键分析与整理预览")
        btn_run.setStyleSheet(
            "QPushButton { background-color: #F08328; color: white; font-weight: bold; padding: 8px 16px; border-radius: 6px; }"
            "QPushButton:hover { background-color: #DF721A; }"
            "QPushButton:disabled { background-color: #F4C396; color: #FFFFFF; }"
        )
        btn_run.clicked.connect(lambda _, inp=path_input, p=preset: self._start_quick_organize_async(inp.text().strip(), p.name))
        self._run_buttons.append(btn_run)
        layout.addWidget(btn_run)
        return frame

    def _browse_dir(self, input_widget: QLineEdit):
        d = QFileDialog.getExistingDirectory(self, "选择整理路径", input_widget.text() or str(Path.home()))
        if d:
            input_widget.setText(d)

    def _update_progress_ui(self, pct: int, status_text: str = "", detail_text: str = ""):
        if pct >= 0:
            clamped = max(0, min(100, int(pct)))
            self.exec_progress_bar.setValue(clamped)
            self.lbl_exec_detail.setText(f"{detail_text} · {clamped}%" if detail_text else f"{clamped}%")
            if self._active_task_id:
                global_task_manager.update_task_progress(self._active_task_id, phase=status_text or None, progress_pct=float(clamped))
        elif detail_text:
            self.lbl_exec_detail.setText(f"{detail_text} · {self.exec_progress_bar.value()}%")
        if status_text:
            self.lbl_exec_status.setText(status_text)

    def _open_preview_if_ready(self, title: str, dest_root: str, plan, asset_count: int):
        if asset_count == 0 or plan is None:
            QMessageBox.information(self, "提示", f"[{title}] 目录中暂无待整理文件。")
            return
        OrganizePreviewDialog(
            classification_items=plan.proposed_groups, destination_root=dest_root,
            conflict_policy="auto_rename", allow_execute=True, parent=self,
        ).exec()

    def _start_quick_organize_async(self, target_dir: str, title: str):
        if not target_dir or not os.path.exists(target_dir):
            QMessageBox.warning(self, "提示", f"指定的目录不存在: {target_dir}")
            return
        if self._worker and self._worker.isRunning():
            QMessageBox.information(self, "提示", "已有快速整理分析任务正在运行，请等待完成或先点击取消。")
            return

        from app.config import app_config
        dest_root = app_config.get("archive_dir", default="D:/归档备份") or "D:/归档备份"
        for b in self._run_buttons:
            b.setEnabled(False)
        self.btn_cancel_quick.setVisible(True)
        self._update_progress_ui(2, f"正在准备快速分析 [{title}]...", "启动中")

        self._worker = _QuickOrganizeWorker(target_dir, title, dest_root, self)
        self._active_task_id = global_task_manager.create_task(f"快速整理 ({title})", TaskType.SCAN, self._worker).task_id
        self._worker.progress_changed.connect(self._update_progress_ui)
        self._worker.log_emitted.connect(lambda m, l: global_task_manager.append_log(self._active_task_id, m, l) if self._active_task_id else None)
        self._worker.finished_plan.connect(self._on_async_finished)
        self._worker.failed.connect(self._on_async_failed)
        self._worker.start()

    def _cancel_quick_organize(self):
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(1500)
        if self._active_task_id:
            global_task_manager.cancel_task(self._active_task_id)
            self._active_task_id = None
        for b in self._run_buttons:
            b.setEnabled(True)
        self.btn_cancel_quick.setVisible(False)
        self._update_progress_ui(0, "已取消快速整理分析", "已取消")

    def _on_async_finished(self, title: str, dest_root: str, plan, asset_count: int):
        if self._active_task_id:
            global_task_manager.set_task_status(self._active_task_id, TaskStatus.COMPLETED)
            self._active_task_id = None
        for b in self._run_buttons:
            b.setEnabled(True)
        self.btn_cancel_quick.setVisible(False)
        self._worker = None
        self._open_preview_if_ready(title, dest_root, plan, asset_count)

    def _on_async_failed(self, err: str):
        if self._active_task_id:
            global_task_manager.set_task_status(self._active_task_id, TaskStatus.FAILED, err)
            self._active_task_id = None
        for b in self._run_buttons:
            b.setEnabled(True)
        self.btn_cancel_quick.setVisible(False)
        self._worker = None
        self._update_progress_ui(0, f"❌ 扫描失败: {err}", "失败")
        QMessageBox.critical(self, "扫描异常", f"扫描目录发生错误: {err}")

    def _run_quick_organize(self, target_dir: str, title: str):
        """同步执行快速分析（供直接调用及自动化回归测试共用统一管道）。"""
        if not target_dir or not os.path.exists(target_dir):
            QMessageBox.warning(self, "提示", f"指定的目录不存在: {target_dir}")
            return
        try:
            plan, count = _run_quick_pipeline(
                target_dir, title, "D:/归档备份",
                on_progress=lambda p, s, d: (self._update_progress_ui(p, s, d), QApplication.processEvents()),
            )
        except Exception as e:
            self._update_progress_ui(0, f"❌ 扫描异常: {e}", "失败")
            QMessageBox.critical(self, "扫描异常", f"扫描目录发生错误: {e}")
            return
        self._open_preview_if_ready(title, "D:/归档备份", plan, count)

    def _open_routing_viewer(self):
        from app.ui.components.routing_table_viewer import RoutingTableViewerDialog
        RoutingTableViewerDialog(self).exec()
