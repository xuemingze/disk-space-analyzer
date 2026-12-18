"""融合方案核心测试：NTFS Junction 原子迁移/恢复、幽灵清理、应用数据双轨分流、扫描器防双算及 UI 子页切换。"""
import os
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.core import junction_migrator as jm
from app.core.app_data_detector import scan_app_data_entries
from app.core.unified_scanner import UnifiedScanner


def test_junction_preflight_same_drive_and_critical_block(tmp_path):
    src = tmp_path / "AppData"
    src.mkdir()
    dst = tmp_path / "Target"
    dst.mkdir()

    # 同盘符拦截
    res_same = jm.JunctionMigrator.preflight_check(str(src), str(dst), check_locks=False)
    assert res_same["ok"] is False and "同一盘符" in res_same["error"]

    # 系统关键路径拦截
    res_sys = jm.JunctionMigrator.preflight_check(r"C:\Windows\System32", str(dst), check_locks=False)
    assert res_sys["ok"] is False and "安全拦截" in res_sys["error"]


def test_atomic_5_step_migration_restore_and_phantom_cleanup(tmp_path, monkeypatch):
    src_root = tmp_path / "src_drive" / "MyToolData"
    src_root.mkdir(parents=True)
    (src_root / "config.json").write_text('{"k": 1}', encoding="utf-8")
    (src_root / "sub").mkdir()
    (src_root / "sub" / "cache.bin").write_bytes(b"hello_junction")

    dst_root = tmp_path / "dst_drive"
    dst_root.mkdir()
    rec_file = tmp_path / "records.json"

    # 测试环境在 tmp_path 同盘验证真实 mklink /J，仅在 preflight 模拟跨盘符
    orig_splitdrive = jm.os.path.splitdrive

    def fake_splitdrive(p):
        norm = os.path.normcase(os.path.normpath(str(p)))
        if os.path.normcase(str(dst_root)) in norm:
            return ("Z:", norm[2:])
        return orig_splitdrive(p)

    monkeypatch.setattr(jm.os.path, "splitdrive", fake_splitdrive)

    # 1. 执行 5 步原子迁移
    res = jm.JunctionMigrator.migrate_directory(
        source_path=str(src_root),
        dest_root=str(dst_root),
        item_name="MyToolData",
        item_type="应用数据",
        check_locks=False,
        use_recycle_bin=False,
        persist_file=rec_file,
    )
    assert res["ok"] is True, res
    rec = res["record"]
    target_path = Path(rec["target_path"])
    assert target_path.is_dir()
    assert (target_path / "config.json").read_text(encoding="utf-8") == '{"k": 1}'
    assert jm.is_junction_path(str(src_root)) is True
    # 透过 Junction 读取仍然透明可读
    assert (src_root / "sub" / "cache.bin").read_bytes() == b"hello_junction"

    # 2. 扫描器遇到 Junction 应自动跳过，不重复扫描联接内部文件
    scanned = UnifiedScanner.scan_directory([str(src_root.parent)], prune_collectives=False, silent=True)
    assert not any(a.name == "cache.bin" for a in scanned)

    # 3. 执行安全恢复（仅拆 Junction 壳，将数据完整搬回原路径）
    res_restore = jm.JunctionMigrator.restore_migration(
        record_id=rec["record_id"], use_recycle_bin=False, persist_file=rec_file
    )
    assert res_restore["ok"] is True, res_restore
    assert jm.is_junction_path(str(src_root)) is False
    assert (src_root / "sub" / "cache.bin").read_bytes() == b"hello_junction"
    assert not target_path.exists()

    # 4. 幽灵记录扫描与清理
    records = jm.JunctionMigrator.load_records(rec_file)
    records.append({
        "record_id": "GHOST_1", "name": "GhostApp", "item_type": "应用数据",
        "source_path": str(tmp_path / "missing_src"), "target_path": str(tmp_path / "missing_dst"),
        "size_bytes": 1024, "migrated_at": "2026-12-18 12:00:00", "status": "active",
    })
    jm.JunctionMigrator.save_records(records, persist_file=rec_file)
    phantoms = jm.JunctionMigrator.scan_phantom_links(rec_file)
    assert len(phantoms) == 1 and phantoms[0]["record_id"] == "GHOST_1"
    assert jm.JunctionMigrator.clean_phantom_links(rec_file) == 1
    assert jm.JunctionMigrator.scan_phantom_links(rec_file) == []


def test_app_data_split_detection_and_ui_subpages(tmp_path):
    from app.ui.app_manager_view import AppManagerView

    fake_gemini = tmp_path / ".gemini"
    fake_gemini.mkdir()
    (fake_gemini / "db.json").write_bytes(b"abc123")
    custom_dir = tmp_path / "MyCustomWork"
    custom_dir.mkdir()

    items = scan_app_data_entries(
        custom_data_dirs=[str(custom_dir)],
        compute_size=True,
        extra_specs=[{"group": "AI 工具", "name": "Gemini CLI 数据", "paths": [str(fake_gemini)]}],
    )
    assert len(items) == 2
    assert items[0]["group"] == "AI 工具" and items[0]["size_bytes"] == 6 and items[0]["is_migrated"] is False
    assert items[1]["name"] == "MyCustomWork" and items[1]["item_type"] == "文件夹"

    app = QApplication.instance() or QApplication(sys.argv)
    am = AppManagerView()
    am.switch_subpage(3)
    assert am.sub_stack.currentIndex() == 2
    am.switch_subpage(4)
    assert am.sub_stack.currentIndex() == 3
    am.close()


def test_archive_ttl_auto_cleanup_and_settings(tmp_path):
    import json
    import time
    from PySide6.QtWidgets import QApplication
    from app.core.archive_ttl_cleaner import cleanup_expired_archives
    from app.ui.settings_view import SettingsView

    m_dir = tmp_path / "manifests"
    m_dir.mkdir()
    arch_root = tmp_path / "Archive"
    expired_dir = arch_root / "办公文档"
    expired_dir.mkdir(parents=True)
    expired_file = expired_dir / "old_report.pdf"
    expired_file.write_bytes(b"old_pdf_content")

    fresh_file = arch_root / "fresh.zip"
    fresh_file.write_bytes(b"fresh_zip")

    # 模拟超过 30 天的归档清单与未到期的归档清单
    now = time.time()
    (m_dir / "manifest_old.json").write_text(json.dumps({
        "created_at": now - 35 * 86400,
        "destination_root": str(arch_root),
        "rollback_status": "NONE",
        "items": [{"target_path": str(expired_file), "size": 15, "status": "success"}],
    }), encoding="utf-8")
    (m_dir / "manifest_new.json").write_text(json.dumps({
        "created_at": now - 5 * 86400,
        "destination_root": str(arch_root),
        "rollback_status": "NONE",
        "items": [{"target_path": str(fresh_file), "size": 9, "status": "success"}],
    }), encoding="utf-8")

    res = cleanup_expired_archives(retention_days=30, use_recycle_bin=False, manifest_dir=m_dir, now_ts=now, force=True)
    assert res["cleaned_files"] == 1
    assert res["cleaned_bytes"] == 15
    assert not expired_file.exists()
    assert not expired_dir.exists()  # 空子目录也一并清理
    assert fresh_file.exists()       # 未到期归档保留

    app = QApplication.instance() or QApplication(sys.argv)
    sv = SettingsView()
    assert sv.spin_arch_days.value() >= 1
    sv.close()


def test_nav_reorg_review_tabs_and_organize_dialog_size(tmp_path):
    from PySide6.QtWidgets import QApplication
    from app.ui.components.organize_dialog import OrganizePreviewDialog
    from app.ui.home_view import HomeView
    from app.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv)

    # 1. OrganizePreviewDialog 去掉重复分类列，真实获取数量与大小
    sample_dir = tmp_path / "SampleApp"
    sample_dir.mkdir()
    (sample_dir / "a.bin").write_bytes(b"x" * 2048)
    (sample_dir / "b.bin").write_bytes(b"y" * 1024)
    dlg = OrganizePreviewDialog(
        classification_items=[{
            "app_name": "SampleApp",
            "original_root": str(sample_dir),
            "target_root": "D:/归档/SampleApp",
            "effective_category": "系统工具",
            "rationale": "测试目录",
            "confidence": 0.95,
            "risk_level": "低风险",
            "action": "归档",
            "is_directory_group": True,
            "sub_items": [{"relative_path": "a.bin", "source_path": str(sample_dir / "a.bin"), "size": 0}],
        }],
        destination_root="D:/归档",
    )
    assert dlg.tree.columnCount() == 9
    headers = [dlg.tree.headerItem().text(i) for i in range(9)]
    assert "建议归档分类" not in headers and "目标规划路径" in headers
    size_col_txt = dlg.tree.topLevelItem(0).text(4)
    assert "2 项" in size_col_txt and "3.00 KB" in size_col_txt
    dlg.close()

    # 2. HomeView 审查页 Tab 精简与底栏迁移按钮
    hv = HomeView()
    tab_titles = [hv.tabs.tabText(i) for i in range(hv.tabs.count())]
    assert not any("Top 100" in t or "可释放资产" in t or "快照与安全回滚" in t for t in tab_titles)
    assert any("清理审查" in t for t in tab_titles)
    assert hasattr(hv, "btn_migrate")
    hv.close()

    # 3. MainWindow 左侧菜单重组（删除文件整理、独立数据迁移+迁移记录、新建归档中心）
    mw = MainWindow()
    assert not hasattr(mw, "btn_nav_organizer")
    assert not hasattr(mw, "btn_sub_organizer")
    assert not hasattr(mw, "organizer_view")
    assert hasattr(mw, "btn_nav_migration") and hasattr(mw, "btn_mig_sub_rec")
    assert hasattr(mw, "btn_nav_archive_center")
    mw.switch_view(6, sub_index=1)
    assert mw.stacked_widget.currentIndex() == 6 and mw.migration_stack.currentIndex() == 1
    mw.switch_view(7)
    assert mw.stacked_widget.currentIndex() == 7
    mw.data_migration_panel.stop_workers()
    mw.close()


def test_rationale_clean_and_migration_record_archive(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from app.ui.components.organize_dialog import OrganizePreviewDialog

    app = QApplication.instance() or QApplication(sys.argv)
    d = tmp_path / "PSDir"
    d.mkdir()
    (d / "ps.exe").write_bytes(b"MZ")
    dlg = OrganizePreviewDialog(
        classification_items=[{
            "app_name": "WindowsPowerShell",
            "original_root": str(d),
            "target_root": "D:/归档/系统工具/WindowsPowerShell",
            "recommended_subpath": "系统工具/WindowsPowerShell",
            "rationale": "识别依据: 系统组件，不可迁移",
            "confidence": 0.99,
            "risk_level": "高风险",
            "action": "保留",
            "is_directory_group": True,
            "sub_items": [{"relative_path": "ps.exe", "source_path": str(d / "ps.exe"), "size": 2}],
        }],
        destination_root="D:/归档",
    )
    assert dlg.tree.topLevelItem(0).text(3) == "系统组件，不可迁移"
    assert hasattr(dlg, "btn_migrate_selected")
    dlg.close()

    # 测试已迁移记录转归档（拆除联接壳）
    src_dir = tmp_path / "src_d" / "AppCache"
    src_dir.mkdir(parents=True)
    (src_dir / "f.dat").write_bytes(b"1234")
    dst_dir = tmp_path / "dst_d"
    dst_dir.mkdir()
    arch_dir = tmp_path / "arch_d"
    rec_file = tmp_path / "mig_recs.json"

    orig_splitdrive = jm.os.path.splitdrive
    monkeypatch.setattr(
        jm.os.path, "splitdrive",
        lambda p: ("Z:", str(p)[2:]) if os.path.normcase(str(dst_dir)) in os.path.normcase(str(p)) else orig_splitdrive(p),
    )
    res_mig = jm.JunctionMigrator.migrate_directory(
        str(src_dir), str(dst_dir), item_name="AppCache", check_locks=False, use_recycle_bin=False, persist_file=rec_file
    )
    assert res_mig["ok"] is True
    rid = res_mig["record"]["record_id"]
    res_arch = jm.JunctionMigrator.archive_migrated_record(rid, str(arch_dir), persist_file=rec_file)
    assert res_arch["ok"] is True
    assert not os.path.lexists(str(src_dir))
    assert (Path(res_arch["archived_path"]) / "f.dat").read_bytes() == b"1234"


def test_sidebar_order_routing_cleanup_and_multi_ignore(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QPushButton, QFileDialog
    from app.ui.main_window import MainWindow
    from app.ui.automation.rule_monitor_page import RuleMonitorPage
    from app.ui.automation.quick_organize_page import QuickOrganizePage
    from app.ui.settings_view import SettingsView

    app = QApplication.instance() or QApplication(sys.argv)
    win = MainWindow()
    nav_buttons = [b for b in win.nav_btn_group.buttons()]
    # 按侧边栏父布局中的实际垂直顺序验证一级菜单
    sidebar_layout = win.btn_nav_home.parentWidget().layout()
    ordered_nav_texts = []
    for i in range(sidebar_layout.count()):
        w = sidebar_layout.itemAt(i).widget()
        if isinstance(w, QPushButton) and w in nav_buttons:
            ordered_nav_texts.append(w.text().strip().rstrip("▸").strip())

    assert ordered_nav_texts == [
        "概览",
        "自动化中心",
        "数据迁移",
        "查重与融合",
        "应用管理",
        "归档中心",
        "设置",
    ]
    win.close()

    rm = RuleMonitorPage()
    assert not any("拓扑路由知识库" in b.text() for b in rm.findChildren(QPushButton))
    rm.close()

    qo = QuickOrganizePage()
    assert not any("拓扑路由知识库" in b.text() for b in qo.findChildren(QPushButton))
    qo.close()

    sv = SettingsView()
    sv.ignore_list.clear()
    d1 = tmp_path / "dir_a"
    d2 = tmp_path / "dir_b"
    d1.mkdir()
    d2.mkdir()

    class _FakeDlg:
        Directory = QFileDialog.Directory
        ShowDirsOnly = QFileDialog.ShowDirsOnly
        DontUseNativeDialog = QFileDialog.DontUseNativeDialog

        def __init__(self, *args, **kwargs):
            self._children = []

        def setFileMode(self, *_):
            pass

        def setOption(self, *_):
            pass

        def findChildren(self, *_):
            return []

        def exec(self):
            return True

        def selectedFiles(self):
            return [str(d1), str(d2)]

    monkeypatch.setattr("app.ui.settings_view.QFileDialog", _FakeDlg)
    sv.add_ignore_folder()
    added = [sv.ignore_list.item(i).text() for i in range(sv.ignore_list.count())]
    assert os.path.normpath(str(d1)) in added
    assert os.path.normpath(str(d2)) in added
    sv.close()


def test_realtime_table_refresh_after_migration(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from app.ui.components.organize_dialog import OrganizePreviewDialog
    from app.ui.components.migration_panels import AppDataMigrationPanel
    from app.ui.home_view import HomeView

    app = QApplication.instance() or QApplication(sys.argv)

    src_dir = tmp_path / "AppCache"
    src_dir.mkdir()
    (src_dir / "data.bin").write_bytes(b"abc")
    dst_root = tmp_path / "Target"
    dst_root.mkdir()

    # 1. OrganizePreviewDialog 迁移后立即发出 migration_completed，且 HomeView 实时移除表格行
    hv = HomeView()
    hv.global_detail_table.add_data([{
        "path": str(src_dir / "data.bin"),
        "name": "data.bin",
        "size": 3,
        "category": "应用数据",
    }])
    assert hv.global_detail_table.source_model.rowCount() == 1

    emitted_hv = []
    hv.migration_completed.connect(lambda: emitted_hv.append(True))

    dlg = OrganizePreviewDialog(
        classification_items=[{
            "app_name": "AppCache",
            "original_root": str(src_dir),
            "target_root": "D:/归档/AppCache",
            "recommended_subpath": "AppCache",
            "rationale": "缓存目录",
            "confidence": 0.95,
            "risk_level": "低风险",
            "action": "迁移",
            "is_directory_group": True,
            "sub_items": [{"relative_path": "data.bin", "source_path": str(src_dir / "data.bin"), "size": 3}],
        }],
        destination_root="D:/归档",
    )
    dlg.migration_completed.connect(hv._on_organize_migration_completed)
    dlg.tree.topLevelItem(0).setCheckState(0, Qt.Checked)

    monkeypatch.setattr(
        jm.JunctionMigrator, "migrate_directory",
        lambda **kwargs: {"ok": True, "record": {"record_id": "r1", "target_path": str(dst_root / "AppCache")}},
    )
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.Ok)

    dlg.execute_migrate_selected()
    assert dlg.tree.topLevelItemCount() == 0
    assert hv.global_detail_table.source_model.rowCount() == 0
    assert emitted_hv == [True]
    dlg.close()
    hv.close()

    # 2. AppDataMigrationPanel 忽略过期 _scan_gen，防止旧后台大小统计覆盖迁移后最新状态
    panel = AppDataMigrationPanel()
    panel._scan_gen = 2
    panel.items = [{"name": "FreshItem", "path": str(src_dir), "group": "AI", "size_bytes": 3, "is_migrated": True}]
    panel._on_sizes_ready([{"name": "StaleItem", "path": str(src_dir), "group": "AI", "size_bytes": 99, "is_migrated": False}], gen=1)
    assert panel.items[0]["name"] == "FreshItem"
    assert panel.items[0]["is_migrated"] is True
    panel.close()


def test_home_archive_finished_updates_cleanup_tab_count(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from app.ui.home_view import HomeView

    app = QApplication.instance() or QApplication(sys.argv)
    hv = HomeView()
    hv.cleanup_review_widget._tier_items = {
        "primary": [{"path": str(tmp_path / "a.tmp"), "name": "a.tmp", "size": 100}],
        "optional": [{"path": str(tmp_path / "b.tmp"), "name": "b.tmp", "size": 200}],
        "keep": [],
    }
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.No)
    hv.on_home_archive_finished("", {
        "success_count": 1,
        "failed_count": 0,
        "skipped_count": 0,
        "archived_bytes": 100,
        "success_paths": [str(tmp_path / "a.tmp")],
    })
    cr_idx = hv.tabs.indexOf(hv.cleanup_review_widget)
    assert "🧹 清理审查 [1]" in hv.tabs.tabText(cr_idx)
    hv.close()


def test_rollback_widget_filters_rolledback_and_cleans_zero_rollable(tmp_path, monkeypatch):
    import json
    import time
    from PySide6.QtWidgets import QApplication, QMessageBox
    import app.core.cleaner as cleaner_mod
    import app.ui.components.rollback_widget as rw_mod
    from app.core.rollback_worker import SnapshotDeleteWorker

    app = QApplication.instance() or QApplication(sys.argv)
    m_dir = tmp_path / "manifests"
    m_dir.mkdir()
    monkeypatch.setattr(cleaner_mod, "ARCHIVE_MANIFEST_DIR", m_dir)
    monkeypatch.setattr(rw_mod, "ARCHIVE_MANIFEST_DIR", m_dir)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.Ok)

    # 快照1：1 个可回滚 + 1 个已回滚
    m1 = m_dir / "manifest_1.json"
    m1.write_text(json.dumps({
        "backup_id": "B1",
        "created_at": time.time(),
        "destination_root": "D:/归档",
        "rollback_status": "PARTIAL_ROLLEDBACK",
        "items": [
            {"entry_id": "e1", "original_path": "E:/dir/keep_rb.txt", "archived_path": "D:/归档/keep_rb.txt", "size": 10, "operation_status": "success", "rollback_status": "pending"},
            {"entry_id": "e2", "original_path": "E:/dir/done_rb.txt", "archived_path": "D:/归档/done_rb.txt", "size": 20, "operation_status": "success", "rollback_status": "success"},
        ],
    }), encoding="utf-8")

    # 快照2：可回滚为 0（即使 rollback_status 仍为 NONE）
    m2 = m_dir / "manifest_2.json"
    m2.write_text(json.dumps({
        "backup_id": "B2",
        "created_at": time.time() - 10,
        "destination_root": "D:/归档",
        "rollback_status": "NONE",
        "items": [
            {"entry_id": "e3", "original_path": "E:/dir/already.txt", "archived_path": "D:/归档/already.txt", "size": 30, "operation_status": "success", "rollback_status": "success"},
        ],
    }), encoding="utf-8")

    w = rw_mod.RollbackWidget()
    assert w.list_widget.count() == 2
    b1_row = next(i for i in range(w.list_widget.count()) if "B1" in w.list_widget.item(i).text())
    w.list_widget.item(b1_row).setSelected(True)
    # 右侧仅显示可回滚的 1 条（keep_rb.txt），已回滚的 done_rb.txt 不显示
    assert w.tree_widget.topLevelItemCount() == 1
    assert w.tree_widget.topLevelItem(0).childCount() == 1
    assert w.tree_widget.topLevelItem(0).child(0).text(0) == "keep_rb.txt"

    # 模拟回滚完成后实时刷新
    data1 = json.loads(m1.read_text(encoding="utf-8"))
    data1["rollback_status"] = "FULL_ROLLEDBACK"
    data1["items"][0]["rollback_status"] = "success"
    m1.write_text(json.dumps(data1), encoding="utf-8")
    w.on_rollback_finished(True, {"success_count": 1, "failed_count": 0, "skipped_count": 0})
    assert w.tree_widget.topLevelItemCount() == 0
    assert any("FULL_ROLLEDBACK" in w.list_widget.item(i).text() for i in range(w.list_widget.count()) if "B1" in w.list_widget.item(i).text())

    # 一键清理无用快照应同时清理 FULL_ROLLEDBACK (m1) 与可回滚=0 (m2)
    worker = SnapshotDeleteWorker([], clean_all=True)
    worker.run()
    assert not m1.exists()
    assert not m2.exists()
    w.on_delete_finished(True, {"success_count": 2, "skipped_count": 0, "failed_count": 0})
    assert w.list_widget.count() == 0
    w.close()


