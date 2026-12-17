"""
AI 审查机制与全域生态拓扑路由联动管理子页面 (AI Audit & Topology Routing Page)
复用 _RoutingTableMixin，与全局拓扑路由知识库保持同构联动。
"""

import os
import time

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QMessageBox, QDoubleSpinBox, QCheckBox, QGroupBox,
)

from app.core.domain_models import TopologyRoutingTable, AIAuditPolicyConfig
from app.ui.components.routing_table_viewer import _RoutingTableMixin

_GROUP_QSS = (
    "QGroupBox { font-weight: bold; color: #D96B16; border: 1px solid #EAEAEF; border-radius: 6px; "
    "margin-top: 6px; padding-top: 10px; background-color: #FAFAFC; }"
    "QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }"
)
_INPUT_QSS = (
    "QLineEdit { background: #FFFFFF; color: #18181B; border: 1px solid #EAEAEF; border-radius: 4px; padding: 4px 8px; font-size: 12px; }"
    "QLineEdit:focus { border-color: #F08328; }"
)
_BTN_QSS = "background: #FFFFFF; color: #18181B; border: 1px solid #EAEAEF; border-radius: 4px; padding: 5px 12px; font-size: 12px;"
_TABLE_QSS = (
    "QTableWidget { background: #FFFFFF; color: #18181B; border: 1px solid #EAEAEF; border-radius: 4px; "
    "gridline-color: #F0F0F4; selection-background-color: #FFF3E6; selection-color: #18181B; font-size: 12px; }"
    "QHeaderView::section { background-color: #FFFFFF; color: #71717A; font-weight: bold; font-size: 12px; "
    "padding: 6px; border: none; border-right: 1px solid #EAEAEF; border-bottom: 1px solid #EAEAEF; }"
)


class AiAuditRoutingPage(_RoutingTableMixin, QWidget):
    """自动化中心 - AI审查与拓扑路由子视图"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.routing_table = TopologyRoutingTable.instance()
        self.policy_config = AIAuditPolicyConfig.get_instance()
        self.init_ui()
        self.refresh_table()

    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(14)

        header_box = QVBoxLayout()
        lbl_title = QLabel("🌐 AI 审查机制与全域生态拓扑路由 (AI Auditor & Topology Routing)")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: bold; color: #D96B16;")
        lbl_desc = QLabel("人为操控 AI 审查准则与自定义 Prompt，结合全局主路由知识库实现 0 Token 秒级精准归档。")
        lbl_desc.setStyleSheet("color: #71717A; font-size: 12px;")
        header_box.addWidget(lbl_title)
        header_box.addWidget(lbl_desc)
        main_layout.addLayout(header_box)

        # 1. AI 审查策略配置卡片
        policy_group = QGroupBox("⚙️ 人为可操控的 AI 审查与自省策略配置 (AI Audit Policy)")
        policy_group.setStyleSheet(_GROUP_QSS)
        policy_layout = QVBoxLayout(policy_group)
        policy_layout.setContentsMargins(12, 10, 12, 10)
        policy_layout.setSpacing(8)

        row1 = QHBoxLayout()
        self.chk_enabled = QCheckBox("启用 AI 智能审查机制 (AI Audit Engine Enabled)")
        self.chk_enabled.setStyleSheet("color: #18181B; font-size: 12px;")
        self.chk_enabled.setChecked(self.policy_config.enabled)
        row1.addWidget(self.chk_enabled)

        self.chk_strip = QCheckBox("严格剥离原材料与中转容器名 (如 '共用文件', 'Downloads', '待分类')")
        self.chk_strip.setStyleSheet("color: #18181B; font-size: 12px;")
        self.chk_strip.setChecked(self.policy_config.strict_strip_staging_containers)
        row1.addWidget(self.chk_strip)
        row1.addStretch()

        conf_lbl = QLabel("置信度阈值:")
        conf_lbl.setStyleSheet("color: #71717A; font-size: 12px;")
        self.spin_conf = QDoubleSpinBox()
        self.spin_conf.setRange(0.10, 1.00)
        self.spin_conf.setSingleStep(0.05)
        self.spin_conf.setValue(self.policy_config.confidence_threshold)
        self.spin_conf.setFixedWidth(75)
        self.spin_conf.setStyleSheet("background: #FFFFFF; color: #18181B; border: 1px solid #EAEAEF; border-radius: 4px; padding: 2px;")
        row1.addWidget(conf_lbl)
        row1.addWidget(self.spin_conf)
        policy_layout.addLayout(row1)

        row2 = QHBoxLayout()
        prompt_lbl = QLabel("自定义 Prompt 审查准则:")
        prompt_lbl.setStyleSheet("color: #71717A; font-size: 12px;")
        row2.addWidget(prompt_lbl)

        self.txt_prompt = QLineEdit(self.policy_config.custom_instruction_prompt)
        self.txt_prompt.setPlaceholderText("填入专属归档审计准则（例如：禁止在路径中保留临时批次编号，统一按财务年-月归类等）")
        self.txt_prompt.setStyleSheet(_INPUT_QSS)
        row2.addWidget(self.txt_prompt, 1)

        btn_reset_policy = QPushButton("恢复默认")
        btn_reset_policy.setStyleSheet("background: #FFFFFF; color: #71717A; border: 1px solid #EAEAEF; border-radius: 4px; padding: 4px 10px; font-size: 11px;")
        btn_reset_policy.clicked.connect(self._reset_policy_defaults)
        row2.addWidget(btn_reset_policy)

        btn_save_policy = QPushButton("💾 保存策略并生效")
        btn_save_policy.setStyleSheet("background: #F08328; color: white; font-weight: bold; border-radius: 4px; padding: 4px 14px; font-size: 12px;")
        btn_save_policy.clicked.connect(self._save_policy)
        row2.addWidget(btn_save_policy)
        policy_layout.addLayout(row2)

        self.lbl_policy_status = QLabel("🟢 AI 审查策略运行中：已启用")
        self.lbl_policy_status.setStyleSheet("color: #1E9E5A; font-size: 11px;")
        policy_layout.addWidget(self.lbl_policy_status)
        main_layout.addWidget(policy_group)

        # 2. 全局拓扑主路由知识库自省表格
        routing_group = QGroupBox("📚 全局拓扑主路由知识库自省管理 (Master Routing Table)")
        routing_group.setStyleSheet(_GROUP_QSS)
        routing_layout = QVBoxLayout(routing_group)
        routing_layout.setContentsMargins(12, 10, 12, 10)
        routing_layout.setSpacing(10)

        toolbar = QHBoxLayout()
        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("🔍 搜索特征模式、分类、模板或发布者...")
        self.edt_search.textChanged.connect(self.refresh_table)
        self.edt_search.setStyleSheet(_INPUT_QSS)
        toolbar.addWidget(self.edt_search, 2)

        self._init_filter_combos()
        combo_qss = "background: #FFFFFF; color: #18181B; border: 1px solid #EAEAEF; border-radius: 4px; padding: 4px 6px;"
        self.cbo_prov_filter.setStyleSheet(combo_qss)
        self.cbo_morph_filter.setStyleSheet(combo_qss)
        toolbar.addWidget(self.cbo_prov_filter, 1)
        toolbar.addWidget(self.cbo_morph_filter, 1)
        toolbar.addSpacing(6)

        for attr, text, slot, style, tip in (
            ("btn_add", "➕ 新增", self._add_rule, "background: #F08328; color: white; font-weight: bold; border-radius: 4px; padding: 5px 12px; font-size: 12px;", ""),
            ("btn_edit", "✏️ 编辑", self._edit_selected_rule, _BTN_QSS, ""),
            ("btn_del", "🗑️ 删除", self._delete_selected_rule, _BTN_QSS, ""),
            ("btn_import", "📥 导入", self._import_rules, _BTN_QSS, ""),
            ("btn_export", "📤 导出", self._export_rules, _BTN_QSS, ""),
            ("btn_refresh", "🔄", self.refresh_table, _BTN_QSS, "刷新规则列表"),
        ):
            btn = QPushButton(text)
            btn.setStyleSheet(style)
            if tip:
                btn.setToolTip(tip)
            btn.clicked.connect(slot)
            setattr(self, attr, btn)
            toolbar.addWidget(btn)
        routing_layout.addLayout(toolbar)

        self.lbl_stats = QLabel("当前主规则: 0 条")
        self.lbl_stats.setStyleSheet("color: #71717A; font-size: 12px;")
        routing_layout.addWidget(self.lbl_stats)

        self.table = self._create_routing_table_widget([
            "特征匹配模式 (Pattern)", "资产形态", "拓扑角色", "PE特征 / 发布者",
            "建议归档分类 (Category)", "目标规划模板", "知识来源 (Provenance)", "命中 / 时间",
        ], col0_width=190)
        self.table.setStyleSheet(_TABLE_QSS)
        routing_layout.addWidget(self.table, 1)

        tip_lbl = QLabel("🛡️ 顶格统治力法则：用户就地手动修改的规则为 USER_CONFIRMED (P1)，拥有最高统治优先级，永不被 AI 自动覆盖。")
        tip_lbl.setStyleSheet("color: #D96B16; font-size: 11px;")
        routing_layout.addWidget(tip_lbl)
        main_layout.addWidget(routing_group, 1)

    def _reset_policy_defaults(self):
        self.chk_enabled.setChecked(True)
        self.chk_strip.setChecked(True)
        self.spin_conf.setValue(0.85)
        self.txt_prompt.setText("")
        self._save_policy()

    def _save_policy(self):
        self.policy_config.enabled = self.chk_enabled.isChecked()
        self.policy_config.strict_strip_staging_containers = self.chk_strip.isChecked()
        self.policy_config.confidence_threshold = round(self.spin_conf.value(), 2)
        self.policy_config.custom_instruction_prompt = self.txt_prompt.text().strip()
        self.policy_config.save()
        status_text = "🟢 AI 审查策略运行中：已启用" if self.policy_config.enabled else "🟡 AI 审查策略已暂停"
        self.lbl_policy_status.setText(f"{status_text} (已落盘: {time.strftime('%H:%M:%S')})")
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QMessageBox.information(self, "策略已生效", "AI 审查机制与自定义 Prompt 策略已保存并全域即刻生效！")
