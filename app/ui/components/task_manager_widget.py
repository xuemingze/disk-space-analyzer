import time
from typing import Optional

from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
    QTableWidgetItem, QHeaderView, QPushButton, QLabel,
    QProgressBar, QMessageBox, QTextEdit, QAbstractItemView
)
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QBrush

from app.core.task_manager import global_task_manager, TaskItem, TaskStatus, TaskType
from app.utils.file_helper import format_size


class TaskLogDialog(QDialog):
    """任务运行日志详情窗口（支持实时流式追加与历史任务摘要兜底）"""
    def __init__(self, task_item: TaskItem, parent=None):
        super().__init__(parent)
        self.task_item = task_item
        self.setWindowTitle(f"任务运行日志 - {task_item.name} ({task_item.task_id})")
        self.resize(740, 480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        # 顶部任务状态摘要条
        meta_lbl = QLabel(
            f"任务: {task_item.name}  |  类型: {task_item.task_type.value}  |  "
            f"状态: {task_item.status.value}  |  进度: {int(round(task_item.progress_percent))}%"
        )
        meta_lbl.setStyleSheet(
            "background-color: #FFF3E6; color: #9A3412; border: 1px solid #FCD8B6; "
            "border-radius: 8px; padding: 8px 12px; font-size: 12px; font-weight: 600;"
        )
        layout.addWidget(meta_lbl)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet(
            "background-color: #FAFAFC; color: #27272A; border: 1px solid #EAEAEF; "
            "border-radius: 8px; font-family: Consolas, 'Microsoft YaHei UI', monospace; font-size: 12px; padding: 8px;"
        )
        layout.addWidget(self.log_text, 1)

        btn_close = QPushButton("关闭")
        btn_close.setProperty("class", "SecondaryButton")
        btn_close.clicked.connect(self.accept)
        layout.addWidget(btn_close, 0, Qt.AlignRight)

        self.refresh_logs()
        global_task_manager.task_log_appended.connect(self._on_live_log_appended)

    def _format_log_html(self, ts: str, message: str, level: str) -> str:
        import html as _html
        color = (
            "#15803D" if level == "success"
            else ("#D97706" if level == "warn"
                  else ("#DC2626" if level == "error" else "#3F3F46"))
        )
        safe_msg = _html.escape(str(message))
        return f'<span style="color: #8E8E96;">[{_html.escape(ts)}]</span> <span style="color: {color};">{safe_msg}</span>'

    def _on_live_log_appended(self, task_id: str, message: str, level: str):
        if task_id != self.task_item.task_id:
            return
        ts = time.strftime("%H:%M:%S")
        self.log_text.append(self._format_log_html(ts, message, level))
        sb = self.log_text.verticalScrollBar()
        sb.setValue(sb.maximum())

    def refresh_logs(self):
        self.log_text.clear()
        logs = list(self.task_item.logs or [])
        if not logs:
            start_s = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.task_item.start_time))
            end_s = (
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.task_item.end_time))
                if self.task_item.end_time else "进行中"
            )
            lines = [
                f"任务 ID: {self.task_item.task_id}",
                f"开始时间: {start_s}  |  结束时间: {end_s}",
                f"当前阶段: {self.task_item.current_phase or '已完成'}",
                f"已处理项: {self.task_item.processed_count:,}  |  容量: {format_size(int(self.task_item.processed_bytes or 0))}",
            ]
            if self.task_item.error_message:
                lines.append(f"错误信息: {self.task_item.error_message}")
            lines.append("提示: 该历史任务产生于实时日志流升级之前，后续新任务的逐条扫描与 AI 裁决日志将在此实时展示。")
            for ln in lines:
                self.log_text.append(self._format_log_html("摘要", ln, "info"))
            return

        for log in logs:
            self.log_text.append(
                self._format_log_html(log.get("time", ""), log.get("message", ""), log.get("level", "info"))
            )
        sb = self.log_text.verticalScrollBar()
        sb.setValue(sb.maximum())

    def closeEvent(self, event):
        try:
            global_task_manager.task_log_appended.disconnect(self._on_live_log_appended)
        except Exception:
            pass
        super().closeEvent(event)


class TaskManagerDialog(QDialog):
    """
    统一后台任务管理控制中心对话框
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("后台任务管理器 (Task Center)")
        self.resize(1120, 620)
        self.setMinimumSize(940, 500)
        self._row_meta: dict = {}

        self.init_ui()
        self.refresh_task_table()

        # 定时器定时刷新任务列表 (每 300ms)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_task_table)
        self.timer.start(300)

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        # 顶部标题栏
        top_row = QHBoxLayout()
        title_lbl = QLabel("全局后台任务管理中心")
        title_lbl.setStyleSheet("font-size: 19px; font-weight: 700; color: #18181B;")
        top_row.addWidget(title_lbl)
        top_row.addStretch()

        self.clear_btn = QPushButton("清理已完成/已取消历史")
        self.clear_btn.setProperty("class", "SecondaryButton")
        self.clear_btn.clicked.connect(self.on_clear_history)
        top_row.addWidget(self.clear_btn)

        layout.addLayout(top_row)

        # 任务表格
        self.table = QTableWidget()
        self.table.setColumnCount(8)
        self.table.setHorizontalHeaderLabels([
            "任务ID", "任务名称", "类型", "状态", "当前阶段", "进度", "速度 / ETA", "操作"
        ])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.table.verticalHeader().setMinimumSectionSize(44)
        self.table.setAlternatingRowColors(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)

        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(72)
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        self.table.setColumnWidth(0, 152)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        self.table.setColumnWidth(1, 172)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        self.table.setColumnWidth(2, 112)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.setColumnWidth(3, 76)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        header.setSectionResizeMode(5, QHeaderView.Fixed)
        self.table.setColumnWidth(5, 132)
        header.setSectionResizeMode(6, QHeaderView.Interactive)
        self.table.setColumnWidth(6, 136)
        header.setSectionResizeMode(7, QHeaderView.Interactive)
        self.table.setColumnWidth(7, 130)

        layout.addWidget(self.table, 1)

        # 底部关闭按钮
        bottom_row = QHBoxLayout()
        self.status_info_label = QLabel("正在监控后台并发与扫描任务...")
        self.status_info_label.setStyleSheet("color: #71717A; font-size: 12px;")
        bottom_row.addWidget(self.status_info_label)
        bottom_row.addStretch()

        close_btn = QPushButton("关闭窗口 (任务在后台持续运行)")
        close_btn.setProperty("class", "SecondaryButton")
        close_btn.clicked.connect(self.accept)
        bottom_row.addWidget(close_btn)

        layout.addLayout(bottom_row)

    def refresh_task_table(self):
        tasks = global_task_manager.list_tasks()
        ordered_tasks = list(reversed(tasks))

        if self.table.rowCount() != len(ordered_tasks):
            self.table.setRowCount(len(ordered_tasks))
            self._row_meta.clear()

        has_active = any(
            t.status in (TaskStatus.RUNNING, TaskStatus.PAUSED, TaskStatus.QUEUED)
            for t in ordered_tasks
        )
        target_act_w = 236 if has_active else 124
        if self.table.columnWidth(7) < target_act_w:
            self.table.setColumnWidth(7, target_act_w)

        status_color_map = {
            TaskStatus.RUNNING: QColor("#D96B16"),
            TaskStatus.PAUSED: QColor("#D97706"),
            TaskStatus.FAILED: QColor("#DC2626"),
            TaskStatus.COMPLETED: QColor("#15803D"),
            TaskStatus.CANCELED: QColor("#71717A"),
        }

        for row, task in enumerate(ordered_tasks):
            # 0. 任务ID
            self._set_item(row, 0, task.task_id)

            # 1. 任务名称
            self._set_item(row, 1, task.name)

            # 2. 类型
            self._set_item(row, 2, task.task_type.value)

            # 3. 状态
            status_item = self.table.item(row, 3)
            if not status_item:
                status_item = QTableWidgetItem(task.status.value)
                status_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, 3, status_item)
            elif status_item.text() != task.status.value:
                status_item.setText(task.status.value)
            sc = status_color_map.get(task.status, QColor("#52525B"))
            status_item.setForeground(QBrush(sc))

            # 4. 当前阶段
            phase_text = task.current_phase or (
                "已完成" if task.status == TaskStatus.COMPLETED else "准备就绪"
            )
            self._set_item(row, 4, phase_text)

            # 5. 进度条（原地刷新，消除闪烁，且已完成任务强制显示 100%）
            display_pct = 100 if task.status == TaskStatus.COMPLETED else int(round(task.progress_percent))
            meta = self._row_meta.get(row)
            if meta and meta.get("task_id") == task.task_id and meta.get("p_bar") is not None:
                p_bar = meta["p_bar"]
                if p_bar.value() != display_pct:
                    p_bar.setValue(display_pct)
            else:
                p_widget = QWidget()
                p_widget.setStyleSheet("background: transparent;")
                p_layout = QVBoxLayout(p_widget)
                p_layout.setContentsMargins(6, 10, 6, 10)
                p_bar = QProgressBar()
                p_bar.setRange(0, 100)
                p_bar.setValue(display_pct)
                p_bar.setTextVisible(True)
                p_bar.setFixedHeight(20)
                p_bar.setStyleSheet(
                    "QProgressBar { background-color: #ECECEF; border: none; border-radius: 6px; "
                    "text-align: center; color: #18181B; font-size: 11px; font-weight: 600; }"
                    "QProgressBar::chunk { background-color: #F08328; border-radius: 6px; }"
                )
                p_layout.addWidget(p_bar)
                self.table.setCellWidget(row, 5, p_widget)
                meta = {"task_id": task.task_id, "status": None, "p_bar": p_bar}
                self._row_meta[row] = meta

            # 6. 速度 / ETA
            if task.status == TaskStatus.COMPLETED:
                speed_text = "已完成"
            elif task.status in (TaskStatus.FAILED, TaskStatus.CANCELED):
                speed_text = "-"
            else:
                eta_str = f"{task.eta_seconds}s" if task.eta_seconds > 0 else "-"
                speed_text = f"{task.current_speed} (ETA: {eta_str})"
            self._set_item(row, 6, speed_text)

            # 7. 操作按钮组（仅状态变更时重建，避免点击被定时刷新打断）
            if meta.get("status") != task.status:
                act_widget = QWidget()
                act_widget.setStyleSheet("background: transparent;")
                act_layout = QHBoxLayout(act_widget)
                act_layout.setContentsMargins(6, 4, 6, 4)
                act_layout.setSpacing(6)

                if task.status in (TaskStatus.RUNNING, TaskStatus.PAUSED):
                    btn_toggle = QPushButton()
                    btn_toggle.setStyleSheet("padding: 4px 10px; font-weight: 600; min-width: 56px;")
                    if task.status == TaskStatus.RUNNING:
                        btn_toggle.setText("暂停")
                        btn_toggle.clicked.connect(lambda _, tid=task.task_id: global_task_manager.pause_task(tid))
                    else:
                        btn_toggle.setText("继续")
                        btn_toggle.clicked.connect(lambda _, tid=task.task_id: global_task_manager.resume_task(tid))
                    act_layout.addWidget(btn_toggle)

                if task.status not in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELED):
                    btn_cancel = QPushButton("停止")
                    btn_cancel.setStyleSheet(
                        "background-color: #DC2626; color: #FFFFFF; border: none; "
                        "padding: 4px 10px; font-weight: 600; border-radius: 6px; min-width: 48px;"
                    )
                    btn_cancel.clicked.connect(lambda _, tid=task.task_id: global_task_manager.cancel_task(tid))
                    act_layout.addWidget(btn_cancel)

                btn_log = QPushButton("查看日志")
                btn_log.setStyleSheet(
                    "QPushButton { background-color: #FFF3E6; color: #D96B16; border: 1px solid #FCD8B6; "
                    "padding: 4px 12px; font-weight: 600; border-radius: 7px; min-width: 78px; }"
                    "QPushButton:hover { background-color: #FFE7CE; }"
                )
                btn_log.clicked.connect(lambda _, t=task: TaskLogDialog(t, self).exec())
                act_layout.addWidget(btn_log)

                act_layout.addStretch()
                self.table.setCellWidget(row, 7, act_widget)
                meta["status"] = task.status

    def _set_item(self, row: int, col: int, text: str):
        item = self.table.item(row, col)
        if not item:
            item = QTableWidgetItem(text)
            self.table.setItem(row, col, item)
        elif item.text() != text:
            item.setText(text)
        item.setToolTip(text)

    def closeEvent(self, event):
        if hasattr(self, "timer") and self.timer.isActive():
            self.timer.stop()
        super().closeEvent(event)

    def on_clear_history(self):
        if hasattr(self, "cleanup_task") and self.cleanup_task.isRunning():
            return

        from app.core.task_manager import TaskHistoryCleanupTask
        self.cleanup_task = TaskHistoryCleanupTask(global_task_manager, self)

        self.clear_btn.setEnabled(False)
        self.clear_btn.setText("清理中...")

        def on_finished(task_id, success, failed, skipped):
            self.clear_btn.setEnabled(True)
            self.clear_btn.setText("清理已完成/已取消历史")
            self._row_meta.clear()
            self.refresh_task_table()

        self.cleanup_task.cleanup_finished.connect(on_finished)
        self.cleanup_task.start()

    def show_task_log(self, task_id: str):
        task = global_task_manager.get_task(task_id)
        if not task:
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"任务日志 - {task.name} ({task_id})")
        dlg.resize(700, 450)
        l = QVBoxLayout(dlg)

        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setStyleSheet(
            "background-color: #FAFAFC; color: #27272A; border: 1px solid #EAEAEF; "
            "border-radius: 8px; font-family: Consolas, monospace; font-size: 12.5px; padding: 10px;"
        )

        html = []
        for log in task.logs:
            ts = log.get("time", "")
            lvl = log.get("level", "info")
            msg = log.get("message", "")

            color = "#D96B16"
            if lvl == "error":
                color = "#DC2626"
            elif lvl == "warn":
                color = "#D97706"
            elif lvl == "success":
                color = "#15803D"

            html.append(
                f'<span style="color: #64748B;">[{ts}]</span> '
                f'<span style="color: {color};">[{lvl.upper()}] {msg}</span>'
            )

        if not html:
            html.append('<span style="color: #64748B;">暂无日志记录...</span>')

        txt.setHtml("<br>".join(html))

        l.addWidget(txt)
        btn = QPushButton("关闭")
        btn.setProperty("class", "SecondaryButton")
        btn.setFixedSize(100, 32)
        btn.clicked.connect(dlg.accept)
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        btn_layout.addWidget(btn)
        l.addLayout(btn_layout)

        dlg.exec()
