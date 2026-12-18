"""
app/ui/app_manager_view.py
左侧一级导航看板:「🎯 软件与应用管理 (App Manager)」
全量聚合呈现已识别软件集合 (注册表 + 系统原生内置组件 + 用户收拢沉淀自定义)
严格遵循《列表与表格模块 UI 设计铁律》:
- 表格垂直表头锁死 44px 行高 (setDefaultSectionSize(44) + QHeaderView.Fixed)
- 列宽清晰分层
- 操作按钮独立 QWidget 居中包装，高度固定 28px 保底
- 列表双击直接在资源管理器中打开物理目录
"""
import json
import os
from typing import Any, Dict, List, Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QFrame, QMessageBox, QFileDialog, QComboBox,
    QAbstractItemView, QStackedWidget, QCheckBox
)
from PySide6.QtCore import Qt, Signal, QTimer, QThread
from PySide6.QtGui import QColor

from app.core.registry_detector import RegistryAppDetector, InstalledAppInfo
from app.core.asset_promoter import AssetPromoterService
from app.core.offline_rules import (
    SOFTWARE_FUNCTION_CATEGORIES, GAME_GENRE_CATEGORIES,
    assess_local_uninstall_risk, add_to_system_blacklist,
    remove_from_system_blacklist, is_in_system_blacklist,
)
from app.core.software_catalog import (
    match_software_catalog,
    sync_ai_classification_to_catalog,
    _PLATFORM_JSON_PATH,
)
from app.core.platform_crawler import update_platform_catalog_from_web, is_platform_auto_update_due
from app.core.events import event_bus
from app.config import app_config


class BatchAIAppJudgeWorker(QThread):
    progress_signal = Signal(int, int, str)
    finished_signal = Signal(int)

    def __init__(self, apps: List[InstalledAppInfo], parent=None):
        super().__init__(parent)
        self.apps = list(apps)

    def run(self):
        from app.core.ai_service import AIService
        llm_cfg = app_config.get("llm", default={}) or {}
        base_url = str(llm_cfg.get("base_url") or "")
        api_key = str(llm_cfg.get("api_key") or "")
        model = str(llm_cfg.get("model") or "gpt-4o-mini")
        updated = 0
        total = len(self.apps)
        for idx, app_info in enumerate(self.apps, start=1):
            self.progress_signal.emit(idx, total, app_info.name)
            try:
                res = AIService.analyze_directory_or_app_with_ai(
                    base_url=base_url, api_key=api_key, model=model,
                    target_path=app_info.install_root,
                )
                sub_c = str(res.get("sub_category") or "").strip()
                if not sub_c:
                    sug = str(res.get("suggested_category") or "")
                    sub_c = sug.split("·")[0].strip() if "·" in sug else sug
                if sub_c:
                    sync_ai_classification_to_catalog(
                        name=app_info.name,
                        path=app_info.install_root,
                        sub_category=sub_c,
                        official_name=str(res.get("official_name") or ""),
                    )
                    updated += 1
            except Exception:
                continue
        self.finished_signal.emit(updated)


class PlatformCatalogCrawlWorker(QThread):
    progress_signal = Signal(str)
    finished_signal = Signal(dict)
    failed_signal = Signal(str)

    def run(self):
        try:
            res = update_platform_catalog_from_web(progress_cb=self.progress_signal.emit)
            self.finished_signal.emit(res)
        except Exception as e:
            self.failed_signal.emit(str(e))


class AppManagerView(QWidget):
    """🎯 软件与应用管理一级看板"""

    PAGE_SIZE = 60

    def __init__(self, parent=None):
        super().__init__(parent)
        self.all_apps: List[InstalledAppInfo] = []
        self._filtered_apps: List[InstalledAppInfo] = []
        self._current_page: int = 0
        self._show_all_rows: bool = False
        self._all_filtered_selected: bool = False
        self._source_scope: str = "all"  # all | custom | system
        self._ai_subcat_overrides: Dict[str, str] = {}
        self._batch_worker: Optional[BatchAIAppJudgeWorker] = None
        self._crawl_worker: Optional[PlatformCatalogCrawlWorker] = None
        self._dirty: bool = False
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(120)
        self._filter_timer.timeout.connect(self._apply_filter_now)
        self._init_ui()
        self.reload_apps()

        # 接入全局沉淀事件与扫描自动下沉事件，一改俱改、实时同步
        AssetPromoterService.instance().collective_promoted.connect(self._on_collective_promoted)
        event_bus.app_topology_updated.connect(self._on_app_topology_updated)
        QTimer.singleShot(3000, self._check_auto_platform_update)

    def _init_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        self.sub_stack = QStackedWidget()
        root_layout.addWidget(self.sub_stack)

        # 子页 0/1 共用：用户沉淀 & 系统自查应用列表页
        apps_page = QWidget()
        layout = QVBoxLayout(apps_page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        # 头部说明与摘要栏
        top_box = QHBoxLayout()
        header_box = QVBoxLayout()
        self.lbl_page_title = QLabel("🎯 软件与应用识别管理 (Installed Apps & Collective Rules)")
        self.lbl_page_title.setStyleSheet("font-size: 22px; font-weight: 700; color: #18181B;")
        self.lbl_page_desc = QLabel(
            "融合系统自带应用自查、软件下载平台目录与用户沉淀，作为 AI 协同研判与知识反哺基态。\n"
            "双击任意条目可直接在资源管理器中打开物理根目录；支持 Ctrl/Shift 多选、选择全部与批量 AI 研判实时同步。"
        )
        self.lbl_page_desc.setStyleSheet("font-size: 12.5px; color: #6E6E77; line-height: 140%;")
        header_box.addWidget(self.lbl_page_title)
        header_box.addWidget(self.lbl_page_desc)
        top_box.addLayout(header_box)
        top_box.addStretch()

        self.lbl_stats = QLabel("已收录 0 款应用")
        self.lbl_stats.setStyleSheet(
            "background-color: #f0fdf4; color: #166534; border: 1px solid #bbf7d0; "
            "border-radius: 6px; padding: 6px 14px; font-weight: bold; font-size: 12px;"
        )
        top_box.addWidget(self.lbl_stats)
        layout.addLayout(top_box)

        # 工具栏 (搜索 + 添加 + 刷新)
        tool_bar = QHBoxLayout()
        tool_bar.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("🔍 快速搜索应用名称、物理根路径或发布商...")
        self.search_input.setFixedHeight(32)
        self.search_input.textChanged.connect(self._schedule_filter)
        tool_bar.addWidget(self.search_input, 1)

        self.cbo_func_filter = QComboBox()
        self.cbo_func_filter.setFixedHeight(32)
        self.cbo_func_filter.addItem("全部分类/风险", "")
        self.cbo_func_filter.addItem("🛡️ 系统高危依赖", "__high_risk__")
        self.cbo_func_filter.addItem("🚫 已在黑名单", "__blacklisted__")
        for c in SOFTWARE_FUNCTION_CATEGORIES:
            self.cbo_func_filter.addItem(f"软件 · {c}", c)
        for g in GAME_GENRE_CATEGORIES:
            self.cbo_func_filter.addItem(f"游戏 · {g}", g)
        self.cbo_func_filter.currentIndexChanged.connect(lambda: self._apply_filter(self.search_input.text()))
        tool_bar.addWidget(self.cbo_func_filter)

        self.btn_add_folder = QPushButton("➕ 添加独立应用目录...")
        self.btn_add_folder.setFixedHeight(32)
        self.btn_add_folder.setStyleSheet("background-color: #F08328; color: #FFFFFF; border: none; border-radius: 8px; font-weight: 600; padding: 0 14px;")
        self.btn_add_folder.clicked.connect(self._on_add_folder_clicked)
        tool_bar.addWidget(self.btn_add_folder)

        self.btn_reload = QPushButton("🔄 系统自查更新")
        self.btn_reload.setFixedHeight(32)
        self.btn_reload.setStyleSheet("background-color: #F4F4F6; color: #27272A; border: 1px solid #E4E4E8; border-radius: 8px; padding: 0 12px;")
        self.btn_reload.setToolTip("通过系统自带应用自查（注册表/内置/App Paths）与软件平台库刷新列表")
        self.btn_reload.clicked.connect(self._on_self_check_update_clicked)
        tool_bar.addWidget(self.btn_reload)

        self.btn_clear_all = QPushButton("🗑️ 清空全部")
        self.btn_clear_all.setFixedHeight(32)
        self.btn_clear_all.setStyleSheet("background-color: #FEF2F2; color: #DC2626; border: 1px solid #FCA5A5; border-radius: 8px; padding: 0 12px; font-weight: 600;")
        self.btn_clear_all.setToolTip("一键清空当前应用管理列表，可通过「系统自查更新」随时重建")
        self.btn_clear_all.clicked.connect(self._on_clear_all_clicked)
        tool_bar.addWidget(self.btn_clear_all)

        self.btn_ai_insights = QPushButton("🤖 AI 智能应用研判")
        self.btn_ai_insights.setFixedHeight(32)
        self.btn_ai_insights.setStyleSheet(
            "QPushButton { background-color: #FFF3E6; color: #D96B16; border: 1px solid #FCD8B6; border-radius: 8px; font-weight: 600; padding: 0 14px; }"
            "QPushButton:hover { background-color: #FFE7CE; }"
        )
        self.btn_ai_insights.clicked.connect(self._on_ai_insights_clicked)
        tool_bar.addWidget(self.btn_ai_insights)

        layout.addLayout(tool_bar)

        # 批量操作与多选提示条（支持 Ctrl/Shift 一键连选）
        batch_bar = QHBoxLayout()
        batch_bar.setSpacing(8)
        self.lbl_sel_info = QLabel("已选 0 项（支持 Ctrl 多选 / Shift 连选）")
        self.lbl_sel_info.setStyleSheet("color: #6E6E77; font-size: 12px;")
        batch_bar.addWidget(self.lbl_sel_info)

        def _mk_batch_btn(text: str, slot, style: str) -> QPushButton:
            b = QPushButton(text)
            b.setFixedHeight(26)
            b.setStyleSheet(style)
            b.clicked.connect(slot)
            batch_bar.addWidget(b)
            return b

        _mk_batch_btn("选择全部", self._select_all_filtered, "background:#F4F4F6;color:#27272A;border:1px solid #E4E4E8;border-radius:6px;padding:0 10px;font-size:11.5px;font-weight:600;")
        self.btn_batch_ai = _mk_batch_btn("🤖 批量研判", self._batch_ai_judge_selected, "background:#EFF6FF;color:#2563EB;border:1px solid #BFDBFE;border-radius:6px;padding:0 10px;font-size:11.5px;font-weight:600;")
        _mk_batch_btn("🚚 批量迁移", self._batch_migrate_selected_apps, "background:#ECFDF5;color:#15803D;border:1px solid #BBF7D0;border-radius:6px;padding:0 10px;font-size:11.5px;font-weight:600;")
        _mk_batch_btn("🛡️ 批量拉黑", self._batch_blacklist_selected, "background:#FFF3E6;color:#D96B16;border:1px solid #FCD8B6;border-radius:6px;padding:0 10px;font-size:11.5px;font-weight:600;")
        _mk_batch_btn("🔓 批量解禁", self._batch_unblacklist_selected, "background:#FEF2F2;color:#DC2626;border:1px solid #FCA5A5;border-radius:6px;padding:0 10px;font-size:11.5px;")
        _mk_batch_btn("🗑️ 批量移除", self._batch_remove_selected, "background:#F4F4F6;color:#DC2626;border:1px solid #E4E4E8;border-radius:6px;padding:0 10px;font-size:11.5px;")
        batch_bar.addStretch()

        self.btn_prev_page = _mk_batch_btn("◀ 上一页", lambda: self._change_page(-1), "background:#F4F4F6;color:#27272A;border:1px solid #E4E4E8;border-radius:6px;padding:0 10px;font-size:11.5px;")
        self.lbl_page_info = QLabel("第 1 / 1 页")
        self.lbl_page_info.setStyleSheet("color: #52525B; font-size: 12px; font-weight: 600;")
        batch_bar.addWidget(self.lbl_page_info)
        self.btn_next_page = _mk_batch_btn("下一页 ▶", lambda: self._change_page(1), "background:#F4F4F6;color:#27272A;border:1px solid #E4E4E8;border-radius:6px;padding:0 10px;font-size:11.5px;")
        self.btn_toggle_all = _mk_batch_btn("显示全部", self._toggle_show_all, "background:#F4F4F6;color:#27272A;border:1px solid #E4E4E8;border-radius:6px;padding:0 10px;font-size:11.5px;")
        layout.addLayout(batch_bar)

        # 全量软件资产表格 - 严格遵循 UI 铁律
        self.table_apps = QTableWidget()
        self.table_apps.setColumnCount(6)
        self.table_apps.setHorizontalHeaderLabels([
            "序号", "应用 / 实体名称", "来源类别", "发布商 / 版本", "物理安装根路径", "操作"
        ])
        self.table_apps.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table_apps.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table_apps.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_apps.setWordWrap(False)
        self.table_apps.setTextElideMode(Qt.ElideRight)
        self.table_apps.itemSelectionChanged.connect(self._on_selection_changed)

        # 铁律 1: 锁死 44px 行高
        vh = self.table_apps.verticalHeader()
        vh.setDefaultSectionSize(44)
        vh.setSectionResizeMode(QHeaderView.Fixed)
        vh.setVisible(False)

        # 铁律 2: 列宽分层（确保名称完整显示且操作按钮不挤压）
        hh = self.table_apps.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.table_apps.setColumnWidth(0, 52)
        hh.setSectionResizeMode(1, QHeaderView.Interactive)
        self.table_apps.setColumnWidth(1, 250)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)
        self.table_apps.setColumnWidth(2, 155)
        hh.setSectionResizeMode(3, QHeaderView.Interactive)
        self.table_apps.setColumnWidth(3, 145)
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        hh.setSectionResizeMode(5, QHeaderView.Fixed)
        self.table_apps.setColumnWidth(5, 266)

        # 绑定双击事件：直接打开物理目录
        self.table_apps.cellDoubleClicked.connect(self._on_cell_double_clicked)

        layout.addWidget(self.table_apps)
        self.sub_stack.addWidget(apps_page)

        # 子页 2：软件下载平台抓取与 AI 知识基态页
        self.platform_page = self._build_platform_crawler_page()
        self.sub_stack.addWidget(self.platform_page)

        # 子页 3 & 4：应用数据无损迁移 & 迁移记录台账
        from app.ui.components.migration_panels import AppDataMigrationPanel, MigrationRecordsPanel
        self.data_migration_page = AppDataMigrationPanel(self)
        self.migration_records_page = MigrationRecordsPanel(self)
        self.data_migration_page.records_changed.connect(self.migration_records_page.reload_records)
        self.migration_records_page.records_changed.connect(self.data_migration_page.reload_data)
        self.sub_stack.addWidget(self.data_migration_page)
        self.sub_stack.addWidget(self.migration_records_page)

    def reload_apps(self, force: bool = False):
        """重新拉取注册表、系统组件、AI 扫描下沉与自定义应用字典"""
        apps_dict = RegistryAppDetector.get_installed_apps(force_reload=force)
        self.all_apps = list(apps_dict.values())
        # 排序：自定义项与 AI 扫描下沉项优先，其次系统预置与注册表
        order_map = {"custom": 0, "ai_scanned": 1, "system_builtin": 2, "registry": 3}
        self.all_apps.sort(key=lambda a: (order_map.get(a.source, 9), a.name.lower()))
        self._current_page = 0
        self._apply_filter_now()

    def _refresh_table(self, app_list: List[InstalledAppInfo]):
        self._filtered_apps = app_list
        self._all_filtered_selected = False
        total = len(app_list)
        if self._show_all_rows or total <= self.PAGE_SIZE:
            page_items = app_list
            total_pages = 1
            self._current_page = 0
            start_idx = 0
        else:
            total_pages = max(1, (total + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
            self._current_page = max(0, min(self._current_page, total_pages - 1))
            start_idx = self._current_page * self.PAGE_SIZE
            page_items = app_list[start_idx:start_idx + self.PAGE_SIZE]

        if hasattr(self, "lbl_page_info"):
            self.lbl_page_info.setText(f"第 {self._current_page + 1} / {total_pages} 页 (当前 {len(page_items)}/{total})")
            self.btn_prev_page.setEnabled((not self._show_all_rows) and self._current_page > 0)
            self.btn_next_page.setEnabled((not self._show_all_rows) and self._current_page + 1 < total_pages)

        self.table_apps.setUpdatesEnabled(False)
        try:
            self._do_refresh_table(page_items, start_idx=start_idx)
        finally:
            self.table_apps.setUpdatesEnabled(True)
        self._on_selection_changed()

    def _do_refresh_table(self, app_list: List[InstalledAppInfo], start_idx: int = 0):
        self.table_apps.setRowCount(len(app_list))

        reg_cnt = sum(1 for a in self.all_apps if a.source == "registry")
        sys_cnt = sum(1 for a in self.all_apps if a.source == "system_builtin")
        cus_cnt = sum(1 for a in self.all_apps if a.source == "custom")

        self.lbl_stats.setText(
            f"已收录 {len(self.all_apps)} 款应用 | 注册表/自查: {reg_cnt} | 系统内置: {sys_cnt} | 自定义: {cus_cnt}"
        )

        for row, app in enumerate(app_list):
            # 0: 序号（在 UserRole 挂载对象，供多选批量操作直接读取）
            it_idx = QTableWidgetItem(str(start_idx + row + 1))
            it_idx.setTextAlignment(Qt.AlignCenter)
            it_idx.setData(Qt.UserRole, app)
            self.table_apps.setItem(row, 0, it_idx)

            # 1: 软件名称 + 高危依赖/黑名单标记
            dep_risk = assess_local_uninstall_risk(app.name, app.install_root)
            in_bl = is_in_system_blacklist(app.install_root)
            clean_name = " ".join(str(app.name or "").split()) or os.path.basename(app.install_root)
            prefix = "🛡️ " if in_bl else ("⚠️ " if dep_risk["is_system_dependency"] else "📦 ")
            it_name = QTableWidgetItem(f"{prefix}{clean_name}")
            tip = f"{clean_name}\n双击打开: {app.install_root}"
            if dep_risk["is_system_dependency"]:
                tip += f"\n[{dep_risk['component_type']}] {dep_risk['risk_reason']}"
            if in_bl:
                tip += "\n[已加入黑名单保护]"
            it_name.setToolTip(tip)
            if in_bl or dep_risk["is_system_dependency"]:
                it_name.setForeground(QColor("#DC2626"))
            self.table_apps.setItem(row, 1, it_name)

            # 2: 来源类别 + 离线 19 类功能标签兜底
            source_map = {
                "registry": ("系统注册表", "#2563EB"),
                "system_builtin": ("系统预置组件", "#7C3AED"),
                "ai_scanned": ("AI扫描下沉", "#D96B16"),
                "custom": ("自定义沉淀", "#16A34A"),
            }
            s_text, s_color = source_map.get(app.source, ("已知应用", "#475569"))
            low_root = os.path.normcase(os.path.normpath(app.install_root))
            ai_sub = self._ai_subcat_overrides.get(low_root)
            if ai_sub:
                s_text = f"{s_text} · {ai_sub}"
            else:
                cat_hit = match_software_catalog(app.name, app.install_root, app.publisher)
                if cat_hit:
                    s_text = f"{s_text} · {cat_hit['sub_category']}"
            it_src = QTableWidgetItem(s_text)
            it_src.setTextAlignment(Qt.AlignCenter)
            it_src.setForeground(QColor(s_color))
            self.table_apps.setItem(row, 2, it_src)

            # 3: 发布商 / 版本
            pub_str = app.publisher or "未知厂商"
            if app.version:
                pub_str += f" ({app.version})"
            it_pub = QTableWidgetItem(pub_str)
            it_pub.setTextAlignment(Qt.AlignCenter)
            self.table_apps.setItem(row, 3, it_pub)

            # 4: 物理安装路径
            it_path = QTableWidgetItem(app.install_root)
            it_path.setToolTip(f"双击直接打开目录:\n{app.install_root}")
            self.table_apps.setItem(row, 4, it_path)

            # 5: 操作栏 - 铁律 3: 独立 QWidget 居中包装，固定 28px 高度
            act_container = QWidget()
            act_layout = QHBoxLayout(act_container)
            act_layout.setContentsMargins(2, 0, 2, 0)
            act_layout.setSpacing(4)
            act_layout.setAlignment(Qt.AlignCenter)

            btn_open = QPushButton("📂 打开")
            btn_open.setFixedSize(56, 28)
            btn_open.setStyleSheet(
                "QPushButton { background-color: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; border-radius: 4px; font-size: 11px; padding: 0 3px; }"
                "QPushButton:hover { background-color: #e2e8f0; }"
            )
            btn_open.clicked.connect(lambda _, p=app.install_root: self._open_directory(p))
            act_layout.addWidget(btn_open)

            btn_ai = QPushButton("🤖 研判")
            btn_ai.setFixedSize(56, 28)
            btn_ai.setStyleSheet(
                "QPushButton { background-color: #eff6ff; color: #2563eb; border: 1px solid #bfdbfe; border-radius: 4px; font-size: 11px; font-weight: bold; padding: 0 3px; }"
                "QPushButton:hover { background-color: #dbeafe; }"
            )
            btn_ai.clicked.connect(lambda _, a=app: self._open_ai_dialog_for_app(a))
            act_layout.addWidget(btn_ai)

            btn_bl = QPushButton("🔓 解禁" if in_bl else "🛡️ 拉黑")
            btn_bl.setFixedSize(60, 28)
            btn_bl.setToolTip("从黑名单取消保护" if in_bl else "加入黑名单路径拦截，防止误删/卸载破坏系统")
            btn_bl.setStyleSheet(
                "QPushButton { background-color: #FEF2F2; color: #DC2626; border: 1px solid #FCA5A5; border-radius: 4px; font-size: 11px; padding: 0 3px; }"
                if in_bl else
                "QPushButton { background-color: #FFF3E6; color: #D96B16; border: 1px solid #FCD8B6; border-radius: 4px; font-size: 11px; padding: 0 3px; }"
            )
            btn_bl.clicked.connect(lambda _, a=app, r_info=dep_risk: self._toggle_app_blacklist(a, r_info))
            act_layout.addWidget(btn_bl)

            btn_del = QPushButton("🗑️ 删除")
            btn_del.setFixedSize(56, 28)
            btn_del.setToolTip("从应用管理列表移除此条目")
            btn_del.setStyleSheet(
                "QPushButton { background-color: #fee2e2; color: #ef4444; border: 1px solid #fca5a5; border-radius: 4px; font-size: 11px; padding: 0 3px; }"
                "QPushButton:hover { background-color: #fecaca; color: #dc2626; }"
            )
            btn_del.clicked.connect(lambda _, p=app.install_root, src=app.source: self._remove_managed_app(p, src))
            act_layout.addWidget(btn_del)

            self.table_apps.setCellWidget(row, 5, act_container)

    def _schedule_filter(self, _text: str = ""):
        self._current_page = 0
        self._filter_timer.start()

    def _apply_filter_now(self):
        self._apply_filter(self.search_input.text())

    def _change_page(self, delta: int):
        self._current_page = max(0, self._current_page + delta)
        self._refresh_table(self._filtered_apps)

    def _toggle_show_all(self):
        self._show_all_rows = not self._show_all_rows
        self.btn_toggle_all.setText("分页显示" if self._show_all_rows else "显示全部")
        self._current_page = 0
        self._refresh_table(self._filtered_apps)

    def _get_selected_apps(self) -> List[InstalledAppInfo]:
        if getattr(self, "_all_filtered_selected", False) and self._filtered_apps:
            return list(self._filtered_apps)
        apps: List[InstalledAppInfo] = []
        seen = set()
        for idx in self.table_apps.selectionModel().selectedRows():
            it = self.table_apps.item(idx.row(), 0)
            app = it.data(Qt.UserRole) if it else None
            if app and idx.row() not in seen:
                seen.add(idx.row())
                apps.append(app)
        return apps

    def _update_selection_label(self):
        cnt = len(self._get_selected_apps())
        if hasattr(self, "lbl_sel_info"):
            suffix = "（已全选全部筛选结果）" if self._all_filtered_selected else "（支持 Ctrl 多选 / Shift 连选）"
            self.lbl_sel_info.setText(f"已选 {cnt} 项{suffix}")

    def _on_selection_changed(self):
        if not getattr(self, "_selecting_all_guard", False):
            self._all_filtered_selected = False
        self._update_selection_label()

    def _select_all_filtered(self):
        if not self._filtered_apps:
            return
        self._selecting_all_guard = True
        self.table_apps.blockSignals(True)
        try:
            self.table_apps.selectAll()
            self._all_filtered_selected = True
        finally:
            self.table_apps.blockSignals(False)
            self._selecting_all_guard = False
        self._update_selection_label()

    def _select_all_visible(self):
        self._select_all_filtered()

    def _batch_blacklist_selected(self):
        apps = self._get_selected_apps()
        if not apps:
            QMessageBox.information(self, "提示", "请先选中至少一个应用（支持 Ctrl 多选或 Shift 一键连选）！")
            return
        for a in apps:
            add_to_system_blacklist(a.install_root, reason=f"批量加入黑名单保护 ({a.name})", auto=False)
        self._apply_filter_now()

    def _batch_unblacklist_selected(self):
        apps = self._get_selected_apps()
        if not apps:
            QMessageBox.information(self, "提示", "请先选中至少一个应用！")
            return
        for a in apps:
            remove_from_system_blacklist(a.install_root)
        self._apply_filter_now()

    def _batch_remove_selected(self):
        apps = self._get_selected_apps()
        if not apps:
            QMessageBox.information(self, "提示", "请先选中至少一个应用！")
            return
        if QMessageBox.question(
            self, "批量移除确认",
            f"确定从应用管理列表中移除选中的 {len(apps)} 项吗？\n（仅从列表移除，不删除物理文件；可随时点击「系统自查更新」恢复系统应用）",
            QMessageBox.Yes | QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        RegistryAppDetector.remove_apps([a.install_root for a in apps])
        self.reload_apps(force=True)

    def _on_self_check_update_clicked(self):
        res = RegistryAppDetector.self_check_update_apps()
        self.reload_apps(force=True)
        QMessageBox.information(self, "系统自查更新完成", f"已通过系统自带应用自查与软件平台库更新列表，当前共收录 {res.get('total', 0)} 款应用。")

    def _on_clear_all_clicked(self):
        if not self.all_apps:
            return
        if QMessageBox.question(
            self, "清空全部确认",
            f"确定清空当前应用管理中的全部 {len(self.all_apps)} 项吗？\n（仅清空索引列表，不删除物理文件；可随时点击「系统自查更新」重新检测）",
            QMessageBox.Yes | QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        RegistryAppDetector.clear_all_apps()
        self.reload_apps(force=True)

    def _toggle_app_blacklist(self, app_info: InstalledAppInfo, dep_risk: dict):
        if is_in_system_blacklist(app_info.install_root):
            remove_from_system_blacklist(app_info.install_root)
        else:
            reason = dep_risk.get("risk_reason") or f"用户将应用 [{app_info.name}] 加入黑名单保护"
            add_to_system_blacklist(app_info.install_root, reason=reason, auto=False)
        self._apply_filter(self.search_input.text())

    def _apply_filter(self, text: str):
        self._current_page = 0
        kw = text.strip().lower()
        mode_val = self.cbo_func_filter.currentData() if hasattr(self, "cbo_func_filter") else ""
        filtered = []
        for a in self.all_apps:
            if self._source_scope == "custom" and a.source != "custom":
                continue
            if self._source_scope == "system" and a.source not in ("registry", "system_builtin"):
                continue
            if kw and not (kw in a.name.lower() or kw in a.install_root.lower() or kw in a.publisher.lower()):
                continue
            if mode_val == "__high_risk__" and not assess_local_uninstall_risk(a.name, a.install_root)["is_system_dependency"]:
                continue
            if mode_val == "__blacklisted__" and not is_in_system_blacklist(a.install_root):
                continue
            if mode_val and not mode_val.startswith("__"):
                low_root = os.path.normcase(os.path.normpath(a.install_root))
                ai_sub = self._ai_subcat_overrides.get(low_root)
                cat_hit = match_software_catalog(a.name, a.install_root, a.publisher)
                matched_sub = ai_sub or (cat_hit["sub_category"] if cat_hit else "")
                hay = f"{a.name} {a.publisher} {a.install_root}".lower()
                if not (matched_sub == mode_val or mode_val.lower() in hay):
                    continue
            filtered.append(a)
        self._refresh_table(filtered)

    def _on_single_ai_insight_applied(self, payload: Dict[str, Any]):
        """单个 AI 研判弹窗完成后实时同步到应用列表"""
        t_path = str(payload.get("target_path") or "").strip()
        sub_c = str(payload.get("sub_category") or "").strip()
        if not sub_c:
            sug = str(payload.get("suggested_category") or "")
            sub_c = sug.split("·")[0].strip() if "·" in sug else sug
        if t_path and sub_c:
            self._ai_subcat_overrides[os.path.normcase(os.path.normpath(t_path))] = sub_c
            self._apply_filter_now()

    def _batch_ai_judge_selected(self):
        apps = self._get_selected_apps()
        if not apps:
            QMessageBox.information(self, "提示", "请先选中至少一个应用（支持 Ctrl/Shift 或点击「选择全部」）！")
            return
        if self._batch_worker and self._batch_worker.isRunning():
            QMessageBox.information(self, "提示", "批量研判正在进行中，请稍候...")
            return
        self.btn_batch_ai.setEnabled(False)
        self.btn_batch_ai.setText(f"⏳ 研判中 (0/{len(apps)})")
        self._batch_worker = BatchAIAppJudgeWorker(apps, self)
        self._batch_worker.progress_signal.connect(
            lambda cur, tot, nm: self.btn_batch_ai.setText(f"⏳ 研判 ({cur}/{tot})")
        )
        self._batch_worker.finished_signal.connect(self._on_batch_ai_finished)
        self._batch_worker.start()

    def _on_batch_ai_finished(self, updated_count: int):
        self.btn_batch_ai.setEnabled(True)
        self.btn_batch_ai.setText("🤖 批量研判")
        self._apply_filter_now()
        if hasattr(self, "platform_table"):
            self._refresh_platform_catalog_table()
        QMessageBox.information(
            self, "批量 AI 研判完成",
            f"已完成 {updated_count} 项应用的 AI 研判，分类已实时同步至应用列表并反哺软件平台词库。",
        )

    def _open_ai_dialog_for_app(self, app_info: InstalledAppInfo):
        from app.ui.components.ai_insight_dialog import AIAssetInsightDialog
        asset_dict = {
            "name": app_info.name,
            "path": app_info.install_root,
            "publisher": app_info.publisher,
            "category": "已安装应用",
            "is_directory_collective": True,
            "file_count": 1
        }
        dlg = AIAssetInsightDialog(asset_dict, self)
        dlg.insight_applied.connect(self._on_single_ai_insight_applied)
        dlg.exec()

    def _on_ai_insights_clicked(self):
        curr_row = self.table_apps.currentRow()
        if curr_row < 0:
            QMessageBox.information(self, "提示", "请先在表格中单击选中需要 AI 研判的应用条目！")
            return
        it_name = self.table_apps.item(curr_row, 1)
        it_path = self.table_apps.item(curr_row, 4)
        if it_name and it_path:
            name_clean = it_name.text().replace("📦 ", "").replace("🛡️ ", "").replace("⚠️ ", "").strip()
            from app.ui.components.ai_insight_dialog import AIAssetInsightDialog
            asset_dict = {
                "name": name_clean,
                "path": it_path.text().strip(),
                "category": "已安装应用",
                "is_directory_collective": True,
                "file_count": 1
            }
            dlg = AIAssetInsightDialog(asset_dict, self)
            dlg.insight_applied.connect(self._on_single_ai_insight_applied)
            dlg.exec()

    def _batch_migrate_selected_apps(self):
        apps = self._get_selected_apps()
        if not apps:
            QMessageBox.information(self, "提示", "请先选中至少一个应用！")
            return
        dest_root = str(app_config.get("migration.default_app_dir", default=str(app_config.get("migration_dir", default="D:\\软件与文件迁移")))).strip()
        if not dest_root:
            dest_root = QFileDialog.getExistingDirectory(self, "选择应用迁移目标根目录")
        if not dest_root:
            return
        from app.core.junction_migrator import JunctionMigrator
        check_locks = bool(app_config.get("migration.check_locks", default=True))
        use_recycle = bool(app_config.get("migration.use_recycle_bin", default=True))
        ok_cnt, errs = 0, []
        for a in apps:
            res = JunctionMigrator.migrate_directory(
                source_path=a.install_root, dest_root=dest_root,
                item_name=a.name, item_type="应用",
                check_locks=check_locks, use_recycle_bin=use_recycle,
            )
            if res.get("ok"):
                ok_cnt += 1
            else:
                errs.append(f"{a.name}: {res.get('error')}")
        self.migration_records_page.reload_records()
        if errs:
            QMessageBox.warning(self, "应用迁移结果", f"成功 {ok_cnt} 项，失败 {len(errs)} 项：\n" + "\n".join(errs[:5]))
        else:
            QMessageBox.information(self, "应用迁移完成", f"✅ 已无损迁移 {ok_cnt} 款应用并建立 NTFS 目录联接！")

    def switch_subpage(self, sub_index: int):
        """切换左侧子菜单：0=用户沉淀, 1=系统自查, 2=软件下载平台抓取, 3=数据迁移, 4=迁移记录"""
        if sub_index == 2:
            self.sub_stack.setCurrentIndex(1)
            self._refresh_platform_catalog_table()
            return
        if sub_index == 3:
            self.sub_stack.setCurrentIndex(2)
            self.data_migration_page.reload_data()
            return
        if sub_index == 4:
            self.sub_stack.setCurrentIndex(3)
            self.migration_records_page.reload_records()
            return
        self.sub_stack.setCurrentIndex(0)
        if sub_index == 0:
            self._source_scope = "custom"
            self.lbl_page_title.setText("📦 用户沉淀应用 (Custom & AI Precipitated)")
            self.lbl_page_desc.setText("展示用户手动添加的独立应用目录及沉淀规则；支持批量 AI 研判并实时反哺软件平台词库。")
        elif sub_index == 1:
            self._source_scope = "system"
            self.lbl_page_title.setText("🔍 系统自查应用 (Windows Registry & Inbox)")
            self.lbl_page_desc.setText("展示 Windows 注册表、系统内置组件与 App Paths 自查应用；可结合软件平台词库与批量 AI 研判分类。")
        else:
            self._source_scope = "all"
        self._apply_filter_now()

    def _build_platform_crawler_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(12)

        top = QHBoxLayout()
        title_col = QVBoxLayout()
        t_lbl = QLabel("🌐 软件下载平台抓取与 AI 知识基态")
        t_lbl.setStyleSheet("font-size: 22px; font-weight: 700; color: #18181B;")
        d_lbl = QLabel(
            "定时或手动抓取软件平台 19 类纯软件名目录（不含安装包与下载地址），与本地 AI 研判结果双向融合反哺，作为扫描与归类的全局基态。"
        )
        d_lbl.setStyleSheet("font-size: 12.5px; color: #6E6E77;")
        title_col.addWidget(t_lbl)
        title_col.addWidget(d_lbl)
        top.addLayout(title_col)
        top.addStretch()
        self.lbl_platform_stats = QLabel("加载中...")
        self.lbl_platform_stats.setStyleSheet(
            "background-color: #f0fdf4; color: #166534; border: 1px solid #bbf7d0; border-radius: 6px; padding: 6px 14px; font-weight: bold; font-size: 12px;"
        )
        top.addWidget(self.lbl_platform_stats)
        lay.addLayout(top)

        ctrl_card = QFrame()
        ctrl_card.setStyleSheet("background-color: #FFFFFF; border: 1px solid #E4E4E8; border-radius: 10px;")
        ctrl_lay = QHBoxLayout(ctrl_card)
        ctrl_lay.setContentsMargins(14, 10, 14, 10)
        ctrl_lay.setSpacing(12)

        self.btn_crawl_now = QPushButton("🌐 手动立即抓取更新")
        self.btn_crawl_now.setFixedHeight(32)
        self.btn_crawl_now.setStyleSheet("background-color: #F08328; color: #FFFFFF; border: none; border-radius: 8px; font-weight: 600; padding: 0 14px;")
        self.btn_crawl_now.clicked.connect(self._on_manual_crawl_clicked)
        ctrl_lay.addWidget(self.btn_crawl_now)

        self.chk_auto_crawl = QCheckBox("启用定时自动更新")
        self.chk_auto_crawl.setChecked(bool(app_config.get("platform_catalog.auto_update_enabled", default=False)))
        self.chk_auto_crawl.stateChanged.connect(self._on_auto_crawl_config_changed)
        ctrl_lay.addWidget(self.chk_auto_crawl)

        self.cbo_crawl_interval = QComboBox()
        self.cbo_crawl_interval.setFixedHeight(30)
        self.cbo_crawl_interval.addItem("每天自动更新", 1)
        self.cbo_crawl_interval.addItem("每 7 天自动更新", 7)
        self.cbo_crawl_interval.addItem("每 30 天自动更新", 30)
        saved_days = int(app_config.get("platform_catalog.interval_days", default=7) or 7)
        idx_d = max(0, self.cbo_crawl_interval.findData(saved_days))
        self.cbo_crawl_interval.setCurrentIndex(idx_d)
        self.cbo_crawl_interval.currentIndexChanged.connect(self._on_auto_crawl_config_changed)
        ctrl_lay.addWidget(self.cbo_crawl_interval)

        self.lbl_crawl_status = QLabel(f"上次更新: {app_config.get('platform_catalog.last_updated_str', default='内置基态')}")
        self.lbl_crawl_status.setStyleSheet("color: #6E6E77; font-size: 12px;")
        ctrl_lay.addWidget(self.lbl_crawl_status)
        ctrl_lay.addStretch()
        lay.addWidget(ctrl_card)

        filter_row = QHBoxLayout()
        self.platform_search = QLineEdit()
        self.platform_search.setPlaceholderText("🔍 搜索平台分类、软件名或反推路径别名...")
        self.platform_search.setFixedHeight(30)
        self.platform_search.textChanged.connect(self._refresh_platform_catalog_table)
        filter_row.addWidget(self.platform_search, 1)
        lay.addLayout(filter_row)

        self.platform_table = QTableWidget()
        self.platform_table.setColumnCount(4)
        self.platform_table.setHorizontalHeaderLabels(["功能分类", "软件数量", "代表软件名录（平台+AI反哺）", "反推路径别名 (path_aliases)"])
        self.platform_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.platform_table.verticalHeader().setDefaultSectionSize(44)
        self.platform_table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.platform_table.verticalHeader().setVisible(False)
        ph = self.platform_table.horizontalHeader()
        ph.setSectionResizeMode(0, QHeaderView.Fixed)
        self.platform_table.setColumnWidth(0, 120)
        ph.setSectionResizeMode(1, QHeaderView.Fixed)
        self.platform_table.setColumnWidth(1, 80)
        ph.setSectionResizeMode(2, QHeaderView.Stretch)
        ph.setSectionResizeMode(3, QHeaderView.Stretch)
        lay.addWidget(self.platform_table)
        return page

    def _refresh_platform_catalog_table(self):
        if not hasattr(self, "platform_table"):
            return
        cats: Dict[str, Any] = {}
        meta: Dict[str, Any] = {}
        if _PLATFORM_JSON_PATH.exists():
            try:
                raw = json.loads(_PLATFORM_JSON_PATH.read_text(encoding="utf-8"))
                cats = raw.get("categories", {})
                meta = raw.get("meta", {})
            except Exception:
                pass
        kw = self.platform_search.text().strip().lower() if hasattr(self, "platform_search") else ""
        rows = []
        for sub, info in cats.items():
            names = info.get("software_names") or []
            aliases = info.get("path_aliases") or []
            if kw and kw not in sub.lower() and not any(kw in str(x).lower() for x in names) and not any(kw in str(x).lower() for x in aliases):
                continue
            rows.append((sub, len(names), ", ".join(names[:16]), ", ".join(aliases[:14])))
        self.platform_table.setRowCount(len(rows))
        for r, (sub, cnt, n_str, a_str) in enumerate(rows):
            it0 = QTableWidgetItem(sub)
            it0.setTextAlignment(Qt.AlignCenter)
            it1 = QTableWidgetItem(str(cnt))
            it1.setTextAlignment(Qt.AlignCenter)
            self.platform_table.setItem(r, 0, it0)
            self.platform_table.setItem(r, 1, it1)
            self.platform_table.setItem(r, 2, QTableWidgetItem(n_str))
            self.platform_table.setItem(r, 3, QTableWidgetItem(a_str))
        if hasattr(self, "lbl_platform_stats"):
            self.lbl_platform_stats.setText(
                f"平台融合基态: {len(cats)} 分类 | {meta.get('total_software_names', 0)} 软件名 | {meta.get('total_path_aliases', 0)} 路径别名"
            )

    def _on_auto_crawl_config_changed(self):
        app_config.set("platform_catalog.auto_update_enabled", self.chk_auto_crawl.isChecked(), level="global")
        app_config.set("platform_catalog.interval_days", int(self.cbo_crawl_interval.currentData() or 7), level="global")

    def _check_auto_platform_update(self):
        if is_platform_auto_update_due() and not (self._crawl_worker and self._crawl_worker.isRunning()):
            self._start_platform_crawl(silent=True)

    def _on_manual_crawl_clicked(self):
        self._start_platform_crawl(silent=False)

    def _start_platform_crawl(self, silent: bool = False):
        if self._crawl_worker and self._crawl_worker.isRunning():
            return
        if hasattr(self, "btn_crawl_now"):
            self.btn_crawl_now.setEnabled(False)
            self.btn_crawl_now.setText("⏳ 正在抓取...")
        self._crawl_worker = PlatformCatalogCrawlWorker(self)
        self._crawl_worker.progress_signal.connect(
            lambda msg: self.lbl_crawl_status.setText(msg) if hasattr(self, "lbl_crawl_status") else None
        )
        self._crawl_worker.finished_signal.connect(lambda res: self._on_crawl_finished(res, silent))
        self._crawl_worker.failed_signal.connect(lambda err: self._on_crawl_failed(err, silent))
        self._crawl_worker.start()

    def _on_crawl_finished(self, res: dict, silent: bool):
        if hasattr(self, "btn_crawl_now"):
            self.btn_crawl_now.setEnabled(True)
            self.btn_crawl_now.setText("🌐 手动立即抓取更新")
        if hasattr(self, "lbl_crawl_status"):
            self.lbl_crawl_status.setText(f"上次更新: {res.get('updated_at', '')} (新增 {res.get('added', 0)} 项)")
        self._refresh_platform_catalog_table()
        self._apply_filter_now()
        if not silent:
            QMessageBox.information(self, "平台抓取更新完成", f"已同步更新软件平台目录：新增 {res.get('added', 0)} 项，当前共 {res.get('total', 0)} 项。")

    def _on_crawl_failed(self, err: str, silent: bool):
        if hasattr(self, "btn_crawl_now"):
            self.btn_crawl_now.setEnabled(True)
            self.btn_crawl_now.setText("🌐 手动立即抓取更新")
        if hasattr(self, "lbl_crawl_status"):
            self.lbl_crawl_status.setText(f"抓取失败: {err}")
        if not silent:
            QMessageBox.warning(self, "平台抓取失败", f"网络请求异常:\n{err}")

    def _on_cell_double_clicked(self, row: int, col: int):
        it_path = self.table_apps.item(row, 4)
        if it_path and it_path.text():
            self._open_directory(it_path.text())

    def _open_directory(self, dir_path: str):
        norm = os.path.normpath(dir_path)
        if os.path.exists(norm):
            os.startfile(norm)
        else:
            QMessageBox.warning(self, "路径不存在", f"未找到该软件物理目录:\n{norm}")

    def _on_add_folder_clicked(self):
        d = QFileDialog.getExistingDirectory(self, "选择独立应用物理安装目录")
        if d:
            from app.ui.components.promote_collective_dialog import PromoteCollectiveDialog
            dlg = PromoteCollectiveDialog(d, self)
            if dlg.exec() == PromoteCollectiveDialog.Accepted:
                t_dir = dlg.selected_target_dir
                a_name = dlg.app_name
                AssetPromoterService.persist_collective(t_dir, app_name=a_name)
                self.reload_apps(force=True)

    def _remove_managed_app(self, app_path: str, source: str):
        norm_p = os.path.normpath(app_path)
        reply = QMessageBox.question(
            self, "确认移除",
            f"确定从应用管理列表中移除该条目吗？\n{norm_p}\n（不删除物理文件，可通过「系统自查更新」恢复）",
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            RegistryAppDetector.remove_apps([norm_p])
            self.reload_apps(force=True)

    def _remove_custom_app(self, app_path: str):
        norm_p = os.path.normpath(app_path)
        low_p = os.path.normcase(norm_p)
        reply = QMessageBox.question(self, "确认删除", f"确定从规则中移除自定义软件目录吗？\n{norm_p}", QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            cfg_dirs = list(app_config.get("custom_app_dirs", default=[]))
            updated = []
            for item in cfg_dirs:
                p = item.get("path") if isinstance(item, dict) else str(item)
                if os.path.normcase(os.path.normpath(p)) != low_p:
                    updated.append(item)
            app_config.set("custom_app_dirs", updated, level="global")
            RegistryAppDetector.set_custom_apps(updated)
            self.reload_apps(force=True)

    def _on_collective_promoted(self, target_dir: str, new_asset: dict):
        """当外部表格触发收拢转集合时，若视图不可见则标记脏位，杜绝非活跃页面占用主线程"""
        if self.isVisible():
            self.reload_apps(force=True)
        else:
            self._dirty = True

    def _on_app_topology_updated(self, added_count: int, total_count: int):
        """扫描完成后新发现合集自动实时下沉至应用拓扑看板"""
        if self.isVisible():
            self.reload_apps(force=True)
        else:
            self._dirty = True
            self.lbl_stats.setText(f"已收录 {total_count} 款应用（刚自动下沉 +{added_count} 个新合集）")

    def closeEvent(self, event):
        if hasattr(self, "data_migration_page"):
            self.data_migration_page.stop_workers()
        for w in (getattr(self, "_batch_worker", None), getattr(self, "_crawl_worker", None)):
            if w and w.isRunning():
                w.requestInterruption()
                w.quit()
                if not w.wait(300):
                    w.terminate()
                    w.wait(200)
        super().closeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_dirty", False):
            self._dirty = False
            self.reload_apps(force=True)
