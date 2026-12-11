"""针对扫描/搜索提速、批量哈希缓存、AI 语义审核缓存及原创小鼠图标的专项测试。"""

import os
import sys
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.core.ai_cache import AISemanticAuditCache
from app.core.hash_cache import HashCache
from app.core.unified_scanner import fast_aggregate_directory
from app.ui.components.data_table import FileTableModel, FileSortFilterProxyModel
from app.ui.icons import get_brand_emblem_pixmap, get_brand_window_icon
from app.utils.file_helper import categorize_file_by_ext


def test_fast_aggregate_directory_scandir_accuracy(tmp_path):
    """验证 os.scandir 版目录聚合能精确统计嵌套文件总大小、数量与最新 mtime。"""
    sub = tmp_path / "nested" / "deep"
    sub.mkdir(parents=True)
    f1 = tmp_path / "a.bin"
    f2 = sub / "b.bin"
    f1.write_bytes(b"x" * 1024)
    f2.write_bytes(b"y" * 2048)

    total_bytes, total_files, latest_mtime = fast_aggregate_directory(str(tmp_path))
    assert total_bytes == 3072
    assert total_files == 2
    assert latest_mtime > 0


def test_categorize_file_by_ext_o1_compatibility():
    """验证 O(1) 扩展名分类同时兼容 Path、文件路径与纯扩展名。"""
    assert categorize_file_by_ext(Path("demo/video.MP4")) == categorize_file_by_ext(".mp4")
    assert categorize_file_by_ext("demo/report.pdf") == categorize_file_by_ext(".pdf")
    assert categorize_file_by_ext(".unknown_ext_xyz") == "其他文件"


def test_hash_cache_batch_roundtrip_and_invalidation(tmp_path):
    """验证 HashCache 批量读写事务及文件变更失效校验。"""
    cache = HashCache.__new__(HashCache)
    cache._init_db(tmp_path / "test_hash.db")

    rows = [
        (r"C:\fake\a.iso", 4096, 1700000001.0, "md5", "s_a", "f_a"),
        (r"C:\fake\b.iso", 8192, 1700000002.0, "md5", "s_b", None),
    ]
    cache.put_hashes_batch(rows)

    res = cache.get_hashes_batch(
        [(r"C:\fake\a.iso", 4096, 1700000001.0), (r"C:\fake\b.iso", 9999, 1700000002.0)],
        "md5",
    )
    assert res[r"C:\fake\a.iso"] == ("s_a", "f_a")
    assert r"C:\fake\b.iso" not in res  # size 变更应判定缓存失效


def test_ai_semantic_audit_cache_lru_and_sqlite(tmp_path):
    """验证两级 AI 语义缓存的键稳定性、内存命中与跨实例持久化复用。"""
    db_file = tmp_path / "ai_cache.db"
    c1 = AISemanticAuditCache.__new__(AISemanticAuditCache)
    c1._setup(db_file)

    k1 = c1.build_key("classify_unit", "MiniMax-M3", {"name": "uv", "samples": ["a", "b"]})
    k2 = c1.build_key("classify_unit", "minimax-m3", {"samples": ["a", "b"], "name": "uv"})
    assert k1 == k2

    payload = {"category": "开发缓存", "confidence": 0.95}
    c1.put(k1, payload, task_type="classify_unit", ttl_seconds=3600)

    # 内存命中
    assert c1.get(k1) == payload
    assert c1.get_stats()["hits"] >= 1

    # 新实例冷启动从 SQLite 命中
    c2 = AISemanticAuditCache.__new__(AISemanticAuditCache)
    c2._setup(db_file)
    assert c2.get(k1) == payload


def test_data_table_multi_token_cached_search():
    """验证 FileSortFilterProxyModel 预聚合检索缓存与多词空格 AND 过滤。"""
    app = QApplication.instance() or QApplication(sys.argv)
    items = [
        {"name": "uv_cache.tmp", "path": r"C:\Users\me\AppData\Local\uv\uv_cache.tmp", "size": 100, "category": "开发缓存", "tag": "安全可清理", "phase_status": "规则已识别"},
        {"name": "vacation.mp4", "path": r"D:\Videos\vacation.mp4", "size": 200, "category": "视频媒体", "tag": "重复副本", "phase_status": "哈希已确认"},
    ]
    model = FileTableModel(items, is_selectable=True)
    proxy = FileSortFilterProxyModel()
    proxy.setSourceModel(model)

    proxy.set_filter_keyword("uv 缓存")
    assert proxy.rowCount() == 1
    assert proxy.sourceModel()._data[proxy.mapToSource(proxy.index(0, 0)).row()]["name"] == "uv_cache.tmp"

    proxy.set_filter_keyword("mp4 哈希")
    assert proxy.rowCount() == 1
    assert proxy.sourceModel()._data[proxy.mapToSource(proxy.index(0, 0)).row()]["name"] == "vacation.mp4"

    proxy.set_filter_keyword("")
    assert proxy.rowCount() == 2


def test_mouse_brand_icon_renders_valid_pixmap():
    """验证原创可爱小鼠面部 SVG 图标正常渲染无损。"""
    app = QApplication.instance() or QApplication(sys.argv)
    pm = get_brand_emblem_pixmap(64)
    assert not pm.isNull()
    assert pm.width() >= 64
    icon = get_brand_window_icon()
    assert not icon.isNull()


def test_migrator_subprocess_decode_handles_illegal_gbk_bytes_without_crash():
    """回归测试：确保 migrator 子进程字节解码在遇到非法 GBK 字节（如 0xa3）及 UTF-8/GBK 混杂输出时不触发 _readerthread 崩溃。"""
    from app.core.migrator import _decode_subprocess_output, _run_powershell_utf8

    # 1. 包含引发原崩溃的孤立 0xa3 字节，必须安全兜底不抛异常
    corrupted = b"C:\\Users\\Demo\\shortcut.lnk|D:\\Apps\\\xa3\x00test"
    decoded = _decode_subprocess_output(corrupted)
    assert "shortcut.lnk" in decoded
    assert "test" in decoded

    # 2. 纯 UTF-8 中文/特殊符号与纯 GBK 中文均能无损解码
    utf8_sample = "测试快捷方式—£©🔥.lnk|D:\\工具\\应用".encode("utf-8")
    assert "测试快捷方式—£©🔥.lnk" in _decode_subprocess_output(utf8_sample)

    gbk_sample = "为目录创建了联接".encode("gbk")
    assert _decode_subprocess_output(gbk_sample) == "为目录创建了联接"

    # 3. 真实执行 PowerShell 输出包含 0xa3 UTF-8 字符 (£ = \xc2\xa3) 确认零线程异常
    rc, out, _ = _run_powershell_utf8("Write-Output 'ok|测试£符号'")
    assert rc == 0
    assert "测试£符号" in out


def test_task_manager_completed_progress_convergence_and_history_heal():
    """验证任务完成时进度自动收敛至 100%，且历史遗留 0%/99% 已完成记录加载时自动自愈。"""
    from app.core.task_manager import TaskItem, TaskStatus, TaskType, global_task_manager

    # 1. 历史反序列化自愈
    stale_dict = {
        "task_id": "TASK_LEGACY_01",
        "name": "全景扫描 (D:\\)",
        "task_type": TaskType.SCAN.value,
        "status": TaskStatus.COMPLETED.value,
        "current_phase": "",
        "progress_percent": 0.0,
        "eta_seconds": 12,
    }
    healed = TaskItem.from_dict(stale_dict)
    assert healed.progress_percent == 100.0
    assert healed.eta_seconds == 0
    assert healed.current_phase == "已完成"

    # 2. 运行态完成收敛
    t = global_task_manager.create_task("单元测试扫描任务", TaskType.SCAN)
    global_task_manager.update_task_progress(t.task_id, phase="阶段一扫描中...", processed_count=5, total_count=10)
    assert 49.0 <= t.progress_percent <= 51.0
    global_task_manager.set_task_status(t.task_id, TaskStatus.COMPLETED)
    assert t.progress_percent == 100.0
    assert t.eta_seconds == 0
    # 清理测试任务条目
    with global_task_manager._task_lock:
        global_task_manager._tasks.pop(t.task_id, None)


def test_data_table_disables_wordwrap_and_uses_middle_elide():
    """验证资产明细表格禁用折行并采用中间省略，杜绝长文件名只显示 '[实体集体] ...'。"""
    from app.ui.components.data_table import FileDataGridWidget
    from PySide6.QtCore import Qt

    app = QApplication.instance() or QApplication(sys.argv)
    grid = FileDataGridWidget(is_selectable=True)
    assert grid.table_view.wordWrap() is False
    assert grid.table_view.textElideMode() == Qt.ElideMiddle


def test_collective_detection_accuracy_upgrades(tmp_path):
    """验证合集判断优化：消除英文词缀误判、空目录/占位目录/安装包目录误封，并识别 Git/CMake/Unity/Obsidian/多级缓存。"""
    from app.core.app_detector import AppDetector

    # 1. 英文词边界：vscode/webapp/device/apple/pygame/toolkit 绝不可被误判为广义大抽屉
    for non_broad in ("vscode", "codex", "webapp", "myapp", "device", "apple", "pygame", "toolkit", "iptv"):
        assert AppDetector.match_broad_container(non_broad) is None, f"{non_broad} 不应误判为广义容器"
    # 但合法词边界与中文广义容器依然命中
    assert AppDetector.match_broad_container("my_apps") is not None
    assert AppDetector.match_broad_container("dev-projects") is not None
    assert AppDetector.match_broad_container("归档备份") is not None

    # 2. 空目录与通用占位/年份分组目录在大抽屉下绝不盲封
    backups = tmp_path / "归档备份"
    empty_sub = backups / "空文件夹"
    empty_sub.mkdir(parents=True)
    assert AppDetector.detect_directory_collective(str(empty_sub)) is None

    new_folder = backups / "新建文件夹"
    new_folder.mkdir()
    (new_folder / "a.txt").write_text("hi", encoding="utf-8")
    assert AppDetector.detect_directory_collective(str(new_folder)) is None

    year_group = backups / "2025"
    (year_group / "项目A").mkdir(parents=True)
    (year_group / "项目B").mkdir(parents=True)
    assert AppDetector.detect_directory_collective(str(year_group)) is None

    # 3. 含单个安装包 + 弱通用目录(数据/) 绝不误判为独立软件集体
    misc_dir = tmp_path / "杂项工具包"
    (misc_dir / "数据").mkdir(parents=True)
    (misc_dir / "WeChatSetup.exe").write_bytes(b"MZ" * 100)
    assert AppDetector.detect_directory_collective(str(misc_dir)) is None

    # 4. 多级路径缓存模式命中 (AppData\Local\uv\cache)
    uv_cache = tmp_path / "AppData" / "Local" / "uv" / "cache"
    uv_cache.mkdir(parents=True)
    (uv_cache / "wheel.whl").write_bytes(b"PK" * 10)
    c_uv = AppDetector.detect_directory_collective(str(uv_cache))
    assert c_uv is not None and c_uv.get("is_cache") is True

    # 5. Git 仓库根目录 / CMake / Unity / Obsidian 正确识别为合集
    git_repo = tmp_path / "my_cpp_engine"
    (git_repo / ".git").mkdir(parents=True)
    (git_repo / "main.cpp").write_text("int main(){}", encoding="utf-8")
    c_git = AppDetector.detect_directory_collective(str(git_repo))
    assert c_git is not None and c_git["collective_type"] == "开发工程集体"

    unity_proj = tmp_path / "StarGame"
    (unity_proj / "Assets").mkdir(parents=True)
    (unity_proj / "ProjectSettings").mkdir(parents=True)
    c_unity = AppDetector.detect_directory_collective(str(unity_proj))
    assert c_unity is not None and "Unity" in c_unity["software_name"]

    vault = tmp_path / "MyNotes"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / "index.md").write_text("# Notes", encoding="utf-8")
    c_vault = AppDetector.detect_directory_collective(str(vault))
    assert c_vault is not None and "Obsidian" in c_vault["software_name"]
