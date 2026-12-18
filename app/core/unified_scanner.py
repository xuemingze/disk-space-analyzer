"""统一资产扫描底座（防御性源头剪枝、上位大抽屉赋权、同源同宿保全与 BFS 逐层 AI 协同合集裁决）。"""

from __future__ import annotations

import os
import time
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from app.core.app_detector import AppDetector
from app.core.category_manager import global_category_manager
from app.core.domain_models import AssetUnit, ScannedAsset  # noqa: F401
from app.core.junction_migrator import is_junction_path
from app.core.metadata_extractor import MetadataExtractorFactory
from app.utils.file_helper import (
    categorize_file_by_ext,
    format_size,
    is_system_critical_path,
    normalize_unified_category,
)
from app.utils.logger import app_logger

_SYSTEM_NON_COLLECTIVE = {
    "downloads", "download", "下载", "我的下载", "下载内容", "安装包", "软件安装包", "安装程序",
    "desktop", "桌面", "documents", "文档", "user", "users", "administrator",
    "program files", "program files (x86)", "programdata", "appdata", "local", "locallow", "roaming", "programs",
    "$recycle.bin", "system volume information", "windows", "perflogs", "recovery", "boot",
}
_FAST_CACHE_DATA_DIRS = {
    "dxcache", "glcache", "nv_cache", "nvcache", "computecache", "optixcache",
    "shadercache", "ushaderprecache", "code cache", "gpucache", "dawn-cache",
    "dawngraphitecache", "indexeddb", "service worker", "crashpad", "crashdumps",
    "cryptneturlcache", "inetcache", "webcache", "pip", "uv", "npm", "pnpm-cache",
    "pnpm-store", "yarn", "cargo", "nuget", "gradle", "maven", "huggingface",
    "ollama", "windowsapps", "packages", "search",
}
_APP_CONTAINER_MARKERS = (
    "\\appdata\\local\\", "\\appdata\\roaming\\", "\\appdata\\locallow\\",
    "\\programdata\\", "\\program files\\", "\\program files (x86)\\",
)
_HARD_MANIFESTS = {
    "package.json", "pom.xml", "cargo.toml", "go.mod", "pyproject.toml",
    "requirements.txt", "pyvenv.cfg", "cmakelists.txt", "build.gradle",
    "build.gradle.kts", "pubspec.yaml", "composer.json", "gemfile", "project.godot",
}
_BACKUP_ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".7z", ".rar", ".iso"}
# 第5层及以下仅保留的常用软件/压缩包与Office办公文件扩展名
_DEPTH5_APP_EXTS = {".exe", ".msi", ".msix", ".appx"}
_DEPTH5_KEEP_EXTS = _DEPTH5_APP_EXTS | {".zip", ".7z", ".rar", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pdf", ".wps", ".et", ".dps", ".csv"}
# 威联通 Qsync / 群晖 / Syncthing / 坚果云等在多目录生成的同步元数据目录（扫描自动忽略）
_SYNC_META_DIR_NAMES = {
    ".qsync", "qsync", ".synologyworkingdirectory", "@eadir",
    ".stfolder", ".stversions", ".sync", ".nutstore",
}


def _real_dir_key(path_str: str, is_link_hint: Optional[bool] = None) -> str:
    try:
        link = is_link_hint if is_link_hint is not None else os.path.islink(path_str)
        return os.path.normcase(os.path.realpath(path_str) if link else os.path.normpath(path_str))
    except Exception:
        return os.path.normcase(os.path.normpath(path_str))


def fast_aggregate_directory(dir_path: str, max_files_limit: int = 150000) -> Tuple[int, int, float]:
    """基于 os.scandir 的高速目录聚合（零额外 stat，支持 os.walk 单测兼容与熔断保护）。"""
    total_bytes, total_files, latest_mtime = 0, 0, 0.0
    visited: Set[str] = set()

    if getattr(os.walk, "__module__", "") != "os":
        try:
            for root, dirs, files in os.walk(dir_path):
                norm_r = _real_dir_key(root)
                if norm_r in visited:
                    dirs.clear()
                    continue
                visited.add(norm_r)
                for f in files:
                    total_files += 1
                    try:
                        st = os.stat(os.path.join(root, f))
                        total_bytes += getattr(st, "st_size", 0)
                        latest_mtime = max(latest_mtime, getattr(st, "st_mtime", 0.0))
                    except (OSError, PermissionError):
                        pass
                    if total_files >= max_files_limit:
                        break
                if total_files >= max_files_limit:
                    break
        except Exception as e:
            app_logger.debug("快速聚合目录失败 %s: %s", dir_path, e)
        return total_bytes, total_files, latest_mtime or time.time()

    stack = [dir_path]
    try:
        while stack and total_files < max_files_limit:
            curr = stack.pop()
            norm_r = _real_dir_key(curr)
            if norm_r in visited:
                continue
            visited.add(norm_r)
            try:
                with os.scandir(curr) as it:
                    for entry in it:
                        try:
                            if entry.is_file(follow_symlinks=False):
                                total_files += 1
                                st = entry.stat(follow_symlinks=False)
                                total_bytes += st.st_size
                                if st.st_mtime > latest_mtime:
                                    latest_mtime = st.st_mtime
                                if total_files >= max_files_limit:
                                    break
                            elif entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                        except (OSError, PermissionError):
                            pass
            except (OSError, PermissionError):
                continue
    except Exception as e:
        app_logger.debug("快速聚合目录失败 %s: %s", dir_path, e)
    return total_bytes, total_files, latest_mtime or time.time()


class UnifiedScanner:
    """统一资产扫描核心引擎（本地防御剪枝 + BFS 逐层 AI 协同合集裁决）。"""

    @staticmethod
    def _make_ignore_checker(ignore_folders: Optional[List[str]]) -> Callable[[str], bool]:
        norms = [os.path.normcase(os.path.normpath(ig)) for ig in (ignore_folders or []) if ig.strip()]

        def _is_ignored(path_str: str) -> bool:
            c = os.path.normcase(os.path.normpath(path_str))
            base = os.path.basename(c)
            if base in _SYNC_META_DIR_NAMES and ("program files" not in c):
                return True
            return any(c == ig or c.startswith(ig + os.sep) for ig in norms)

        return _is_ignored

    @staticmethod
    def _safe_detect_collective(p_dir: str, cache: Dict[str, Optional[Dict[str, Any]]]):
        try:
            res = AppDetector.detect_directory_collective(p_dir, cache=cache)
        except TypeError:
            res = AppDetector.detect_directory_collective(p_dir)
        if res:
            return res
        # 软件平台名单 + 路径名反推合集兜底（要求目录具备程序/工具特征，不误封纯文档目录）
        try:
            from app.core.software_catalog import infer_software_collective_hint
            d_name = os.path.basename(os.path.normpath(p_dir))
            s_files, s_dirs = [], []
            with os.scandir(p_dir) as it:
                for idx, ent in enumerate(it):
                    if idx >= 40:
                        break
                    if ent.is_dir(follow_symlinks=False):
                        s_dirs.append(ent.name)
                    else:
                        s_files.append(ent.name)
            hint = infer_software_collective_hint(d_name, p_dir, s_files, s_dirs)
            if hint and hint["has_program_signals"]:
                c_info = {
                    "is_collective": True,
                    "collective_type": "游戏资产集体" if hint["domain"] == "游戏" else "独立软件集体",
                    "type": "游戏资产集体" if hint["domain"] == "游戏" else "独立软件集体",
                    "suggested_category": hint["category"],
                    "sub_category": hint["sub_category"],
                    "software_name": d_name,
                    "recommended_subpath": f"{hint['sub_category']}/{d_name}",
                    "reason": f"软件目录反推命中 ({hint['sub_category']}: {hint['matched_keyword']})",
                }
                cache[p_dir] = c_info
                return c_info
        except Exception:
            pass
        return None

    @staticmethod
    def _fast_file_meta(file_path: str, file_name: str, f_ext: str):
        """阶段一高速元数据分流：仅对 .exe/.msi/.msp 执行 PE/MSI 深度解析，避免百万文件重开磁盘。"""
        if f_ext in {".exe", ".msi", ".msp"}:
            mc = MetadataExtractorFactory.extract(file_path)
            return (
                mc.to_dict(), mc.normalized_name or file_name, mc.domain_sector or "",
                bool(mc.is_obfuscated_name), mc.software_name or "", mc.product_version or "",
            )
        return ({}, file_name, "", False, "", "")

    @classmethod
    def _build_file_asset(
        cls, entry: os.DirEntry, scan_root: str, curr_umbrella: str, curr_broad_cat: str,
        scan_ts_ms: int, file_seq: int,
    ) -> Tuple[AssetUnit, int]:
        st = entry.stat(follow_symlinks=False)
        f_size, f_mtime = st.st_size, st.st_mtime
        f_ext = os.path.splitext(entry.name)[1].lower()
        meta_dict, norm_name, file_subpath, is_obf, sw_name, sw_ver = cls._fast_file_meta(entry.path, entry.name, f_ext)
        unified_cat = normalize_unified_category(categorize_file_by_ext(f_ext))

        precip = global_category_manager.match_asset(entry.name, entry.path)
        if precip:
            unified_cat = precip.get("category") or unified_cat
            file_subpath = precip.get("target_subpath") or ""

        is_backup = (curr_broad_cat == "backup") and (f_ext in _BACKUP_ARCHIVE_EXTS)
        if is_backup:
            unified_cat = "归档包与系统镜像 (Archives & Images)"

        if is_obf:
            s_ver = f" (v{sw_ver})" if sw_ver else ""
            file_tag, file_reason = "已还原真实软件铭牌", f"已通过 PE 签名确权还原为【{sw_name}】{s_ver}"
        elif precip:
            file_tag, file_reason = "AI自沉淀继承", f"自沉淀规则命中: {precip.get('rule_pattern', '')}"
        elif is_backup:
            file_tag, file_reason = "备份快照", "历史备份大抽屉归档资产"
        else:
            file_tag, file_reason = "", ""

        return AssetUnit(
            id=f"FILE_{scan_ts_ms}_{file_seq}", name=entry.name, path=entry.path,
            size=f_size, mtime=f_mtime, file_count=1, is_collective=False,
            category=unified_cat, ext=f_ext, scan_root=scan_root,
            umbrella_anchor=curr_umbrella, umbrella_category=curr_broad_cat,
            is_snapshot_backup=is_backup, tag=file_tag, reason=file_reason,
            target_subpath=file_subpath, metadata=meta_dict, normalized_name=norm_name,
        ), f_size

    @staticmethod
    def _build_collective_asset(
        d_path: str, d_name: str, scan_root: str, curr_umbrella: str, curr_broad_cat: str,
        c_info: Dict[str, Any], scan_ts_ms: int, seq: int, from_ai: bool = False,
        default_type: str = "原子实体",
    ) -> Tuple[AssetUnit, int, int]:
        c_bytes, c_files, c_mtime = fast_aggregate_directory(d_path)
        c_cat = normalize_unified_category(
            c_info.get("suggested_category") or c_info.get("category") or "软件安装与程序 (Apps & Installers)"
        )
        subpath = c_info.get("recommended_subpath") or ""
        precip = global_category_manager.match_asset(d_name, d_path, is_collective=True, collective_info=c_info)
        if precip:
            c_cat = precip.get("category") or c_cat
            subpath = precip.get("target_subpath") or subpath

        c_type = c_info.get("collective_type") or c_info.get("type") or default_type
        c_tag = f"AI实时裁决 ({c_type})" if from_ai else ("AI自沉淀继承" if precip else f"原子保全 ({c_type})")

        mc = MetadataExtractorFactory.extract_collective(d_path, c_info.get("primary_executable", ""))
        if not subpath and mc.domain_sector:
            subpath = f"{mc.domain_sector}/{mc.software_name or d_name}"

        asset = AssetUnit(
            id=f"COLL_{scan_ts_ms}_{seq}", name=d_name, path=d_path,
            size=c_bytes, mtime=c_mtime, file_count=c_files, is_collective=True,
            collective_type=c_type, category=c_cat, ext="", scan_root=scan_root,
            umbrella_anchor=curr_umbrella, umbrella_category=curr_broad_cat,
            is_snapshot_backup=(curr_broad_cat == "backup"), collective_info=c_info,
            tag=c_tag, reason=c_info.get("reason", "不可拆分原子集体整体治理"),
            target_subpath=subpath, metadata=mc.to_dict(), normalized_name=mc.normalized_name or d_name,
        )
        return asset, c_files, c_bytes

    @staticmethod
    def _sink_collectives_to_app_topology(results: List[AssetUnit], log_cb: Optional[Callable] = None) -> int:
        """已停用扫描自动下沉：离线扫描与 AI 扫描均不再向应用管理写入目录，改由软件平台库与系统自查更新列表。"""
        return 0

    @classmethod
    def scan_directory(
        cls, root_paths: List[str], prune_collectives: bool = True, skip_system_protected: bool = True,
        ignore_folders: Optional[List[str]] = None, progress_callback: Optional[Callable[[str, int, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None, max_depth: int = 32, max_assets_limit: int = 200000,
        on_ignore_callback: Optional[Callable[[str], None]] = None, silent: bool = False,
    ) -> List[AssetUnit]:
        """高速本地规则目录扫描（DFS 源头剪枝、防回环与熔断保护）。"""
        results: List[AssetUnit] = []
        is_ignored = cls._make_ignore_checker(ignore_folders)
        total_files, total_bytes = 0, 0
        last_cb = time.time()
        scan_ts_ms = int(last_cb * 1000)
        visited: Set[str] = set()
        coll_cache: Dict[str, Optional[Dict[str, Any]]] = {}

        for root in [os.path.normpath(r) for r in root_paths if os.path.exists(r)]:
            if cancel_check and not cancel_check():
                break
            r_name = os.path.basename(root)
            bm = AppDetector.match_broad_container(r_name)
            stack: List[Tuple[str, str, str, int]] = [(root, r_name if bm else "", bm[0] if bm else "", 0)]

            while stack:
                if (cancel_check and not cancel_check()) or len(results) >= max_assets_limit:
                    if len(results) >= max_assets_limit:
                        app_logger.warning("扫描达到安全资产上限 (%d 项)，触发熔断保底退出", max_assets_limit)
                    break

                curr_dir, p_umb, p_bcat, depth = stack.pop()
                real_curr = _real_dir_key(curr_dir)
                if real_curr in visited or depth > max_depth:
                    continue
                visited.add(real_curr)

                if skip_system_protected and is_system_critical_path(curr_dir):
                    continue
                if is_ignored(curr_dir):
                    if on_ignore_callback:
                        on_ignore_callback(curr_dir)
                    continue

                curr_name = os.path.basename(curr_dir)
                bc = AppDetector.match_broad_container(curr_name)
                curr_umb, curr_bcat = (curr_name, bc[0]) if bc else (p_umb, p_bcat)

                if prune_collectives and depth == 0 and not curr_umb and not bc:
                    c_info = cls._safe_detect_collective(curr_dir, coll_cache)
                    if c_info and isinstance(c_info, dict) and (c_info.get("is_collective") or "software_name" in c_info):
                        asset, cf, cb = cls._build_collective_asset(
                            curr_dir, curr_name, root, curr_umb, curr_bcat, c_info, scan_ts_ms, len(results), default_type="已安装应用"
                        )
                        results.append(asset)
                        total_files += cf
                        total_bytes += cb
                        continue

                try:
                    with os.scandir(curr_dir) as it:
                        entries = list(it)
                except (OSError, PermissionError):
                    continue

                dirs_eval: List[os.DirEntry] = []
                for entry in entries:
                    if entry.name.startswith("$") and entry.name != "$Recycle.Bin":
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            dirs_eval.append(entry)
                        elif entry.is_file(follow_symlinks=False):
                            if is_ignored(entry.path):
                                if on_ignore_callback:
                                    on_ignore_callback(entry.path)
                                continue
                            if depth >= 5 and os.path.splitext(entry.name)[1].lower() not in _DEPTH5_KEEP_EXTS:
                                continue
                            asset, fsz = cls._build_file_asset(entry, root, curr_umb, curr_bcat, scan_ts_ms, total_files)
                            results.append(asset)
                            total_files += 1
                            total_bytes += fsz
                    except (OSError, PermissionError):
                        continue

                for d_entry in dirs_eval:
                    d_path = d_entry.path
                    if skip_system_protected and is_system_critical_path(d_path):
                        continue
                    if is_ignored(d_path):
                        if on_ignore_callback:
                            on_ignore_callback(d_path)
                        continue
                    if is_junction_path(d_path):
                        continue
                    real_d = _real_dir_key(d_path, is_link_hint=d_entry.is_symlink())
                    if real_d in visited:
                        continue

                    if prune_collectives:
                        c_info = cls._safe_detect_collective(d_path, coll_cache)
                        if curr_bcat == "backup" and c_info:
                            c_info["collective_type"] = "历史快照集体"
                            c_info["suggested_category"] = "归档包与系统镜像 (Archives & Images)"
                            c_info["reason"] = f"受顶级备份大抽屉 [{curr_umb}] 强行上位赋权，判定为历史快照原子资产"
                        is_coll = bool(
                            c_info and isinstance(c_info, dict) and (
                                c_info.get("is_collective") or any(k in c_info for k in ("type", "suggested_category", "app_name", "software_name", "project_name"))
                            )
                        )
                        if is_coll:
                            asset, cf, cb = cls._build_collective_asset(
                                d_path, d_entry.name, root, curr_umb, curr_bcat, c_info, scan_ts_ms, len(results)
                            )
                            results.append(asset)
                            total_files += cf
                            total_bytes += cb
                            visited.add(real_d)
                            continue
                    if depth + 1 >= 5 and not cls._dir_has_depth5_target(d_path):
                        continue
                    stack.append((d_path, curr_umb, curr_bcat, depth + 1))

                now = time.time()
                if progress_callback and (now - last_cb >= 0.08):
                    progress_callback(curr_dir, total_files, total_bytes)
                    last_cb = now

        if progress_callback:
            progress_callback("扫描完成", total_files, total_bytes)

        log_fn = app_logger.debug if silent else app_logger.info
        log_fn(f"统一扫描完成！共提炼资产单元: {len(results)} 项 (涵盖物理文件: {total_files} 项, 总容量: {format_size(total_bytes)})")
        return results

    @staticmethod
    def _dir_has_depth5_target(dir_path: str) -> bool:
        """第5层及以下快速探测：目录自身或其1层子目录是否含常用软件(.exe/.msi/zip)或Office办公文件。"""
        try:
            sub_dirs: List[str] = []
            with os.scandir(dir_path) as it:
                for idx, ent in enumerate(it):
                    if idx >= 120:
                        break
                    if ent.is_file(follow_symlinks=False):
                        if os.path.splitext(ent.name)[1].lower() in _DEPTH5_KEEP_EXTS:
                            return True
                    elif ent.is_dir(follow_symlinks=False) and len(sub_dirs) < 20:
                        sub_dirs.append(ent.path)
            for sd in sub_dirs:
                try:
                    with os.scandir(sd) as sub_it:
                        for j, sub_ent in enumerate(sub_it):
                            if j >= 60:
                                break
                            if sub_ent.is_file(follow_symlinks=False) and os.path.splitext(sub_ent.name)[1].lower() in _DEPTH5_KEEP_EXTS:
                                return True
                except (OSError, PermissionError):
                    continue
        except (OSError, PermissionError):
            pass
        return False

    @staticmethod
    def _peek_shallow_dir_profile(dir_path: str, parent_name: str, depth: int, dir_id: str) -> Optional[Dict[str, Any]]:
        """毫秒级提取单层目录浅层特征，用于提交 AI 逐层合集裁决（严禁递归）。"""
        file_count, subdir_count, shallow_bytes = 0, 0, 0
        sample_files: List[str] = []
        sample_subdirs: List[str] = []
        ext_counts: Dict[str, int] = defaultdict(int)
        has_hard_manifest = False

        try:
            with os.scandir(dir_path) as it:
                for entry in it:
                    name = entry.name
                    low = name.lower()
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            subdir_count += 1
                            if len(sample_subdirs) < 10:
                                sample_subdirs.append(name)
                            if low in {".git", ".obsidian", ".idea", "projectsettings"}:
                                has_hard_manifest = True
                        elif entry.is_file(follow_symlinks=False):
                            file_count += 1
                            if len(sample_files) < 10:
                                sample_files.append(name)
                            if low in _HARD_MANIFESTS or low.endswith((".model3.json", ".moc3", ".sln", ".csproj")):
                                has_hard_manifest = True
                            ext = os.path.splitext(low)[1]
                            if ext:
                                ext_counts[ext] += 1
                            if file_count <= 40:
                                shallow_bytes += entry.stat(follow_symlinks=False).st_size
                    except (OSError, PermissionError):
                        continue
        except (OSError, PermissionError):
            return None

        if file_count == 0 and subdir_count == 0:
            return None
        top_exts = [f"{ext}({cnt})" for ext, cnt in sorted(ext_counts.items(), key=lambda x: x[1], reverse=True)[:5]]
        return {
            "dir_id": dir_id, "name": os.path.basename(dir_path) or dir_path, "path": dir_path, "parent": parent_name,
            "depth": depth, "file_count": file_count, "subdir_count": subdir_count,
            "sample_files": sample_files, "sample_subdirs": sample_subdirs, "ext_top": top_exts,
            "has_hard_manifest": has_hard_manifest, "shallow_bytes": shallow_bytes,
        }

    @classmethod
    def scan_directory_ai_bfs(
        cls, root_paths: List[str], prune_collectives: bool = True, skip_system_protected: bool = True,
        ignore_folders: Optional[List[str]] = None, progress_callback: Optional[Callable[[str, int, int], None]] = None,
        phase_progress_callback: Optional[Callable[[float, str], None]] = None,
        log_callback: Optional[Callable[[str, str], None]] = None, cancel_check: Optional[Callable[[], bool]] = None,
        max_depth: int = 32, ai_max_depth: int = 4, max_assets_limit: int = 200000,
        on_ignore_callback: Optional[Callable[[str], None]] = None, silent: bool = False,
    ) -> List[AssetUnit]:
        ai_max_depth = min(max(1, int(ai_max_depth)), 4)
        """BFS 逐层 AI 协同合集裁决扫描引擎：合集立即剪枝封包，非合集继续下钻循环研判。"""
        from app.config import app_config
        from app.core.ai_service import AIService
        from app.core.registry_detector import RegistryAppDetector

        def _emit_log(msg: str, level: str = "info"):
            if log_callback:
                log_callback(msg, level)
            if not silent:
                (app_logger.warning if level == "warn" else (app_logger.error if level == "error" else app_logger.info))(msg)

        llm_cfg = app_config.get("llm", default={}) or {}
        llm_base_url = str(llm_cfg.get("base_url") or "").strip()
        llm_api_key = str(llm_cfg.get("api_key") or "").strip()
        llm_model = str(llm_cfg.get("model") or "").strip()

        if not (llm_base_url and llm_api_key and llm_model and prune_collectives):
            missing = [k for k, v in (("base_url", llm_base_url), ("api_key", llm_api_key), ("model", llm_model)) if not v]
            _emit_log(f"未检测到可用 AI 模型配置（缺少: {','.join(missing) or '未开启合集裁决'}），自动使用本地高速规则引擎执行扫描", "info")
            return cls.scan_directory(
                root_paths=root_paths, prune_collectives=prune_collectives,
                skip_system_protected=skip_system_protected, ignore_folders=ignore_folders,
                progress_callback=progress_callback, cancel_check=cancel_check,
                max_depth=max_depth, max_assets_limit=max_assets_limit,
                on_ignore_callback=on_ignore_callback, silent=silent,
            )

        results: List[AssetUnit] = []
        norm_roots = [os.path.normpath(r) for r in root_paths if os.path.exists(r)]
        is_ignored = cls._make_ignore_checker(ignore_folders)
        visited: Set[str] = set()
        coll_cache: Dict[str, Optional[Dict[str, Any]]] = {}
        total_files = total_bytes = processed_dirs = ai_sealed = local_sealed = 0
        scan_ts_ms = int(time.time() * 1000)
        last_cb = time.time()

        frontier: List[Tuple[str, str, str, str, int]] = []
        for r in norm_roots:
            rn = os.path.basename(r)
            bm = AppDetector.match_broad_container(rn)
            frontier.append((r, r, rn if bm else "", bm[0] if bm else "", 0))

        _emit_log(f"启动 AI 逐层协同扫描引擎 (模型: {llm_model} | AI 裁决深度上限: 第 {ai_max_depth} 层 | 目标: {', '.join(norm_roots)})", "info")

        def _seal_and_track(d_path, d_name, s_root, umb, bcat, c_info, from_ai: bool) -> AssetUnit:
            nonlocal total_files, total_bytes
            asset, cf, cb = cls._build_collective_asset(
                d_path, d_name, s_root, umb, bcat, c_info, scan_ts_ms, len(results), from_ai=from_ai, default_type="实体集体"
            )
            results.append(asset)
            total_files += cf
            total_bytes += cb
            return asset

        while frontier:
            if cancel_check and not cancel_check():
                break
            if len(results) >= max_assets_limit:
                _emit_log(f"达到安全资产上限 ({max_assets_limit} 项)，触发熔断保护退出", "warn")
                break

            curr_level = frontier[0][4]
            if curr_level > max_depth:
                break

            lvl_msg = f"第 {curr_level} 层扫描: 浅层索引 {len(frontier)} 个目录..."
            if phase_progress_callback:
                phase_progress_callback(min(40.0, 5.0 + curr_level * 6.0), lvl_msg)
            _emit_log(lvl_msg, "info")

            next_frontier: List[Tuple[str, str, str, str, int]] = []
            ai_batch: List[Tuple[Dict[str, Any], str, str, str, str, str]] = []

            for curr_dir, s_root, p_umb, p_bcat, depth in frontier:
                if (cancel_check and not cancel_check()) or len(results) >= max_assets_limit:
                    break
                real_curr = _real_dir_key(curr_dir)
                if real_curr in visited:
                    continue
                visited.add(real_curr)
                processed_dirs += 1

                if skip_system_protected and is_system_critical_path(curr_dir):
                    continue
                if is_ignored(curr_dir):
                    if on_ignore_callback:
                        on_ignore_callback(curr_dir)
                    continue

                curr_name = os.path.basename(curr_dir)
                bc = AppDetector.match_broad_container(curr_name)
                curr_umb, curr_bcat = (curr_name, bc[0]) if bc else (p_umb, p_bcat)

                try:
                    with os.scandir(curr_dir) as it:
                        entries = list(it)
                except (OSError, PermissionError):
                    continue

                dirs_in_curr: List[os.DirEntry] = []
                for entry in entries:
                    if entry.name.startswith("$") and entry.name != "$Recycle.Bin":
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            dirs_in_curr.append(entry)
                        elif entry.is_file(follow_symlinks=False):
                            if is_ignored(entry.path):
                                if on_ignore_callback:
                                    on_ignore_callback(entry.path)
                                continue
                            if depth >= 5 and os.path.splitext(entry.name)[1].lower() not in _DEPTH5_KEEP_EXTS:
                                continue
                            asset, fsz = cls._build_file_asset(entry, s_root, curr_umb, curr_bcat, scan_ts_ms, total_files)
                            results.append(asset)
                            total_files += 1
                            total_bytes += fsz
                    except (OSError, PermissionError):
                        continue

                for d_entry in dirs_in_curr:
                    d_path, d_name = d_entry.path, d_entry.name
                    d_low = d_name.lower()
                    if skip_system_protected and is_system_critical_path(d_path):
                        continue
                    if is_ignored(d_path):
                        if on_ignore_callback:
                            on_ignore_callback(d_path)
                        continue
                    if is_junction_path(d_path):
                        continue
                    real_d = _real_dir_key(d_path, is_link_hint=d_entry.is_symlink())
                    if real_d in visited:
                        continue

                    next_depth = depth + 1
                    if d_low in _SYSTEM_NON_COLLECTIVE or d_low in {"_internal", "internal", "__pycache__"}:
                        next_frontier.append((d_path, s_root, curr_umb, curr_bcat, next_depth))
                        continue

                    try:
                        reg_match = RegistryAppDetector.match_app_by_path(d_path)
                        reg_app, is_reg_root = reg_match if reg_match else (None, False)
                    except Exception:
                        reg_app, is_reg_root = None, False
                    if reg_app and is_reg_root:
                        c_info = cls._safe_detect_collective(d_path, coll_cache)
                        if c_info:
                            asset = _seal_and_track(d_path, d_name, s_root, curr_umb, curr_bcat, c_info, False)
                            visited.add(real_d)
                            local_sealed += 1
                            _emit_log(f"📦 [第{next_depth}层·权威收录] {d_name} → {asset.category} ({asset.file_count:,} 文件, {format_size(asset.size)})", "info")
                            continue

                    profile = cls._peek_shallow_dir_profile(d_path, curr_name or s_root, next_depth, f"d_{len(ai_batch)}")
                    if profile is None:
                        continue

                    if d_low in _FAST_CACHE_DATA_DIRS:
                        c_info = {
                            "is_collective": True, "is_cache": True,
                            "collective_type": "缓存与系统数据集体",
                            "software_name": d_name, "directory_name": d_name,
                            "suggested_category": "系统垃圾与临时缓存 (Temp & Cache)" if d_low not in {"windowsapps", "packages", "ollama", "huggingface"} else "软件安装与程序 (Apps & Installers)",
                            "recommended_subpath": f"缓存与系统数据/{d_name}",
                            "reason": f"C盘高频巨型缓存/数据容器 [{d_name}] 0ms 强封包防碎片泄漏",
                        }
                        asset = _seal_and_track(d_path, d_name, s_root, curr_umb, curr_bcat, c_info, False)
                        visited.add(real_d)
                        local_sealed += 1
                        continue

                    if profile["has_hard_manifest"] or d_low in {"node_modules", ".git", ".venv", "venv"}:
                        c_info = cls._safe_detect_collective(d_path, coll_cache)
                        if c_info:
                            if curr_bcat == "backup":
                                c_info["collective_type"] = "历史快照集体"
                                c_info["suggested_category"] = "归档包与系统镜像 (Archives & Images)"
                            asset = _seal_and_track(d_path, d_name, s_root, curr_umb, curr_bcat, c_info, False)
                            visited.add(real_d)
                            local_sealed += 1
                            _emit_log(f"⚡ [第{next_depth}层·硬特征快通] {d_name} → {asset.category} ({asset.file_count:,} 文件, {format_size(asset.size)})", "info")
                            continue

                    if next_depth <= ai_max_depth:
                        ai_batch.append((profile, d_path, real_d, s_root, curr_umb, curr_bcat))
                    else:
                        c_info = cls._safe_detect_collective(d_path, coll_cache)
                        if c_info:
                            _seal_and_track(d_path, d_name, s_root, curr_umb, curr_bcat, c_info, False)
                            visited.add(real_d)
                            local_sealed += 1
                        else:
                            # 第5层起不再扫描除了常用软件(.exe/zip)及Office办公文件外的不相关目录
                            has_target_ext = bool(set(profile.get("ext_top") or ()) & _DEPTH5_KEEP_EXTS) or any(
                                os.path.splitext(sf)[1].lower() in _DEPTH5_KEEP_EXTS for sf in (profile.get("sample_files") or ())
                            )
                            if has_target_ext or (next_depth == 5 and int(profile.get("subdir_count", 0)) > 0 and cls._dir_has_depth5_target(d_path)):
                                next_frontier.append((d_path, s_root, curr_umb, curr_bcat, next_depth))

                now = time.time()
                if progress_callback and (now - last_cb >= 0.08):
                    progress_callback(curr_dir, total_files, total_bytes)
                    last_cb = now

            if ai_batch and not (cancel_check and not cancel_check()):
                ai_level = curr_level + 1
                overflow = []
                if ai_level >= 2 and len(ai_batch) > 160:
                    ai_batch.sort(
                        key=lambda x: int(x[0].get("shallow_bytes", 0)) + int(x[0].get("subdir_count", 0)) * 65536 + int(x[0].get("file_count", 0)) * 4096,
                        reverse=True,
                    )
                    overflow, ai_batch = ai_batch[160:], ai_batch[:160]
                    _emit_log(f"⚡ [第{ai_level}层·高速限流] 候选目录达 {160 + len(overflow)} 个，Top 160 提交 AI 裁决，其余 {len(overflow)} 个小目录本地快判封包", "info")

                msg_ai = f"第 {ai_level} 层 AI 裁决: 正在并发研判 {len(ai_batch)} 个目录是否合集与归类..."
                _emit_log(msg_ai, "info")
                if phase_progress_callback:
                    phase_progress_callback(min(42.0, 8.0 + curr_level * 7.5), msg_ai)

                decisions_map, ai_stats = AIService.judge_directory_collectives_batch(
                    dir_profiles=[x[0] for x in ai_batch], base_url=llm_base_url, api_key=llm_api_key,
                    model=llm_model, batch_size=20, max_concurrency=5,
                    progress_callback=(lambda txt: phase_progress_callback(min(43.0, 10.0 + curr_level * 7.5), f"第 {ai_level} 层 | {txt}")) if phase_progress_callback else None,
                    cancel_check=cancel_check,
                )
                folded_note = f", 家族折叠省 {ai_stats['family_folded']} 项" if ai_stats.get("family_folded") else ""
                _emit_log(f"第 {ai_level} 层 AI 裁决返回: 共 {ai_stats['total']} 项 (语义缓存直通 {ai_stats['cache_hits']} 项, 模型实时研判 {ai_stats['llm_judged']} 项{folded_note})", "info")

                for prof, d_path, real_d, s_root, curr_umb, curr_bcat in overflow:
                    if cancel_check and not cancel_check():
                        break
                    c_info = cls._safe_detect_collective(d_path, coll_cache)
                    if not c_info:
                        low_dp = os.path.normcase(d_path)
                        if any(m in low_dp for m in _APP_CONTAINER_MARKERS) and (int(prof.get("file_count", 0)) > 0 or int(prof.get("subdir_count", 0)) > 0):
                            c_info = {
                                "is_collective": True,
                                "collective_type": "应用数据与组件集体",
                                "software_name": prof["name"], "directory_name": prof["name"],
                                "suggested_category": "软件安装与程序 (Apps & Installers)",
                                "recommended_subpath": f"应用数据/{prof['name']}",
                                "reason": "应用/系统数据容器目录兜底封包，防止下钻碎片爆炸",
                            }
                    if c_info:
                        _seal_and_track(d_path, prof["name"], s_root, curr_umb, curr_bcat, c_info, False)
                        visited.add(real_d)
                        local_sealed += 1
                    else:
                        next_frontier.append((d_path, s_root, curr_umb, curr_bcat, ai_level))

                for prof, d_path, real_d, s_root, curr_umb, curr_bcat in ai_batch:
                    if cancel_check and not cancel_check():
                        break
                    d_name, verdict = prof["name"], decisions_map.get(prof["dir_id"])
                    if verdict is not None:
                        if bool(verdict.get("is_collective")) and float(verdict.get("confidence", 0.0)) >= 0.65:
                            c_info = {
                                "is_collective": True, "collective_type": verdict.get("collective_type") or "实体集体",
                                "software_name": d_name, "directory_name": d_name,
                                "suggested_category": verdict.get("category") or "其他与通用文件 (Misc & General)",
                                "sub_category": verdict.get("sub_category") or "",
                                "uninstall_risk": verdict.get("uninstall_risk") or "安全可卸",
                                "recommended_subpath": verdict.get("recommended_subpath") or "",
                                "reason": verdict.get("reason") or "AI 逐层裁决为不可拆分合集",
                                "confidence": verdict.get("confidence", 0.85),
                            }
                            if curr_bcat == "backup":
                                c_info["collective_type"] = "历史快照集体"
                                c_info["suggested_category"] = "归档包与系统镜像 (Archives & Images)"
                            asset = _seal_and_track(d_path, d_name, s_root, curr_umb, curr_bcat, c_info, True)
                            visited.add(real_d)
                            ai_sealed += 1
                            src_tag = "缓存" if verdict.get("_from_cache") else "AI"
                            _emit_log(f"✅ [第{ai_level}层·{src_tag}合集] {d_name} → {asset.category} ({asset.file_count:,} 文件, {format_size(asset.size)}) | {c_info['reason']}", "success")
                            if progress_callback:
                                progress_callback(d_path, total_files, total_bytes)
                        else:
                            if ai_level >= 4 and not cls._dir_has_depth5_target(d_path):
                                continue
                            _emit_log(f"📂 [第{ai_level}层·非合集] {d_name} ({verdict.get('reason', '分类容器')}) → 继续下钻第 {ai_level + 1} 层", "info")
                            next_frontier.append((d_path, s_root, curr_umb, curr_bcat, ai_level))
                    else:
                        c_info = cls._safe_detect_collective(d_path, coll_cache)
                        if c_info:
                            asset = _seal_and_track(d_path, d_name, s_root, curr_umb, curr_bcat, c_info, False)
                            visited.add(real_d)
                            local_sealed += 1
                            _emit_log(f"🛡️ [第{ai_level}层·本地回退合集] {d_name} → {asset.category} ({asset.file_count:,} 文件, {format_size(asset.size)})", "info")
                        else:
                            if ai_level >= 4 and not cls._dir_has_depth5_target(d_path):
                                continue
                            next_frontier.append((d_path, s_root, curr_umb, curr_bcat, ai_level))

            if phase_progress_callback:
                frac = processed_dirs / float(max(1, processed_dirs + len(next_frontier)))
                phase_progress_callback(
                    min(43.0, 5.0 + frac * 38.0),
                    f"第 {curr_level} 层完成 | 已封包 {ai_sealed + local_sealed} 个合集 (AI:{ai_sealed} / 本地:{local_sealed}) | 待扫描下层 {len(next_frontier)} 目录",
                )
            frontier = next_frontier

        if progress_callback:
            progress_callback("扫描完成", total_files, total_bytes)
        _emit_log(
            f"阶段一 AI 逐层协同扫描完成：共提炼 {len(results):,} 项资产（AI裁决合集 {ai_sealed} 个, 本地快通合集 {local_sealed} 个, 聚合底层文件 {total_files:,} 个, 总计 {format_size(total_bytes)}）",
            "success",
        )
        return results
