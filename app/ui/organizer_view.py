import os
import time
from pathlib import Path
from typing import List, Dict, Any, Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QFileDialog, QScrollArea, QFrame, QGroupBox,
    QSlider, QComboBox, QMessageBox, QCheckBox, QSpinBox, QFormLayout
)
from PySide6.QtCore import Qt

from app.config import app_config
from app.core.ai_service import AIService
from app.core.task_manager import global_task_manager, TaskType, TaskStatus
from app.ui.components.organize_dialog import OrganizePreviewDialog
from app.ui.home_view import AIWorker
from app.core.scanner import DirectoryScanTask
from app.core.organize_models import OrganizeOptions, OrganizeMode


class OrganizerView(QWidget):
    """
    智能文件整理与归档管理页 (支持以 App / 工具链为原子单元的树状目录整理规划)
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_dir = self.get_best_default_organize_dir()
        self.scan_task: Optional[DirectoryScanTask] = None
        self.ai_worker: Optional[AIWorker] = None
        self.scan_task_id: Optional[str] = None
        self.ai_task_id: Optional[str] = None

        self.init_ui()

    @classmethod
    def get_best_default_organize_dir(cls) -> str:
        """
        智能探测并获取最优的默认整理目录：
        1. 优先读取持久化配置 `org_source_dir`
        2. 依次探测 Downloads、Desktop、Documents 等标准用户目录，选择真实存在且包含可整理资产的目录
        3. 若均为空，降级回退至 Downloads 目录
        """
        saved = app_config.get("org_source_dir")
        if saved and os.path.isdir(saved):
            return saved

        user_home = Path.home()
        candidates = [
            user_home / "Downloads",
            user_home / "Desktop",
            user_home / "Documents"
        ]

        def _has_files(p: Path) -> bool:
            try:
                for root, dirs, files in os.walk(p):
                    if files:
                        return True
            except Exception:
                pass
            return False

        for c in candidates:
            if c.exists() and _has_files(c):
                return str(c)

        # 兜底
        return str(user_home / "Downloads")

    def init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        title_lbl = QLabel("目录级 AI 分类与整理规划中心")
        title_lbl.setStyleSheet("font-size: 22px; font-weight: 700; color: #18181B;")
        main_layout.addWidget(title_lbl)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        
        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setSpacing(16)

        # 1. 路径设置
        path_group = QGroupBox("📁 路径设置")
        path_layout = QFormLayout(path_group)
        
        self.dir_input = QLineEdit(self.current_dir)
        btn_browse_src = QPushButton("浏览...")
        btn_browse_src.clicked.connect(self.browse_source)
        src_row = QHBoxLayout()
        src_row.addWidget(self.dir_input)
        src_row.addWidget(btn_browse_src)
        path_layout.addRow("整理根目录:", src_row)

        self.dest_input = QLineEdit(app_config.get("archive_dir", default="D:/归档备份"))
        btn_browse_dest = QPushButton("浏览...")
        btn_browse_dest.clicked.connect(self.browse_dest)
        dest_row = QHBoxLayout()
        dest_row.addWidget(self.dest_input)
        dest_row.addWidget(btn_browse_dest)
        path_layout.addRow("归档目标根目录:", dest_row)
        
        content_layout.addWidget(path_group)

        # 2. 偏好设置
        pref_group = QGroupBox("⚙️ 分类与偏好设置")
        pref_layout = QFormLayout(pref_group)
        
        from app.ui.components.category_dialog import CategoryManagerDialog
        self.btn_manage_categories = QPushButton("📂 管理全局自定义分类...")
        self.btn_manage_categories.clicked.connect(lambda: CategoryManagerDialog(self).exec())
        pref_layout.addRow("", self.btn_manage_categories)

        # 整理模式
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("综合智能整理 (综合上下文与类型)", OrganizeMode.COMPREHENSIVE.value)
        self.mode_combo.addItem("按文件类型分类 (文档/代码/多媒体/安装包)", OrganizeMode.BY_TYPE.value)
        self.mode_combo.addItem("按文件名前缀/项目归类", OrganizeMode.BY_PREFIX.value)
        self.mode_combo.addItem("按时间日期层级归档 (年/月)", OrganizeMode.BY_DATE.value)
        self.mode_combo.addItem("按应用工具链/项目工程聚合", OrganizeMode.BY_APP.value)
        saved_mode = app_config.get("org_mode", default=OrganizeMode.COMPREHENSIVE.value)
        idx_mode = self.mode_combo.findData(saved_mode)
        if idx_mode >= 0:
            self.mode_combo.setCurrentIndex(idx_mode)
        pref_layout.addRow("整理模式:", self.mode_combo)

        # 建议目录语言
        self.lang_combo = QComboBox()
        self.lang_combo.addItem("中文规范命名 (推荐)", "zh")
        self.lang_combo.addItem("英文规范命名 (English)", "en")
        saved_lang = app_config.get("org_language", default="zh")
        idx_lang = self.lang_combo.findData(saved_lang)
        if idx_lang >= 0:
            self.lang_combo.setCurrentIndex(idx_lang)
        pref_layout.addRow("建议目录语言:", self.lang_combo)

        # 自定义整理指令
        self.custom_prompt_input = QLineEdit()
        self.custom_prompt_input.setPlaceholderText("例如：将发票和凭据按年份归档，把代码工程单独归入 Projects")
        self.custom_prompt_input.setText(app_config.get("org_custom_prompt", default=""))
        pref_layout.addRow("自定义整理指令:", self.custom_prompt_input)

        # 内容样本抽样感知
        self.chk_sample_content = QCheckBox("启用文件内容安全抽样 (仅限常见纯文本前 300 字节，默认关闭)")
        self.chk_sample_content.setChecked(app_config.get("org_enable_sampling", default=False))
        pref_layout.addRow("内容安全抽样:", self.chk_sample_content)
        
        # 场景偏好
        self.work_personal_slider = QSlider(Qt.Horizontal)
        self.work_personal_slider.setRange(0, 100)
        self.work_personal_slider.setValue(app_config.get("org_work_weight", default=60))
        self.lbl_work_slider = QLabel(f"工作类 {self.work_personal_slider.value()}% / 私人类 {100 - self.work_personal_slider.value()}%")
        self.work_personal_slider.valueChanged.connect(lambda v: self.lbl_work_slider.setText(f"工作类 {v}% / 私人类 {100 - v}%"))
        slider_row = QHBoxLayout()
        slider_row.addWidget(self.work_personal_slider)
        slider_row.addWidget(self.lbl_work_slider)
        pref_layout.addRow("场景分类比重:", slider_row)

        # 未知目录处理方式
        self.unknown_combo = QComboBox()
        self.unknown_combo.addItems(["转入人工确认 (安全)", "放入归档杂项", "忽略并跳过"])
        self.unknown_combo.setCurrentIndex(app_config.get("org_unknown_policy", default=0))
        pref_layout.addRow("未知目录处理:", self.unknown_combo)

        # 冲突处理
        self.conflict_combo = QComboBox()
        self.conflict_combo.addItems(["自动重命名 (推荐)", "跳过", "覆盖"])
        self.conflict_combo.setCurrentIndex(app_config.get("org_conflict_policy", default=0))
        pref_layout.addRow("文件冲突策略:", self.conflict_combo)
        
        # 跨磁盘移动
        self.chk_execute = QCheckBox("允许直接执行文件移动 (不勾选则仅生成离线批处理脚本)")
        self.chk_execute.setChecked(app_config.get("org_allow_execute", default=False))
        pref_layout.addRow("执行安全策略:", self.chk_execute)

        self.chk_cross_disk = QCheckBox("允许跨磁盘移动 (物理剪切)")
        self.chk_cross_disk.setChecked(app_config.get("org_cross_disk", default=True))
        pref_layout.addRow("磁盘策略:", self.chk_cross_disk)
        
        # 最低置信度
        self.spin_conf = QSpinBox()
        self.spin_conf.setRange(50, 100)
        self.spin_conf.setValue(app_config.get("org_min_conf", default=75))
        self.spin_conf.setSuffix("%")
        pref_layout.addRow("自动勾选最低置信度:", self.spin_conf)

        # 高风险处理
        self.high_risk_combo = QComboBox()
        self.high_risk_combo.addItems(["强制拦截屏蔽 (最安全)", "允许人工强行解锁"])
        self.high_risk_combo.setCurrentIndex(app_config.get("org_high_risk_policy", default=0))
        pref_layout.addRow("高风险目录策略:", self.high_risk_combo)

        content_layout.addWidget(pref_group)
        content_layout.addStretch()
        
        scroll_area.setWidget(content_widget)
        main_layout.addWidget(scroll_area)

        # 3. 底部执行栏
        bottom_bar = QFrame()
        bottom_bar.setProperty("class", "CardFrame")
        bottom_layout = QHBoxLayout(bottom_bar)
        
        self.lbl_status = QLabel("就绪")
        self.lbl_status.setStyleSheet("color: #71717A;")
        bottom_layout.addWidget(self.lbl_status)
        bottom_layout.addStretch()

        self.btn_run = QPushButton("🚀 启动全景目录扫描与 AI 规划")
        self.btn_run.setStyleSheet("background-color: #F08328; color: #FFFFFF; border: none; border-radius: 9px; font-weight: 700; padding: 10px 22px; font-size: 14px;")
        self.btn_run.clicked.connect(self.start_ai_planning)
        bottom_layout.addWidget(self.btn_run)

        # AI 诊断决策卡片 (统一面向对象组件：由用户定夺，绝不越权)
        from app.ui.components.decision_banner import AIDecisionBannerWidget
        self.decision_banner = AIDecisionBannerWidget(self)
        self.decision_banner.inspect_details_requested.connect(self.inspect_global_details_maximized)
        self.decision_banner.force_ai_requested.connect(self.force_ai_classify)
        self.decision_banner.retry_ai_requested.connect(self.force_ai_classify)
        self.decision_banner.load_fallback_requested.connect(self.inspect_global_details_maximized)
        main_layout.addWidget(self.decision_banner)

        main_layout.addWidget(bottom_bar)

    def browse_source(self):
        d = QFileDialog.getExistingDirectory(self, "选择整理根目录", self.dir_input.text())
        if d: self.dir_input.setText(d)

    def browse_dest(self):
        d = QFileDialog.getExistingDirectory(self, "选择归档目标", self.dest_input.text())
        if d: self.dest_input.setText(d)

    def save_prefs(self):
        app_config.set("org_source_dir", self.dir_input.text().strip())
        app_config.set("archive_dir", self.dest_input.text().strip())
        app_config.set("org_work_weight", self.work_personal_slider.value())
        app_config.set("org_unknown_policy", self.unknown_combo.currentIndex())
        app_config.set("org_conflict_policy", self.conflict_combo.currentIndex())
        app_config.set("org_cross_disk", self.chk_cross_disk.isChecked())
        app_config.set("org_allow_execute", self.chk_execute.isChecked())
        app_config.set("org_min_conf", self.spin_conf.value())
        app_config.set("org_high_risk_policy", self.high_risk_combo.currentIndex())
        app_config.set("org_mode", self.mode_combo.currentData() or OrganizeMode.COMPREHENSIVE.value)
        app_config.set("org_language", self.lang_combo.currentData() or "zh")
        app_config.set("org_custom_prompt", self.custom_prompt_input.text().strip())
        app_config.set("org_enable_sampling", self.chk_sample_content.isChecked())

    def start_ai_planning(self):
        src = self.dir_input.text().strip()
        dest = self.dest_input.text().strip()
        if not os.path.isdir(src):
            QMessageBox.warning(self, "错误", "整理根目录无效！")
            return
        if not dest:
            QMessageBox.warning(self, "错误", "目标归档目录不能为空！")
            return

        self.save_prefs()
        self.btn_run.setEnabled(False)
        self.lbl_status.setText("🔍 阶段 1: 正在启动 BFS 逐层 AI 协同扫描与合集实时裁决...")

        # 1. Start Directory Scan (全站统一调用 BFS 逐层 AI 协同合集裁决引擎)
        self.scan_task = DirectoryScanTask(
            [src], True, False, [],
            prune_collectives=True,
            enable_ai_layer_scan=True,
        )
        self.scan_task_id = global_task_manager.create_task("目录层级扫描 (AI逐层裁决)", TaskType.SCAN, self.scan_task).task_id

        def _on_org_phase(phase_txt: str):
            self.lbl_status.setText(f"🔍 {phase_txt}")
            if getattr(self, "scan_task_id", None):
                global_task_manager.update_task_progress(self.scan_task_id, phase=phase_txt)

        def _on_org_pct(pct: float):
            if getattr(self, "scan_task_id", None):
                # 整理页阶段一扫描映射至 0% -> 100% 任务进度
                mapped = min(99.0, float(pct) * 2.2)
                global_task_manager.update_task_progress(self.scan_task_id, progress_pct=mapped)

        def _on_org_log(msg: str, level: str):
            if getattr(self, "scan_task_id", None):
                global_task_manager.append_log(self.scan_task_id, msg, level)

        self.scan_task.phase_changed.connect(_on_org_phase)
        self.scan_task.phase1_progress_pct.connect(_on_org_pct)
        self.scan_task.log_emitted.connect(_on_org_log)
        self.scan_task.finished_ok.connect(self.on_scan_completed)
        self.scan_task.error.connect(self.on_scan_error)
        
        # DirectoryScanTask inherits from QThread (via BaseScanTask)
        self.scan_task.start()

    def on_scan_error(self, err: str):
        self.btn_run.setEnabled(True)
        self.lbl_status.setText(f"❌ 扫描失败: {err}")
        if getattr(self, "scan_task_id", None):
            global_task_manager.set_task_status(self.scan_task_id, TaskStatus.FAILED, err)
            self.last_scan_task_id = self.scan_task_id
            self.scan_task_id = None

    def on_scan_completed(self, result: dict):
        if getattr(self, "scan_task_id", None):
            global_task_manager.set_task_status(self.scan_task_id, TaskStatus.COMPLETED)
            self.last_scan_task_id = self.scan_task_id
            self.scan_task_id = None

        all_scanned_files = result.get("all_scanned_files", [])
        if not all_scanned_files:
            self.btn_run.setEnabled(True)
            self.lbl_status.setText("就绪")
            src_p = self.dir_input.text().strip()
            QMessageBox.information(
                self,
                "提示",
                f"在当前整理目录 [{src_p}] 中未扫描到任何待整理文件。\n\n"
                f"建议点击“浏览...”切换到包含文档、安装包或影音等文件的目录（如桌面、文档等）后重试。"
            )
            return

        self.cached_scan_result = result

        # 准则一架构：独立资产 > 100 项诊断与决策卡片（由用户定夺，绝不越权）
        if len(all_scanned_files) > 100:
            self.btn_run.setEnabled(True)
            self.lbl_status.setText(f"⚠️ 扫描到 {len(all_scanned_files)} 项散落独立资产 (80% 可能性为集合判断错误)，已暂停自动 AI 规划")
            self.decision_banner.show_over_threshold_diagnosis(len(all_scanned_files), "AI 目录整理")
            return

        self.decision_banner.hide()
        self.execute_ai_classify_worker(all_scanned_files)

    def force_ai_classify(self):
        """用户明确授权强制执行 AI 目录整理"""
        self.decision_banner.hide()
        if hasattr(self, "cached_scan_result") and self.cached_scan_result:
            all_files = self.cached_scan_result.get("all_scanned_files", [])
            if all_files:
                self.btn_run.setEnabled(False)
                self.execute_ai_classify_worker(all_files)

    def inspect_global_details_maximized(self):
        """直接跳转并最大化主控扫描菜单的「全局扫描资产明细」卡片，供用户收拢转集合"""
        p = self.parent()
        while p:
            if hasattr(p, "switch_view") and hasattr(p, "home_view"):
                if hasattr(self, "cached_scan_result") and self.cached_scan_result:
                    p.home_view.current_scan_result = self.cached_scan_result
                    all_files = self.cached_scan_result.get("all_scanned_files", [])
                    if all_files:
                        tot_b = self.cached_scan_result.get("total_bytes", sum(int(f.get("size", 0)) for f in all_files))
                        p.home_view.global_detail_table.populate_data(all_files, tot_b)
                        p.home_view.tabs.setTabText(1, f"📑 全局扫描资产明细 [{len(all_files)}]")
                p.switch_view(0)
                p.home_view.jump_to_maximized_global_detail()
                break
            p = p.parent()

    def execute_ai_classify_worker(self, all_scanned_files: list):
        self.lbl_status.setText("🤖 阶段 2: 正在提交目录级报告至 AI 进行规划...")
        
        # Pass preferences to AI via kwargs
        prefs = {
            "work_ratio": self.work_personal_slider.value() / 100.0,
            "personal_ratio": (100 - self.work_personal_slider.value()) / 100.0,
            "min_conf": self.spin_conf.value() / 100.0,
            "conflict_policy": "auto_rename" if self.conflict_combo.currentIndex() == 0 else ("skip" if self.conflict_combo.currentIndex() == 1 else "overwrite")
        }

        mode_str = self.mode_combo.currentData() or OrganizeMode.COMPREHENSIVE.value
        try:
            mode_enum = OrganizeMode(mode_str)
        except Exception:
            mode_enum = OrganizeMode.COMPREHENSIVE

        options = OrganizeOptions(
            mode=mode_enum,
            language=self.lang_combo.currentData() or "zh",
            custom_prompt=self.custom_prompt_input.text().strip(),
            enable_content_sampling=self.chk_sample_content.isChecked(),
            work_ratio=self.work_personal_slider.value() / 100.0,
            personal_ratio=(100 - self.work_personal_slider.value()) / 100.0,
            min_confidence=self.spin_conf.value() / 100.0,
            conflict_policy="auto_rename" if self.conflict_combo.currentIndex() == 0 else ("skip" if self.conflict_combo.currentIndex() == 1 else "overwrite"),
            unknown_policy="manual_confirm" if self.unknown_combo.currentIndex() == 0 else ("misc" if self.unknown_combo.currentIndex() == 1 else "skip"),
            high_risk_policy="block" if self.high_risk_combo.currentIndex() == 0 else "allow_manual"
        )

        self.ai_worker = AIWorker(
            "classify",
            all_scanned_files,
            destination_root=self.dest_input.text().strip(),
            prefs=prefs,
            options=options
        )
        self.ai_task_id = global_task_manager.create_task("AI 目录级归档规划", TaskType.AI_ANALYSIS, self.ai_worker).task_id
        self.ai_worker.classify_done.connect(self.on_ai_classify_done)
        self.ai_worker.failed.connect(self.on_ai_error)
        
        # Optional progress updates
        if hasattr(self.ai_worker, "phase_changed"):
            self.ai_worker.phase_changed.connect(lambda p: self.lbl_status.setText(f"🤖 阶段 2: {p}"))
            
        self.ai_worker.start()

    def on_ai_error(self, err: str):
        self.btn_run.setEnabled(True)
        self.lbl_status.setText(f"❌ AI 规划失败: {err}")
        self.decision_banner.show_ai_error_diagnosis(err, "AI 目录整理")
        if getattr(self, "ai_task_id", None):
            global_task_manager.set_task_status(self.ai_task_id, TaskStatus.FAILED, err)
            self.ai_task_id = None

    def on_ai_classify_done(self, classified_groups: List[Dict[str, Any]]):
        self.btn_run.setEnabled(True)
        if not classified_groups:
            self.lbl_status.setText("❌ AI 规划未产生任何有效结果")
            if getattr(self, "ai_task_id", None):
                global_task_manager.set_task_status(self.ai_task_id, TaskStatus.FAILED, "返回结果为空")
                self.ai_task_id = None
            QMessageBox.warning(self, "AI 规划失败", "未识别到任何符合条件的目录单元，或 AI 解析失败。请检查原始文件或网络设置。")
            return
            
        self.lbl_status.setText("✅ AI 规划已就绪等待确认")
        if getattr(self, "ai_task_id", None):
            global_task_manager.set_task_status(self.ai_task_id, TaskStatus.COMPLETED)
            self.last_ai_task_id = self.ai_task_id
            self.ai_task_id = None

            
        for g in classified_groups:
            g["task_id"] = getattr(self, "last_scan_task_id", "")
            g["report_id"] = getattr(self, "last_ai_task_id", "")


        dest_root = self.dest_input.text().strip()
        conflict = "auto_rename" if self.conflict_combo.currentIndex() == 0 else ("skip" if self.conflict_combo.currentIndex() == 1 else "overwrite")

        dlg = OrganizePreviewDialog(
            classification_items=classified_groups,
            destination_root=dest_root,
            conflict_policy=conflict,
            allow_execute=self.chk_execute.isChecked(),
            parent=self
        )
        dlg.exec()
