import os
from typing import List, Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QGroupBox, QFileDialog, QMessageBox,
    QFrame, QCheckBox, QSpinBox, QInputDialog, QListView, QTreeView,
    QListWidget, QListWidgetItem, QAbstractItemView, QScrollArea,
    QSizePolicy, QMenu, QApplication,
)
from PySide6.QtCore import Qt, QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QAction

from app.config import app_config, BUILTIN_PROFILES
from app.core.ai_service import AIService
from app.core.hash_cache import hash_cache
from app.core.offline_rules import (
    get_system_blacklist, add_to_system_blacklist, remove_from_system_blacklist,
    ensure_default_win_blacklist,
)


class FetchModelsWorker(QThread):
    finished_signal = Signal(bool, list, str)

    def __init__(self, base_url: str, api_key: str, parent=None):
        super().__init__(parent)
        self.base_url = base_url
        self.api_key = api_key

    def run(self):
        self.finished_signal.emit(*AIService.fetch_models(self.base_url, self.api_key))


class TestConnectionWorker(QThread):
    finished_signal = Signal(bool, str)

    def __init__(self, base_url: str, api_key: str, model: str, parent=None):
        super().__init__(parent)
        self.base_url = base_url
        self.api_key = api_key
        self.model = model

    def run(self):
        self.finished_signal.emit(*AIService.test_connection(self.base_url, self.api_key, self.model))


class SettingsView(QWidget):
    """配置继承追踪、AI 模型拉取、忽略路径与全局参数管理页面 (Settings)"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.fetch_worker: Optional[FetchModelsWorker] = None
        self.test_worker: Optional[TestConnectionWorker] = None
        self.init_ui()
        self.load_profiles_to_ui()
        self.load_settings()

    @staticmethod
    def _sec_btn(text: str, slot, *, secondary: bool = True, style: str = "") -> QPushButton:
        btn = QPushButton(text)
        if secondary:
            btn.setProperty("class", "SecondaryButton")
        if style:
            btn.setStyleSheet(style)
        btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        btn.clicked.connect(slot)
        return btn

    @staticmethod
    def _form_lbl(text: str, min_w: int = 110) -> QLabel:
        lbl = QLabel(text)
        if min_w:
            lbl.setMinimumWidth(min_w)
        lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        return lbl

    def _add_group(self, title: str) -> QVBoxLayout:
        box = QGroupBox(title)
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        self.content_layout.addWidget(box)
        return lay

    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("SettingsScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.content_widget = QWidget()
        self.content_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(28, 18, 28, 24)
        self.content_layout.setSpacing(14)

        for text, style in (
            ("⚙️ 系统配置、配置继承与 AI 大模型管理", "font-size: 22px; font-weight: 700; color: #18181B;"),
            ("支持多层配置继承（系统默认 ➔ 全局配置 ➔ 任务级预设），实时展示参数来源与生效值。", "color: #71717A; font-size: 12.5px;"),
        ):
            lbl = QLabel(text)
            lbl.setStyleSheet(style)
            lbl.setWordWrap(True)
            self.content_layout.addWidget(lbl)

        # 0. 配置方案与继承链
        profile_layout = self._add_group("📑 配置预设方案与继承链 (Configuration Profiles)")
        p_row = QHBoxLayout()
        p_row.setSpacing(10)
        self.profile_combo = QComboBox()
        self.profile_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.profile_combo.setView(QListView())
        self.profile_combo.currentIndexChanged.connect(self.on_profile_changed)
        self.create_profile_btn = self._sec_btn("➕ 新建继承方案...", self.create_new_profile)
        self.del_profile_btn = self._sec_btn("🗑️ 删除方案", self.delete_current_profile)
        p_row.addWidget(self._form_lbl("当前激活方案:"))
        p_row.addWidget(self.profile_combo, 1)
        p_row.addWidget(self.create_profile_btn)
        p_row.addWidget(self.del_profile_btn)
        profile_layout.addLayout(p_row)

        self.inheritance_info_label = QLabel("🔗 当前继承链路: Base Config -> default")
        self.inheritance_info_label.setStyleSheet("color: #1E9E5A; font-size: 12px; font-weight: 600;")
        self.inheritance_info_label.setWordWrap(True)
        profile_layout.addWidget(self.inheritance_info_label)

        # 1. AI 模型接口配置卡片
        llm_layout = self._add_group("🤖 OpenAI 兼容大模型接入配置")

        url_layout = QHBoxLayout()
        url_layout.setSpacing(10)
        self.base_url_input = QLineEdit()
        self.base_url_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.base_url_input.setPlaceholderText("例如: https://api.openai.com/v1 或 https://api.deepseek.com/v1")
        self.src_url_lbl = self._create_source_badge()
        url_layout.addWidget(self._form_lbl("API Base URL:"))
        url_layout.addWidget(self.base_url_input, 1)
        url_layout.addWidget(self.src_url_lbl)
        llm_layout.addLayout(url_layout)

        key_layout = QHBoxLayout()
        key_layout.setSpacing(10)
        self.api_key_input = QLineEdit()
        self.api_key_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.api_key_input.setEchoMode(QLineEdit.Password)
        self.api_key_input.setPlaceholderText("sk-...")
        self.src_key_lbl = self._create_source_badge()
        self.toggle_pwd_btn = self._sec_btn("👁️ 显示", self.toggle_key_visibility)
        self.toggle_pwd_btn.setMinimumWidth(72)
        key_layout.addWidget(self._form_lbl("API Key 密钥:"))
        key_layout.addWidget(self.api_key_input, 1)
        key_layout.addWidget(self.toggle_pwd_btn)
        key_layout.addWidget(self.src_key_lbl)
        llm_layout.addLayout(key_layout)

        model_layout = QHBoxLayout()
        model_layout.setSpacing(10)
        self.model_combo = QComboBox()
        self.model_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.model_combo.setEditable(True)
        self.model_combo.setView(QListView())
        self.model_combo.setMaxVisibleItems(15)
        self.model_combo.setPlaceholderText("选择模型或手动输入 Model ID")
        self.src_model_lbl = self._create_source_badge()
        self.fetch_models_btn = self._sec_btn(
            "🔄 自动拉取远端模型列表", self.fetch_remote_models, secondary=False,
            style="background-color: #FFF3E6; color: #D96B16; border: 1px solid #FCD8B6; border-radius: 8px; font-weight: 600;",
        )
        self.test_conn_btn = self._sec_btn("⚡ 测试连接", self.test_llm_connection)
        model_layout.addWidget(self._form_lbl("指定/选择大模型:"))
        model_layout.addWidget(self.model_combo, 1)
        model_layout.addWidget(self.fetch_models_btn)
        model_layout.addWidget(self.test_conn_btn)
        model_layout.addWidget(self.src_model_lbl)
        llm_layout.addLayout(model_layout)

        self.llm_status_label = QLabel("")
        self.llm_status_label.setStyleSheet("color: #64748B; font-size: 11px;")
        self.llm_status_label.setWordWrap(True)
        llm_layout.addWidget(self.llm_status_label)

        # 2. 性能与哈希参数卡片
        perf_layout = self._add_group("⚡ 扫描与哈希性能参数")
        p_row1 = QHBoxLayout()
        p_row1.setSpacing(10)
        self.concurrency_spin = QSpinBox()
        self.concurrency_spin.setRange(1, 16)
        self.concurrency_spin.setValue(4)
        self.concurrency_spin.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.src_conc_lbl = self._create_source_badge()
        self.hash_combo = QComboBox()
        self.hash_combo.setView(QListView())
        self.hash_combo.addItems(["MD5 (极速推荐)", "SHA256 (高强度安全)"])
        self.hash_combo.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.src_hash_lbl = self._create_source_badge()
        for w in (self._form_lbl("并发比对线程数:"), self.concurrency_spin, self.src_conc_lbl):
            p_row1.addWidget(w)
        p_row1.addSpacing(16)
        for w in (self._form_lbl("哈希算法:", 0), self.hash_combo, self.src_hash_lbl):
            p_row1.addWidget(w)
        p_row1.addStretch()
        perf_layout.addLayout(p_row1)

        p_row2 = QHBoxLayout()
        p_row2.setSpacing(10)
        self.chk_use_cache = QCheckBox("启用 SQLite 持久化哈希缓存 (避免未修改文件重复读取)")
        self.chk_use_cache.setChecked(True)
        self.chk_use_cache.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.clear_cache_btn = self._sec_btn("🧹 清空哈希缓存库", self.on_clear_hash_cache)
        p_row2.addWidget(self.chk_use_cache)
        p_row2.addStretch()
        p_row2.addWidget(self.clear_cache_btn)
        perf_layout.addLayout(p_row2)

        # 3. 归档与迁移基准目录卡片
        arch_layout = self._add_group("📦 默认归档与迁移路径")
        for label_txt, inp_attr, btn_attr, src_attr, slot in (
            ("默认归档根路径:", "default_arch_input", "browse_arch_btn", "src_arch_lbl", self.browse_default_archive),
            ("默认迁移根路径:", "default_mig_input", "browse_mig_btn", "src_mig_lbl", self.browse_default_migration),
        ):
            row = QHBoxLayout()
            row.setSpacing(10)
            edit = QLineEdit()
            edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn = self._sec_btn("📁 浏览...", slot)
            badge = self._create_source_badge()
            setattr(self, inp_attr, edit)
            setattr(self, btn_attr, btn)
            setattr(self, src_attr, badge)
            row.addWidget(self._form_lbl(label_txt))
            row.addWidget(edit, 1)
            row.addWidget(btn)
            row.addWidget(badge)
            arch_layout.addLayout(row)

        mig_opts = QHBoxLayout()
        mig_opts.setSpacing(16)
        self.chk_mig_locks = QCheckBox("迁移前检测文件进程占用 (Restart Manager)")
        self.chk_mig_locks.setChecked(True)
        self.chk_mig_recycle = QCheckBox("清理原目录备份时移入系统回收站")
        self.chk_mig_recycle.setChecked(True)
        mig_opts.addWidget(self.chk_mig_locks)
        mig_opts.addWidget(self.chk_mig_recycle)
        mig_opts.addStretch()
        arch_layout.addLayout(mig_opts)

        arch_ttl_row = QHBoxLayout()
        arch_ttl_row.setSpacing(10)
        self.chk_arch_auto_del = QCheckBox("归档冷库到期自动删除 (类似分类回收站):")
        self.chk_arch_auto_del.setChecked(True)
        self.spin_arch_days = QSpinBox()
        self.spin_arch_days.setRange(1, 3650)
        self.spin_arch_days.setValue(30)
        self.spin_arch_days.setSuffix(" 天")
        self.cbo_arch_del_mode = QComboBox()
        self.cbo_arch_del_mode.addItems(["到期移入系统回收站", "到期永久删除"])
        self.btn_clean_expired_arch = self._sec_btn("🧹 立即清理过期归档", self._on_clean_expired_archives_now)
        arch_ttl_row.addWidget(self.chk_arch_auto_del)
        arch_ttl_row.addWidget(self.spin_arch_days)
        arch_ttl_row.addWidget(self.cbo_arch_del_mode)
        arch_ttl_row.addStretch()
        arch_ttl_row.addWidget(self.btn_clean_expired_arch)
        arch_layout.addLayout(arch_ttl_row)

        # 4. 忽略文件夹配置卡片
        ignore_layout = self._add_group("🚫 忽略文件夹与目录过滤 (Ignore Folders)")
        ignore_desc_layout = QHBoxLayout()
        ignore_desc = QLabel("扫描时将自动跳过以下文件夹及其所有子目录，可有效避免扫描构建产物、依赖缓存（如 node_modules, .git）或自定义目录。")
        ignore_desc.setStyleSheet("color: #71717A; font-size: 12px;")
        ignore_desc.setWordWrap(True)
        self.ignore_count_lbl = QLabel("已配置 0 个忽略路径")
        self.ignore_count_lbl.setStyleSheet("color: #D96B16; font-size: 11.5px; font-weight: 600;")
        ignore_desc_layout.addWidget(ignore_desc, 1)
        ignore_desc_layout.addWidget(self.ignore_count_lbl)
        ignore_layout.addLayout(ignore_desc_layout)

        self.ignore_list = QListWidget()
        self.ignore_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.ignore_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.ignore_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.ignore_list.customContextMenuRequested.connect(self.on_ignore_list_context_menu)
        self.ignore_list.itemDoubleClicked.connect(self.on_ignore_item_double_clicked)
        ignore_layout.addWidget(self.ignore_list)

        ignore_btn_layout = QHBoxLayout()
        ignore_btn_layout.setSpacing(8)
        for attr, text, slot in (
            ("add_ignore_btn", "📁 浏览添加...", self.add_ignore_folder),
            ("manual_add_ignore_btn", "✏️ 手动输入...", self.manual_add_ignore_folder),
            ("edit_ignore_btn", "📝 编辑选中", self.edit_selected_ignore_folder),
            ("del_ignore_btn", "🗑️ 删除选中", self.del_ignore_folder),
            ("clear_ignore_btn", "🧹 清空全部", self.clear_ignore_folders),
        ):
            btn = self._sec_btn(text, slot)
            setattr(self, attr, btn)
            ignore_btn_layout.addWidget(btn)
        ignore_btn_layout.addStretch()
        self.src_ignore_lbl = self._create_source_badge()
        ignore_btn_layout.addWidget(self.src_ignore_lbl)
        ignore_layout.addLayout(ignore_btn_layout)

        # 4.5 系统高危依赖与保护黑名单
        bl_layout = self._add_group("🛡️ 系统高危依赖与保护黑名单 (System Blacklist)")
        bl_desc_row = QHBoxLayout()
        bl_desc = QLabel("AI 或本地引擎识别到的「系统依赖-高危禁删」（运行库/驱动/输入法宿主/虚拟网卡/安全组件/公共SDK）会自动加入此黑名单并严禁删除；您可随时手动增删。")
        bl_desc.setStyleSheet("color: #71717A; font-size: 12px;")
        bl_desc.setWordWrap(True)
        self.blacklist_count_lbl = QLabel("已保护 0 项")
        self.blacklist_count_lbl.setStyleSheet("color: #DC2626; font-size: 11.5px; font-weight: 600;")
        bl_desc_row.addWidget(bl_desc, 1)
        bl_desc_row.addWidget(self.blacklist_count_lbl)
        bl_layout.addLayout(bl_desc_row)

        self.blacklist_list = QListWidget()
        self.blacklist_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.blacklist_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        bl_layout.addWidget(self.blacklist_list)

        bl_btn_row = QHBoxLayout()
        bl_btn_row.setSpacing(8)
        for attr, text, slot in (
            ("add_bl_btn", "📁 加入黑名单...", self.add_blacklist_folder),
            ("manual_bl_btn", "✏️ 手动输入...", self.manual_add_blacklist_folder),
            ("del_bl_btn", "🔓 取消/移除选中", self.del_blacklist_folder),
            ("clear_bl_btn", "🧹 清空全部", self.clear_blacklist_folders),
        ):
            btn = self._sec_btn(text, slot)
            setattr(self, attr, btn)
            bl_btn_row.addWidget(btn)
        bl_btn_row.addStretch()
        bl_layout.addLayout(bl_btn_row)

        # 5. 软件与应用识别管理
        app_layout = self._add_group("🎯 软件与应用识别管理 (Installed Apps & Custom Rules)")
        app_desc_layout = QHBoxLayout()
        app_desc = QLabel("基于防御性剪枝原则，系统自动根据 Windows 注册表将应用作为原子集体封包。您可在此添加免安装绿色软件或独立应用根目录。")
        app_desc.setStyleSheet("color: #71717A; font-size: 12px;")
        app_desc.setWordWrap(True)
        self.app_status_lbl = QLabel("正在索引应用...")
        self.app_status_lbl.setStyleSheet("color: #1E9E5A; font-size: 11.5px; font-weight: 600;")
        app_desc_layout.addWidget(app_desc, 1)
        app_desc_layout.addWidget(self.app_status_lbl)
        app_layout.addLayout(app_desc_layout)

        self.custom_app_list = QListWidget()
        self.custom_app_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.custom_app_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        app_layout.addWidget(self.custom_app_list)

        app_btn_layout = QHBoxLayout()
        app_btn_layout.setSpacing(8)
        for attr, text, slot in (
            ("add_app_btn", "📁 添加独立应用目录...", self.add_custom_app_folder),
            ("manual_add_app_btn", "✏️ 手动输入路径...", self.manual_add_custom_app_folder),
            ("del_app_btn", "🗑️ 删除选中", self.del_custom_app_folder),
            ("clear_app_btn", "🧹 清空全部", self.clear_custom_app_folders),
        ):
            btn = self._sec_btn(text, slot)
            setattr(self, attr, btn)
            app_btn_layout.addWidget(btn)
        app_btn_layout.addStretch()
        app_layout.addLayout(app_btn_layout)

        self.content_layout.addStretch()

        # 底部保存按钮
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(12)
        self.save_global_btn = self._sec_btn("💾 保存至全局配置 (Global)", lambda: self.save_settings(level="global"))
        self.save_profile_btn = self._sec_btn(
            "💾 保存至当前方案覆盖 (Profile Override)", lambda: self.save_settings(level="profile"), secondary=False,
            style="font-size: 13px; font-weight: 700; background-color: #F08328; color: #FFFFFF; border: none; border-radius: 9px; padding: 8px 20px;",
        )
        btn_layout.addStretch()
        btn_layout.addWidget(self.save_global_btn)
        btn_layout.addWidget(self.save_profile_btn)
        self.content_layout.addLayout(btn_layout)

        self.scroll_area.setWidget(self.content_widget)
        main_layout.addWidget(self.scroll_area)

    def _create_source_badge(self) -> QLabel:
        lbl = QLabel("[全局配置]")
        lbl.setStyleSheet("color: #0284C7; font-size: 10.5px; padding: 2px 7px; background-color: #EFF6FF; border-radius: 5px; font-weight: 600;")
        lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        return lbl

    def _update_source_badge(self, lbl: QLabel, source: str):
        lbl.setText(f"[{source}]")
        styles = {
            "任务级预设": "color: #D96B16; font-size: 10.5px; padding: 2px 7px; background-color: #FFF3E6; border-radius: 5px; font-weight: 600;",
            "全局配置": "color: #15803D; font-size: 10.5px; padding: 2px 7px; background-color: #ECFDF3; border-radius: 5px; font-weight: 600;",
        }
        lbl.setStyleSheet(styles.get(source, "color: #6E6E77; font-size: 10.5px; padding: 2px 7px; background-color: #F1F1F4; border-radius: 5px;"))

    @staticmethod
    def _make_ignore_item(norm_p: str) -> QListWidgetItem:
        item = QListWidgetItem(norm_p)
        status = "本地存在" if os.path.exists(norm_p) else "本地未找到(规则仍生效)"
        item.setToolTip(f"忽略路径: {norm_p}\n状态: {status}\n双击或右键可编辑/删除/打开")
        return item

    def _update_ignore_count(self):
        self.ignore_count_lbl.setText(f"已配置 {self.ignore_list.count()} 个忽略路径")

    def _get_current_ignore_paths(self) -> List[str]:
        return [
            self.ignore_list.item(i).text().strip()
            for i in range(self.ignore_list.count())
            if self.ignore_list.item(i) and self.ignore_list.item(i).text().strip()
        ]

    def _add_single_ignore_path(self, raw_path: str, prompt_if_not_exist: bool = True) -> bool:
        cleaned = raw_path.strip().strip('"').strip("'")
        if not cleaned:
            return False
        norm_path = os.path.normpath(cleaned)
        existing = [os.path.normcase(self.ignore_list.item(i).text()) for i in range(self.ignore_list.count())]
        if os.path.normcase(norm_path) in existing:
            QMessageBox.warning(self, "重复路径", f"该路径已在忽略列表中，无需重复添加：\n{norm_path}")
            return False
        if not os.path.exists(norm_path) and prompt_if_not_exist:
            if QMessageBox.question(
                self, "路径不存在确认",
                f"以下路径在当前磁盘上未检测到对应的文件夹：\n{norm_path}\n\n是否仍要将其添加为忽略规则？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
            ) != QMessageBox.Yes:
                return False
        item = self._make_ignore_item(norm_path)
        self.ignore_list.addItem(item)
        self.ignore_list.scrollToItem(item)
        self._update_ignore_count()
        return True

    def add_ignore_folder(self):
        dlg = QFileDialog(self, "选择要忽略的文件夹（支持 Ctrl/Shift 多选）")
        dlg.setFileMode(QFileDialog.Directory)
        dlg.setOption(QFileDialog.ShowDirsOnly, True)
        dlg.setOption(QFileDialog.DontUseNativeDialog, True)
        for view in dlg.findChildren(QListView) + dlg.findChildren(QTreeView):
            view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        if dlg.exec():
            for dir_path in dlg.selectedFiles():
                if dir_path:
                    self._add_single_ignore_path(dir_path, prompt_if_not_exist=False)

    def manual_add_ignore_folder(self):
        text, ok = QInputDialog.getText(
            self, "手动添加忽略路径",
            "请输入或粘贴需要忽略的文件夹完整路径 (例如: D:\\workspace\\build 或 %TEMP%):",
        )
        if ok and text.strip():
            self._add_single_ignore_path(os.path.expandvars(text.strip()), prompt_if_not_exist=True)

    def edit_selected_ignore_folder(self):
        current_item = self.ignore_list.currentItem() or (self.ignore_list.item(0) if self.ignore_list.count() > 0 else None)
        if not current_item:
            QMessageBox.information(self, "提示", "当前忽略列表为空，请先添加路径！")
            return
        old_path = current_item.text()
        new_path, ok = QInputDialog.getText(self, "编辑忽略路径", "修改忽略文件夹路径:", text=old_path)
        if not (ok and new_path.strip()):
            return
        cleaned = os.path.normpath(os.path.expandvars(new_path.strip()))
        norm_case = os.path.normcase(cleaned)
        if norm_case != os.path.normcase(old_path):
            existing = [
                os.path.normcase(self.ignore_list.item(i).text())
                for i in range(self.ignore_list.count())
                if self.ignore_list.item(i) is not current_item
            ]
            if norm_case in existing:
                QMessageBox.warning(self, "重复路径", f"修改后的路径已在列表中存在：\n{cleaned}")
                return
        if not os.path.exists(cleaned):
            if QMessageBox.question(
                self, "路径不存在确认", f"修改后的路径在当前磁盘上未检测到：\n{cleaned}\n\n是否仍要保存？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
            ) != QMessageBox.Yes:
                return
        current_item.setText(cleaned)
        status = "本地存在" if os.path.exists(cleaned) else "本地未找到(规则仍生效)"
        current_item.setToolTip(f"忽略路径: {cleaned}\n状态: {status}\n双击或右键可编辑/删除/打开")

    def on_ignore_item_double_clicked(self, item: QListWidgetItem):
        if item:
            self.ignore_list.setCurrentItem(item)
            self.edit_selected_ignore_folder()

    def del_ignore_folder(self):
        selected = self.ignore_list.selectedItems()
        if not selected:
            QMessageBox.information(self, "提示", "请先在列表中选中要删除的路径项！")
            return
        for item in selected:
            self.ignore_list.takeItem(self.ignore_list.row(item))
        self._update_ignore_count()

    def clear_ignore_folders(self):
        if self.ignore_list.count() == 0:
            return
        if QMessageBox.question(
            self, "清空确认", f"确定要清空全部 {self.ignore_list.count()} 条忽略路径规则吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) == QMessageBox.Yes:
            self.ignore_list.clear()
            self._update_ignore_count()

    def on_ignore_list_context_menu(self, pos):
        item = self.ignore_list.itemAt(pos)
        menu = QMenu(self)
        for text, slot in (("📁 浏览添加路径...", self.add_ignore_folder), ("✏️ 手动输入路径...", self.manual_add_ignore_folder)):
            menu.addAction(text, slot)
        menu.addSeparator()
        if item:
            path_str = item.text()
            for text, slot in (
                ("📋 复制完整路径", lambda: QApplication.clipboard().setText(path_str)),
                ("📂 在文件资源管理器中打开", lambda: self._open_in_explorer(path_str)),
                ("📝 编辑此路径", self.edit_selected_ignore_folder),
                ("🗑️ 删除选中项", self.del_ignore_folder),
            ):
                menu.addAction(text, slot)
            menu.addSeparator()
        menu.addAction("🧹 清空全部路径", self.clear_ignore_folders)
        menu.exec(self.ignore_list.mapToGlobal(pos))

    def _open_in_explorer(self, path_str: str):
        if os.path.exists(path_str):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path_str))
        else:
            QMessageBox.warning(self, "无法打开", f"目标路径在磁盘上不存在：\n{path_str}")

    def _refresh_blacklist_ui(self):
        self.blacklist_list.clear()
        entries = get_system_blacklist()
        for e in entries:
            tag = "自动" if e.get("auto") else "手动"
            item = QListWidgetItem(f"[{tag}] {e['path']}")
            item.setData(Qt.UserRole, e["path"])
            item.setToolTip(f"路径: {e['path']}\n原因: {e.get('reason', '')}")
            self.blacklist_list.addItem(item)
        self.blacklist_count_lbl.setText(f"已保护 {len(entries)} 项")

    def add_blacklist_folder(self):
        dir_path = QFileDialog.getExistingDirectory(self, "选择要加入黑名单保护的目录")
        if dir_path:
            add_to_system_blacklist(dir_path, reason="用户手动加入黑名单路径拦截", auto=False)
            self._refresh_blacklist_ui()

    def manual_add_blacklist_folder(self):
        text, ok = QInputDialog.getText(self, "手动加入黑名单", "请输入需要禁止删除的完整目录或文件路径:")
        if ok and text.strip():
            add_to_system_blacklist(os.path.expandvars(text.strip()), reason="用户手动加入黑名单路径拦截", auto=False)
            self._refresh_blacklist_ui()

    def del_blacklist_folder(self):
        selected = self.blacklist_list.selectedItems()
        if not selected:
            QMessageBox.information(self, "提示", "请先选中要取消黑名单保护的路径！")
            return
        for item in selected:
            remove_from_system_blacklist(item.data(Qt.UserRole) or "")
        self._refresh_blacklist_ui()

    def clear_blacklist_folders(self):
        if self.blacklist_list.count() == 0:
            return
        if QMessageBox.question(
            self, "清空黑名单", f"确定取消全部 {self.blacklist_list.count()} 项黑名单保护吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) == QMessageBox.Yes:
            app_config.set("system_blacklist", [], level="global")
            self._refresh_blacklist_ui()

    def load_profiles_to_ui(self):
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        profiles = app_config.list_profiles()
        active = app_config.get_active_profile_name()
        for p_id, p_val in profiles.items():
            self.profile_combo.addItem(f"{p_val.get('name', p_id)} (继承: {p_val.get('parent', 'base')})", p_id)
        for i in range(self.profile_combo.count()):
            if self.profile_combo.itemData(i) == active:
                self.profile_combo.setCurrentIndex(i)
                break
        self.profile_combo.blockSignals(False)
        self.update_inheritance_label()

    def on_profile_changed(self, index: int):
        p_id = self.profile_combo.itemData(index)
        if p_id:
            app_config.set_active_profile(p_id)
            self.update_inheritance_label()
            self.load_settings()

    def update_inheritance_label(self):
        p_id = app_config.get_active_profile_name()
        profiles = app_config.list_profiles()
        temp_chain, curr = [], p_id
        while curr and curr != "base" and curr in profiles:
            temp_chain.append(curr)
            curr = profiles[curr].get("parent", "base")
        chain = ["Base Config"] + list(reversed(temp_chain))
        self.inheritance_info_label.setText(f"🔗 配置继承链路: {' ➔ '.join(chain)} (未覆盖属性自动继承上一层)")
        self.del_profile_btn.setEnabled(p_id not in BUILTIN_PROFILES)

    def create_new_profile(self):
        p_id, ok1 = QInputDialog.getText(self, "新建方案", "请输入方案唯一标识 (例如: extreme_clean):")
        if not ok1 or not p_id.strip():
            return
        p_id = p_id.strip().lower().replace(" ", "_")
        p_name, ok2 = QInputDialog.getText(self, "方案名称", "请输入方案显示名称:", text=f"方案 ({p_id})")
        if not ok2 or not p_name.strip():
            return
        current_active = app_config.get_active_profile_name()
        if app_config.create_custom_profile(p_id, p_name.strip(), f"用户自定义方案，继承自 {current_active}", parent=current_active):
            app_config.set_active_profile(p_id)
            self.load_profiles_to_ui()
            QMessageBox.information(self, "创建成功", f"方案 [{p_name}] 已创建并激活！")
        else:
            QMessageBox.warning(self, "创建失败", "方案 ID 已存在！")

    def delete_current_profile(self):
        p_id = app_config.get_active_profile_name()
        if p_id in BUILTIN_PROFILES:
            QMessageBox.warning(self, "不可删除", "内置默认方案无法删除！")
            return
        if QMessageBox.question(self, "确认删除", f"确定删除方案 [{p_id}] 吗？", QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            app_config.delete_custom_profile(p_id)
            self.load_profiles_to_ui()
            self.load_settings()

    def toggle_key_visibility(self):
        is_pwd = self.api_key_input.echoMode() == QLineEdit.Password
        self.api_key_input.setEchoMode(QLineEdit.Normal if is_pwd else QLineEdit.Password)
        self.toggle_pwd_btn.setText("🙈 隐藏" if is_pwd else "👁️ 显示")

    def _browse_dir_into(self, edit: QLineEdit, title: str):
        selected = QFileDialog.getExistingDirectory(self, title, edit.text().strip() or "D:/")
        if selected:
            edit.setText(selected)

    def browse_default_archive(self):
        self._browse_dir_into(self.default_arch_input, "选择默认归档根路径")

    def browse_default_migration(self):
        self._browse_dir_into(self.default_mig_input, "选择默认迁移目标根路径")

    def _refresh_app_status_label(self):
        try:
            from app.core.registry_detector import RegistryAppDetector
            apps = RegistryAppDetector.get_installed_apps()
            self.app_status_lbl.setText(f"🟢 注册表索引 {len(apps)} 款应用 | 自定义 {self.custom_app_list.count()} 个")
        except Exception:
            self.app_status_lbl.setText("🟢 应用识别索引就绪")

    def _append_custom_app_path(self, raw_path: str):
        if raw_path and raw_path.strip():
            norm_p = os.path.normpath(raw_path.strip())
            existing = {self.custom_app_list.item(i).text() for i in range(self.custom_app_list.count())}
            if norm_p not in existing:
                self.custom_app_list.addItem(norm_p)
                self._refresh_app_status_label()

    def add_custom_app_folder(self):
        self._append_custom_app_path(QFileDialog.getExistingDirectory(self, "选择独立应用/软件根目录"))

    def manual_add_custom_app_folder(self):
        text, ok = QInputDialog.getText(self, "手动输入应用根路径", "请输入独立软件的物理安装根目录:")
        if ok:
            self._append_custom_app_path(text)

    def del_custom_app_folder(self):
        for item in self.custom_app_list.selectedItems():
            self.custom_app_list.takeItem(self.custom_app_list.row(item))
        self._refresh_app_status_label()

    def clear_custom_app_folders(self):
        if self.custom_app_list.count() > 0 and QMessageBox.question(
            self, "清空自定义应用", "确定清空所有自定义应用路径吗？", QMessageBox.Yes | QMessageBox.No
        ) == QMessageBox.Yes:
            self.custom_app_list.clear()
            self._refresh_app_status_label()

    def load_settings(self):
        """从三层配置引擎中加载并装填所有 UI 参数"""
        for keys, default, widget, badge in (
            (("llm", "base_url"), "https://api.openai.com/v1", self.base_url_input, self.src_url_lbl),
            (("llm", "api_key"), "", self.api_key_input, self.src_key_lbl),
            (("archive_dir",), "D:/归档备份", self.default_arch_input, self.src_arch_lbl),
            (("migration_dir",), "D:/软件与文件迁移", self.default_mig_input, self.src_mig_lbl),
        ):
            val, src = app_config.get_with_source(*keys, default=default)
            widget.setText(val)
            self._update_source_badge(badge, src)

        models = app_config.get("llm", "available_models", default=["gpt-4o-mini", "gpt-4o", "deepseek-chat", "qwen-max"])
        curr_model, src = app_config.get_with_source("llm", "model", default="gpt-4o-mini")
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItems(models)
        idx = self.model_combo.findText(curr_model)
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)
        else:
            self.model_combo.setEditText(curr_model)
        self.model_combo.blockSignals(False)
        self._update_source_badge(self.src_model_lbl, src)

        val, src = app_config.get_with_source("perf_options", "concurrency", default=4)
        self.concurrency_spin.setValue(val)
        self._update_source_badge(self.src_conc_lbl, src)

        val, src = app_config.get_with_source("hash_algorithm", default="md5")
        self.hash_combo.setCurrentIndex(1 if "sha" in str(val).lower() else 0)
        self._update_source_badge(self.src_hash_lbl, src)

        if hasattr(self, "chk_mig_locks"):
            self.chk_mig_locks.setChecked(bool(app_config.get("migration.check_locks", default=True)))
            self.chk_mig_recycle.setChecked(bool(app_config.get("migration.use_recycle_bin", default=True)))
        if hasattr(self, "chk_arch_auto_del"):
            self.chk_arch_auto_del.setChecked(bool(app_config.get("archive_auto_delete.enabled", default=True)))
            self.spin_arch_days.setValue(int(app_config.get("archive_auto_delete.retention_days", default=30) or 30))
            use_rec = bool(app_config.get("archive_auto_delete.use_recycle_bin", default=True))
            self.cbo_arch_del_mode.setCurrentIndex(0 if use_rec else 1)

        ignore_folders, src = app_config.get_with_source("ignore_folders", default=[])
        self.ignore_list.blockSignals(True)
        self.ignore_list.clear()
        if isinstance(ignore_folders, list):
            for path_str in ignore_folders:
                if str(path_str).strip():
                    self.ignore_list.addItem(self._make_ignore_item(os.path.normpath(str(path_str).strip())))
        self.ignore_list.blockSignals(False)
        self._update_source_badge(self.src_ignore_lbl, src)
        self._update_ignore_count()
        ensure_default_win_blacklist()
        self._refresh_blacklist_ui()

        custom_apps, _ = app_config.get_with_source("custom_app_dirs", default=[])
        self.custom_app_list.clear()
        if isinstance(custom_apps, list):
            for path_str in custom_apps:
                if str(path_str).strip():
                    self.custom_app_list.addItem(os.path.normpath(str(path_str).strip()))
        self._refresh_app_status_label()

    def fetch_remote_models(self):
        base_url, api_key = self.base_url_input.text().strip(), self.api_key_input.text().strip()
        if not base_url:
            QMessageBox.warning(self, "提示", "请先输入 API Base URL！")
            return
        self.fetch_models_btn.setEnabled(False)
        self.llm_status_label.setText("⏳ 正在请求 /v1/models 获取可用模型列表...")
        self.llm_status_label.setStyleSheet("color: #D96B16; font-weight: 500;")
        self.fetch_worker = FetchModelsWorker(base_url, api_key)
        self.fetch_worker.finished_signal.connect(self.on_fetch_models_finished)
        self.fetch_worker.start()

    def _persist_llm_config_silent(self):
        """将当前大模型配置静默持久化至全局配置（在拉取模型或连通测试通过后立即生效，无需再点保存）"""
        all_models = [self.model_combo.itemText(i) for i in range(self.model_combo.count())]
        curr_model = self.model_combo.currentText().strip()
        if curr_model and curr_model not in all_models:
            all_models.insert(0, curr_model)
        base_url = self.base_url_input.text().strip()
        api_key = self.api_key_input.text().strip()
        if not base_url:
            return
        app_config.set("llm", {
            "base_url": base_url,
            "api_key": api_key,
            "model": curr_model,
            "available_models": all_models,
        }, level="global")

    def on_fetch_models_finished(self, success: bool, models: List[str], msg: str):
        self.fetch_models_btn.setEnabled(True)
        if success and models:
            curr_model = self.model_combo.currentText().strip()
            self.model_combo.blockSignals(True)
            self.model_combo.clear()
            self.model_combo.addItems(models)
            idx = self.model_combo.findText(curr_model)
            self.model_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.model_combo.blockSignals(False)
            self._persist_llm_config_silent()
            self.llm_status_label.setText(f"✅ 成功拉取到 {len(models)} 个可用模型并已装填下拉列表！")
            self.llm_status_label.setStyleSheet("color: #1E9E5A; font-weight: 600;")
            self.model_combo.showPopup()
            QMessageBox.information(self, "拉取成功", f"成功拉取到 {len(models)} 个可用模型！\n请在下拉框中选择或直接输入所需模型。")
        else:
            self.llm_status_label.setText(f"❌ 拉取模型列表失败: {msg}")
            self.llm_status_label.setStyleSheet("color: #DC2626; font-weight: 600;")
            QMessageBox.warning(self, "拉取失败", f"无法获取远端模型列表:\n{msg}\n您可直接在输入框中手动指定 Model ID。")

    def test_llm_connection(self):
        base_url, api_key, model = self.base_url_input.text().strip(), self.api_key_input.text().strip(), self.model_combo.currentText().strip()
        if not base_url or not model:
            QMessageBox.warning(self, "提示", "请确保 Base URL 与 Model 均已填写！")
            return
        self.test_conn_btn.setEnabled(False)
        self.llm_status_label.setText("⚡ 正在测试 API 连通性...")
        self.llm_status_label.setStyleSheet("color: #D96B16; font-weight: 500;")
        self.test_worker = TestConnectionWorker(base_url, api_key, model)
        self.test_worker.finished_signal.connect(self.on_test_connection_finished)
        self.test_worker.start()

    def on_test_connection_finished(self, success: bool, msg: str):
        self.test_conn_btn.setEnabled(True)
        self.llm_status_label.setText(f"{'✅' if success else '❌'} {msg}")
        self.llm_status_label.setStyleSheet(f"color: {'#1E9E5A' if success else '#DC2626'}; font-weight: 600;")
        if success:
            self._persist_llm_config_silent()
            QMessageBox.information(self, "连通性测试", "🎉 API 连通性测试通过并已自动保存模型配置！")
        else:
            QMessageBox.warning(self, "连接失败", f"API 连通测试失败:\n{msg}")

    def _on_clean_expired_archives_now(self):
        from app.core.archive_ttl_cleaner import cleanup_expired_archives
        from app.utils.file_helper import format_size
        days = self.spin_arch_days.value()
        use_rec = (self.cbo_arch_del_mode.currentIndex() == 0)
        res = cleanup_expired_archives(retention_days=days, use_recycle_bin=use_rec, force=True)
        QMessageBox.information(
            self, "归档过期清理完成",
            f"已按保留 {days} 天策略扫描归档台账：\n共清理 {res['cleaned_files']} 项过期归档，释放 {format_size(res['cleaned_bytes'])}。",
        )

    def on_clear_hash_cache(self):
        if QMessageBox.question(self, "清空缓存", "确定要清空所有已缓存的文件哈希记录吗？", QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            hash_cache.clear_cache()
            QMessageBox.information(self, "缓存已清空", "SQLite 哈希缓存数据库已清空！")

    def save_settings(self, level: str = "global"):
        """将当前 UI 中所有配置持久化保存"""
        all_models = [self.model_combo.itemText(i) for i in range(self.model_combo.count())]
        curr_model = self.model_combo.currentText().strip()
        if curr_model and curr_model not in all_models:
            all_models.insert(0, curr_model)

        ignore_folders = self._get_current_ignore_paths()
        app_config.set("llm", {
            "base_url": self.base_url_input.text().strip(),
            "api_key": self.api_key_input.text().strip(),
            "model": curr_model,
            "available_models": all_models,
        }, level=level)
        app_config.set("perf_options", {
            "concurrency": self.concurrency_spin.value(),
            "use_hash_cache": self.chk_use_cache.isChecked(),
        }, level=level)
        app_config.set("hash_algorithm", "sha256" if self.hash_combo.currentIndex() == 1 else "md5", level=level)
        app_config.set("archive_dir", self.default_arch_input.text().strip(), level=level)
        mig_dir = self.default_mig_input.text().strip()
        app_config.set("migration_dir", mig_dir, level=level)
        if hasattr(self, "chk_mig_locks"):
            app_config.set("migration.default_app_dir", mig_dir, level=level)
            app_config.set("migration.default_data_dir", mig_dir, level=level)
            app_config.set("migration.check_locks", self.chk_mig_locks.isChecked(), level=level)
            app_config.set("migration.use_recycle_bin", self.chk_mig_recycle.isChecked(), level=level)
        if hasattr(self, "chk_arch_auto_del"):
            app_config.set("archive_auto_delete.enabled", self.chk_arch_auto_del.isChecked(), level=level)
            app_config.set("archive_auto_delete.retention_days", self.spin_arch_days.value(), level=level)
            app_config.set("archive_auto_delete.use_recycle_bin", self.cbo_arch_del_mode.currentIndex() == 0, level=level)
        app_config.set("ignore_folders", ignore_folders, level=level)

        custom_apps = [self.custom_app_list.item(i).text() for i in range(self.custom_app_list.count())]
        app_config.set("custom_app_dirs", custom_apps, level=level)
        try:
            from app.core.registry_detector import RegistryAppDetector
            RegistryAppDetector.set_custom_apps(custom_apps)
        except Exception:
            pass

        self.load_settings()
        target_name = "全局通用配置" if level == "global" else f"当前方案 [{app_config.get_active_profile_name()}] 覆盖"
        QMessageBox.information(self, "保存成功", f"✅ 参数与 {len(ignore_folders)} 条忽略规则已成功持久化保存至 {target_name}！")
