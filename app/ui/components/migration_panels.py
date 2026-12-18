"""
应用数据无损迁移面板 & 迁移记录台账面板（融合 Viap 核心体验与暖白橙 UI 规范）。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from app.config import app_config
from app.core.app_data_detector import scan_app_data_entries
from app.core.junction_migrator import JunctionMigrator, dir_size_fast
from app.utils.file_helper import format_size


class _DataScanWorker(QThread):
    finished_signal = Signal(list)

    def __init__(self, custom_dirs: List[str], parent=None):
        super().__init__(parent)
        self.custom_dirs = list(custom_dirs)

    def run(self):
        items = scan_app_data_entries(custom_data_dirs=self.custom_dirs, compute_size=False)
        for it in items:
            if self.isInterruptionRequested():
                return
            p = it["migrated_target"] if (it.get("is_migrated") and it.get("migrated_target")) else it["path"]
            it["size_bytes"] = dir_size_fast(p, max_files=20000)
        if not self.isInterruptionRequested():
            self.finished_signal.emit(items)


class _MigrateExecWorker(QThread):
    progress_signal = Signal(str)
    finished_signal = Signal(list)

    def __init__(self, tasks: List[Dict[str, Any]], dest_root: str, check_locks: bool, use_recycle: bool, parent=None):
        super().__init__(parent)
        self.tasks = list(tasks)
        self.dest_root = dest_root
        self.check_locks = check_locks
        self.use_recycle = use_recycle

    def run(self):
        results = []
        for it in self.tasks:
            res = JunctionMigrator.migrate_directory(
                source_path=it["path"],
                dest_root=self.dest_root,
                item_name=it.get("name", ""),
                item_type=it.get("item_type", "应用数据"),
                check_locks=self.check_locks,
                use_recycle_bin=self.use_recycle,
                progress_cb=self.progress_signal.emit,
            )
            results.append((it, res))
        self.finished_signal.emit(results)


class AppDataMigrationPanel(QWidget):
    """「数据迁移」子页面：按应用分组枚举数据目录并执行 NTFS Junction 无损迁移/一键恢复"""
    records_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: List[Dict[str, Any]] = []
        self._scan_worker: Optional[_DataScanWorker] = None
        self._stale_scan_workers: List[_DataScanWorker] = []
        self._scan_gen: int = 0
        self._mig_worker: Optional[_MigrateExecWorker] = None
        self._init_ui()

    def _init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(12)

        top = QHBoxLayout()
        t_col = QVBoxLayout()
        t_lbl = QLabel("📦 应用数据无损迁移 (NTFS Junction)")
        t_lbl.setStyleSheet("font-size: 22px; font-weight: 700; color: #18181B;")
        d_lbl = QLabel(
            "精准分流应用数据（社交软件 / AI 工具 / 开发环境 / 浏览器缓存），通过 NTFS 目录联接无损迁至目标盘，软件零感知照常运行。"
        )
        d_lbl.setStyleSheet("font-size: 12.5px; color: #6E6E77;")
        t_col.addWidget(t_lbl)
        t_col.addWidget(d_lbl)
        top.addLayout(t_col)
        top.addStretch()

        self.lbl_summary = QLabel("待加载...")
        self.lbl_summary.setStyleSheet(
            "background-color: #f0fdf4; color: #166534; border: 1px solid #bbf7d0; border-radius: 6px; padding: 6px 14px; font-weight: bold; font-size: 12px;"
        )
        top.addWidget(self.lbl_summary)
        lay.addLayout(top)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_select_all = QPushButton("全选可迁移")
        self.btn_select_all.setFixedHeight(30)
        self.btn_select_all.setStyleSheet("background:#F4F4F6;color:#27272A;border:1px solid #E4E4E8;border-radius:6px;padding:0 12px;")
        self.btn_select_all.clicked.connect(self._toggle_select_all)
        bar.addWidget(self.btn_select_all)

        self.btn_batch_mig = QPushButton("🚚 批量无损迁移")
        self.btn_batch_mig.setFixedHeight(30)
        self.btn_batch_mig.setStyleSheet("background:#F08328;color:#FFFFFF;border:none;border-radius:6px;padding:0 14px;font-weight:600;")
        self.btn_batch_mig.clicked.connect(self._on_batch_migrate)
        bar.addWidget(self.btn_batch_mig)

        self.btn_add_dir = QPushButton("➕ 添加文件夹")
        self.btn_add_dir.setFixedHeight(30)
        self.btn_add_dir.setStyleSheet("background:#F4F4F6;color:#27272A;border:1px solid #E4E4E8;border-radius:6px;padding:0 12px;")
        self.btn_add_dir.clicked.connect(self._on_add_custom_dir)
        bar.addWidget(self.btn_add_dir)

        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.setFixedHeight(30)
        self.btn_refresh.setStyleSheet("background:#F4F4F6;color:#27272A;border:1px solid #E4E4E8;border-radius:6px;padding:0 12px;")
        self.btn_refresh.clicked.connect(self.reload_data)
        bar.addWidget(self.btn_refresh)
        bar.addStretch()

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color:#6E6E77;font-size:12px;")
        bar.addWidget(self.lbl_status)
        lay.addLayout(bar)

        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(["选择", "功能分组", "应用 / 数据名称", "路径与迁移状态", "占用大小", "操作"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        vh = self.table.verticalHeader()
        vh.setDefaultSectionSize(44)
        vh.setSectionResizeMode(QHeaderView.Fixed)
        vh.setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 50)
        hh.setSectionResizeMode(1, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 120)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)
        self.table.setColumnWidth(2, 170)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.Fixed)
        self.table.setColumnWidth(4, 100)
        hh.setSectionResizeMode(5, QHeaderView.Fixed)
        self.table.setColumnWidth(5, 160)
        lay.addWidget(self.table)

    def reload_data(self):
        custom_dirs = list(app_config.get("migration.custom_data_dirs", default=[]))
        # 先快速渲染骨架（不阻塞 UI），再后台算大小
        self._scan_gen += 1
        gen = self._scan_gen
        self.items = scan_app_data_entries(custom_data_dirs=custom_dirs, compute_size=False)
        self._render_table()
        if self._scan_worker and self._scan_worker.isRunning():
            self._stale_scan_workers.append(self._scan_worker)
        self.lbl_status.setText("⏳ 正在统计各数据目录大小...")
        worker = _DataScanWorker(custom_dirs, self)
        worker.finished_signal.connect(lambda items, g=gen: self._on_sizes_ready(items, g))
        worker.finished.connect(lambda w=worker: self._cleanup_scan_worker(w))
        self._scan_worker = worker
        worker.start()

    def _cleanup_scan_worker(self, worker: _DataScanWorker):
        if worker in self._stale_scan_workers:
            self._stale_scan_workers.remove(worker)

    def stop_workers(self):
        for w in [self._scan_worker, self._mig_worker, *self._stale_scan_workers]:
            if w and w.isRunning():
                w.requestInterruption()
                w.quit()
                if not w.wait(300):
                    w.terminate()
                    w.wait(200)

    def closeEvent(self, event):
        self.stop_workers()
        super().closeEvent(event)

    def _on_sizes_ready(self, items: List[Dict[str, Any]], gen: Optional[int] = None):
        if gen is not None and gen != self._scan_gen:
            return
        self.items = items
        self.lbl_status.setText("")
        self._render_table()

    def _render_table(self):
        self.table.setRowCount(len(self.items))
        freeable = sum(int(x.get("size_bytes", 0)) for x in self.items if not x.get("is_migrated"))
        migrated_cnt = sum(1 for x in self.items if x.get("is_migrated"))
        self.lbl_summary.setText(f"可释放 {format_size(freeable)} | 已迁移 {migrated_cnt} 项 | 共 {len(self.items)} 项")

        for r, item in enumerate(self.items):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            chk.setCheckState(Qt.Unchecked)
            chk.setData(Qt.UserRole, item)
            self.table.setItem(r, 0, chk)

            it_grp = QTableWidgetItem(item.get("group", ""))
            it_grp.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(r, 1, it_grp)

            name_txt = f"{item.get('name', '')}" + (" [系统]" if item.get("is_system_user_dir") else "")
            self.table.setItem(r, 2, QTableWidgetItem(name_txt))

            if item.get("is_migrated"):
                p_txt = f"已迁移 → {item.get('migrated_target') or '-'}  (原: {item.get('path')})"
                it_p = QTableWidgetItem(p_txt)
                it_p.setForeground(QColor("#16A34A"))
            else:
                it_p = QTableWidgetItem(item.get("path", ""))
            self.table.setItem(r, 3, it_p)

            sz = int(item.get("size_bytes", 0))
            it_sz = QTableWidgetItem(format_size(sz) if sz > 0 else "--")
            it_sz.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, 4, it_sz)

            act_w = QWidget()
            act_l = QHBoxLayout(act_w)
            act_l.setContentsMargins(2, 0, 2, 0)
            act_l.setSpacing(4)
            act_l.setAlignment(Qt.AlignCenter)

            btn_open = QPushButton("📂")
            btn_open.setFixedSize(36, 28)
            btn_open.setToolTip("打开目录")
            btn_open.setStyleSheet("background:#F4F4F6;border:1px solid #E4E4E8;border-radius:4px;padding:0;")
            btn_open.clicked.connect(lambda _, p=item["path"]: os.startfile(p) if os.path.exists(p) else None)
            act_l.addWidget(btn_open)

            if item.get("is_migrated"):
                btn_act = QPushButton("↩️ 恢复")
                btn_act.setFixedSize(76, 28)
                btn_act.setStyleSheet("background:#F4F4F6;color:#27272A;border:1px solid #D4D4D8;border-radius:4px;font-size:11px;padding:0 4px;")
                btn_act.clicked.connect(lambda _, it=item: self._restore_single(it))
            else:
                btn_act = QPushButton("🚚 迁移")
                btn_act.setFixedSize(76, 28)
                btn_act.setStyleSheet("background:#ECFDF5;color:#15803D;border:1px solid #BBF7D0;border-radius:4px;font-size:11px;font-weight:600;padding:0 4px;")
                btn_act.clicked.connect(lambda _, it=item: self._migrate_items([it]))
            act_l.addWidget(btn_act)
            self.table.setCellWidget(r, 5, act_w)

    def _toggle_select_all(self):
        any_unchecked = any(
            self.table.item(r, 0).checkState() == Qt.Unchecked
            for r in range(self.table.rowCount())
            if not self.items[r].get("is_migrated")
        )
        state = Qt.Checked if any_unchecked else Qt.Unchecked
        for r in range(self.table.rowCount()):
            if not self.items[r].get("is_migrated"):
                self.table.item(r, 0).setCheckState(state)

    def _on_add_custom_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择需要纳入迁移管理的文件夹")
        if d:
            dirs = list(app_config.get("migration.custom_data_dirs", default=[]))
            norm = os.path.normpath(d)
            if norm not in dirs:
                dirs.append(norm)
                app_config.set("migration.custom_data_dirs", dirs, level="global")
                self.reload_data()

    def _on_batch_migrate(self):
        selected = [
            self.items[r] for r in range(self.table.rowCount())
            if self.table.item(r, 0).checkState() == Qt.Checked and not self.items[r].get("is_migrated")
        ]
        if not selected:
            QMessageBox.information(self, "提示", "请先勾选至少一个未迁移的数据目录！")
            return
        self._migrate_items(selected)

    def _migrate_items(self, targets: List[Dict[str, Any]]):
        if self._mig_worker and self._mig_worker.isRunning():
            QMessageBox.information(self, "提示", "迁移任务正在进行中，请稍候...")
            return
        dest_root = str(app_config.get("migration.default_data_dir", default=str(app_config.get("migration_dir", default="D:\\软件与文件迁移")))).strip()
        if not dest_root:
            dest_root = QFileDialog.getExistingDirectory(self, "选择目标迁移根目录")
        if not dest_root:
            return
        names = "\n".join(f"• {t['name']} ({t['path']})" for t in targets[:8])
        if QMessageBox.question(
            self, "确认无损迁移",
            f"将把以下 {len(targets)} 项无损迁移至:\n{dest_root}\n并在原路径保留透明 NTFS 目录联接：\n\n{names}",
            QMessageBox.Yes | QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        check_locks = bool(app_config.get("migration.check_locks", default=True))
        use_recycle = bool(app_config.get("migration.use_recycle_bin", default=True))
        self.btn_batch_mig.setEnabled(False)
        self._mig_worker = _MigrateExecWorker(targets, dest_root, check_locks, use_recycle, self)
        self._mig_worker.progress_signal.connect(lambda m: self.lbl_status.setText(m))
        self._mig_worker.finished_signal.connect(self._on_migrate_finished)
        self._mig_worker.start()

    def _on_migrate_finished(self, results: list):
        self.btn_batch_mig.setEnabled(True)
        self.lbl_status.setText("")
        ok_cnt = sum(1 for _, r in results if r.get("ok"))
        errs = [f"{it['name']}: {r.get('error')}" for it, r in results if not r.get("ok")]
        self.reload_data()
        self.records_changed.emit()
        if errs:
            QMessageBox.warning(self, "迁移结果", f"成功 {ok_cnt} 项，失败 {len(errs)} 项：\n" + "\n".join(errs[:5]))
        else:
            QMessageBox.information(self, "迁移完成", f"✅ 成功无损迁移 {ok_cnt} 项并建立 NTFS 目录联接！")

    def _restore_single(self, item: Dict[str, Any]):
        if QMessageBox.question(self, "确认恢复", f"确定将 [{item['name']}] 搬回原路径并拆除联接吗？\n{item['path']}", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        use_recycle = bool(app_config.get("migration.use_recycle_bin", default=True))
        res = JunctionMigrator.restore_migration(source_path=item["path"], use_recycle_bin=use_recycle)
        if res.get("ok"):
            self.reload_data()
            self.records_changed.emit()
            QMessageBox.information(self, "恢复成功", f"已完整恢复至原路径:\n{res.get('restored_path')}")
        else:
            QMessageBox.warning(self, "恢复失败", str(res.get("error")))


class MigrationRecordsPanel(QWidget):
    """「迁移记录」子页面：台账检索、一键恢复、幽灵链接扫描清理与备份导入导出"""
    records_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.records: List[Dict[str, Any]] = []
        self._init_ui()

    def _init_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(12)

        top = QHBoxLayout()
        t_col = QVBoxLayout()
        t_lbl = QLabel("🕒 迁移记录与联接台账 (Migration Records)")
        t_lbl.setStyleSheet("font-size: 22px; font-weight: 700; color: #18181B;")
        d_lbl = QLabel("管理所有通过 NTFS 目录联接迁移的应用与数据，支持一键安全恢复、幽灵联接清理与台账备份/导入导出。")
        d_lbl.setStyleSheet("font-size: 12.5px; color: #6E6E77;")
        t_col.addWidget(t_lbl)
        t_col.addWidget(d_lbl)
        top.addLayout(t_col)
        top.addStretch()
        self.lbl_stats = QLabel("0 项")
        self.lbl_stats.setStyleSheet("background-color:#f0fdf4;color:#166534;border:1px solid #bbf7d0;border-radius:6px;padding:6px 14px;font-weight:bold;font-size:12px;")
        top.addWidget(self.lbl_stats)
        lay.addLayout(top)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("🔍 搜索名称或原路径/目标路径...")
        self.search_input.setFixedHeight(30)
        self.search_input.textChanged.connect(self._render_table)
        bar.addWidget(self.search_input, 1)

        self.cbo_type = QComboBox()
        self.cbo_type.setFixedHeight(30)
        self.cbo_type.addItems(["全部类型", "应用", "应用数据", "文件夹"])
        self.cbo_type.currentIndexChanged.connect(self._render_table)
        bar.addWidget(self.cbo_type)

        for txt, slot in [
            ("📦 批量归档", self._on_batch_archive),
            ("🔗 幽灵链接清理", self._on_clean_phantoms),
            ("💾 备份记录", self._on_backup),
            ("📤 导出", self._on_export),
            ("📥 导入", self._on_import),
            ("🔄 刷新", self.reload_records),
        ]:
            b = QPushButton(txt)
            b.setFixedHeight(30)
            b.setStyleSheet(
                "background:#ECFDF5;color:#15803D;border:1px solid #BBF7D0;border-radius:6px;padding:0 10px;font-size:12px;font-weight:600;"
                if "批量归档" in txt else
                "background:#F4F4F6;color:#27272A;border:1px solid #E4E4E8;border-radius:6px;padding:0 10px;font-size:12px;"
            )
            b.clicked.connect(slot)
            bar.addWidget(b)
        lay.addLayout(bar)

        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(["名称 / 时间", "类型", "原路径 → 目标路径", "状态", "释放大小", "操作"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        vh = self.table.verticalHeader()
        vh.setDefaultSectionSize(44)
        vh.setSectionResizeMode(QHeaderView.Fixed)
        vh.setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Interactive)
        self.table.setColumnWidth(0, 170)
        hh.setSectionResizeMode(1, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 80)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.setColumnWidth(3, 80)
        hh.setSectionResizeMode(4, QHeaderView.Fixed)
        self.table.setColumnWidth(4, 100)
        hh.setSectionResizeMode(5, QHeaderView.Fixed)
        self.table.setColumnWidth(5, 172)
        lay.addWidget(self.table)

    def reload_records(self):
        self.records = JunctionMigrator.load_records()
        self._render_table()

    def _render_table(self):
        kw = self.search_input.text().strip().lower()
        t_filter = self.cbo_type.currentText()
        filtered = []
        for r in self.records:
            if t_filter != "全部类型" and r.get("item_type") != t_filter:
                continue
            if kw and kw not in f"{r.get('name', '')} {r.get('source_path', '')} {r.get('target_path', '')}".lower():
                continue
            filtered.append(r)

        active_recs = [r for r in self.records if r.get("status", "active") == "active"]
        freed = sum(int(r.get("size_bytes", 0)) for r in active_recs)
        self.lbl_stats.setText(f"迁移中 {len(active_recs)} 项 | 已释放 {format_size(freed)}")

        self.table.setRowCount(len(filtered))
        for row, r in enumerate(filtered):
            it0 = QTableWidgetItem(f"{r.get('name', '')}\n{r.get('migrated_at', '')}")
            it0.setData(Qt.UserRole, r)
            self.table.setItem(row, 0, it0)
            it_t = QTableWidgetItem(r.get("item_type", ""))
            it_t.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, 1, it_t)
            self.table.setItem(row, 2, QTableWidgetItem(f"{r.get('source_path', '')}  →  {r.get('target_path', '')}"))
            raw_st = r.get("status", "active")
            st = "已迁移" if raw_st == "active" else ("已归档" if raw_st == "archived" else "已恢复")
            it_st = QTableWidgetItem(st)
            it_st.setTextAlignment(Qt.AlignCenter)
            it_st.setForeground(QColor("#16A34A" if st == "已迁移" else ("#0284C7" if st == "已归档" else "#71717A")))
            self.table.setItem(row, 3, it_st)
            it_sz = QTableWidgetItem(format_size(int(r.get("size_bytes", 0))))
            it_sz.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(row, 4, it_sz)

            act_w = QWidget()
            act_l = QHBoxLayout(act_w)
            act_l.setContentsMargins(2, 0, 2, 0)
            act_l.setSpacing(6)
            act_l.setAlignment(Qt.AlignCenter)
            if raw_st == "active":
                btn = QPushButton("↩️ 恢复")
                btn.setFixedSize(74, 28)
                btn.setStyleSheet("background:#F4F4F6;color:#27272A;border:1px solid #D4D4D8;border-radius:4px;font-size:11px;padding:0 4px;")
                btn.clicked.connect(lambda _, rec=r: self._on_restore(rec))
                act_l.addWidget(btn)

                btn_arch = QPushButton("📦 归档")
                btn_arch.setFixedSize(74, 28)
                btn_arch.setStyleSheet("background:#ECFDF5;color:#15803D;border:1px solid #BBF7D0;border-radius:4px;font-size:11px;font-weight:600;padding:0 4px;")
                btn_arch.clicked.connect(lambda _, rec=r: self._archive_records([rec]))
                act_l.addWidget(btn_arch)
            self.table.setCellWidget(row, 5, act_w)

    def _on_batch_archive(self):
        selected_recs = []
        for idx in self.table.selectionModel().selectedRows():
            it = self.table.item(idx.row(), 0)
            rec = it.data(Qt.UserRole) if it else None
            if rec and rec.get("status", "active") == "active":
                selected_recs.append(rec)
        if not selected_recs:
            QMessageBox.information(self, "提示", "请先在表格中选中至少一条状态为「已迁移」的记录（支持 Ctrl/Shift 多选）！")
            return
        self._archive_records(selected_recs)

    def _archive_records(self, recs: List[Dict[str, Any]]):
        arch_root = str(app_config.get("archive_dir", default="D:\\归档备份")).strip()
        if not arch_root:
            arch_root = QFileDialog.getExistingDirectory(self, "选择归档冷库根目录")
        if not arch_root:
            return
        if QMessageBox.question(
            self, "确认归档",
            f"将把选中的 {len(recs)} 项已迁移目录移入归档冷库:\n{arch_root}\n并安全拆除原路径联接壳，是否继续？",
            QMessageBox.Yes | QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        ok_cnt, errs = 0, []
        for rec in recs:
            res = JunctionMigrator.archive_migrated_record(rec.get("record_id", ""), arch_root)
            if res.get("ok"):
                ok_cnt += 1
            else:
                errs.append(f"{rec.get('name')}: {res.get('error')}")
        self.reload_records()
        self.records_changed.emit()
        if errs:
            QMessageBox.warning(self, "归档结果", f"成功 {ok_cnt} 项，失败 {len(errs)} 项：\n" + "\n".join(errs[:5]))
        else:
            QMessageBox.information(self, "归档完成", f"✅ 成功将 {ok_cnt} 项迁入归档冷库并拆除原联接！")

    def _on_restore(self, rec: Dict[str, Any]):
        if QMessageBox.question(self, "确认恢复", f"确定恢复 [{rec.get('name')}] 到原路径吗？", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        res = JunctionMigrator.restore_migration(record_id=rec.get("record_id"))
        if res.get("ok"):
            self.reload_records()
            self.records_changed.emit()
            QMessageBox.information(self, "恢复成功", f"已恢复至: {res.get('restored_path')}")
        else:
            QMessageBox.warning(self, "恢复失败", str(res.get("error")))

    def _on_clean_phantoms(self):
        phantoms = JunctionMigrator.scan_phantom_links()
        if not phantoms:
            QMessageBox.information(self, "检测完成", "✅ 未发现失效的幽灵迁移记录或损坏联接。")
            return
        if QMessageBox.question(self, "清理幽灵链接", f"发现 {len(phantoms)} 条目标已失效的幽灵记录，确认清理吗？", QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            cnt = JunctionMigrator.clean_phantom_links()
            self.reload_records()
            QMessageBox.information(self, "清理完成", f"已清理 {cnt} 条失效记录。")

    def _on_backup(self):
        dest = JunctionMigrator.backup_records()
        QMessageBox.information(self, "备份成功", f"迁移记录已备份至:\n{dest}")

    def _on_export(self):
        p, _ = QFileDialog.getSaveFileName(self, "导出迁移记录", "migration_records.json", "JSON (*.json)")
        if p:
            cnt = JunctionMigrator.export_records(Path(p))
            QMessageBox.information(self, "导出成功", f"已导出 {cnt} 条迁移记录。")

    def _on_import(self):
        p, _ = QFileDialog.getOpenFileName(self, "导入迁移记录", "", "JSON (*.json)")
        if p:
            cnt = JunctionMigrator.import_records(Path(p))
            self.reload_records()
            QMessageBox.information(self, "导入成功", f"新增导入 {cnt} 条迁移记录。")
