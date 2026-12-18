import os
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QPushButton, QLabel, QStackedWidget, QFrame, QButtonGroup,
    QMessageBox
)
from PySide6.QtCore import Qt, QSize, QTimer
from PySide6.QtGui import QCloseEvent, QCursor

from app.ui.home_view import HomeView
from app.ui.organizer_view import OrganizerView
from app.ui.settings_view import SettingsView
from app.ui.automation import AutomationCenterView
from app.ui.dedup import DedupMergeView
from app.ui.app_manager_view import AppManagerView
from app.automation.manager import AutomationManager
from app.ui.components.task_manager_widget import TaskManagerDialog
from app.ui.components.overview_widgets import SidebarDiskFooter, create_emblem_label
from app.ui.icons import get_svg_icon, get_brand_window_icon
from app.ui.styles import WARM_LIGHT_STYLE
from app.core.task_manager import global_task_manager
from app.config import app_config


class MainWindow(QMainWindow):
    """
    应用程序主窗口：Purrge 极简暖灰侧边栏 + 多视图路由 + 底部实时磁盘与任务状态
    """
    def __init__(self):
        super().__init__()
        self.setWindowTitle("空间全景深度分析与冗余文件扫描")
        self.setWindowIcon(get_brand_window_icon())

        w = app_config.get("ui", "window_width", default=1360)
        h = app_config.get("ui", "window_height", default=900)
        self.resize(w, h)
        self.setMinimumSize(1120, 740)

        self.setStyleSheet(WARM_LIGHT_STYLE)
        self.init_ui()

        # 定期刷新底部任务状态指示
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(2000)
        self._status_timer.timeout.connect(self._refresh_sidebar_task_status)
        self._status_timer.start()

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. 左侧极简暖灰导航侧边栏
        sidebar = QFrame()
        sidebar.setObjectName("SidebarWidget")
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(3)

        # 顶部品牌 Logo 与标题
        brand_wrap = QWidget()
        brand_wrap.setStyleSheet("background: transparent;")
        brand_layout = QHBoxLayout(brand_wrap)
        brand_layout.setContentsMargins(16, 18, 14, 16)
        brand_layout.setSpacing(11)

        brand_icon = create_emblem_label(40, with_shadow=True)
        brand_text_col = QVBoxLayout()
        brand_text_col.setContentsMargins(0, 1, 0, 1)
        brand_text_col.setSpacing(1)

        title_label = QLabel("空间全景")
        title_label.setObjectName("AppTitleLabel")

        subtitle_label = QLabel("v2.0.7 · 智能空间治理")
        subtitle_label.setObjectName("AppSubtitleLabel")

        brand_text_col.addWidget(title_label)
        brand_text_col.addWidget(subtitle_label)

        brand_layout.addWidget(brand_icon)
        brand_layout.addLayout(brand_text_col, 1)
        sidebar_layout.addWidget(brand_wrap)

        # 导航按钮组
        self.nav_btn_group = QButtonGroup(self)
        self.nav_btn_group.setExclusive(True)

        icon_sz = QSize(17, 17)

        # 1.1 概览 (Home)
        self.btn_nav_home = QPushButton("  概览")
        self.btn_nav_home.setProperty("class", "NavButton")
        self.btn_nav_home.setIcon(get_svg_icon("overview"))
        self.btn_nav_home.setIconSize(icon_sz)
        self.btn_nav_home.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_nav_home.setCheckable(True)
        self.btn_nav_home.setChecked(True)
        self.btn_nav_home.clicked.connect(lambda: self.switch_view(0))
        self.nav_btn_group.addButton(self.btn_nav_home)
        sidebar_layout.addWidget(self.btn_nav_home)

        # 1.2 文件整理
        self.btn_nav_organizer = QPushButton("  文件整理")
        self.btn_nav_organizer.setProperty("class", "NavButton")
        self.btn_nav_organizer.setIcon(get_svg_icon("organizer"))
        self.btn_nav_organizer.setIconSize(icon_sz)
        self.btn_nav_organizer.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_nav_organizer.setCheckable(True)
        self.btn_nav_organizer.clicked.connect(lambda: self.switch_view(1))
        self.nav_btn_group.addButton(self.btn_nav_organizer)
        sidebar_layout.addWidget(self.btn_nav_organizer)

        # 1.3 可展开的「自动化中心」主导航
        self.btn_nav_automation = QPushButton("  自动化中心 ▸")
        self.btn_nav_automation.setProperty("class", "NavButton")
        self.btn_nav_automation.setIcon(get_svg_icon("automation"))
        self.btn_nav_automation.setIconSize(icon_sz)
        self.btn_nav_automation.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_nav_automation.setCheckable(True)
        self.btn_nav_automation.clicked.connect(self._on_automation_clicked)
        self.nav_btn_group.addButton(self.btn_nav_automation)
        sidebar_layout.addWidget(self.btn_nav_automation)

        # 1.3.1 自动化中心可展开子菜单容器（默认收起，保持侧栏简洁）
        self.sub_nav_container = QWidget()
        self.sub_nav_container.setStyleSheet("background: transparent;")
        sub_layout = QVBoxLayout(self.sub_nav_container)
        sub_layout.setContentsMargins(0, 0, 0, 2)
        sub_layout.setSpacing(2)

        self.sub_btn_group = QButtonGroup(self)
        self.sub_btn_group.setExclusive(True)

        sub_icon_sz = QSize(14, 14)
        self.btn_sub_monitor = QPushButton(" 规则监控")
        self.btn_sub_monitor.setIcon(get_svg_icon("monitor", size=14))
        self.btn_sub_schedule = QPushButton(" 计划任务")
        self.btn_sub_schedule.setIcon(get_svg_icon("schedule", size=14))
        self.btn_sub_quick = QPushButton(" 快速整理")
        self.btn_sub_quick.setIcon(get_svg_icon("bolt", size=14))
        self.btn_sub_cli = QPushButton(" 命令行与脚本")
        self.btn_sub_cli.setIcon(get_svg_icon("terminal", size=14))
        self.btn_sub_ai_audit = QPushButton(" AI审查与拓扑路由")
        self.btn_sub_ai_audit.setIcon(get_svg_icon("globe", size=14))

        self.sub_nav_btns = [
            (self.btn_sub_monitor, 0),
            (self.btn_sub_schedule, 1),
            (self.btn_sub_quick, 2),
            (self.btn_sub_cli, 3),
            (self.btn_sub_ai_audit, 4),
        ]

        for btn, sub_idx in self.sub_nav_btns:
            btn.setProperty("class", "SubNavButton")
            btn.setIconSize(sub_icon_sz)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setCheckable(True)
            btn.clicked.connect(lambda _, s_idx=sub_idx: self.switch_view(2, sub_index=s_idx))
            self.sub_btn_group.addButton(btn)
            sub_layout.addWidget(btn)

        self.btn_sub_monitor.setChecked(True)
        self.sub_nav_container.setVisible(False)
        sidebar_layout.addWidget(self.sub_nav_container)

        # 1.4 查重与融合
        self.btn_nav_dedup = QPushButton("  查重与融合")
        self.btn_nav_dedup.setProperty("class", "NavButton")
        self.btn_nav_dedup.setIcon(get_svg_icon("dedup"))
        self.btn_nav_dedup.setIconSize(icon_sz)
        self.btn_nav_dedup.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_nav_dedup.setCheckable(True)
        self.btn_nav_dedup.clicked.connect(lambda: self.switch_view(3))
        self.nav_btn_group.addButton(self.btn_nav_dedup)
        sidebar_layout.addWidget(self.btn_nav_dedup)

        # 1.5 可展开的「应用管理」主导航（用户沉淀 / 系统自查 / 软件下载平台抓取）
        self.btn_nav_app_mgr = QPushButton("  应用管理 ▸")
        self.btn_nav_app_mgr.setProperty("class", "NavButton")
        self.btn_nav_app_mgr.setIcon(get_svg_icon("apps"))
        self.btn_nav_app_mgr.setIconSize(icon_sz)
        self.btn_nav_app_mgr.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_nav_app_mgr.setCheckable(True)
        self.btn_nav_app_mgr.clicked.connect(self._on_app_mgr_clicked)
        self.nav_btn_group.addButton(self.btn_nav_app_mgr)
        sidebar_layout.addWidget(self.btn_nav_app_mgr)

        self.app_sub_nav_container = QWidget()
        self.app_sub_nav_container.setStyleSheet("background: transparent;")
        app_sub_layout = QVBoxLayout(self.app_sub_nav_container)
        app_sub_layout.setContentsMargins(0, 0, 0, 2)
        app_sub_layout.setSpacing(2)

        self.app_sub_btn_group = QButtonGroup(self)
        self.app_sub_btn_group.setExclusive(True)

        self.btn_app_sub_custom = QPushButton(" 用户沉淀")
        self.btn_app_sub_custom.setIcon(get_svg_icon("apps", size=14))
        self.btn_app_sub_system = QPushButton(" 系统自查")
        self.btn_app_sub_system.setIcon(get_svg_icon("monitor", size=14))
        self.btn_app_sub_platform = QPushButton(" 软件下载平台抓取")
        self.btn_app_sub_platform.setIcon(get_svg_icon("globe", size=14))

        self.app_sub_nav_btns = [
            (self.btn_app_sub_custom, 0),
            (self.btn_app_sub_system, 1),
            (self.btn_app_sub_platform, 2),
        ]
        for btn, s_idx in self.app_sub_nav_btns:
            btn.setProperty("class", "SubNavButton")
            btn.setIconSize(sub_icon_sz)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setCheckable(True)
            btn.clicked.connect(lambda _, idx=s_idx: self.switch_view(4, sub_index=idx))
            self.app_sub_btn_group.addButton(btn)
            app_sub_layout.addWidget(btn)

        self.btn_app_sub_system.setChecked(True)
        self.app_sub_nav_container.setVisible(False)
        sidebar_layout.addWidget(self.app_sub_nav_container)

        # 1.6 设置
        self.btn_nav_settings = QPushButton("  设置")
        self.btn_nav_settings.setProperty("class", "NavButton")
        self.btn_nav_settings.setIcon(get_svg_icon("settings"))
        self.btn_nav_settings.setIconSize(icon_sz)
        self.btn_nav_settings.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_nav_settings.setCheckable(True)
        self.btn_nav_settings.clicked.connect(lambda: self.switch_view(5))
        self.nav_btn_group.addButton(self.btn_nav_settings)
        sidebar_layout.addWidget(self.btn_nav_settings)

        sidebar_layout.addStretch()

        # 底部任务状态胶囊 + 本地磁盘实时条（对标参考图左下角）
        self.sidebar_footer = SidebarDiskFooter()
        self.sidebar_footer.tasks_clicked.connect(self.open_task_manager)
        self.btn_task_mgr = self.sidebar_footer.status_btn
        sidebar_layout.addWidget(self.sidebar_footer)

        main_layout.addWidget(sidebar)

        # 2. 右侧多视图路由栈
        self.stacked_widget = QStackedWidget()
        self.stacked_widget.setObjectName("MainContentArea")

        self.home_view = HomeView()
        self.organizer_view = OrganizerView()
        self.automation_view = AutomationCenterView()
        self.dedup_view = DedupMergeView()
        self.app_manager_view = AppManagerView()
        self.settings_view = SettingsView()

        self.stacked_widget.addWidget(self.home_view)         # 0
        self.stacked_widget.addWidget(self.organizer_view)    # 1
        self.stacked_widget.addWidget(self.automation_view)   # 2
        self.stacked_widget.addWidget(self.dedup_view)        # 3
        self.stacked_widget.addWidget(self.app_manager_view)  # 4
        self.stacked_widget.addWidget(self.settings_view)     # 5

        # 视图联动信号
        self.home_view.navigate_to_organizer.connect(self.navigate_to_organizer_with_path)
        self.home_view.navigate_to_settings.connect(lambda: self.switch_view(5))
        self.home_view.disk_summary_updated.connect(self.sidebar_footer.refresh_disk_usage)

        main_layout.addWidget(self.stacked_widget, 1)

    def _refresh_sidebar_task_status(self):
        try:
            active_cnt = sum(
                1 for t in global_task_manager.list_tasks()
                if getattr(t, "status", None) and str(t.status.value).lower() in ("running", "paused")
            )
            self.sidebar_footer.set_active_task_count(active_cnt)
        except Exception:
            pass

    def navigate_to_organizer_with_path(self, target_path: str = ""):
        """从主控扫描直接无缝路由跳转至文件整理页，并同步目标路径"""
        if target_path and os.path.exists(target_path):
            self.organizer_view.dir_input.setText(target_path)
        self.switch_view(1)

    def _on_automation_clicked(self):
        """点击自动化中心主按钮：切换视图并折叠/展开子菜单"""
        if self.stacked_widget.currentIndex() == 2:
            is_visible = self.sub_nav_container.isVisible()
            self.sub_nav_container.setVisible(not is_visible)
            self.btn_nav_automation.setText("  自动化中心 ▾" if not is_visible else "  自动化中心 ▸")
        else:
            self.sub_nav_container.setVisible(True)
            self.btn_nav_automation.setText("  自动化中心 ▾")
            self.switch_view(2)

    def _on_app_mgr_clicked(self):
        """点击应用管理主按钮：切换视图并折叠/展开子菜单"""
        if self.stacked_widget.currentIndex() == 4:
            is_visible = self.app_sub_nav_container.isVisible()
            self.app_sub_nav_container.setVisible(not is_visible)
            self.btn_nav_app_mgr.setText("  应用管理 ▾" if not is_visible else "  应用管理 ▸")
        else:
            self.app_sub_nav_container.setVisible(True)
            self.btn_nav_app_mgr.setText("  应用管理 ▾")
            self.switch_view(4, sub_index=1)

    def switch_view(self, index: int, sub_index: int = None):
        """路由切换主视图，支持联动自动化中心子页面"""
        self.stacked_widget.setCurrentIndex(index)
        if index == 0:
            self.btn_nav_home.setChecked(True)
            if hasattr(self.home_view, "refresh_overview_metadata"):
                self.home_view.refresh_overview_metadata()
        elif index == 1:
            self.btn_nav_organizer.setChecked(True)
        elif index == 2:
            self.btn_nav_automation.setChecked(True)
            self.sub_nav_container.setVisible(True)
            self.btn_nav_automation.setText("  自动化中心 ▾")
            if sub_index is not None:
                self.automation_view.switch_subpage(sub_index)
                if 0 <= sub_index < len(self.sub_nav_btns):
                    self.sub_nav_btns[sub_index][0].setChecked(True)
            else:
                curr_sub = self.automation_view.sub_stack.currentIndex()
                if 0 <= curr_sub < len(self.sub_nav_btns):
                    self.sub_nav_btns[curr_sub][0].setChecked(True)
        elif index == 3:
            self.btn_nav_dedup.setChecked(True)
        elif index == 4:
            self.btn_nav_app_mgr.setChecked(True)
            self.app_sub_nav_container.setVisible(True)
            self.btn_nav_app_mgr.setText("  应用管理 ▾")
            target_sub = 1 if sub_index is None else sub_index
            self.app_manager_view.switch_subpage(target_sub)
            if 0 <= target_sub < len(self.app_sub_nav_btns):
                self.app_sub_nav_btns[target_sub][0].setChecked(True)
        elif index == 5:
            self.btn_nav_settings.setChecked(True)

    def open_task_manager(self):
        dlg = TaskManagerDialog(self)
        dlg.exec()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            handled = False
            if hasattr(self, "home_view") and hasattr(self.home_view, "is_tab_fullscreen"):
                if self.home_view.is_tab_fullscreen():
                    self.home_view.toggle_tab_fullscreen()
                    handled = True

            if not handled and self.isFullScreen():
                self.showNormal()
                handled = True

            if not handled:
                super().keyPressEvent(event)
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent):
        """主窗口关闭时安全拦截活跃后台任务并停止自动化监控"""
        if global_task_manager.has_active_tasks():
            reply = QMessageBox.question(
                self, "任务运行中",
                "当前仍有正在执行的后台扫描、哈希或归档任务！\n\n"
                "确定要立即中止所有后台任务并退出程序吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                for t in global_task_manager.list_tasks():
                    if t.worker and hasattr(t.worker, "cancel"):
                        t.worker.cancel()
                AutomationManager.get_instance().stop_services()
                event.accept()
            else:
                event.ignore()
        else:
            AutomationManager.get_instance().stop_services()
            event.accept()
