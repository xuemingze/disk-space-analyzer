import os
import subprocess
from pathlib import Path
from typing import List, Dict, Any, Optional

from PySide6.QtWidgets import (
    QProgressDialog,
    QApplication,
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTreeWidget, QTreeWidgetItem, QHeaderView,
    QProgressBar, QMessageBox, QFrame, QAbstractItemView,
    QMenu, QComboBox, QStyledItemDelegate, QCompleter
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QBrush, QFont, QIcon

from app.core.category_manager import global_category_manager
from app.core.cleaner import ArchiveWorker
from app.utils.file_helper import format_size
from app.core.organize_models import sanitize_subpath
from app.core.domain_models import (
    ArchiveDestinationPath, HistorySuggestionProvider, ArchivePlanningUnit,
    TopologyRoutingTable, MorphologyType
)


class TreeInplaceItemDelegate(QStyledItemDelegate):
    """
    目录树归档计划预览就地编辑委托：
    1. 支持建议归档分类 (第 2 列) 与目标规划路径 (第 3 列) 就地编辑微调；
    2. 严格践行「防清空重写原则 (Zero-clearing Rule)」：初始化时保留并全选原文本，光标就绪，严禁先清空；
    3. 集成「历史候选与建议联想 (QCompleter)」：
       - 第 2 列提供标准业务领域与自沉淀分类候选联想；
       - 第 3 列提供智能生成路径、现有物理目录与历史归档路径候选联想。
    """
    def __init__(self, dialog: "OrganizePreviewDialog", parent=None):
        super().__init__(parent or dialog)
        self.dialog = dialog

    def createEditor(self, parent, option, index):
        col = index.column()
        if col not in (2, 3):
            return None

        editor = QLineEdit(parent)
        editor.setStyleSheet("""
            QLineEdit {
                background-color: #F7F7F8;
                color: #18181B;
                font-weight: bold;
                font-size: 12px;
                padding: 2px 6px;
                border: 2px solid #F08328;
                border-radius: 4px;
                selection-background-color: #FFF3E6;
                selection-color: #D96B16;
            }
        """)

        # 候选联想与历史建议 (QCompleter) - 第 2 列为目标规划路径
        item = self.dialog.tree.itemFromIndex(index)
        u_data = item.data(0, Qt.UserRole) if item else {}
        gdata = u_data.get("data", {}) if isinstance(u_data, dict) else {}
        app_name = gdata.get("app_name", "")
        cat = gdata.get("effective_category", gdata.get("suggested_category", ""))
        candidates = HistorySuggestionProvider.get_path_suggestions(
            dest_root=self.dialog.destination_root,
            current_cat=cat,
            app_name=app_name
        )

        if candidates:
            completer = QCompleter(candidates, editor)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setFilterMode(Qt.MatchContains)
            completer.setCompletionMode(QCompleter.PopupCompletion)

            popup = completer.popup()
            if popup:
                popup.setStyleSheet("""
                    QListView {
                        background-color: #FFFFFF;
                        color: #18181B;
                        border: 1px solid #E4E4E8;
                        selection-background-color: #3B82F6;
                        selection-color: #FFFFFF;
                        font-size: 12px;
                        padding: 4px;
                    }
                """)
            editor.setCompleter(completer)

        return editor

    def setEditorData(self, editor, index):
        # 核心防清空契约：严格在原路径/分类基础上修改，绝不先清空
        val = index.data(Qt.EditRole) or index.data(Qt.DisplayRole) or ""
        val_str = str(val).strip()
        if val_str == "-":
            val_str = ""
        editor.setText(val_str)
        # 文本全选保留，光标就绪，方便用户就地在原路径上增删微调或方向键单字调整
        editor.selectAll()

    def setModelData(self, editor, model, index):
        new_text = editor.text().strip()
        if not new_text:
            return
        col = index.column()
        item = self.dialog.tree.itemFromIndex(index)
        if not item:
            return

        if col == 2:
            self.dialog._on_path_edited(item, new_text)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)


class OrganizePreviewDialog(QDialog):
    """
    AI 归档计划预览、目录树层级审核与安全确认执行向导 (QTreeWidget 目录视图)
    """
    migration_completed = Signal(list)

    def __init__(
        self,
        classification_items: List[Dict[str, Any]], # 传入目录聚合单元列表 (由 AppDetector.group_files_by_parent_or_tool 或 AIService 生成)
        destination_root: str,
        conflict_policy: str = "auto_rename",
        allow_execute: bool = True,
        parent=None
    ):
        super().__init__(parent)
        self.classification_items = classification_items
        self.destination_root = os.path.normpath(destination_root)
        self.conflict_policy = conflict_policy
        self.allow_execute = allow_execute
        self.archive_worker: Optional[ArchiveWorker] = None
        self.last_manifest_path: str = ""
        self._is_updating_checks = False

        self.setWindowTitle("🤖 AI 目录树归档计划预览与安全确认")
        self.resize(1100, 680)
        self.setModal(True)

        self.init_ui()

        # 核心保证：分析完成进入弹窗预览即刻提炼沉淀入主路由表 (0 Token 本地秒级命中保证)
        try:
            TopologyRoutingTable.instance().precipitate_ai_decisions(self.classification_items)
        except Exception:
            pass

        self.populate_tree()


    def closeEvent(self, event):
        if hasattr(self, 'archive_worker') and self.archive_worker and self.archive_worker.isRunning():
            try:
                self.archive_worker.progress_signal.disconnect(self.on_archive_progress)
                self.archive_worker.finished_signal.disconnect(self.on_archive_finished)
            except RuntimeError:
                pass
        super().closeEvent(event)

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        # 1. 顶部标题栏
        top_bar = QHBoxLayout()
        title_lbl = QLabel("🌳 AI 智能归档规划目录树 (按 App / 工具链整体分组)")
        title_lbl.setStyleSheet("font-size: 16px; font-weight: bold; color: #D96B16;")
        top_bar.addWidget(title_lbl)
        top_bar.addStretch()

        dest_desc = QLabel(f"目标归档根路径: <code style='color: #15803D;'>{self.destination_root}</code>")
        dest_desc.setStyleSheet("font-size: 12px; color: #71717A;")
        top_bar.addWidget(dest_desc)
        layout.addLayout(top_bar)

        # 2. 统计摘要与详细勾选拦截报告
        self.lbl_auto_checked = QLabel("自动勾选: 0项")
        self.lbl_auto_checked.setStyleSheet("color: #1E9E5A; font-weight: bold;")
        self.lbl_unselected = QLabel("未勾选: 0项")
        self.lbl_unselected.setStyleSheet("color: #F59E0B; font-weight: bold;")
        self.lbl_risk_stats = QLabel("风险统计: 低 0 | 中 0 | 高 0")
        self.lbl_risk_stats.setStyleSheet("color: #71717A;")

        # 2. 统计摘要与快捷操作栏
        stats_frame = QFrame()
        stats_frame.setProperty("class", "CardFrame")
        stats_layout = QHBoxLayout(stats_frame)
        stats_layout.setContentsMargins(12, 8, 12, 8)
        stats_layout.setSpacing(10)

        total_groups = len(self.classification_items)
        total_files = sum(g.get("file_count", len(g.get("sub_items", []))) for g in self.classification_items)
        total_bytes = sum(g.get("total_size", sum(s.get("size", 0) for s in g.get("sub_items", []))) for g in self.classification_items)
        need_conf_groups = sum(1 for g in self.classification_items if g.get("require_confirmation", False))

        self.stats_label = QLabel(
            f"待归档单元: <b>{total_groups}</b> 个目录/组 (共 <b>{total_files}</b> 个文件，<b>{format_size(total_bytes)}</b>) | "
            f"需人工确认: <span style='color: {'#F59E0B' if need_conf_groups > 0 else '#10B981'}; font-weight: bold;'>{need_conf_groups} 组</span>"
        )
        self.stats_label.setStyleSheet("font-size: 12px; color: #27272A;")
        stats_layout.addWidget(self.stats_label)
        stats_layout.addStretch()

        # 展开/折叠与知识库按钮
        self.btn_routing_table = QPushButton("🌐 拓扑路由知识库")
        self.btn_routing_table.setProperty("class", "SecondaryButton")
        self.btn_routing_table.setToolTip("查看、编辑、导入/导出拓扑路由规则与配置 AI 审查策略")
        self.btn_routing_table.clicked.connect(self._open_routing_table_viewer)
        stats_layout.addWidget(self.btn_routing_table)

        self.btn_expand_all = QPushButton("📂 全部展开")
        self.btn_expand_all.setProperty("class", "SecondaryButton")
        self.btn_expand_all.clicked.connect(self._expand_all_with_progress)
        stats_layout.addWidget(self.btn_expand_all)

        self.btn_collapse_all = QPushButton("📁 全部折叠")
        self.btn_collapse_all.setProperty("class", "SecondaryButton")
        self.btn_collapse_all.clicked.connect(lambda: self.tree.collapseAll())
        stats_layout.addWidget(self.btn_collapse_all)

        layout.addWidget(stats_frame)

        # 3. 核心目录树表格 (QTreeWidget) - 已移除重复的“建议归档分类”列
        self.tree = QTreeWidget()
        self.tree.setColumnCount(9)
        self.tree.setHeaderLabels([
            "目录 / 文件单元", "所属 App / 工具", "目标规划路径",
            "识别依据 / 特征", "数量 / 大小", "置信度", "安全等级", "操作", "任务与报告关联"
        ])
        self.tree.setAlternatingRowColors(False)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.itemChanged.connect(self._schedule_update_stats)
        self.tree.itemExpanded.connect(self._on_item_expanded)
        
        # 绑定专用就地微调编辑委托 (防清空重写、历史候选预览、F2/双击激活)
        self.tree_delegate = TreeInplaceItemDelegate(self, self.tree)
        self.tree.setItemDelegateForColumn(2, self.tree_delegate)
        self.tree.setEditTriggers(
            QAbstractItemView.DoubleClicked |
            QAbstractItemView.EditKeyPressed |
            QAbstractItemView.SelectedClicked
        )
        
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        self.tree.setColumnWidth(0, 240)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        self.tree.setColumnWidth(1, 150)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        self.tree.setColumnWidth(2, 210)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.Interactive)
        self.tree.setColumnWidth(4, 110)
        header.setSectionResizeMode(5, QHeaderView.Interactive)
        self.tree.setColumnWidth(5, 60)
        header.setSectionResizeMode(6, QHeaderView.Interactive)
        self.tree.setColumnWidth(6, 80)
        header.setSectionResizeMode(7, QHeaderView.Interactive)
        self.tree.setColumnWidth(7, 80)
        header.setSectionResizeMode(8, QHeaderView.Interactive)
        self.tree.setColumnWidth(8, 120)

        layout.addWidget(self.tree, 1)

        # 4. 实时执行进度条
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        self.status_label = QLabel("提示：勾选父目录将作为整体原子单元整体迁移，保留内部完整相对层级。")
        self.status_label.setStyleSheet("color: #71717A; font-size: 11px;")
        layout.addWidget(self.status_label)

        # 5. 底部操作栏
        btn_bar = QHBoxLayout()
        self.btn_select_all = QPushButton("☑️ 全选")
        self.btn_select_all.setProperty("class", "SecondaryButton")
        self.btn_select_all.clicked.connect(lambda: self._set_all_checked_state(Qt.Checked))
        btn_bar.addWidget(self.btn_select_all)

        self.btn_select_safe = QPushButton("🛡️ 仅勾选安全推荐项 (免确认)")
        self.btn_select_safe.setProperty("class", "SecondaryButton")
        self.btn_select_safe.clicked.connect(self._select_safe_only)
        btn_bar.addWidget(self.btn_select_safe)

        self.btn_clear_sel = QPushButton("🚫 全部取消")
        self.btn_clear_sel.setProperty("class", "SecondaryButton")
        self.btn_clear_sel.clicked.connect(lambda: self._set_all_checked_state(Qt.Unchecked))
        btn_bar.addWidget(self.btn_clear_sel)

        btn_bar.addStretch()

        self.btn_migrate_selected = QPushButton("🚚 迁移所选")
        self.btn_migrate_selected.setStyleSheet(
            "font-size: 13px; font-weight: bold; background-color: #EFF6FF; color: #2563EB; "
            "border: 1px solid #BFDBFE; border-radius: 6px; padding: 8px 18px;"
        )
        self.btn_migrate_selected.setToolTip("将勾选的目录通过 NTFS 目录联接无损迁移至目标盘并保留原位联接")
        self.btn_migrate_selected.clicked.connect(self.execute_migrate_selected)
        btn_bar.addWidget(self.btn_migrate_selected)

        self.btn_execute = QPushButton("🚀 确认并开始后台归档")
        self.btn_execute.setStyleSheet(
            "font-size: 13px; font-weight: bold; background-color: #059669; border-color: #1E9E5A; padding: 8px 22px;"
        )
        self.btn_execute.clicked.connect(self.execute_archive)
        btn_bar.addWidget(self.btn_execute)

        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setProperty("class", "SecondaryButton")
        self.btn_cancel.clicked.connect(self.reject)
        btn_bar.addWidget(self.btn_cancel)

        layout.addLayout(btn_bar)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F2:
            curr_item = self.tree.currentItem()
            if curr_item:
                curr_col = self.tree.currentColumn()
                target_col = 2
                self.tree.editItem(curr_item, target_col)
                return
        super().keyPressEvent(event)

    def _open_routing_table_viewer(self):
        """打开全局拓扑路由知识库与自省管理对话框"""
        from app.ui.components.routing_table_viewer import RoutingTableViewerDialog
        dlg = RoutingTableViewerDialog(self)
        dlg.exec()

    def populate_tree(self):
        self._is_updating_checks = True
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()
        
        # 全局设计铁律：顶级蓝底白字，子级绿底白字，纯色深底统一使用清晰纯白字
        folder_bg = QBrush(QColor("#FFF3E6"))
        folder_fg = QBrush(QColor("#18181B"))
        
        auto_checked_count = 0
        unselected_count = 0
        risk_low = 0
        risk_mid = 0
        risk_high = 0

        for group in self.classification_items:
            if not os.environ.get("QT_QPA_PLATFORM"):
                QApplication.processEvents()
            orig_root = group.get("original_root", "")
            sub_items = group.get("sub_items", [])
            
            risk = group.get("risk_level", "未知风险")
            
            if "低风险" in risk:
                risk_color = QColor("#15803D")
                risk_low += 1
            elif "中风险" in risk:
                risk_color = QColor("#D97706")
                risk_mid += 1
            else:
                risk_color = QColor("#EF4444")
                risk_high += 1
                if risk == "未知风险":
                    risk = "高风险 (无法确认系统影响)"
            
            conf = float(group.get("confidence", 0.0))
            require_conf = group.get("require_confirmation", True)
            
            app_name = group.get("app_name", "").lower()
            unrecognized = not app_name or "未识别" in app_name or "未知" in app_name
            
            is_system_path = False
            if orig_root:
                from app.utils.file_helper import is_system_critical_path
                is_system_path = is_system_critical_path(orig_root)
            
            act_val = str(group.get("action") or "").strip()
            default_checked = False
            if (not require_conf) and conf >= 0.7 and (not unrecognized) and (not is_system_path) and act_val not in ("保留", "跳过", "忽略"):
                default_checked = True
                auto_checked_count += 1
            else:
                unselected_count += 1
                
            group_item = QTreeWidgetItem(self.tree)
            group_item.setFlags(
                group_item.flags() |
                Qt.ItemIsUserCheckable |
                Qt.ItemIsAutoTristate |
                Qt.ItemIsEditable |
                Qt.ItemIsEnabled |
                Qt.ItemIsSelectable
            )
            init_check_state = Qt.Checked if default_checked else Qt.Unchecked
            group_item.setCheckState(0, init_check_state)
            group_item.setData(0, Qt.UserRole, {"type": "group", "data": group})
            
            from pathlib import Path
            pt = Path(orig_root)
            display_name = pt.name if pt.name else str(pt)
            group_item.setText(0, f"📦 {display_name}")
            group_item.setToolTip(0, orig_root)
            
            for col in range(9):
                group_item.setBackground(col, folder_bg)
                group_item.setForeground(col, folder_fg)
                
            source = group.get("source", "离线规则")
            correction_rec = group.get("correction_record")
            is_corrected = bool(correction_rec or group.get("action") == "已纠偏")
            corr_badge = " [AI已纠偏]" if is_corrected else ""
            group_item.setText(1, f"{group.get('app_name', '')} [{source}]{corr_badge}")
            font = group_item.font(1)
            font.setBold(True)
            if is_corrected:
                group_item.setForeground(1, QBrush(QColor("#7C3AED")))  # 高亮淡紫强调 AI 绝对纠偏
                diag_msg = ""
                if isinstance(correction_rec, dict):
                    diag_msg = f"{correction_rec.get('diagnostic_tag', '[AI已纠偏]')}: {correction_rec.get('reason', '')}"
                elif hasattr(correction_rec, "diagnostic_tag"):
                    diag_msg = f"{correction_rec.diagnostic_tag}: {correction_rec.reason}"
                elif correction_rec:
                    diag_msg = str(correction_rec)
                else:
                    diag_msg = "已由 AI 核心审查引擎执行绝对纠偏并剔除中转污染目录"
                group_item.setToolTip(1, f"【AI 绝对纠偏诊断】\n{diag_msg}")
            elif source == "AI":
                group_item.setForeground(1, QBrush(QColor("#0284C7")))  # 高亮天蓝白字
            elif "涉敏" in source or "降级" in source:
                group_item.setForeground(1, QBrush(QColor("#D96B16")))  # 高亮琥珀橙字
                group_item.setToolTip(1, "触发大模型内容安全审查 (422 Sensitive)，已安全保留本地离线启发式规则")
            else:
                group_item.setForeground(1, QBrush(QColor("#18181B")))
            group_item.setFont(1, font)
            
            # 第 2 列：目标规划路径 (采用 TreeInplaceItemDelegate 就地编辑，防清空 + 历史联想)
            target_path_str = group.get("target_root", "")
            group_item.setText(2, target_path_str)
            group_item.setForeground(2, QBrush(QColor("#D96B16")))
            group_item.setToolTip(2, f"{target_path_str}\n[双击或按 F2 就地微调修改]")
            
            # 第 3 列：识别依据（只显示依据后面的纯正文，不显示推荐细分子层级与前缀）
            rationale_text = str(group.get("rationale", "") or "").strip()
            for prefix_strip in ("识别依据:", "识别依据：", "依据理由:", "依据理由："):
                if prefix_strip in rationale_text:
                    rationale_text = rationale_text.split(prefix_strip, 1)[-1].strip()
            group_item.setText(3, rationale_text)
            group_item.setToolTip(3, rationale_text)
            
            # 第 4 列：数量 / 大小（优先从 group 元数据/子项累加，若为 0 则真实统计物理目录大小）
            grp_count = int(group.get("file_count") or 0) or len(sub_items)
            total_size = int(group.get("total_size") or group.get("size") or 0)
            if total_size <= 0:
                total_size = sum(int(s.get("size", 0) or 0) for s in sub_items)
            if total_size <= 0:
                probe_p = group.get("original_root") or (sub_items[0].get("source_path") if sub_items else "")
                if probe_p and os.path.isdir(probe_p):
                    from app.core.unified_scanner import fast_aggregate_directory
                    total_size, calc_files, _ = fast_aggregate_directory(probe_p, max_files_limit=50000)
                    if calc_files > 0:
                        grp_count = calc_files
                elif probe_p and os.path.isfile(probe_p):
                    try:
                        total_size = os.path.getsize(probe_p)
                    except OSError:
                        pass
            size_str = f"{grp_count:,} 项 ({format_size(total_size)})"
            group_item.setText(4, size_str)
            group_item.setTextAlignment(4, Qt.AlignRight | Qt.AlignVCenter)
            
            group_item.setText(5, f"{conf * 100:.0f}%")
            group_item.setTextAlignment(5, Qt.AlignCenter)
            
            group_item.setText(6, risk)
            group_item.setTextAlignment(6, Qt.AlignCenter)
            group_item.setForeground(6, QBrush(risk_color))
            
            action_text = group.get("action", "")
            group_item.setText(7, action_text)
            group_item.setTextAlignment(7, Qt.AlignCenter)
            if is_corrected or action_text == "已纠偏":
                group_item.setForeground(7, QBrush(QColor("#7C3AED")))
            
            task_info = f"R:{group.get('report_id','-')} | T:{group.get('task_id','-')}"
            group_item.setText(8, task_info)
            
            if sub_items:
                dummy = QTreeWidgetItem(group_item)
                dummy.setText(0, "加载中...")
                dummy.setFlags(dummy.flags() | Qt.ItemIsUserCheckable)
                dummy.setCheckState(0, init_check_state)
            
            # 关键：在添加 dummy 子项后重新强制设定顶级项的 CheckState，防止 Qt ItemIsAutoTristate 计算丢失复选框
            group_item.setCheckState(0, init_check_state)

        self._is_updating_checks = False
        self.tree.setUpdatesEnabled(True)
        # self.tree.expandToDepth(0)
        self.update_stats()


    def _is_unexpanded(self, item: QTreeWidgetItem) -> bool:
        """判断顶级节点是否尚处于分批延迟加载状态（未展开真实子节点）"""
        return item is not None and item.childCount() == 1 and item.child(0).text(0) == "加载中..."

    def get_selected_file_items(self) -> List[Dict[str, Any]]:
        """
        获取当前所有勾选的文件项。
        支持：
        1. 未展开的顶级分组节点（以顶级节点勾选状态为准，提取其 group['sub_items']）；
        2. 已展开的节点（以各个子项的逐项独立勾选状态为准，支持局部勾选/反选）。
        """
        selected_file_items = []

        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            u_data = item.data(0, Qt.UserRole) or {}
            if u_data.get("type") != "group":
                continue
            group = u_data.get("data", {})
            eff_cat = group.get("effective_category", group.get("suggested_category", ""))
            sub_items = group.get("sub_items", [])

            if self._is_unexpanded(item):
                if item.checkState(0) == Qt.Checked:
                    if sub_items:
                        for sub in sub_items:
                            selected_file_items.append({
                                "path": sub.get("original_path", ""),
                                "target_category": eff_cat,
                                "custom_target": sub.get("target_path", ""),
                                "size": sub.get("size", 0)
                            })
                    elif group.get("original_root"):
                        selected_file_items.append({
                            "path": group.get("original_root", ""),
                            "target_category": eff_cat,
                            "custom_target": group.get("target_root", ""),
                            "size": group.get("total_size", 0)
                        })
            else:
                for j in range(item.childCount()):
                    child = item.child(j)
                    c_data = child.data(0, Qt.UserRole) or {}
                    if c_data.get("type") == "file" and child.checkState(0) == Qt.Checked:
                        sub = c_data.get("data", {})
                        selected_file_items.append({
                            "path": sub.get("original_path", ""),
                            "target_category": eff_cat,
                            "custom_target": sub.get("target_path", ""),
                            "size": sub.get("size", 0)
                        })

        return selected_file_items
    def _set_all_checked_state(self, state: Any):
        if isinstance(state, bool):
            check_state = Qt.Checked if state else Qt.Unchecked
        elif isinstance(state, Qt.CheckState):
            check_state = state
        else:
            check_state = Qt.Checked if bool(state) else Qt.Unchecked

        self._is_updating_checks = True
        
        def recurse_check(item):
            item.setCheckState(0, check_state)
            for j in range(item.childCount()):
                recurse_check(item.child(j))
                
        for i in range(self.tree.topLevelItemCount()):
            recurse_check(self.tree.topLevelItem(i))
            
        self._is_updating_checks = False
        self.update_stats()


    @staticmethod
    def _sub_target_path(dest_obj: ArchiveDestinationPath, sub: dict, is_dir: bool) -> str:
        rel = sub.get("relative_path", "")
        if rel and is_dir:
            return dest_obj.relative_join(rel)
        return dest_obj.relative_join(sub.get("name", Path(rel).name if rel else "unnamed"))

    def _apply_group_destination_update(
        self,
        item: QTreeWidgetItem,
        u_data: dict,
        group: dict,
        dest_obj: ArchiveDestinationPath,
        new_cat: Optional[str] = None,
    ):
        new_target = str(dest_obj)
        is_dir = group.get("is_directory_group", True)
        group["target_root"] = new_target
        if new_cat is not None:
            group["effective_category"] = new_cat
            group["suggested_category"] = new_cat
            group["source"] = "User"
            group["require_confirmation"] = True
        item.setData(0, Qt.UserRole, u_data)

        for orig_g in self.classification_items:
            if orig_g.get("group_id") == group.get("group_id") or orig_g.get("original_root") == group.get("original_root"):
                orig_g["target_root"] = new_target
                orig_g["source"] = "User"
                orig_g["require_confirmation"] = True
                if new_cat is not None:
                    orig_g["effective_category"] = new_cat
                    orig_g["suggested_category"] = new_cat
                o_dir = orig_g.get("is_directory_group", True)
                for sub in orig_g.get("sub_items", []):
                    sub["target_path"] = self._sub_target_path(dest_obj, sub, o_dir)

        orig_root = group.get("original_root", "")
        item.setText(2, new_target)
        item.setText(1, f"{group.get('app_name', Path(orig_root).name)} [User]")
        item.setForeground(1, QBrush(QColor("#D97706")))

        for i in range(item.childCount()):
            child = item.child(i)
            c_data = child.data(0, Qt.UserRole)
            if c_data and c_data.get("type") == "file":
                sub = c_data["data"]
                sub["target_path"] = self._sub_target_path(dest_obj, sub, is_dir)
                child.setData(0, Qt.UserRole, c_data)
                child.setText(2, sub["target_path"])

        for sub in group.get("sub_items", []):
            sub["target_path"] = self._sub_target_path(dest_obj, sub, is_dir)

        HistorySuggestionProvider.record_path(new_target)
        pattern_name = group.get("name", Path(orig_root).name if orig_root else "")
        morph = MorphologyType.SEALED_COLLECTIVE if group.get("is_directory_group") else MorphologyType.INDEPENDENT_ASSET
        TopologyRoutingTable.instance().record_user_override(
            pattern_or_name=pattern_name,
            new_cat=new_cat if new_cat is not None else group.get("effective_category", group.get("suggested_category", "未分类/待人工确认")),
            new_target=new_target,
            morphology=morph,
        )
        self.tree.viewport().update()

    def _on_category_edited(self, item: QTreeWidgetItem, new_cat_name: str):
        """处理建议归档分类就地微调修改，基于 ArchiveDestinationPath 防重去冗余并全域同构级联更新"""
        u_data = item.data(0, Qt.UserRole)
        if not u_data or not new_cat_name:
            return
        item_type = u_data.get("type")
        if item_type == "group":
            group = u_data["data"]
            if new_cat_name == group.get("effective_category", group.get("suggested_category", "")):
                return
            dest_obj = ArchiveDestinationPath.build(
                dest_root=self.destination_root,
                category=new_cat_name,
                subpath=sanitize_subpath(group.get("recommended_subpath", "")),
                entity_name=Path(group.get("original_root", "")).name,
                is_dir=group.get("is_directory_group", True),
            )
            self._apply_group_destination_update(item, u_data, group, dest_obj, new_cat=new_cat_name)
        elif item_type == "file":
            sub = u_data["data"]
            sub["category"] = new_cat_name
            item.setText(2, new_cat_name)
            if sub.get("name"):
                TopologyRoutingTable.instance().record_user_override(
                    pattern_or_name=sub["name"],
                    new_cat=new_cat_name,
                    new_target=sub.get("target_path", ""),
                    morphology=MorphologyType.INDEPENDENT_ASSET,
                )
            self.tree.viewport().update()

    def _on_path_edited(self, item: QTreeWidgetItem, new_path_str: str):
        """处理目标规划路径就地微调修改，执行安全检验并全域同构级联更新"""
        u_data = item.data(0, Qt.UserRole)
        if not u_data or not new_path_str:
            return
        dest_obj = ArchiveDestinationPath(new_path_str)
        is_safe, reason = dest_obj.is_safe()
        if not is_safe:
            QMessageBox.warning(self, "规划路径不合法", f"所填写的归档规划路径存在安全风险: {reason}")
            return
        HistorySuggestionProvider.record_path(new_path_str)

        item_type = u_data.get("type")
        if item_type == "group":
            group = u_data["data"]
            if new_path_str != group.get("target_root", ""):
                self._apply_group_destination_update(item, u_data, group, dest_obj, new_cat=None)
        elif item_type == "file":
            sub = u_data["data"]
            sub["target_path"] = new_path_str
            item.setData(0, Qt.UserRole, u_data)
            item.setText(2, new_path_str)
            if sub.get("name"):
                TopologyRoutingTable.instance().record_user_override(
                    pattern_or_name=sub["name"],
                    new_cat=sub.get("category", "未分类/待人工确认"),
                    new_target=new_path_str,
                    morphology=MorphologyType.INDEPENDENT_ASSET,
                )
            self.tree.viewport().update()

    def _on_category_changed(self, group_item, new_cat_name):
        """向下兼容历史调用"""
        self._on_category_edited(group_item, new_cat_name)

    def _materialize_group_children(self, item: QTreeWidgetItem, progress=None, files_processed: int = 0) -> int:
        u_data = item.data(0, Qt.UserRole)
        if not u_data or u_data.get("type") != "group":
            return files_processed
        parent_check_state = item.checkState(0)
        item.removeChild(item.child(0))
        group = u_data["data"]
        risk = group.get("risk_level", "未知风险")
        risk_color = QColor("#15803D" if "低风险" in risk else ("#D97706" if "中风险" in risk else "#EF4444"))
        child_cat = group.get("effective_category", group.get("suggested_category", ""))
        action_txt = group.get("action", "")
        trace_txt = f"R:{group.get('report_id','-')} | T:{group.get('task_id','-')}"
        child_bg, child_fg = QBrush(QColor("#ECFDF3")), QBrush(QColor("#18181B"))
        cat_fg, path_fg, risk_fg = QBrush(QColor("#0284C7")), QBrush(QColor("#D96B16")), QBrush(risk_color)
        from app.utils.file_helper import format_size

        new_children = []
        for sub in group.get("sub_items", []):
            if progress and progress.wasCanceled():
                break
            ch = QTreeWidgetItem()
            ch.setFlags(ch.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate | Qt.ItemIsEditable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            ch.setCheckState(0, parent_check_state)
            ch.setData(0, Qt.UserRole, {"type": "file", "data": sub, "parent_group": group})
            vals = (sub.get("relative_path", ""), "-", sub.get("target_path", ""), "包含在目录单元中", format_size(sub.get("size", 0)), "-", risk, action_txt, trace_txt)
            for c_col, v in enumerate(vals):
                ch.setText(c_col, v)
                ch.setBackground(c_col, child_bg)
                ch.setForeground(c_col, child_fg)
            for c_col in (5, 6, 7):
                ch.setTextAlignment(c_col, Qt.AlignCenter)
            ch.setTextAlignment(4, Qt.AlignRight | Qt.AlignVCenter)
            ch.setForeground(2, path_fg)
            ch.setForeground(6, risk_fg)
            new_children.append(ch)
            if len(new_children) >= 500:
                item.addChildren(new_children)
                files_processed += len(new_children)
                new_children = []
                if progress:
                    progress.setValue(files_processed)
                if not os.environ.get("QT_QPA_PLATFORM"):
                    QApplication.processEvents()
        if new_children:
            item.addChildren(new_children)
            files_processed += len(new_children)
            if progress:
                progress.setValue(files_processed)
        return files_processed

    def _on_item_expanded(self, item):
        if item.childCount() == 1 and item.child(0).text(0) == "加载中...":
            u_data = item.data(0, Qt.UserRole)
            if not u_data or u_data.get("type") != "group":
                return
            total_files = len(u_data["data"].get("sub_items", []))
            progress = None
            if total_files > 500:
                progress = QProgressDialog("正在加载当前目录项...", "取消", 0, total_files, self)
                progress.setWindowTitle("节点展开")
                progress.setWindowModality(Qt.WindowModal)
                progress.setMinimumDuration(0)
            self.tree.setUpdatesEnabled(False)
            try:
                self._materialize_group_children(item, progress=progress)
            finally:
                self.tree.setUpdatesEnabled(True)
                if progress:
                    progress.setValue(total_files)

    def _expand_all_with_progress(self):
        try:
            self.tree.itemExpanded.disconnect(self._on_item_expanded)
        except RuntimeError:
            pass
        groups_to_expand = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount()) if not self.tree.topLevelItem(i).isExpanded()]
        if not groups_to_expand:
            self.tree.itemExpanded.connect(self._on_item_expanded)
            return

        total_files = sum(
            len((it.data(0, Qt.UserRole) or {}).get("data", {}).get("sub_items", []))
            for it in groups_to_expand
            if (it.data(0, Qt.UserRole) or {}).get("type") == "group"
        )
        progress = None
        if total_files > 500 and not os.environ.get("QT_QPA_PLATFORM"):
            progress = QProgressDialog("正在分批展开目录树...", "取消", 0, total_files, self)
            progress.setWindowTitle("批量展开")
            progress.setWindowModality(Qt.WindowModal)
            progress.setMinimumDuration(0)

        files_processed = 0
        self.tree.setUpdatesEnabled(False)
        try:
            for item in groups_to_expand:
                if progress and progress.wasCanceled():
                    break
                if item.childCount() == 1 and item.child(0).text(0) == "加载中...":
                    files_processed = self._materialize_group_children(item, progress=progress, files_processed=files_processed)
                item.setExpanded(True)
        finally:
            self.tree.setUpdatesEnabled(True)
            self.tree.itemExpanded.connect(self._on_item_expanded)
            if progress:
                progress.setValue(total_files)

    def _select_safe_only(self):
        self._is_updating_checks = True
        
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            u_data = item.data(0, Qt.UserRole) or {}
            if u_data.get("type") != "group":
                continue
            g_info = u_data.get("data", {})
            is_safe = (not g_info.get("require_confirmation", False)) and (g_info.get("confidence", 0) >= 0.7) and ("低风险" in g_info.get("risk_level", ""))
            target_state = Qt.Checked if is_safe else Qt.Unchecked
            
            item.setCheckState(0, target_state)
            for j in range(item.childCount()):
                item.child(j).setCheckState(0, target_state)
                
        self._is_updating_checks = False
        self.update_stats()


    def _schedule_update_stats(self, item, column):
        if column != 0: return
        if not hasattr(self, '_stats_timer'):
            from PySide6.QtCore import QTimer
            self._stats_timer = QTimer(self)
            self._stats_timer.setSingleShot(True)
            self._stats_timer.timeout.connect(self.update_stats)
        self._stats_timer.start(50) # 50ms debounce

    def update_stats(self):
        selected_items = self.get_selected_file_items()
        selected_count = len(selected_items)
        total_bytes = sum(it.get("size", 0) for it in selected_items)
        
        from app.utils.file_helper import format_size
        self.lbl_auto_checked.setText(f"已勾选: {selected_count}项 ({format_size(total_bytes)})")
        
        total_groups = len(self.classification_items)
        total_files = sum(g.get("file_count", len(g.get("sub_items", []))) for g in self.classification_items)
        need_conf_groups = sum(1 for g in self.classification_items if g.get("require_confirmation", False))
        if hasattr(self, "stats_label") and self.stats_label:
            self.stats_label.setText(
                f"待归档单元: <b>{total_groups}</b> 个目录/组 (共 <b>{total_files}</b> 个文件) | "
                f"需人工确认: <span style='color: {'#F59E0B' if need_conf_groups > 0 else '#10B981'}; font-weight: bold;'>{need_conf_groups} 组</span> | "
                f"已勾选: <span style='color: #1E9E5A; font-weight: bold;'>{selected_count} 个文件 ({format_size(total_bytes)})</span>"
            )

    def export_script(self):
        """仅导出执行批处理脚本"""
        selected_file_items = self.get_selected_file_items()

        if not selected_file_items:
            QMessageBox.warning(self, "提示", "未勾选任何文件！")
            return

        from pathlib import Path
        import os
        
        script_path, _ = QFileDialog.getSaveFileName(self, "保存批处理脚本", "DiskAnalyzer_Migration.bat", "Batch Files (*.bat)")
        if not script_path:
            return

        try:
            with open(script_path, "w", encoding="utf-8") as f:
                f.write("@echo off\n")
                f.write("chcp 65001 > nul\n")
                f.write("echo === 空间全景深度分析与冗余文件扫描 - 文件迁移脚本 ===\n\n")
                for item in selected_file_items:
                    src = os.path.normpath(item["path"])
                    custom_target = item.get("custom_target")
                    if custom_target:
                        dest = os.path.normpath(custom_target)
                    else:
                        dest = os.path.normpath(str(Path(self.destination_root) / item.get("target_category", "") / Path(src).name))
                    
                    dest_dir = os.path.dirname(dest)
                    f.write(f'if not exist "{dest_dir}" mkdir "{dest_dir}"\n')
                    f.write(f'move /Y "{src}" "{dest}"\n')
                
                f.write("\necho.\necho 迁移完成！\npause\n")
            
            QMessageBox.information(self, "导出成功", f"脚本已成功导出至：\n{script_path}")
            # Do not close dialog, let user decide if they want to exit
        except Exception as e:
            QMessageBox.critical(self, "导出失败", f"无法写入文件: {e}")

    def execute_migrate_selected(self):
        """将目录树中勾选的目录通过 NTFS Junction 无损迁移至目标盘"""
        from app.config import app_config
        from app.core.junction_migrator import JunctionMigrator
        from PySide6.QtWidgets import QFileDialog

        selected_dirs: List[Tuple[Any, Dict[str, Any], str]] = []
        for i in range(self.tree.topLevelItemCount()):
            top_item = self.tree.topLevelItem(i)
            if top_item.checkState(0) != Qt.Unchecked:
                u_data = top_item.data(0, Qt.UserRole) or {}
                grp = u_data.get("data", {}) if isinstance(u_data, dict) else {}
                orig_root = str(grp.get("original_root") or "").strip()
                if orig_root and os.path.isdir(orig_root):
                    selected_dirs.append((top_item, grp, orig_root))

        if not selected_dirs:
            QMessageBox.information(self, "提示", "请先勾选至少一个物理目录（NTFS 目录联接迁移仅支持目录）。")
            return

        dest_root = str(app_config.get("migration.default_data_dir", default=str(app_config.get("migration_dir", default="D:\\软件与文件迁移")))).strip()
        if not dest_root:
            dest_root = QFileDialog.getExistingDirectory(self, "选择迁移目标根目录")
        if not dest_root:
            return
        if QMessageBox.question(
            self, "确认无损迁移",
            f"将把勾选的 {len(selected_dirs)} 个目录无损迁移至:\n{dest_root}\n并在原路径保留透明 NTFS 目录联接，是否继续？",
            QMessageBox.Yes | QMessageBox.No,
        ) != QMessageBox.Yes:
            return

        check_locks = bool(app_config.get("migration.check_locks", default=True))
        use_recycle = bool(app_config.get("migration.use_recycle_bin", default=True))
        ok_items, migrated_paths, errs = [], [], []
        for top_item, grp, orig_root in selected_dirs:
            res = JunctionMigrator.migrate_directory(
                source_path=orig_root, dest_root=dest_root,
                item_name=str(grp.get("app_name") or os.path.basename(orig_root)),
                item_type="应用数据", check_locks=check_locks, use_recycle_bin=use_recycle,
            )
            if res.get("ok"):
                ok_items.append(top_item)
                migrated_paths.append(orig_root)
                for sub in grp.get("sub_items") or []:
                    sp = sub.get("source_path") or sub.get("path")
                    if sp:
                        migrated_paths.append(str(sp))
            else:
                errs.append(f"{os.path.basename(orig_root)}: {res.get('error')}")
        for it in ok_items:
            idx = self.tree.indexOfTopLevelItem(it)
            if idx >= 0:
                self.tree.takeTopLevelItem(idx)
        self.update_stats()
        if migrated_paths:
            self.migration_completed.emit(migrated_paths)
        if errs:
            QMessageBox.warning(self, "迁移结果", f"成功 {len(ok_items)} 项，失败 {len(errs)} 项：\n" + "\n".join(errs[:5]))
        else:
            QMessageBox.information(self, "迁移完成", f"✅ 成功无损迁移 {len(ok_items)} 个目录并建立 NTFS 目录联接！")

    def execute_archive(self):
        """收集勾选的项目并启动后台流式归档"""
        selected_file_items = self.get_selected_file_items()

        if not selected_file_items:
            QMessageBox.warning(self, "提示", "您尚未勾选任何需要归档的目录或文件！")
            return

        selected_groups_count = 0
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item.checkState(0) in (Qt.Checked, Qt.PartiallyChecked):
                selected_groups_count += 1

        total_bytes = sum(it.get("size", 0) for it in selected_file_items)
        reply = QMessageBox.question(
            self, "确认启动后台归档",
            f"已勾选 <b>{len(selected_file_items)}</b> 个文件 (共 {format_size(total_bytes)})\n"
            f"包含 <b>{selected_groups_count}</b> 个完整工具/目录处理单元。\n\n"
            f"目标根目录: <code>{self.destination_root}</code>\n"
            f"是否立即启动后台流式安全归档？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
        )
        if reply != QMessageBox.Yes:
            return

        self.btn_execute.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.status_label.setText("正在执行后台目录级安全归档...")

        report_id = ""
        scan_id = ""
        if hasattr(self, "classification_items") and self.classification_items and len(self.classification_items) > 0:
            report_id = self.classification_items[0].get("report_id", "")
            scan_id = self.classification_items[0].get("task_id", "")
        self.archive_worker = ArchiveWorker(
            file_items=selected_file_items,
            destination_root=self.destination_root,
            conflict_policy=self.conflict_policy,
            preserve_structure=True,
            report_id=report_id,
            scan_task_id=scan_id
        )
        from app.core.task_manager import global_task_manager, TaskType
        self.archive_task = global_task_manager.create_task(
            name=f"批量归档 ({len(selected_file_items)} 项)",
            task_type=TaskType.MIGRATION,
            worker=self.archive_worker
        )
        self.archive_worker.progress_signal.connect(self.on_archive_progress)
        self.archive_worker.finished_signal.connect(self.on_archive_finished)
        self.archive_worker.start()

    def on_archive_progress(self, cur, tot, speed, eta, proc_b, tot_b):
        pct = (cur / tot * 100.0) if tot > 0 else 0.0
        self.progress_bar.setValue(int(pct))
        self.status_label.setText(
            f"⚡ 正在归档: {cur}/{tot} ({format_size(proc_b)} / {format_size(tot_b)}) | 速度: {speed} | 预计剩余: {eta}s"
        )

    def on_archive_finished(self, all_success: bool, summary: dict):
        self.btn_execute.setEnabled(True)
        self.btn_cancel.setEnabled(True)
        self.last_manifest_path = summary.get("manifest_path", "")
        self.last_summary = summary

        msg = (
            f"🎉 智能目录归档已全部完成！\n"
            f"成功迁移: {summary['success_count']} 个文件\n"
            f"失败项: {summary['failed_count']} 个 | 跳过项: {summary['skipped_count']} 个\n"
            f"释放/迁移容量: {format_size(summary['archived_bytes'])}\n"
            f"回滚凭证: {Path(summary.get('manifest_path', '')).name}\n\n"
            f"是否立即在文件资源管理器中打开目标归档目录？"
        )
        reply = QMessageBox.question(self, "归档任务完成", msg, QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if reply == QMessageBox.Yes:
            if os.path.exists(self.destination_root):
                subprocess.Popen(f'explorer.exe "{os.path.normpath(self.destination_root)}"')

        self.accept()
