"""测试 AI 卸载风险评估、高危系统依赖自动/手动黑名单、家族折叠省 Token 与人类化功能分类。"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import app_config
from app.core.ai_service import AIService
from app.core.cleaner import DeleteWorker
from app.core.offline_rules import (
    GAME_GENRE_CATEGORIES,
    SOFTWARE_FUNCTION_CATEGORIES,
    add_to_system_blacklist,
    assess_local_uninstall_risk,
    evaluate_offline_governance,
    fold_directory_profiles_by_family,
    get_system_blacklist_paths,
    is_in_system_blacklist,
    is_protected_user_or_system_path,
    normalize_family_stem,
    remove_from_system_blacklist,
)


@pytest.fixture(autouse=True)
def isolated_blacklist():
    orig = list(app_config.get("system_blacklist", default=[]) or [])
    app_config.set("system_blacklist", [], level="global")
    yield
    app_config.set("system_blacklist", orig, level="global")


def test_taxonomy_constants_cover_software_and_games():
    for sw in ("聊天社交", "输入法", "浏览器", "编程软件", "驱动工具", "智能生成"):
        assert sw in SOFTWARE_FUNCTION_CATEGORIES
    for gm in ("角色扮演", "动作冒险", "MOBA", "模拟经营", "平台工具"):
        assert gm in GAME_GENRE_CATEGORIES


def test_family_folding_and_ai_fanout_saves_tokens():
    assert normalize_family_stem("IT资产管理2026") == "IT资产管理"
    assert normalize_family_stem("IT资产管理2026副本") == "IT资产管理"
    assert normalize_family_stem("IT资产管理2026-1") == "IT资产管理"

    profiles = [
        {"dir_id": "d_0", "name": "IT资产管理2026", "parent": "工作项目", "depth": 1, "file_count": 12, "subdir_count": 2},
        {"dir_id": "d_1", "name": "IT资产管理2026副本", "parent": "工作项目", "depth": 1, "file_count": 12, "subdir_count": 2},
        {"dir_id": "d_2", "name": "IT资产管理2026-1", "parent": "工作项目", "depth": 1, "file_count": 10, "subdir_count": 1},
    ]
    reps, fmap = fold_directory_profiles_by_family(profiles)
    assert len(reps) == 1
    assert set(fmap["d_0"]) == {"d_0", "d_1", "d_2"}

    fake_resp = MagicMock(status_code=200)
    fake_resp.json.return_value = {
        "choices": [{
            "message": {
                "content": json.dumps({
                    "decisions": [{
                        "dir_id": "d_0",
                        "is_collective": True,
                        "collective_type": "业务账套集体",
                        "category": "文档报表与账套 (Docs & Business)",
                        "sub_category": "资产管理类",
                        "uninstall_risk": "安全可卸",
                        "recommended_subpath": "资产管理类/IT资产管理",
                        "reason": "IT资产管理项目同族多版本",
                        "confidence": 0.94,
                    }]
                }, ensure_ascii=False)
            }
        }]
    }

    with patch("requests.post", return_value=fake_resp) as mock_post:
        decisions, stats = AIService.judge_directory_collectives_batch(
            profiles, base_url="https://api.example.com/v1", api_key="sk-test", model="gpt-4o-mini"
        )

    assert mock_post.call_count == 1
    assert stats["family_folded"] == 2
    for did in ("d_0", "d_1", "d_2"):
        assert decisions[did]["sub_category"] == "资产管理类"
        assert decisions[did]["recommended_subpath"] == "资产管理类/IT资产管理"


def test_non_standard_system_dependency_auto_blacklist_and_user_cancel(tmp_path):
    drv_dir = tmp_path / "CustomWintunProxy"
    drv_dir.mkdir()
    (drv_dir / "wintun.sys").write_bytes(b"SYS")

    risk = assess_local_uninstall_risk("CustomWintunProxy", str(drv_dir), ["wintun.sys"])
    assert risk["is_system_dependency"] is True
    assert risk["uninstall_risk"] == "系统依赖-高危禁删"

    verdict = evaluate_offline_governance(str(drv_dir), name="CustomWintunProxy", is_collective=True)
    assert verdict["tier"] == "keep"
    assert verdict["protected"] is True

    # 通过 analyze_directory_or_app_with_ai 自动拉黑
    res = AIService.analyze_directory_or_app_with_ai("", "", "", str(drv_dir))
    assert res["uninstall_risk"] == "系统依赖-高危禁删"
    assert is_in_system_blacklist(str(drv_dir)) is True
    assert is_protected_user_or_system_path(str(drv_dir)) is True

    # DeleteWorker 必须拦截黑名单路径
    summary_holder = {}
    worker = DeleteWorker([str(drv_dir)], to_recycle_bin=True)
    worker.finished_signal.connect(lambda ok, s: summary_holder.update(s))
    worker.run()
    assert drv_dir.exists()
    assert summary_holder["failed_count"] == 1

    # 用户可随时取消黑名单
    assert remove_from_system_blacklist(str(drv_dir)) is True
    assert is_in_system_blacklist(str(drv_dir)) is False
    assert add_to_system_blacklist(str(drv_dir), reason="手动加黑", auto=False) is True
    assert str(drv_dir.resolve()) in [str(Path(p).resolve()) for p in get_system_blacklist_paths()]


def test_ui_app_manager_and_settings_blacklist_controls(tmp_path):
    app = QApplication.instance() or QApplication(sys.argv)
    from app.ui.app_manager_view import AppManagerView
    from app.ui.settings_view import SettingsView

    sample_dir = tmp_path / "MySharedSDK"
    sample_dir.mkdir()
    add_to_system_blacklist(str(sample_dir), reason="公共SDK保护", auto=True)

    sv = SettingsView()
    assert sv.blacklist_list.count() >= 1
    assert "自动" in sv.blacklist_list.item(0).text()

    am = AppManagerView()
    assert am.cbo_func_filter.count() > 20
    am.close()
    sv.close()


def test_software_catalog_zero_token_hit_and_token_curve_ui(tmp_path):
    from app.core.software_catalog import match_software_catalog
    from app.core.token_tracker import TokenUsageTracker
    from app.core.offline_rules import ensure_default_win_blacklist
    from app.ui.components.overview_widgets import AITokenCurveCard

    assert match_software_catalog("微信", r"D:\Apps\WeChat")["sub_category"] == "聊天社交"
    assert match_software_catalog("Qoder", r"D:\Apps\Qoder")["sub_category"] == "编程软件"
    assert match_software_catalog("原神", r"G:\Games\Genshin")["sub_category"] == "角色扮演"
    assert match_software_catalog("Steam", r"D:\Steam")["sub_category"] == "平台工具"

    # 19 类软件词库命中时 0 次调用 LLM
    profiles = [
        {"dir_id": "d_0", "name": "WeChat", "path": r"D:\Apps\WeChat", "parent": "Apps", "depth": 1, "file_count": 20, "subdir_count": 3},
    ]
    with patch("requests.post") as mock_post:
        decs, stats = AIService.judge_directory_collectives_batch(
            profiles, base_url="https://api.example.com/v1", api_key="sk-test", model="gpt-4o-mini"
        )
    assert mock_post.call_count == 0
    assert stats["cache_hits"] == 1
    assert decs["d_0"]["sub_category"] == "聊天社交"

    # TokenUsageTracker + AITokenCurveCard 离屏渲染
    tracker = TokenUsageTracker(store_path=tmp_path / "tok.json")
    tracker.record_usage(120, 45, 165, task_desc="测试裁决", model="gpt-4o-mini")
    tracker.record_saved(280)
    snap = tracker.get_snapshot()
    assert snap["today_tokens"] == 165
    assert snap["saved_tokens_today"] == 280

    app = QApplication.instance() or QApplication(sys.argv)
    card = AITokenCurveCard()
    card.update_from_snapshot(snap)
    assert card.total_lbl.text() == "165"
    assert "280" in card.saved_badge.text()
    card.resize(360, 180)
    card.repaint()
    card.close()

    # Win10/11 基线黑名单首次自动注入（只注入一次，不覆盖用户取消）
    orig_seeded = app_config.get("win_blacklist_seeded", default=False)
    try:
        app_config.set("win_blacklist_seeded", False, level="global")
        added = ensure_default_win_blacklist()
        assert added >= 1
        assert app_config.get("win_blacklist_seeded", default=False) is True
        assert ensure_default_win_blacklist() == 0
    finally:
        app_config.set("win_blacklist_seeded", orig_seeded, level="global")


def test_app_manager_pagination_shift_multiselect_and_qsync_ignore(tmp_path):
    import time
    from PySide6.QtWidgets import QAbstractItemView
    from app.core.registry_detector import InstalledAppInfo
    from app.core.unified_scanner import UnifiedScanner
    from app.ui.app_manager_view import AppManagerView

    # 1. Qsync / 多文件夹同步元数据目录扫描自动忽略
    work_dir = tmp_path / "WorkSync"
    work_dir.mkdir()
    (work_dir / "doc.txt").write_text("ok", encoding="utf-8")
    for sync_name in (".qsync", "Qsync", "@eaDir", ".stfolder"):
        sd = work_dir / sync_name
        sd.mkdir()
        (sd / "sync_meta.db").write_bytes(b"123")

    scanned = UnifiedScanner.scan_directory([str(work_dir)], silent=True)
    scanned_paths = [a.path for a in scanned]
    assert any(p.endswith("doc.txt") for p in scanned_paths)
    assert not any(any(s in p for s in (".qsync", "Qsync", "@eaDir", ".stfolder")) for p in scanned_paths)

    # 2. AppManagerView 1,500+ 应用分页极速加载 + ExtendedSelection (Ctrl/Shift) + 批量拉黑
    app = QApplication.instance() or QApplication(sys.argv)
    am = AppManagerView()
    assert am.table_apps.selectionMode() == QAbstractItemView.ExtendedSelection

    fake_apps = [
        InstalledAppInfo(name=f"App_{i:04d}", install_root=str(tmp_path / f"App_{i:04d}"), publisher="Test", version="1.0", source="custom")
        for i in range(1500)
    ]
    t0 = time.perf_counter()
    am.all_apps = fake_apps
    am._refresh_table(fake_apps)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.8, f"1500 apps render too slow: {elapsed:.3f}s"
    assert am.table_apps.rowCount() == am.PAGE_SIZE

    am._select_all_filtered()
    assert len(am._get_selected_apps()) == len(fake_apps)
    am._batch_blacklist_selected()
    assert is_in_system_blacklist(str(tmp_path / "App_0000")) is True
    am.close()



def test_software_catalog_path_inference_and_ai_feedback(tmp_path):
    from app.core.software_catalog import (
        match_software_catalog,
        infer_software_collective_hint,
        record_ai_learned_path_alias,
    )

    # 1. 反推路径别名（英文厂商路径/版本号安装包）
    m1 = match_software_catalog("CloudMusic", r"D:\Program Files\Netease\CloudMusic")
    assert m1 and m1["sub_category"] == "音乐软件"
    m2 = match_software_catalog("SunloginClient", r"D:\Oray\SunLogin\SunloginClient")
    assert m2 and m2["sub_category"] == "系统工具"
    m3 = match_software_catalog("Bandizip-7.35-x64-Setup.exe", r"E:\Downloads\Bandizip-7.35-x64-Setup.exe")
    assert m3 and m3["sub_category"] == "解压刻录"

    # 2. 短词边界保护（不误命中无关长词）
    assert match_software_catalog("abcqqdef", r"D:\Work\abcqqdef") is None

    # 3. 合集反推区分：真实程序目录 vs 同名纯文档目录
    prog_hint = infer_software_collective_hint(
        "SunloginClient", r"D:\Tools\SunloginClient",
        sample_files=["SunloginClient.exe", "config.ini"], sample_subdirs=["bin"],
    )
    assert prog_hint and prog_hint["has_program_signals"] is True

    doc_hint = infer_software_collective_hint(
        "微信", r"D:\个人资料\微信",
        sample_files=["聊天记录备份.docx", "工作汇报.pdf"], sample_subdirs=[],
    )
    assert doc_hint and doc_hint["has_program_signals"] is False and doc_hint["is_doc_only"] is True

    # 4. AI 研判新路径反哺知识库后立即可 0-Token 命中
    learned_file = tmp_path / "ai_learned.json"
    key = record_ai_learned_path_alias("MyTurboBench", "VendorZ", "系统工具", persist_file=learned_file)
    assert key == "vendorz/myturbobench"
    assert learned_file.exists()
    m4 = match_software_catalog("MyTurboBench", r"C:\Apps\VendorZ\MyTurboBench")
    assert m4 and m4["sub_category"] == "系统工具"



def test_large_table_selection_perf_no_freeze():
    import time
    from PySide6.QtWidgets import QApplication
    from app.ui.components.data_table import FileDataGridWidget

    app = QApplication.instance() or QApplication(sys.argv)
    grid = FileDataGridWidget(is_selectable=True)
    rows = [
        {"name": f"f_{i}.bin", "path": f"C:/Temp/f_{i}.bin", "size": 1024, "mtime": 1700000000}
        for i in range(50000)
    ]
    grid.populate_data(rows)
    t0 = time.perf_counter()
    grid.select_all(True)
    grid.invert_selection()
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.8, f"50k selection too slow: {elapsed:.3f}s"
    grid.close()



def test_depth5_filter_antigravity_fix_and_app_mgr_subpages(tmp_path):
    from PySide6.QtWidgets import QApplication
    from app.core.software_catalog import match_software_catalog
    from app.core.unified_scanner import UnifiedScanner
    from app.core.registry_detector import InstalledAppInfo
    from app.ui.app_manager_view import AppManagerView

    # 1. Antigravity / Gemini 分类不再误归聊天社交
    m_ag = match_software_catalog("Antigravity 2.41.1", r"C:\Users\Administrator\AppData\Local\Programs\antigravity", "Google (2.41.1)")
    assert m_ag and m_ag["sub_category"] == "编程软件"
    m_gm = match_software_catalog("Gemini", r"C:\Users\Administrator\AppData\Local\Programs\gemini", "Google LLC (1.27.4)")
    assert m_gm and m_gm["sub_category"] == "智能生成"

    # 2. 第5层起仅扫描 .exe/.zip/Office 文件与含目标格式目录，过滤不相关文件与目录
    d1 = tmp_path / "L1" / "L2" / "L3" / "L4"
    d5_keep = d1 / "L5_Keep"
    d5_keep.mkdir(parents=True)
    (d5_keep / "tool.exe").write_bytes(b"MZ")
    (d5_keep / "pack.zip").write_bytes(b"PK")
    (d5_keep / "report.docx").write_bytes(b"DOC")
    (d5_keep / "junk.dat").write_bytes(b"JUNK")
    d5_noise = d1 / "L5_Noise" / "DSS"
    d5_noise.mkdir(parents=True)
    (d5_noise / "secret.key").write_bytes(b"KEY")

    scanned = UnifiedScanner.scan_directory([str(tmp_path)], prune_collectives=False, silent=True)
    names = {a.name for a in scanned}
    assert {"tool.exe", "pack.zip", "report.docx"}.issubset(names)
    assert "junk.dat" not in names and "secret.key" not in names

    # 3. AppManagerView 3 个子页面切换 & AI 研判实时同步列表 & 平台定时配置
    app = QApplication.instance() or QApplication(sys.argv)
    am = AppManagerView()
    fake_app = InstalledAppInfo(name="CustomTool", install_root=str(tmp_path / "CustomTool"), publisher="Dev", source="custom")
    am.all_apps = [fake_app]
    am.switch_subpage(0)
    assert am.sub_stack.currentIndex() == 0 and am.table_apps.rowCount() == 1
    am._on_single_ai_insight_applied({"target_path": fake_app.install_root, "sub_category": "编程软件"})
    assert "编程软件" in am.table_apps.item(0, 2).text()

    am.switch_subpage(2)
    assert am.sub_stack.currentIndex() == 1
    assert am.platform_table.rowCount() >= 19
    am.close()



def test_config_manager_atomic_save_and_auto_recover_from_empty(tmp_path):
    from app.config import ConfigManager

    cfg_path = tmp_path / "config.json"
    cm = ConfigManager(cfg_path)
    cm.set("llm.model", "test-model-recover", level="global")
    cm.set("llm.api_key", "sk-keep-me", level="global")
    assert cfg_path.with_suffix(".json.bak").exists()

    # 模拟异常截断成 0 字节（Expecting value: line 1 column 1）
    cfg_path.write_text("", encoding="utf-8")
    cm2 = ConfigManager(cfg_path)
    assert cm2.get("llm.model") == "test-model-recover"
    assert cm2.get("llm.api_key") == "sk-keep-me"
    assert cfg_path.stat().st_size > 100



def test_settings_auto_persist_llm_on_test_success(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from app.config import ConfigManager
    from app.ui import settings_view as sv

    app = QApplication.instance() or QApplication(sys.argv)
    iso_cfg = ConfigManager(tmp_path / "cfg.json")
    monkeypatch.setattr(sv, "app_config", iso_cfg)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.Ok)

    view = sv.SettingsView()
    view.base_url_input.setText("https://heysmart.funkits.cn/v1")
    view.api_key_input.setText("sk-verified-123")
    view.model_combo.setCurrentText("DeepSeek-v4.1-flash-1017")
    view.on_test_connection_finished(True, "ok")

    saved = iso_cfg.get("llm", default={})
    assert saved.get("base_url") == "https://heysmart.funkits.cn/v1"
    assert saved.get("api_key") == "sk-verified-123"
    assert saved.get("model") == "DeepSeek-v4.1-flash-1017"
    view.close()


def test_custom_prompt_keep_lnk_and_office_docs(tmp_path):
    from unittest.mock import patch, MagicMock
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from app.core.ai_service import AIService
    from app.core.organize_models import OrganizeOptions, OrganizeMode
    from app.ui.components.organize_dialog import OrganizePreviewDialog

    f_lnk = tmp_path / "Antigravity.lnk"
    f_lnk.write_bytes(b"LNK")
    f_doc = tmp_path / "集团打印机报价.docx"
    f_doc.write_bytes(b"DOCX")
    f_exe = tmp_path / "Setup.exe"
    f_exe.write_bytes(b"MZ")

    items = [
        {"name": f_lnk.name, "path": str(f_lnk), "size": 100, "ext": ".lnk", "is_directory_collective": False},
        {"name": f_doc.name, "path": str(f_doc), "size": 200, "ext": ".docx", "is_directory_collective": False},
        {"name": f_exe.name, "path": str(f_exe), "size": 300, "ext": ".exe", "is_directory_collective": False},
    ]

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [{
            "message": {
                "content": '{"groups":['
                '{"group_id":"grp_0001","app_name":"Antigravity","suggested_category":"快捷方式","recommended_subpath":"","rationale":"桌面快捷方式","confidence":0.9,"action":"归档","risk_level":"低风险","require_confirmation":false},'
                '{"group_id":"grp_0002","app_name":"集团打印机报价","suggested_category":"办公文档","recommended_subpath":"","rationale":"工作办公文档","confidence":0.9,"action":"归档","risk_level":"低风险","require_confirmation":false},'
                '{"group_id":"grp_0003","app_name":"Setup","suggested_category":"系统工具","recommended_subpath":"安装包","rationale":"软件安装包","confidence":0.95,"action":"归档","risk_level":"低风险","require_confirmation":false}'
                ']}'
            }
        }]
    }
    opts = OrganizeOptions(mode=OrganizeMode.COMPREHENSIVE, custom_prompt="把所有安装包分类整理，快捷方式和工作办公文档不动")
    with patch("requests.post", return_value=mock_resp), patch.object(AIService.get_session(), "post", return_value=mock_resp):
        groups = AIService.classify_files_with_ai(
            base_url="https://mock.local/v1", api_key="sk-test", model="mock",
            file_items=items, destination_root=str(tmp_path / "Dest"), options=opts,
        )

    by_name = {Path(g["original_root"]).name: g for g in groups}
    assert by_name["Antigravity.lnk"]["action"] == "保留"
    assert by_name["集团打印机报价.docx"]["action"] == "保留"
    assert by_name["Setup.exe"]["action"] == "归档"

    app = QApplication.instance() or QApplication(sys.argv)
    dlg = OrganizePreviewDialog(classification_items=groups, destination_root=str(tmp_path / "Dest"))
    for i in range(dlg.tree.topLevelItemCount()):
        it = dlg.tree.topLevelItem(i)
        nm = it.text(0)
        if "Antigravity.lnk" in nm or "集团打印机报价.docx" in nm:
            assert it.checkState(0) == Qt.Unchecked
    dlg.close()
