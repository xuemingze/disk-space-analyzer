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

    # 2. 运行态完成收敛（隔离 _HISTORY_FILE 避免污染宿主用户历史记录）
    from pathlib import Path
    old_history = global_task_manager._HISTORY_FILE
    try:
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            global_task_manager._HISTORY_FILE = Path(td) / "test_task_history.json"
            t = global_task_manager.create_task("单元测试扫描任务", TaskType.SCAN)
            global_task_manager.update_task_progress(t.task_id, phase="阶段一扫描中...", processed_count=5, total_count=10)
            assert 49.0 <= t.progress_percent <= 51.0
            global_task_manager.set_task_status(t.task_id, TaskStatus.COMPLETED)
            assert t.progress_percent == 100.0
            assert t.eta_seconds == 0
            assert len(t.logs) >= 3  # 创建 + 阶段切换 + 完成 均自动写日志
            with global_task_manager._task_lock:
                global_task_manager._tasks.pop(t.task_id, None)
    finally:
        global_task_manager._HISTORY_FILE = old_history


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


def test_task_log_dialog_live_streaming_and_legacy_fallback(tmp_path):
    """验证任务运行日志不再为空：生命周期自动入志、弹窗实时订阅流式追加、旧版无日志任务展示结构化摘要。"""
    from app.core.task_manager import global_task_manager, TaskItem, TaskType, TaskStatus
    from app.ui.components.task_manager_widget import TaskLogDialog

    app = QApplication.instance() or QApplication(sys.argv)
    old_history = global_task_manager._HISTORY_FILE
    try:
        global_task_manager._HISTORY_FILE = tmp_path / "hist.json"
        # 1. 实时任务创建 -> 打开弹窗 -> 运行期间追加日志应实时渲染进文本框
        t = global_task_manager.create_task("实时日志验证扫描", TaskType.SCAN)
        dlg = TaskLogDialog(t)
        assert "任务已创建" in dlg.log_text.toPlainText()

        global_task_manager.append_log(t.task_id, "第 1 层 AI 裁决: 识别合集 3 个", "success")
        app.processEvents()
        content = dlg.log_text.toPlainText()
        assert "第 1 层 AI 裁决: 识别合集 3 个" in content
        dlg.close()

        # 2. 旧版历史任务 logs=[] 时，展示结构化任务摘要而非空白页
        legacy = TaskItem("TASK_LEGACY_1", "历史全景扫描 (D:\\)", TaskType.SCAN)
        legacy.status = TaskStatus.COMPLETED
        legacy.progress_percent = 100.0
        legacy.current_phase = "已完成"
        legacy.logs = []
        dlg_legacy = TaskLogDialog(legacy)
        legacy_txt = dlg_legacy.log_text.toPlainText()
        assert "TASK_LEGACY_1" in legacy_txt
        assert "已完成" in legacy_txt
        dlg_legacy.close()

        with global_task_manager._task_lock:
            global_task_manager._tasks.pop(t.task_id, None)
    finally:
        global_task_manager._HISTORY_FILE = old_history


def test_ai_judge_directory_collectives_batch_and_cache(tmp_path, monkeypatch):
    """验证 AIService.judge_directory_collectives_batch 批量解析与二次零 Token 语义缓存命中。"""
    import json as _json
    from unittest.mock import MagicMock
    from app.core.ai_service import AIService
    from app.core.ai_cache import AISemanticAuditCache

    temp_cache = object.__new__(AISemanticAuditCache)
    temp_cache._setup(tmp_path / "ai_dir_cache.db")
    monkeypatch.setattr("app.core.ai_cache.ai_audit_cache", temp_cache)
    monkeypatch.setattr("app.core.ai_service.ai_audit_cache", temp_cache)

    profiles = [
        {
            "dir_id": "d_0",
            "name": "MyPortableTool",
            "parent": "D:\\",
            "depth": 1,
            "is_broad_container": False,
            "direct_files": 4,
            "direct_dirs": 1,
            "sample_files": ["tool.exe", "config.ini"],
            "sample_dirs": ["data"],
            "ext_hist": {".exe": 1, ".ini": 1},
            "has_hard_manifest": False,
            "shallow_bytes": 4096,
        },
        {
            "dir_id": "d_1",
            "name": "GamesHub",
            "parent": "D:\\",
            "depth": 1,
            "is_broad_container": False,
            "direct_files": 1,
            "direct_dirs": 3,
            "sample_files": ["readme.txt"],
            "sample_dirs": ["CyberGame", "PixelQuest"],
            "ext_hist": {".txt": 1},
            "has_hard_manifest": False,
            "shallow_bytes": 512,
        },
    ]

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": _json.dumps(
                        {
                            "decisions": [
                                {
                                    "dir_id": "d_0",
                                    "is_collective": True,
                                    "collective_type": "便携绿色软件",
                                    "category": "软件安装与程序 (Apps & Installers)",
                                    "recommended_subpath": "实用工具/MyPortableTool",
                                    "confidence": 0.92,
                                    "reason": "含主程序与数据子目录，不可拆分",
                                },
                                {
                                    "dir_id": "d_1",
                                    "is_collective": False,
                                    "collective_type": "分类容器",
                                    "category": "媒体与影音资源 (Media & Entertainment)",
                                    "recommended_subpath": "",
                                    "confidence": 0.90,
                                    "reason": "多款游戏汇总容器，需下钻判断子目录",
                                },
                            ]
                        },
                        ensure_ascii=False,
                    )
                }
            }
        ]
    }
    mock_session = MagicMock()
    mock_session.post.return_value = mock_resp
    monkeypatch.setattr(AIService, "get_session", classmethod(lambda cls: mock_session))
    # 让测试能同时验证缓存写回与二次直通
    monkeypatch.setattr("app.core.ai_service._is_mocked_callable", lambda fn: False)

    decisions1, stats1 = AIService.judge_directory_collectives_batch(
        dir_profiles=profiles,
        base_url="https://mock.local/v1",
        api_key="sk-test",
        model="mock-llm",
    )
    assert stats1["llm_judged"] == 2 and stats1["cache_hits"] == 0
    assert decisions1["d_0"]["is_collective"] is True
    assert decisions1["d_1"]["is_collective"] is False
    assert mock_session.post.call_count == 1

    # 二次调用：完全命中语义缓存，0 次 HTTP 请求
    decisions2, stats2 = AIService.judge_directory_collectives_batch(
        dir_profiles=profiles,
        base_url="https://mock.local/v1",
        api_key="sk-test",
        model="mock-llm",
    )
    assert stats2["cache_hits"] == 2 and stats2["llm_judged"] == 0
    assert mock_session.post.call_count == 1
    assert decisions2["d_0"]["_from_cache"] is True


def test_bfs_ai_guided_collective_scan_loop(tmp_path, monkeypatch):
    """验证 BFS AI 逐层协同扫描闭环：根目录先交 AI -> 合集立即剪枝反馈 -> 非合集继续下钻并再次 AI 判别，全程实时进度与日志。"""
    from app.core.unified_scanner import UnifiedScanner
    from app.core.ai_service import AIService
    from app.config import app_config

    # 构造 2 层测试目录结构（刻意避开硬清单文件，确保全部流经 AI 逐层裁决）
    tool_dir = tmp_path / "MyPortableTool"
    (tool_dir / "data").mkdir(parents=True)
    (tool_dir / "tool_runner.bin").write_bytes(b"A" * 2048)
    (tool_dir / "data" / "prefs.cfg").write_text("theme=light", encoding="utf-8")

    hub_dir = tmp_path / "ArcadeVault"
    game_dir = hub_dir / "CyberOdyssey"
    (game_dir / "paks").mkdir(parents=True)
    (game_dir / "paks" / "world.pak").write_bytes(b"B" * 4096)
    (hub_dir / "catalog.txt").write_text("games list", encoding="utf-8")

    # 配置伪 LLM 参数以激活 AI BFS 通道
    monkeypatch.setattr(
        app_config,
        "get",
        lambda *keys, default=None: (
            {"base_url": "https://mock.local/v1", "api_key": "sk-mock", "model": "mock-fast"}
            if keys == ("llm",)
            else default
        ),
    )

    ai_rounds = []

    def fake_judge_batch(dir_profiles, **kwargs):
        names = [p["name"] for p in dir_profiles]
        ai_rounds.append((dir_profiles[0]["depth"], sorted(names)))
        decisions = {}
        for p in dir_profiles:
            did = p["dir_id"]
            if p["name"] == "MyPortableTool":
                decisions[did] = {
                    "dir_id": did,
                    "is_collective": True,
                    "collective_type": "便携工具集体",
                    "category": "软件安装与程序 (Apps & Installers)",
                    "recommended_subpath": "实用工具/MyPortableTool",
                    "confidence": 0.93,
                    "reason": "独立便携工具包，整体保全",
                }
            elif p["name"] == "ArcadeVault":
                decisions[did] = {
                    "dir_id": did,
                    "is_collective": False,
                    "collective_type": "分类容器",
                    "category": "媒体与影音资源 (Media & Entertainment)",
                    "recommended_subpath": "",
                    "confidence": 0.91,
                    "reason": "顶层游戏仓库容器，应继续下钻",
                }
            elif p["name"] == "CyberOdyssey":
                decisions[did] = {
                    "dir_id": did,
                    "is_collective": True,
                    "collective_type": "单机游戏集体",
                    "category": "媒体与影音资源 (Media & Entertainment)",
                    "recommended_subpath": "单机游戏/CyberOdyssey",
                    "confidence": 0.95,
                    "reason": "独立游戏资源包，整体封包",
                }
        return decisions, {"total": len(dir_profiles), "cache_hits": 0, "llm_judged": len(dir_profiles)}

    monkeypatch.setattr(AIService, "judge_directory_collectives_batch", classmethod(lambda cls, **kw: fake_judge_batch(**kw)))

    phase_events = []
    log_events = []

    assets = UnifiedScanner.scan_directory_ai_bfs(
        root_paths=[str(tmp_path)],
        prune_collectives=True,
        skip_system_protected=True,
        phase_progress_callback=lambda pct, txt: phase_events.append((pct, txt)),
        log_callback=lambda msg, lvl: log_events.append((lvl, msg)),
        ai_max_depth=3,
        silent=True,
    )

    # 1. 验证两轮 BFS AI 逐层调用：第 1 层判 ArcadeVault + MyPortableTool，第 2 层仅下钻并判 CyberOdyssey
    assert ai_rounds == [(1, ["ArcadeVault", "MyPortableTool"]), (2, ["CyberOdyssey"])]

    by_name = {a.name: a for a in assets}
    # 2. MyPortableTool 在第 1 层被 AI 封印并剪枝，内部文件绝不散落
    assert "MyPortableTool" in by_name and by_name["MyPortableTool"].is_collective is True
    assert "AI实时裁决" in by_name["MyPortableTool"].tag
    assert "tool_runner.bin" not in by_name and "prefs.cfg" not in by_name

    # 3. ArcadeVault 非合集继续下钻：catalog.txt 被独立收录，CyberOdyssey 在第 2 层被 AI 封印并剪枝
    assert "ArcadeVault" not in by_name
    assert "catalog.txt" in by_name and by_name["catalog.txt"].is_collective is False
    assert "CyberOdyssey" in by_name and by_name["CyberOdyssey"].is_collective is True
    assert by_name["CyberOdyssey"].target_subpath == "单机游戏/CyberOdyssey"
    assert "world.pak" not in by_name

    # 4. 验证实时进度与实时日志流非空且覆盖关键阶段
    assert len(phase_events) >= 3
    assert phase_events[-1][0] >= phase_events[0][0]
    joined_logs = "\n".join(msg for _, msg in log_events)
    assert "AI合集" in joined_logs
    assert "非合集" in joined_logs
    assert "继续下钻" in joined_logs


def test_home_view_deduplicates_migrate_button_in_favor_of_archive():
    """验证审查页底部操作栏已精简二选一：移除重复的「智能迁移」，保留「一键归档」。"""
    from app.ui.home_view import HomeView

    app = QApplication.instance() or QApplication(sys.argv)
    view = HomeView()
    assert hasattr(view, "btn_archive")
    assert not hasattr(view, "btn_migrate")
    view.close()


def test_scanned_collectives_auto_sink_to_app_topology_and_notify_ui(tmp_path, monkeypatch):
    """验证扫描完毕后新识别合集自动实时下沉至应用拓扑（过滤缓存目录、发出实时事件并支持移除）。"""
    from app.core import registry_detector as rd
    from app.core.events import event_bus

    app = QApplication.instance() or QApplication(sys.argv)
    iso_file = tmp_path / "scanned_collectives.json"
    monkeypatch.setattr(rd, "SCANNED_COLLECTIVES_PERSIST_FILE", iso_file)
    rd.RegistryAppDetector._cached_apps = None
    rd.RegistryAppDetector._cached_roots_sorted = None

    events_received = []
    event_bus.app_topology_updated.connect(lambda a, tot: events_received.append((a, tot)))

    fake_app_dir = tmp_path / "BlenderPortable"
    fake_app_dir.mkdir()
    fake_cache_dir = tmp_path / "node_modules"
    fake_cache_dir.mkdir()

    added = rd.RegistryAppDetector.register_scanned_collectives(
        [
            {
                "name": "BlenderPortable",
                "path": str(fake_app_dir),
                "is_directory_collective": True,
                "collective_type": "便携绿色软件",
                "category": "软件安装与程序 (Apps & Installers)",
                "collective_info": {"software_name": "Blender Portable", "collective_type": "便携绿色软件"},
            },
            {
                "name": "node_modules",
                "path": str(fake_cache_dir),
                "is_directory_collective": True,
                "collective_type": "开发依赖缓存",
                "category": "缓存与开发依赖",
                "collective_info": {"is_cache": True},
            },
        ],
        emit_event=True,
        persist_file=iso_file,
    )
    app.processEvents()

    assert added == 1
    assert len(events_received) >= 1 and events_received[-1][0] == 1

    apps = rd.RegistryAppDetector.get_installed_apps(force_reload=True)
    low_app = os.path.normcase(os.path.normpath(str(fake_app_dir)))
    low_cache = os.path.normcase(os.path.normpath(str(fake_cache_dir)))
    assert low_app in apps and apps[low_app].source == "ai_scanned"
    assert low_cache not in apps

    # 支持从应用拓扑中手动移除下沉条目
    assert rd.RegistryAppDetector.remove_scanned_collective(str(fake_app_dir), persist_file=iso_file) is True
    apps_after = rd.RegistryAppDetector.get_installed_apps(force_reload=True)
    assert low_app not in apps_after


def test_all_scan_modules_unified_to_bfs_ai_and_quick_organize_has_progress_bar():
    """验证自动化中心、文件整理、管道、查重全部统一走 BFS AI 扫描，且快速整理页具备执行进度条。"""
    import inspect
    from app.automation import scheduler, watcher
    from app.core import scan_pipeline
    from app.dedup import detector
    from app.ui import organizer_view
    from app.ui.automation.quick_organize_page import QuickOrganizePage

    assert "scan_directory_ai_bfs" in inspect.getsource(scheduler.TaskScheduler._execute_scheduled_task)
    assert "scan_directory_ai_bfs" in inspect.getsource(watcher.RuleWatcher._check_rule)
    assert "scan_directory_ai_bfs" in inspect.getsource(scan_pipeline.FastMetadataDiscoveryStep.execute)
    assert "scan_directory_ai_bfs" in inspect.getsource(detector.DedupDetector.scan_and_analyze)
    assert "enable_ai_layer_scan=True" in inspect.getsource(organizer_view.OrganizerView.start_ai_planning)

    app = QApplication.instance() or QApplication(sys.argv)
    page = QuickOrganizePage()
    assert hasattr(page, "exec_progress_bar")
    assert hasattr(page, "lbl_exec_status")
    page._update_progress_ui(64, "正在扫描 [桌面清理] · 第 1 层 AI 裁决...", "已扫 32 项")
    assert page.exec_progress_bar.value() == 64
    assert "桌面清理" in page.lbl_exec_status.text()
    page.close()
