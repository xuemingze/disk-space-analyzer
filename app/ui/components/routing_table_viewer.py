"""
全局拓扑路由知识库与自省管理视图 (Topology Routing Table Viewer & AI Auditor)
包含：AIAuditPolicyDialog、RoutingRuleEditDialog、RoutingTableViewerDialog。
"""

import os
import time
import uuid
from pathlib import Path
from typing import List, Optional

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QMessageBox, QFileDialog, QComboBox, QTextEdit, QDoubleSpinBox, QCheckBox, QWidget,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QBrush

from app.core.domain_models import (
    TopologyRoutingTable, MasterRoutingRule, MorphologyType, KnowledgeProvenance,
    TopologyRole, AIAuditPolicyConfig,
)

_DIALOG_BASE_QSS = (
    "QDialog { background-color: #F7F7F8; color: #18181B; }"
    "QLabel { color: #27272A; font-size: 12px; }"
    "QLineEdit, QTextEdit, QDoubleSpinBox, QComboBox { background-color: #FFFFFF; color: #18181B; border: 1px solid #EAEAEF; border-radius: 4px; padding: 6px; font-size: 12px; }"
    "QLineEdit:focus, QTextEdit:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: #F08328; }"
    "QCheckBox { color: #27272A; font-size: 13px; spacing: 8px; }"
    "QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #E4E4E8; border-radius: 3px; background-color: #FFFFFF; }"
    "QCheckBox::indicator:checked { background-color: #F08328; border-color: #F08328; }"
    "QPushButton { background-color: #FFFFFF; color: #18181B; border: 1px solid #EAEAEF; border-radius: 4px; padding: 6px 14px; font-size: 12px; font-weight: 500; }"
    "QPushButton:hover { background-color: #EAEAEF; border-color: #F08328; }"
    "QPushButton#btn_primary { background-color: #F08328; color: #FFFFFF; font-weight: bold; border-color: #DF721A; }"
    "QPushButton#btn_primary:hover { background-color: #DF721A; }"
    "QTableWidget { background-color: #FFFFFF; color: #18181B; border: 1px solid #EAEAEF; border-radius: 4px; gridline-color: #F0F0F4; selection-background-color: #FFF3E6; selection-color: #18181B; font-size: 12px; }"
    "QHeaderView::section { background-color: #FFFFFF; color: #71717A; font-weight: bold; font-size: 12px; padding: 6px; border: none; border-right: 1px solid #EAEAEF; border-bottom: 1px solid #EAEAEF; }"
)

_MORPH_LABELS = {
    MorphologyType.INDEPENDENT_ASSET: "独立资产",
    MorphologyType.SEALED_COLLECTIVE: "密封集合",
    MorphologyType.LOOSE_MEDIA: "离散媒体",
}
_ROLE_LABELS = {
    TopologyRole.APP_COLLECTIVE: "软件集体",
    TopologyRole.STAGING_BUCKET: "中转容器",
}
_PROV_DISPLAY = {
    KnowledgeProvenance.USER_CONFIRMED: ("用户确认 (P1)", "#D97706"),
    KnowledgeProvenance.AI_LEARNED: ("AI自学 (P2)", "#0284C7"),
    KnowledgeProvenance.SYSTEM_BUILTIN: ("系统内置 (P3)", "#71717A"),
}


def _fill_combo(combo: QComboBox, items, selected=None):
    for label, val in items:
        combo.addItem(label, val)
    if selected is not None:
        for idx in range(combo.count()):
            if combo.itemData(idx) == selected:
                combo.setCurrentIndex(idx)
                break


class AIAuditPolicyDialog(QDialog):
    """AI 审查机制与自定义 Prompt 策略配置对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("⚙️ AI 审查机制与自省策略配置")
        self.resize(580, 480)
        self.setStyleSheet(_DIALOG_BASE_QSS)
        self.config = AIAuditPolicyConfig.get_instance()
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)

        title_lbl = QLabel("AI 核心编排审核与自省控制台")
        title_lbl.setStyleSheet("font-size: 16px; font-weight: bold; color: #D96B16;")
        layout.addWidget(title_lbl)

        desc_lbl = QLabel("配置 AI 自动审查算法。AI 负责对扫描路径进行深度语义研判与纠偏，并反哺主路由表。")
        desc_lbl.setStyleSheet("color: #71717A; font-size: 12px;")
        desc_lbl.setWordWrap(True)
        layout.addWidget(desc_lbl)

        self.chk_enabled = QCheckBox("启用 AI 智能审查机制 (AI Audit Engine Enabled)")
        self.chk_enabled.setChecked(self.config.enabled)
        layout.addWidget(self.chk_enabled)

        self.chk_strip = QCheckBox("严格剥离原材料与中转容器名 (如 '共用文件', 'Downloads', '待分类')")
        self.chk_strip.setChecked(self.config.strict_strip_staging_containers)
        layout.addWidget(self.chk_strip)

        conf_row = QHBoxLayout()
        conf_row.addWidget(QLabel("AI 审查与自沉淀置信度阈值 (Confidence Threshold):"))
        conf_row.addStretch()
        self.spin_conf = QDoubleSpinBox()
        self.spin_conf.setRange(0.10, 1.00)
        self.spin_conf.setSingleStep(0.05)
        self.spin_conf.setValue(self.config.confidence_threshold)
        self.spin_conf.setFixedWidth(100)
        conf_row.addWidget(self.spin_conf)
        layout.addLayout(conf_row)

        layout.addWidget(QLabel("自定义 AI 审查与自省提示词 (Prompt):"))
        self.txt_prompt = QTextEdit()
        self.txt_prompt.setPlaceholderText("可填入企业专属或个人自定义归档审计准则（例如：禁止在路径中保留临时批次编号，统一使用年-月归类等）")
        self.txt_prompt.setText(self.config.custom_instruction_prompt)
        self.txt_prompt.setMinimumHeight(120)
        layout.addWidget(self.txt_prompt)

        btn_bar = QHBoxLayout()
        btn_reset = QPushButton("恢复默认")
        btn_reset.clicked.connect(self._reset_defaults)
        btn_bar.addWidget(btn_reset)
        btn_bar.addStretch()

        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_bar.addWidget(btn_cancel)

        btn_save = QPushButton("保存并立即生效")
        btn_save.setObjectName("btn_primary")
        btn_save.clicked.connect(self._save)
        btn_bar.addWidget(btn_save)
        layout.addLayout(btn_bar)

    def _reset_defaults(self):
        self.chk_enabled.setChecked(True)
        self.chk_strip.setChecked(True)
        self.spin_conf.setValue(0.80)
        self.txt_prompt.setPlainText("")

    def _save(self):
        self.config.enabled = self.chk_enabled.isChecked()
        self.config.strict_strip_staging_containers = self.chk_strip.isChecked()
        self.config.confidence_threshold = round(self.spin_conf.value(), 2)
        self.config.custom_instruction_prompt = self.txt_prompt.toPlainText().strip()
        self.config.save()
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QMessageBox.information(self, "配置已保存", "AI 审查与自省策略配置已保存并立即生效。")
        self.accept()


class RoutingRuleEditDialog(QDialog):
    """强类型主路由规则添加/编辑对话框"""

    def __init__(self, rule: Optional[MasterRoutingRule] = None, parent=None):
        super().__init__(parent)
        self.rule = rule
        self.is_edit = rule is not None
        self.setWindowTitle("✏️ 编辑拓扑主路由规则" if self.is_edit else "➕ 新增拓扑主路由规则")
        self.resize(540, 420)
        self.setStyleSheet(_DIALOG_BASE_QSS + "QLabel { min-width: 90px; }")
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)

        title_lbl = QLabel("编辑主路由规则" if self.is_edit else "新增主路由规则")
        title_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #D96B16;")
        layout.addWidget(title_lbl)

        def _add_row(label: str, widget: QWidget):
            row = QHBoxLayout()
            row.addWidget(QLabel(label))
            row.addWidget(widget)
            layout.addLayout(row)

        self.edt_pattern = QLineEdit(self.rule.pattern if self.rule else "")
        self.edt_pattern.setPlaceholderText("例如: MotrixNext_*.exe, node_modules, WeChat.exe")
        _add_row("特征匹配模式:", self.edt_pattern)

        self.cbo_morph = QComboBox()
        _fill_combo(self.cbo_morph, [
            ("独立资产 (INDEPENDENT_ASSET)", MorphologyType.INDEPENDENT_ASSET),
            ("密封集合 (SEALED_COLLECTIVE)", MorphologyType.SEALED_COLLECTIVE),
            ("离散媒体 (LOOSE_MEDIA)", MorphologyType.LOOSE_MEDIA),
        ], self.rule.morphology if self.rule else None)
        _add_row("资产形态:", self.cbo_morph)

        self.cbo_role = QComboBox()
        _fill_combo(self.cbo_role, [
            ("独立软件集体 (APP_COLLECTIVE)", TopologyRole.APP_COLLECTIVE),
            ("中转容器 (STAGING_BUCKET)", TopologyRole.STAGING_BUCKET),
        ], self.rule.topology_role if self.rule else None)
        _add_row("拓扑角色:", self.cbo_role)

        self.edt_pe = QLineEdit(self.rule.pe_signature if self.rule and self.rule.pe_signature else "")
        self.edt_pe.setPlaceholderText("可选，如 Tencent, Microsoft Corporation, Adobe")
        _add_row("PE特征/发布者:", self.edt_pe)

        self.edt_cat = QLineEdit(self.rule.target_category if self.rule else "")
        self.edt_cat.setPlaceholderText("例如: 软件安装与程序 (Apps & Installers)")
        _add_row("建议归档分类:", self.edt_cat)

        self.edt_tpl = QLineEdit(self.rule.target_subpath_template if self.rule else "")
        self.edt_tpl.setPlaceholderText("可选细分子路径，如: 工具/网络传输")
        _add_row("规划路径模板:", self.edt_tpl)

        self.cbo_prov = QComboBox()
        _fill_combo(self.cbo_prov, [
            ("用户确认 (USER_CONFIRMED - P1顶格锁定)", KnowledgeProvenance.USER_CONFIRMED),
            ("AI自学 (AI_LEARNED - P2)", KnowledgeProvenance.AI_LEARNED),
            ("系统内置 (SYSTEM_BUILTIN - P3)", KnowledgeProvenance.SYSTEM_BUILTIN),
        ], self.rule.provenance if self.rule else KnowledgeProvenance.USER_CONFIRMED)
        _add_row("知识来源:", self.cbo_prov)

        layout.addStretch()
        btn_bar = QHBoxLayout()
        btn_bar.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_bar.addWidget(btn_cancel)
        btn_ok = QPushButton("确定保存")
        btn_ok.setObjectName("btn_primary")
        btn_ok.clicked.connect(self._on_confirm)
        btn_bar.addWidget(btn_ok)
        layout.addLayout(btn_bar)

    def _on_confirm(self):
        pat = self.edt_pattern.text().strip()
        cat = self.edt_cat.text().strip()
        if not pat or not cat:
            QMessageBox.warning(self, "校验失败", "特征匹配模式不能为空。" if not pat else "建议归档分类不能为空。")
            return

        raw_morph, raw_role, raw_prov = self.cbo_morph.currentData(), self.cbo_role.currentData(), self.cbo_prov.currentData()
        self.result_rule = MasterRoutingRule(
            rule_id=self.rule.rule_id if self.rule else str(uuid.uuid4())[:8],
            pattern=pat,
            pe_signature=self.edt_pe.text().strip(),
            morphology=raw_morph if isinstance(raw_morph, MorphologyType) else MorphologyType(raw_morph),
            topology_role=raw_role if isinstance(raw_role, TopologyRole) else TopologyRole(raw_role),
            target_category=cat,
            target_subpath_template=self.edt_tpl.text().strip(),
            provenance=raw_prov if isinstance(raw_prov, KnowledgeProvenance) else KnowledgeProvenance(raw_prov),
            hit_count=self.rule.hit_count if self.rule else 1,
            updated_at=time.time(),
        )
        self.accept()


class _RoutingTableMixin:
    """共享主路由规则表格配置、过滤渲染与 CRUD/导入导出逻辑"""

    def _init_filter_combos(self):
        self.cbo_prov_filter = QComboBox()
        _fill_combo(self.cbo_prov_filter, [
            ("全部来源", ""),
            ("用户确认 (USER_CONFIRMED)", KnowledgeProvenance.USER_CONFIRMED.value),
            ("AI自学 (AI_LEARNED)", KnowledgeProvenance.AI_LEARNED.value),
            ("系统内置 (SYSTEM_BUILTIN)", KnowledgeProvenance.SYSTEM_BUILTIN.value),
        ])
        self.cbo_prov_filter.currentIndexChanged.connect(self.refresh_table)

        self.cbo_morph_filter = QComboBox()
        _fill_combo(self.cbo_morph_filter, [
            ("全部形态", ""),
            ("独立资产", MorphologyType.INDEPENDENT_ASSET.value),
            ("密封集合", MorphologyType.SEALED_COLLECTIVE.value),
            ("离散媒体", MorphologyType.LOOSE_MEDIA.value),
        ])
        self.cbo_morph_filter.currentIndexChanged.connect(self.refresh_table)

    def _create_routing_table_widget(self, headers: List[str], col0_width: int = 180) -> QTableWidget:
        tbl = QTableWidget()
        tbl.setColumnCount(8)
        tbl.setHorizontalHeaderLabels(headers)
        tbl.verticalHeader().setVisible(False)
        tbl.verticalHeader().setDefaultSectionSize(44)
        tbl.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tbl.doubleClicked.connect(self._edit_selected_rule)
        hh = tbl.horizontalHeader()
        for col, width in enumerate((col0_width, 90, 110, 130, 160, None, 120, 110)):
            hh.setSectionResizeMode(col, QHeaderView.Stretch if width is None else QHeaderView.Interactive)
            if width is not None:
                tbl.setColumnWidth(col, width)
        return tbl

    def refresh_table(self):
        """重新加载主路由规则并刷新表格呈现"""
        rules = self.routing_table.get_master_rules()
        search_kw = self.edt_search.text().strip().lower()
        prov_filter = self.cbo_prov_filter.currentData()
        morph_filter = self.cbo_morph_filter.currentData()

        filtered: List[MasterRoutingRule] = []
        counts = {KnowledgeProvenance.USER_CONFIRMED: 0, KnowledgeProvenance.AI_LEARNED: 0}
        sys_cnt = 0
        for r in rules:
            if r.provenance in counts:
                counts[r.provenance] += 1
            else:
                sys_cnt += 1
            prov_v = r.provenance.value if isinstance(r.provenance, KnowledgeProvenance) else str(r.provenance)
            morph_v = r.morphology.value if isinstance(r.morphology, MorphologyType) else str(r.morphology)
            role_v = r.topology_role.value if isinstance(r.topology_role, TopologyRole) else str(r.topology_role)
            if (prov_filter and prov_v != prov_filter) or (morph_filter and morph_v != morph_filter):
                continue
            if search_kw and search_kw not in f"{r.pattern} {r.target_category} {r.target_subpath_template} {r.pe_signature or ''} {role_v}".lower():
                continue
            filtered.append(r)

        filtered.sort(key=lambda item: item.priority_sort_key())
        self.lbl_stats.setText(
            f"主规则总计: <b>{len(rules)}</b> 条 (当前筛选呈现: {len(filtered)} 条) | "
            f"<span style='color: #F59E0B;'>用户锁定: {counts[KnowledgeProvenance.USER_CONFIRMED]}</span> | "
            f"<span style='color: #D96B16;'>AI自学: {counts[KnowledgeProvenance.AI_LEARNED]}</span> | "
            f"<span style='color: #71717A;'>内置: {sys_cnt}</span>"
        )

        self.table.setRowCount(len(filtered))
        for row_idx, r in enumerate(filtered):
            prov_text, prov_color = _PROV_DISPLAY.get(r.provenance, ("系统内置 (P3)", "#71717A"))
            up_time = time.strftime("%m-%d %H:%M", time.localtime(r.updated_at)) if r.updated_at else "-"
            cells = (
                (f"🏷️ {r.pattern}", None, None, f"规则 ID: {r.rule_id}\n模式: {r.pattern}"),
                (_MORPH_LABELS.get(r.morphology, str(getattr(r.morphology, "value", r.morphology))), Qt.AlignCenter, None, ""),
                (_ROLE_LABELS.get(r.topology_role, str(getattr(r.topology_role, "value", r.topology_role))), Qt.AlignCenter, None, ""),
                (r.pe_signature or "-", None, None, r.pe_signature or ""),
                (r.target_category, None, "#0284C7", r.target_category),
                (r.target_subpath_template or "-", None, None, r.target_subpath_template or ""),
                (prov_text, Qt.AlignCenter, prov_color, ""),
                (f"{r.hit_count}次 | {up_time}", Qt.AlignCenter, None, ""),
            )
            for col, (text, align, color, tip) in enumerate(cells):
                it = QTableWidgetItem(text)
                if col == 0:
                    it.setData(Qt.UserRole, r)
                if align:
                    it.setTextAlignment(align)
                if color:
                    it.setForeground(QBrush(QColor(color)))
                if tip:
                    it.setToolTip(tip)
                self.table.setItem(row_idx, col, it)

    def _get_selected_rule(self) -> Optional[MasterRoutingRule]:
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return item.data(Qt.UserRole) if item else None

    def _open_rule_editor(self, rule: Optional[MasterRoutingRule] = None):
        dlg = RoutingRuleEditDialog(rule, self)
        if dlg.exec() == QDialog.Accepted and hasattr(dlg, "result_rule"):
            self.routing_table.upsert_master_rule(dlg.result_rule, force_override=True)
            self.refresh_table()

    def _add_rule(self):
        self._open_rule_editor(None)

    def _edit_selected_rule(self):
        rule = self._get_selected_rule()
        if not rule:
            if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                QMessageBox.information(self, "提示", "请先在列表中选中一条需要编辑的主路由规则。")
            return
        self._open_rule_editor(rule)

    def _delete_selected_rule(self):
        rule = self._get_selected_rule()
        if not rule:
            if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                QMessageBox.information(self, "提示", "请先在列表中选中一条需要删除的主路由规则。")
            return
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            if QMessageBox.question(
                self, "确认删除",
                f"确定要删除主路由规则「{rule.pattern}」吗？\n删除后该规则将不再参与秒级路由命中。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
        self.routing_table.delete_master_rule(rule.pattern)
        self.refresh_table()

    def _import_rules(self):
        path_str, _ = QFileDialog.getOpenFileName(
            self, "选择要导入的主路由规则 JSON 文件", "", "JSON Files (*.json);;All Files (*)"
        )
        if not path_str:
            return
        strategy = "merge"
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            msg = QMessageBox(self)
            msg.setWindowTitle("选择导入策略")
            msg.setText("请选择主路由规则的导入策略：\n\n1. 增量合并 (Merge)：保留现有规则，仅更新或添加外部规则；\n2. 完全覆盖 (Overwrite)：清空当前主路由规则，完全采用文件内容。")
            msg.addButton("增量合并 (推荐)", QMessageBox.AcceptRole)
            btn_overwrite = msg.addButton("完全覆盖", QMessageBox.DestructiveRole)
            btn_cancel = msg.addButton("取消", QMessageBox.RejectRole)
            msg.exec()
            if msg.clickedButton() == btn_cancel:
                return
            strategy = "overwrite" if msg.clickedButton() == btn_overwrite else "merge"
        imported_cnt, overwrote_cnt = self.routing_table.import_master_rules(Path(path_str), strategy=strategy)
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QMessageBox.information(self, "导入完成", f"主路由规则导入完成！\n新增规则: {imported_cnt} 条\n覆盖/更新规则: {overwrote_cnt} 条")
        self.refresh_table()

    def _export_rules(self):
        path_str, _ = QFileDialog.getSaveFileName(
            self, "保存主路由规则 JSON 文件", "master_routing_rules_export.json", "JSON Files (*.json);;All Files (*)"
        )
        if not path_str:
            return
        ok = self.routing_table.export_master_rules(Path(path_str))
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            if ok:
                QMessageBox.information(self, "导出成功", f"主路由规则已成功导出至:\n{path_str}")
            else:
                QMessageBox.critical(self, "导出失败", "导出主路由规则发生异常，请检查写入权限。")


class RoutingTableViewerDialog(_RoutingTableMixin, QDialog):
    """全局拓扑路由知识库与自省管理对话框 (44px 固定行高铁律)"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("🌐 全局拓扑路由知识库与自省管理")
        self.resize(1060, 640)
        self.setStyleSheet(_DIALOG_BASE_QSS)
        self.routing_table = TopologyRoutingTable.instance()
        self.init_ui()
        self.refresh_table()

    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(18, 16, 18, 16)
        main_layout.setSpacing(12)

        top_bar = QHBoxLayout()
        title_box = QVBoxLayout()
        lbl_title = QLabel("🌐 全局拓扑路由知识库与自省管理")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: bold; color: #D96B16;")
        self.lbl_stats = QLabel("当前主规则: 0 条")
        self.lbl_stats.setStyleSheet("color: #71717A; font-size: 12px;")
        title_box.addWidget(lbl_title)
        title_box.addWidget(self.lbl_stats)
        top_bar.addLayout(title_box)
        top_bar.addStretch()

        for attr, text, tip, slot in (
            ("btn_ai_audit", "⚙️ AI 审查配置", "配置 AI 审查策略、置信度阈值与自定义 Prompt", self._open_ai_audit_policy),
            ("btn_import", "📥 导入规则", "从 JSON 文件导入主路由表 (支持增量合并或完全覆盖)", self._import_rules),
            ("btn_export", "📤 导出规则", "将全量主路由表与拓扑规则导出为标准 JSON 备份", self._export_rules),
            ("btn_refresh", "🔄 刷新", "", self.refresh_table),
        ):
            btn = QPushButton(text)
            if tip:
                btn.setToolTip(tip)
            btn.clicked.connect(slot)
            setattr(self, attr, btn)
            top_bar.addWidget(btn)
        main_layout.addLayout(top_bar)

        filter_bar = QHBoxLayout()
        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("🔍 搜索特征模式、分类、角色或发布者...")
        self.edt_search.textChanged.connect(self.refresh_table)
        filter_bar.addWidget(self.edt_search, 2)

        self._init_filter_combos()
        filter_bar.addWidget(self.cbo_prov_filter, 1)
        filter_bar.addWidget(self.cbo_morph_filter, 1)
        filter_bar.addSpacing(10)

        for attr, text, slot, primary in (
            ("btn_add", "➕ 新增规则", self._add_rule, True),
            ("btn_edit", "✏️ 编辑选中", self._edit_selected_rule, False),
            ("btn_delete", "🗑️ 删除选中", self._delete_selected_rule, False),
        ):
            btn = QPushButton(text)
            if primary:
                btn.setObjectName("btn_primary")
            btn.clicked.connect(slot)
            setattr(self, attr, btn)
            filter_bar.addWidget(btn)
        main_layout.addLayout(filter_bar)

        self.table = self._create_routing_table_widget([
            "特征模式 (Pattern)", "资产形态", "拓扑角色", "PE特征 / 发布者",
            "建议分类 (Category)", "规划子路径模板", "知识来源 (Provenance)", "命中 / 时间",
        ], col0_width=180)
        main_layout.addWidget(self.table, 1)

        bottom_bar = QHBoxLayout()
        tip_lbl = QLabel("🛡️ 铁律说明：用户就地手动修改的规则具有最高优先级 (USER_CONFIRMED)，绝对锁定且永不被 AI 自学覆盖。")
        tip_lbl.setStyleSheet("color: #D96B16; font-size: 11px;")
        bottom_bar.addWidget(tip_lbl)
        bottom_bar.addStretch()
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        bottom_bar.addWidget(btn_close)
        main_layout.addLayout(bottom_bar)

    def _open_ai_audit_policy(self):
        """打开 AI 审查与自省策略配置对话框"""
        AIAuditPolicyDialog(self).exec()
