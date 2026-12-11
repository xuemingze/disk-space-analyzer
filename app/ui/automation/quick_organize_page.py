"""
快速整理子页面 (Quick Organize Page)
功能：
1. 预置「桌面」、「下载」、「我的文档」、「图片素材」等高频目录的快捷治理卡片；
2. 统一调用「BFS 逐层 AI 协同合集裁决」扫描引擎，后台异步执行杜绝界面假死，并实时驱动底部执行进度条与后台任务日志；
3. 严格遵循安全原则：扫描分析后立即弹出 OrganizePreviewDialog 预览审核对话框，
   由用户明确勾选确认后才调用底层 ArchiveWorker，绝不直接暗箱物理移动。
"""

import os
from pathlib import Path
from typing import List, Dict, Any, Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QGridLayout, QFrame, QMessageBox, QFileDialog, QLineEdit,
    QProgressBar, QApplication
)
from PySide6.QtCore import Qt, QThread, Signal

from app.automation.quick_organizer import QuickOrganizeManager
from app.automation.models import QuickPreset
from app.automation.plan_resolver import AutomationPlanResolver
from app.core.unified_scanner import UnifiedScanner
from app.core.task_manager import global_task_manager, TaskType, TaskStatus
from app.ui.components.organize_dialog import OrganizePreviewDialog
from app.utils.file_helper import format_size


def _assets_to_scanned_dicts(assets) -> List[Dict[str, Any]]:
    scanned_files: List[Dict[str, Any]] = []
    for asset in assets:
        scanned_files.append({
            "path": asset.path,
            "name": asset.name,
            "size": asset.size,
            "mtime": asset.mtime,
            "ext": asset.ext,
            "category": asset.category,
            "is_directory_collective": asset.is_collective,
            "collective_info": asset.collective_info,
            "umbrella_anchor": asset.umbrella_anchor,
            "target_subpath": asset.target_subpath,
            "tag": asset.tag,
            "reason": asset.reason,
            "metadata": asset.metadata,
        })
    return scanned_files


class _QuickOrganizeWorker(QThread):
    """后台异步快速整理工作线程（统一使用 BFS 逐层 AI 协同合集裁决 + 规划编排）"""
    progress_changed = Signal(int, str, str)   # (pct, status_text, detail_text)
    log_emitted = Signal(str, str)             # (msg, level)
    finished_plan = Signal(str, str, object, int)  # (title, dest_root, plan_or_None, asset_count)
    failed = Signal(str)

    def __init__(self, target_dir: str, title: str, dest_root: str = "D:/归档备份", parent=None):
        super().__init__(parent)
        self.target_dir = target_dir
        self.title = title
        self.dest_root = dest_root
        self._running = True

    def cancel(self):
        self._running = False

    def run(self):
        try:
            self.progress_changed.emit(5, f"正在对 [{self.title}] 启动 BFS 逐层 AI 协同扫描...", self.target_dir)

            def _on_scan_progress(curr_path: str, cur_files: int, cur_bytes: int):
                if not self._running:
                    return
                detail = f"已扫 {cur_files:,} 个文件 ({format_size(cur_bytes)})"
                self.progress_changed.emit(-1, "", detail)

            def _on_phase_progress(raw_pct: float, phase_text: str):
                if not self._running:
                    return
                # 阶段一 BFS AI 扫描 (5% -> 43%) 映射至快速整理进度条 (5% -> 72%)
                mapped = max(5, min(72, int(round(5 + (float(raw_pct) / 43.0) * 67))))
                self.progress_changed.emit(mapped, f"[{self.title}] {phase_text}", "")

            def _on_log(msg: str, lvl: str = "info"):
                self.log_emitted.emit(msg, lvl)

            assets = UnifiedScanner.scan_directory_ai_bfs(
                root_paths=[self.target_dir],
                prune_collectives=True,
                skip_system_protected=True,
                max_depth=4,
                ai_max_depth=4,
                progress_callback=_on_scan_progress,
                phase_progress_callback=_on_phase_progress,
                log_callback=_on_log,
                cancel_check=lambda: self._running,
            )

            if not self._running:
                return

            scanned_files = _assets_to_scanned_dicts(assets)
            if not scanned_files:
                self.progress_changed.emit(100, f"[{self.title}] 扫描完成：未发现待整理文件", "0 项资产")
                self.finished_plan.emit(self.title, self.dest_root, None, 0)
                return

            self.progress_changed.emit(
                78,
                f"[{self.title}] 扫描提炼 {len(scanned_files)} 项资产，正在生成 AI 整理规划方案...",
                f"共 {len(scanned_files)} 项资产",
            )
            self.log_emitted.emit(
                f"快速整理 [{self.title}] 扫描完成 ({len(scanned_files)} 项)，正在构建预览归档提案...",
                "info",
            )

            plan = AutomationPlanResolver.resolve_quick_organize_plan(
                title=self.title,
                target_dir=self.target_dir,
                dest_root=self.dest_root,
                scanned_files=scanned_files,
                organize_mode="comprehensive",
            )

            if not self._running:
                return

            self.progress_changed.emit(
                100,
                f"[{self.title}] 分析完成，已生成 {len(plan.proposed_groups)} 组整理提案，正在打开预览...",
                f"{len(plan.proposed_groups)} 组提案就绪",
            )
            self.log_emitted.emit(
                f"快速整理 [{self.title}] 提案生成完毕：共 {len(plan.proposed_groups)} 组待人工复核",
                "success",
            )
            self.finished_plan.emit(self.title, self.dest_root, plan, len(scanned_files))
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

        # 头部
        header_layout = QHBoxLayout()
        top_box = QVBoxLayout()
        lbl_title = QLabel("⚡ 快速整理入口 (Quick Organize)")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: bold; color: #D96B16;")
        lbl_desc = QLabel("针对高频杂乱系统目录提供一键分析与整理入口；统一调用 BFS 逐层 AI 协同合集裁决并展示预览确认")
        lbl_desc.setStyleSheet("color: #71717A; font-size: 12px;")
        top_box.addWidget(lbl_title)
        top_box.addWidget(lbl_desc)
        header_layout.addLayout(top_box)

        header_layout.addStretch()

        btn_routing = QPushButton("🌐 拓扑路由知识库")
        btn_routing.setStyleSheet("""
            QPushButton {
                background-color: #FFFFFF;
                color: #18181B;
                border: 1px solid #EAEAEF;
                border-radius: 6px;
                padding: 6px 14px;
                font-size: 12px;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: #FFF3E6;
                border-color: #F08328;
            }
        """)
        btn_routing.clicked.connect(self._open_routing_viewer)
        header_layout.addWidget(btn_routing)

        main_layout.addLayout(header_layout)

        # 卡片网格 (2x2)
        grid = QGridLayout()
        grid.setSpacing(16)

        for i, preset in enumerate(self.presets):
            row = i // 2
            col = i % 2
            card = self._create_preset_card(preset)
            grid.addWidget(card, row, col)

        main_layout.addLayout(grid)
        main_layout.addStretch()

        # 执行进度条区域（位于预设卡片下方、安全提示条上方）
        self.progress_panel = QFrame()
        self.progress_panel.setObjectName("QuickOrganizeProgressPanel")
        self.progress_panel.setStyleSheet("""
            QFrame#QuickOrganizeProgressPanel {
                background-color: #FFFFFF;
                border: 1px solid #EAEAEF;
                border-radius: 10px;
            }
        """)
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
            "QPushButton { background-color: #FEF2F2; color: #DC2626; border: 1px solid #FECACA; "
            "border-radius: 6px; padding: 2px 10px; font-size: 11.5px; font-weight: 600; }"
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
        self.exec_progress_bar.setStyleSheet("""
            QProgressBar {
                background-color: #F4F4F6;
                border: none;
                border-radius: 5px;
            }
            QProgressBar::chunk {
                background-color: #F08328;
                border-radius: 5px;
            }
        """)
        prog_layout.addWidget(self.exec_progress_bar)
        main_layout.addWidget(self.progress_panel)

        # 安全提示
        tip = QLabel("🛡️ 快速整理安全规约：一键操作只负责「一键扫描并打开规划预览」，必须经由您的复核与勾选确认后才会落盘执行。")
        tip.setStyleSheet("color: #D96B16; font-size: 12px; background: #FAFAFC; padding: 10px; border-radius: 6px; border: 1px solid #EAEAEF;")
        main_layout.addWidget(tip)

    def _create_preset_card(self, preset: QuickPreset) -> QFrame:
        """构建单个预设卡片"""
        frame = QFrame()
        frame.setStyleSheet("""
            QFrame {
                background: #FFFFFF;
                border: 1px solid #EAEAEF;
                border-radius: 8px;
                padding: 14px;
            }
            QFrame:hover {
                border-color: #F08328;
            }
        """)
        layout = QVBoxLayout(frame)
        layout.setSpacing(10)

        # 头部
        header_row = QHBoxLayout()
        lbl_icon = QLabel(preset.icon)
        lbl_icon.setStyleSheet("font-size: 24px;")
        lbl_name = QLabel(preset.name)
        lbl_name.setStyleSheet("font-size: 15px; font-weight: bold; color: #18181B;")
        header_row.addWidget(lbl_icon)
        header_row.addWidget(lbl_name)
        header_row.addStretch()
        layout.addLayout(header_row)

        # 说明
        lbl_desc = QLabel(preset.description)
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("color: #71717A; font-size: 12px; line-height: 140%;")
        layout.addWidget(lbl_desc)

        # 路径选择与微调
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

        # 操作按钮
        btn_run = QPushButton("⚡ 一键分析与整理预览")
        btn_run.setStyleSheet("""
            QPushButton {
                background-color: #F08328;
                color: white;
                font-weight: bold;
                padding: 8px 16px;
                border-radius: 6px;
            }
            QPushButton:hover {
                background-color: #DF721A;
            }
            QPushButton:disabled {
                background-color: #F4C396;
                color: #FFFFFF;
            }
        """)
        btn_run.clicked.connect(lambda _, inp=path_input, p=preset: self._start_quick_organize_async(inp.text().strip(), p.name))
        self._run_buttons.append(btn_run)
        layout.addWidget(btn_run)

        return frame

    def _browse_dir(self, input_widget: QLineEdit):
        d = QFileDialog.getExistingDirectory(self, "选择整理路径", input_widget.text() or str(Path.home()))
        if d:
            input_widget.setText(d)

    def _set_buttons_enabled(self, enabled: bool):
        for btn in self._run_buttons:
            btn.setEnabled(enabled)

    def _update_progress_ui(self, pct: int, status_text: str = "", detail_text: str = ""):
        if pct >= 0:
            clamped = max(0, min(100, int(pct)))
            self.exec_progress_bar.setValue(clamped)
            if detail_text:
                self.lbl_exec_detail.setText(f"{detail_text} · {clamped}%")
            else:
                self.lbl_exec_detail.setText(f"{clamped}%")
            if self._active_task_id:
                global_task_manager.update_task_progress(
                    self._active_task_id,
                    phase=status_text or None,
                    progress_pct=float(clamped),
                )
        elif detail_text:
            self.lbl_exec_detail.setText(f"{detail_text} · {self.exec_progress_bar.value()}%")

        if status_text:
            self.lbl_exec_status.setText(status_text)

    def _start_quick_organize_async(self, target_dir: str, title: str):
        """UI 交互入口：后台线程异步运行 BFS 逐层 AI 扫描与提案编排，实时更新执行进度条"""
        if not target_dir or not os.path.exists(target_dir):
            QMessageBox.warning(self, "提示", f"指定的目录不存在: {target_dir}")
            return
        if self._worker and self._worker.isRunning():
            QMessageBox.information(self, "提示", "已有快速整理分析任务正在运行，请等待完成或先点击取消。")
            return

        from app.config import app_config
        dest_root = app_config.get("archive_dir", default="D:/归档备份") or "D:/归档备份"

        self._set_buttons_enabled(False)
        self.btn_cancel_quick.setVisible(True)
        self._update_progress_ui(2, f"正在准备快速分析 [{title}]...", "启动中")

        self._worker = _QuickOrganizeWorker(target_dir=target_dir, title=title, dest_root=dest_root, parent=self)
        task_item = global_task_manager.create_task(
            name=f"快速整理 ({title})",
            task_type=TaskType.SCAN,
            worker=self._worker,
        )
        self._active_task_id = task_item.task_id

        self._worker.progress_changed.connect(self._update_progress_ui)
        self._worker.log_emitted.connect(
            lambda msg, lvl: global_task_manager.append_log(self._active_task_id, msg, lvl)
            if self._active_task_id else None
        )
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
        self._set_buttons_enabled(True)
        self.btn_cancel_quick.setVisible(False)
        self._update_progress_ui(0, "已取消快速整理分析", "已取消")

    def _on_async_finished(self, title: str, dest_root: str, plan, asset_count: int):
        if self._active_task_id:
            global_task_manager.set_task_status(self._active_task_id, TaskStatus.COMPLETED)
            self._active_task_id = None
        self._set_buttons_enabled(True)
        self.btn_cancel_quick.setVisible(False)
        self._worker = None

        if asset_count == 0 or plan is None:
            QMessageBox.information(self, "提示", f"[{title}] 目录中暂无待整理文件。")
            return

        dlg = OrganizePreviewDialog(
            classification_items=plan.proposed_groups,
            destination_root=dest_root,
            conflict_policy="auto_rename",
            allow_execute=True,
            parent=self,
        )
        dlg.exec()

    def _on_async_failed(self, err: str):
        if self._active_task_id:
            global_task_manager.set_task_status(self._active_task_id, TaskStatus.FAILED, err)
            self._active_task_id = None
        self._set_buttons_enabled(True)
        self.btn_cancel_quick.setVisible(False)
        self._worker = None
        self._update_progress_ui(0, f"❌ 扫描失败: {err}", "失败")
        QMessageBox.critical(self, "扫描异常", f"扫描目录发生错误: {err}")

    def _run_quick_organize(self, target_dir: str, title: str):
        """同步执行快速分析（供直接调用及自动化回归测试使用；与异步入口共用同一 BFS AI 扫描底座与进度条）"""
        if not target_dir or not os.path.exists(target_dir):
            QMessageBox.warning(self, "提示", f"指定的目录不存在: {target_dir}")
            return

        self._update_progress_ui(10, f"正在对 [{title}] 启动 BFS 逐层 AI 协同扫描...", "扫描中")
        QApplication.processEvents()

        try:
            assets = UnifiedScanner.scan_directory_ai_bfs(
                root_paths=[target_dir],
                prune_collectives=True,
                skip_system_protected=True,
                max_depth=4,
                ai_max_depth=4,
                phase_progress_callback=lambda pct, txt: (
                    self._update_progress_ui(max(10, min(72, int(round(10 + (float(pct) / 43.0) * 62)))), f"[{title}] {txt}"),
                    QApplication.processEvents(),
                ),
            )
            scanned_files = _assets_to_scanned_dicts(assets)
        except Exception as e:
            self._update_progress_ui(0, f"❌ 扫描异常: {e}", "失败")
            QMessageBox.critical(self, "扫描异常", f"扫描目录发生错误: {e}")
            return

        if not scanned_files:
            self._update_progress_ui(100, f"[{title}] 扫描完成：未发现待整理文件", "0 项")
            QMessageBox.information(self, "提示", f"[{title}] 目录中暂无待整理文件。")
            return

        self._update_progress_ui(80, f"[{title}] 正在生成 AI 整理规划方案...", f"{len(scanned_files)} 项")
        QApplication.processEvents()

        dest_root = "D:/归档备份"
        plan = AutomationPlanResolver.resolve_quick_organize_plan(
            title=title,
            target_dir=target_dir,
            dest_root=dest_root,
            scanned_files=scanned_files,
            organize_mode="comprehensive"
        )

        self._update_progress_ui(100, f"[{title}] 分析完成，已生成 {len(plan.proposed_groups)} 组整理提案", "就绪")
        QApplication.processEvents()

        dlg = OrganizePreviewDialog(
            classification_items=plan.proposed_groups,
            destination_root=dest_root,
            conflict_policy="auto_rename",
            allow_execute=True,
            parent=self
        )
        dlg.exec()

    def _open_routing_viewer(self):
        """打开全局拓扑路由知识库对话框"""
        from app.ui.components.routing_table_viewer import RoutingTableViewerDialog
        dlg = RoutingTableViewerDialog(self)
        dlg.exec()
