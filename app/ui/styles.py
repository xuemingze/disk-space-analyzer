"""Warm minimalist light-mode theme inspired by Purrge.

Palette tokens:
- Canvas background:     #F7F7F8
- Sidebar background:    #EFEFF1  (border #E4E4E8)
- Card surface:          #FFFFFF  (border #EAEAEF, radius 14px)
- Primary accent:        #F08328  (hover #DF721A, soft tint #FFF3E6, text #D96B16)
- Secondary accent:      #F5C28B  (soft peach for "需你决定")
- Success / freed green: #1E9E5A  (soft tint #ECFDF3)
- Danger red:            #DC2626  (soft tint #FEF2F2)
- Text primary:          #18181B
- Text secondary:        #52525B
- Text muted:            #8E8E96
"""

import os
import tempfile
from pathlib import Path

_CHECK_SVG_CONTENT = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none">'
    '<path d="M3.5 8.5L6.5 11.5L12.5 4.8" stroke="#FFFFFF" stroke-width="2.2" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

def _resolve_check_svg_path() -> str:
    candidate = Path(__file__).resolve().parents[2] / "assets" / "check_white.svg"
    if candidate.exists():
        return candidate.as_posix()
    fallback = Path(tempfile.gettempdir()) / "disk_analyzer_check_white.svg"
    try:
        if not fallback.exists():
            fallback.write_text(_CHECK_SVG_CONTENT, encoding="utf-8")
        return fallback.as_posix()
    except OSError:
        return candidate.as_posix()

_CHECK_SVG_PATH = _resolve_check_svg_path()

THEME = {
    "canvas": "#F7F7F8",
    "sidebar": "#EFEFF1",
    "sidebar_border": "#E4E4E8",
    "surface": "#FFFFFF",
    "surface_subtle": "#F4F4F6",
    "surface_hover": "#EAEAEF",
    "border": "#E6E6EB",
    "border_strong": "#D4D4DC",
    "text_primary": "#18181B",
    "text_secondary": "#52525B",
    "text_muted": "#8E8E96",
    "accent": "#F08328",
    "accent_hover": "#DF721A",
    "accent_pressed": "#C86212",
    "accent_soft": "#FFF3E6",
    "accent_soft_border": "#FCD8B6",
    "accent_text": "#D96B16",
    "peach": "#F5C28B",
    "peach_soft": "#FEF6EC",
    "peach_text": "#B86E1A",
    "success": "#1E9E5A",
    "success_hover": "#17864B",
    "success_soft": "#ECFDF3",
    "danger": "#DC2626",
    "danger_hover": "#B91C1C",
    "danger_soft": "#FEF2F2",
    "info": "#2563EB",
    "info_soft": "#EFF6FF",
    "bar_used": "#B5B5BC",
    "bar_track": "#EAEAEF",
}


WARM_LIGHT_STYLE = """
/* ================= 全局基础 ================= */
QWidget {
    background-color: #F7F7F8;
    color: #18181B;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
    font-size: 13px;
    selection-background-color: #F08328;
    selection-color: #FFFFFF;
}

QMainWindow {
    background-color: #F7F7F8;
}

QDialog {
    background-color: #F7F7F8;
    color: #18181B;
}

QLabel {
    background-color: transparent;
    color: #18181B;
}

/* ================= 左侧导航栏 ================= */
#SidebarWidget {
    background-color: #EFEFF1;
    border-right: 1px solid #E4E4E8;
    min-width: 214px;
    max-width: 214px;
}

#AppTitleLabel {
    font-size: 15px;
    font-weight: 700;
    color: #18181B;
    background-color: transparent;
    padding: 0px;
}

#AppSubtitleLabel {
    font-size: 11px;
    color: #8E8E96;
    background-color: transparent;
    padding: 0px;
}

/* 一级导航按钮（胶囊选中态） */
QPushButton.NavButton {
    background-color: transparent;
    color: #3F3F46;
    text-align: left;
    padding: 9px 14px;
    margin: 1px 10px;
    font-size: 13.5px;
    font-weight: 500;
    border: none;
    border-radius: 10px;
}

QPushButton.NavButton:hover {
    background-color: #E7E7EC;
    color: #18181B;
}

QPushButton.NavButton:checked {
    background-color: #E1E1E6;
    color: #18181B;
    font-weight: 600;
}

/* 二级子导航按钮 */
QPushButton.SubNavButton {
    background-color: transparent;
    color: #6E6E77;
    text-align: left;
    padding: 7px 12px 7px 34px;
    margin: 1px 10px;
    font-size: 12.5px;
    font-weight: 500;
    border: none;
    border-radius: 8px;
}

QPushButton.SubNavButton:hover {
    background-color: #E7E7EC;
    color: #18181B;
}

QPushButton.SubNavButton:checked {
    background-color: #FFF3E6;
    color: #D96B16;
    font-weight: 600;
}

/* 侧边栏底部状态胶囊按钮 */
QPushButton#SidebarStatusPill {
    background-color: #E6E6EA;
    color: #52525B;
    border: none;
    border-radius: 10px;
    padding: 8px 12px;
    text-align: left;
    font-size: 12px;
    font-weight: 500;
}

QPushButton#SidebarStatusPill:hover {
    background-color: #DCDCE2;
    color: #18181B;
}

/* ================= 主内容区域与卡片 ================= */
#MainContentArea {
    background-color: #F7F7F8;
}

QFrame.CardFrame {
    background-color: #FFFFFF;
    border: 1px solid #EAEAEF;
    border-radius: 14px;
    padding: 14px;
}

QFrame.SubtleCard {
    background-color: #FAFAFB;
    border: 1px solid #EAEAEF;
    border-radius: 12px;
}

/* ================= 按钮体系 ================= */
QPushButton {
    background-color: #F08328;
    color: #FFFFFF;
    border: 1px solid #E87A1F;
    border-radius: 9px;
    padding: 7px 16px;
    font-weight: 600;
    min-height: 20px;
}

QPushButton:hover {
    background-color: #DF721A;
    border-color: #D96B16;
}

QPushButton:pressed {
    background-color: #C86212;
}

QPushButton:disabled {
    background-color: #ECECEF;
    color: #A1A1AA;
    border-color: #E4E4E8;
}

QPushButton.PrimaryButton {
    background-color: #F08328;
    color: #FFFFFF;
    border: 1px solid #E87A1F;
    border-radius: 9px;
    padding: 8px 20px;
    font-weight: 600;
}

QPushButton.PrimaryButton:hover {
    background-color: #DF721A;
}

QPushButton.SecondaryButton {
    background-color: #F4F4F6;
    color: #27272A;
    border: 1px solid #E4E4E8;
    border-radius: 9px;
    padding: 7px 15px;
    font-weight: 500;
}

QPushButton.SecondaryButton:hover {
    background-color: #EAEAEF;
    color: #18181B;
    border-color: #D4D4DC;
}

QPushButton.SecondaryButton:pressed {
    background-color: #E2E2E8;
}

QPushButton.GhostButton {
    background-color: transparent;
    color: #52525B;
    border: none;
    border-radius: 8px;
    padding: 6px 10px;
    font-weight: 500;
}

QPushButton.GhostButton:hover {
    background-color: #ECECF0;
    color: #18181B;
}

QPushButton.SuccessButton {
    background-color: #1E9E5A;
    color: #FFFFFF;
    border: 1px solid #198E4F;
    border-radius: 9px;
}

QPushButton.SuccessButton:hover {
    background-color: #17864B;
    border-color: #157A44;
}

QPushButton.DangerButton {
    background-color: #DC2626;
    color: #FFFFFF;
    border: 1px solid #DC2626;
    border-radius: 9px;
}

QPushButton.DangerButton:hover {
    background-color: #B91C1C;
    border-color: #B91C1C;
}

QPushButton.SoftDangerButton {
    background-color: #FEF2F2;
    color: #DC2626;
    border: 1px solid #FECACA;
    border-radius: 9px;
    font-weight: 600;
}

QPushButton.SoftDangerButton:hover {
    background-color: #FEE2E2;
    border-color: #FCA5A5;
}

/* ================= 输入控件 ================= */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #FFFFFF;
    color: #18181B;
    border: 1px solid #E2E2E8;
    border-radius: 8px;
    padding: 6px 10px;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus {
    border: 1px solid #F08328;
    background-color: #FFFFFF;
}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QTextEdit:disabled {
    background-color: #F4F4F6;
    color: #9CA3AF;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
    padding-right: 6px;
}

QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #18181B;
    border: 1px solid #E2E2E8;
    border-radius: 8px;
    padding: 4px;
    selection-background-color: #FFF3E6;
    selection-color: #D96B16;
    outline: none;
}

QComboBox QAbstractItemView::item {
    min-height: 28px;
    padding-left: 8px;
    border-radius: 6px;
    color: #18181B;
}

QComboBox QAbstractItemView::item:hover {
    background-color: #F4F4F6;
    color: #18181B;
}

QComboBox QAbstractItemView::item:selected {
    background-color: #FFF3E6;
    color: #D96B16;
}

/* ================= 表格与树视图 ================= */
QTableWidget, QTableView {
    background-color: #FFFFFF;
    alternate-background-color: #FAFAFC;
    gridline-color: #F0F0F4;
    border: 1px solid #EAEAEF;
    border-radius: 10px;
    color: #18181B;
    selection-background-color: #FFF3E6;
    selection-color: #18181B;
    outline: none;
}

QTreeWidget, QTreeView {
    background-color: #FFFFFF;
    alternate-background-color: #FAFAFC;
    border: 1px solid #EAEAEF;
    border-radius: 10px;
    color: #18181B;
    selection-background-color: #FFF3E6;
    selection-color: #18181B;
    outline: none;
}

QTreeWidget::item, QTreeView::item {
    min-height: 28px;
    padding: 3px 6px;
    border-radius: 6px;
    color: #18181B;
}

QTreeWidget::item:hover, QTreeView::item:hover {
    background-color: #F4F4F6;
    color: #18181B;
}

QTreeWidget::item:selected, QTreeView::item:selected {
    background-color: #FFF3E6;
    color: #18181B;
}

QHeaderView::section {
    background-color: #F8F8FA;
    color: #52525B;
    padding: 8px 10px;
    border: none;
    border-bottom: 1px solid #EAEAEF;
    font-weight: 600;
    font-size: 12.5px;
}

QTableWidget::item, QTableView::item {
    padding: 5px 8px;
    border-bottom: 1px solid #F3F3F6;
    color: #18181B;
}

QTableWidget::item:selected, QTableView::item:selected {
    background-color: #FFF3E6;
    color: #18181B;
}

/* ================= 标签页 QTabWidget ================= */
QTabWidget::pane {
    border: 1px solid #EAEAEF;
    border-radius: 12px;
    background-color: #FFFFFF;
    top: -1px;
    padding: 4px;
}

QTabBar::tab {
    background-color: #F1F1F4;
    color: #6E6E77;
    padding: 8px 15px;
    margin-right: 4px;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    border: 1px solid transparent;
    border-bottom: none;
    font-weight: 500;
}

QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #18181B;
    font-weight: 600;
    border: 1px solid #EAEAEF;
    border-top: 2px solid #F08328;
    border-bottom: 1px solid #FFFFFF;
}

QTabBar::tab:hover:!selected {
    background-color: #E8E8ED;
    color: #18181B;
}

/* ================= 进度条 ================= */
QProgressBar {
    background-color: #ECECEF;
    border: none;
    border-radius: 6px;
    text-align: center;
    color: #18181B;
    font-weight: 600;
    font-size: 11px;
    height: 12px;
}

QProgressBar::chunk {
    background-color: #F08328;
    border-radius: 6px;
}

/* ================= 极简细滚动条 ================= */
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px 0px;
}

QScrollBar::handle:vertical {
    background: #CECED6;
    min-height: 28px;
    border-radius: 4px;
}

QScrollBar::handle:vertical:hover {
    background: #A8A8B3;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}

QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 0px 2px;
}

QScrollBar::handle:horizontal {
    background: #CECED6;
    min-width: 28px;
    border-radius: 4px;
}

QScrollBar::handle:horizontal:hover {
    background: #A8A8B3;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}

/* ================= 复选框 / 单选框 / 分组框 ================= */
QCheckBox, QRadioButton {
    spacing: 7px;
    color: #27272A;
    background-color: transparent;
}

QCheckBox::indicator, QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border: 1.5px solid #C8C8D2;
    border-radius: 4px;
    background-color: #FFFFFF;
}

QRadioButton::indicator {
    border-radius: 8px;
}

QCheckBox::indicator:hover, QRadioButton::indicator:hover {
    border-color: #F08328;
}

QCheckBox::indicator:checked, QRadioButton::indicator:checked {
    background-color: #F08328;
    border-color: #F08328;
}

QCheckBox::indicator:checked {
    image: url("__CHECK_SVG__");
}

QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #EAEAEF;
    border-radius: 12px;
    margin-top: 12px;
    padding: 14px 12px 10px 12px;
    font-weight: 600;
    color: #27272A;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    background-color: #FFFFFF;
    color: #52525B;
    font-size: 12.5px;
}

/* ================= 列表 QListWidget ================= */
QListWidget, QListView {
    background-color: #FFFFFF;
    alternate-background-color: #FAFAFC;
    color: #18181B;
    border: 1px solid #EAEAEF;
    border-radius: 10px;
    padding: 6px;
    selection-background-color: #FFF3E6;
    selection-color: #D96B16;
    outline: none;
}

QListWidget::item {
    min-height: 28px;
    padding: 4px 10px;
    border-radius: 7px;
    margin-bottom: 2px;
    color: #18181B;
}

QListWidget::item:hover {
    background-color: #F4F4F6;
    color: #18181B;
}

QListWidget::item:selected {
    background-color: #FFF3E6;
    color: #D96B16;
}

/* ================= 滚动区域 / 菜单 / 提示框 ================= */
QScrollArea {
    background-color: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background-color: transparent;
}

QMenu {
    background-color: #FFFFFF;
    color: #18181B;
    border: 1px solid #E4E4E8;
    border-radius: 10px;
    padding: 6px;
}

QMenu::item {
    padding: 7px 22px 7px 14px;
    border-radius: 6px;
    color: #18181B;
}

QMenu::item:selected {
    background-color: #FFF3E6;
    color: #D96B16;
}

QMenu::separator {
    height: 1px;
    background: #EFEFF2;
    margin: 4px 8px;
}

QToolTip {
    background-color: #18181B;
    color: #FFFFFF;
    border: none;
    border-radius: 6px;
    padding: 5px 9px;
    font-size: 12px;
}

QSplitter::handle {
    background-color: #EAEAEF;
}
"""

WARM_LIGHT_STYLE = WARM_LIGHT_STYLE.replace("__CHECK_SVG__", _CHECK_SVG_PATH)

# Backward-compatible export alias used by MainWindow and tests
MODERN_DARK_STYLE = WARM_LIGHT_STYLE
