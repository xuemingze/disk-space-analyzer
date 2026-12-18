import datetime
import json
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem, QTreeWidgetItemIterator,
    QVBoxLayout, QWidget,
)

from app.core.cleaner import ARCHIVE_MANIFEST_DIR
from app.core.events import event_bus
from app.core.rollback_worker import RollbackWorker, SnapshotDeleteWorker
from app.core.task_manager import TaskStatus, TaskType, global_task_manager
from app.utils.file_helper import format_size


def _is_rollbackable(item: dict) -> bool:
    return item.get("operation_status") == "success" and item.get("rollback_status") != "success"


class RollbackWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rollback_worker = None
        self.delete_worker = None
        self.current_manifest = None
        self.current_task_id = None
        self.current_del_task_id = None
        self.init_ui()
        event_bus.files_state_changed.connect(self.on_global_files_changed, Qt.QueuedConnection)

    def on_global_files_changed(self, event_type: str, *_):
        if event_type in ("archived", "rollbacked", "snapshots_deleted"):
            self.load_manifests(keep_selection=True)

    def init_ui(self):
        layout = QVBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.list_widget = QListWidget()
        self.list_widget.setSelectionMode(QListWidget.ExtendedSelection)
        self.list_widget.itemSelectionChanged.connect(self.on_manifest_selected)

        btn_refresh = QPushButton("🔄 刷新快照列表")
        btn_refresh.clicked.connect(lambda: self.load_manifests(keep_selection=True))
        self.btn_delete_selected = QPushButton("🗑️ 删除选中快照")
        self.btn_delete_selected.clicked.connect(self.delete_selected_snapshots)
        self.btn_clean_all = QPushButton("🧹 一键清理无用快照")
        self.btn_clean_all.clicked.connect(self.clean_all_snapshots)

        for w in (QLabel("📂 历史归档/备份记录"), self.list_widget, btn_refresh, self.btn_delete_selected, self.btn_clean_all):
            left_layout.addWidget(w)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.lbl_info = QLabel("请选择左侧归档记录")
        self.tree_widget = QTreeWidget()
        self.tree_widget.setHeaderLabels(["文件/目录", "当前归档路径", "预计恢复路径", "大小", "回滚状态", "详情"])
        for col, width in ((0, 250), (1, 200), (2, 200)):
            self.tree_widget.setColumnWidth(col, width)
        self.tree_widget.setSelectionMode(QTreeWidget.ExtendedSelection)

        btn_layout = QHBoxLayout()
        self.btn_select_all = QPushButton("全选可回滚项")
        self.btn_select_all.clicked.connect(self.select_all_rollbackable)
        self.btn_rollback_selected = QPushButton("🔙 回滚选中项")
        self.btn_rollback_selected.clicked.connect(self.execute_selective_rollback)
        self.btn_rollback_all = QPushButton("⏪ 回滚整个归档")
        self.btn_rollback_all.clicked.connect(self.execute_full_rollback)
        self.btn_rollback_all.setStyleSheet("background-color: #EF4444; color: white;")
        btn_layout.addWidget(self.btn_select_all)
        btn_layout.addStretch()
        btn_layout.addWidget(self.btn_rollback_selected)
        btn_layout.addWidget(self.btn_rollback_all)

        right_layout.addWidget(self.lbl_info)
        right_layout.addWidget(self.tree_widget)
        right_layout.addLayout(btn_layout)

        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setSizes([300, 700])
        layout.addWidget(splitter)
        self.load_manifests()

    def load_manifests(self, keep_selection: bool = False):
        prev = self.current_manifest if keep_selection else None
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        self.tree_widget.clear()
        self.current_manifest = None
        self.lbl_info.setText("请选择左侧归档记录")

        restored_item = None
        if ARCHIVE_MANIFEST_DIR.exists():
            files = sorted(ARCHIVE_MANIFEST_DIR.glob("manifest_*.json"), key=lambda x: x.stat().st_mtime, reverse=True)
            for file in files:
                try:
                    data = json.loads(file.read_text(encoding="utf-8"))
                    c_str = datetime.datetime.fromtimestamp(data.get("created_at", 0)).strftime("%Y-%m-%d %H:%M")
                    item = QListWidgetItem(f"{c_str} | {data.get('backup_id', 'Unknown')}\n状态: {data.get('rollback_status', 'NONE')}")
                    item.setData(Qt.UserRole, str(file))
                    self.list_widget.addItem(item)
                    if prev and str(file) == prev:
                        restored_item = item
                except Exception:
                    pass
        self.list_widget.blockSignals(False)
        if restored_item:
            restored_item.setSelected(True)
            self.on_manifest_selected()

    def on_manifest_selected(self):
        selected = self.list_widget.selectedItems()
        if not selected:
            return
        file_path = selected[0].data(Qt.UserRole)
        self.tree_widget.clear()
        self.current_manifest = file_path
        try:
            data = json.loads(Path(file_path).read_text(encoding="utf-8"))
        except Exception as e:
            self.lbl_info.setText(f"读取快照失败: {e}")
            return

        items = data.get("items", [])
        rollbackable_items = [it for it in items if _is_rollbackable(it)]
        total_size = sum(it.get("size", 0) for it in rollbackable_items)
        self.lbl_info.setText(
            f"归档目录: {data.get('destination_root')}\n"
            f"文件数: {len(items)} | 可回滚大小: {format_size(total_size)} | 可回滚: {len(rollbackable_items)}"
        )

        root_nodes = {}
        for it in rollbackable_items:
            orig = it.get("original_path", "")
            p = Path(orig)
            parent = str(p.parent)
            if parent not in root_nodes:
                p_node = QTreeWidgetItem(self.tree_widget, [parent])
                p_node.setFlags(p_node.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
                p_node.setCheckState(0, Qt.Unchecked)
                root_nodes[parent] = p_node

            node = QTreeWidgetItem(root_nodes[parent], [
                p.name,
                it.get("archived_path") or it.get("target_path", ""),
                orig,
                format_size(it.get("size", 0)),
                f"归档:{it.get('operation_status', '')} 回滚:{it.get('rollback_status', '')}",
                it.get("error_message", ""),
            ])
            node.setData(0, Qt.UserRole, it.get("entry_id", ""))
            node.setFlags(node.flags() | Qt.ItemIsUserCheckable)
            node.setCheckState(0, Qt.Unchecked)
        self.tree_widget.expandAll()

    def select_all_rollbackable(self):
        it = QTreeWidgetItemIterator(self.tree_widget)
        while it.value():
            item = it.value()
            if item.childCount() == 0 and (item.flags() & Qt.ItemIsUserCheckable):
                item.setCheckState(0, Qt.Checked)
            it += 1

    def execute_selective_rollback(self):
        if not self.current_manifest:
            return
        selected_ids = []
        it = QTreeWidgetItemIterator(self.tree_widget)
        while it.value():
            item = it.value()
            if item.childCount() == 0 and item.checkState(0) == Qt.Checked and (item.flags() & Qt.ItemIsUserCheckable):
                if eid := item.data(0, Qt.UserRole):
                    selected_ids.append(eid)
            it += 1
        if not selected_ids:
            QMessageBox.warning(self, "提示", "未选中任何可回滚文件")
            return
        if QMessageBox.question(self, "确认", f"确定要回滚选中的 {len(selected_ids)} 个文件吗？") == QMessageBox.Yes:
            self.do_rollback(selected_ids)

    def execute_full_rollback(self):
        if self.current_manifest and QMessageBox.question(
            self, "确认", "确定要回滚当前归档下的所有可回滚文件吗？\n警告: 此操作将撤销该批次的所有归档操作！"
        ) == QMessageBox.Yes:
            self.do_rollback(None)

    def do_rollback(self, selected_ids):
        self.rollback_worker = RollbackWorker(self.current_manifest, selected_ids)
        self.current_task_id = global_task_manager.create_task("回滚还原快照", TaskType.CLEANUP, self.rollback_worker).task_id
        self.rollback_worker.finished_signal.connect(self.on_rollback_finished)
        self.rollback_worker.start()

    def on_rollback_finished(self, success, summary):
        if self.current_task_id:
            global_task_manager.set_task_status(self.current_task_id, TaskStatus.COMPLETED if success else TaskStatus.FAILED)
        self.load_manifests(keep_selection=True)
        msg = f"回滚完成！\n成功: {summary['success_count']}，失败: {summary['failed_count']}，跳过: {summary['skipped_count']}"
        (QMessageBox.information if success else QMessageBox.warning)(self, "回滚成功" if success else "回滚存在异常", msg)

    def delete_selected_snapshots(self):
        selected = self.list_widget.selectedItems()
        if not selected:
            QMessageBox.warning(self, "提示", "请先选择要删除的快照！")
            return
        paths = [item.data(Qt.UserRole) for item in selected]
        if QMessageBox.question(self, "删除确认", f"确定要删除选中的 {len(paths)} 个归档快照吗？\n注意：正在回滚中的快照将自动跳过。") == QMessageBox.Yes:
            self._start_delete_worker(paths, clean_all=False)

    def clean_all_snapshots(self):
        if QMessageBox.question(
            self, "清理确认", "确定要一键清理所有已失效、已完全回滚或可回滚为 0 的无用快照吗？\n（可回滚的未完成快照将被保留。）"
        ) == QMessageBox.Yes:
            self._start_delete_worker([], clean_all=True)

    def _start_delete_worker(self, paths, clean_all):
        self.btn_delete_selected.setEnabled(False)
        self.btn_clean_all.setEnabled(False)
        self.delete_worker = SnapshotDeleteWorker(paths, clean_all=clean_all)
        self.current_del_task_id = global_task_manager.create_task("清理归档快照", TaskType.CLEANUP, self.delete_worker).task_id
        self.delete_worker.finished_signal.connect(self.on_delete_finished)
        self.delete_worker.start()

    def on_delete_finished(self, success, summary):
        self.btn_delete_selected.setEnabled(True)
        self.btn_clean_all.setEnabled(True)
        if self.current_del_task_id:
            global_task_manager.set_task_status(self.current_del_task_id, TaskStatus.COMPLETED)
        self.load_manifests()
        QMessageBox.information(
            self, "清理完成",
            f"操作完成！\n成功删除: {summary['success_count']} 个\n跳过/占用: {summary['skipped_count']} 个\n失败: {summary['failed_count']} 个",
        )
