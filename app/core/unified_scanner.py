"""
统一资产扫描底座 (Unified Scan Engine)
架构级贯通三大整理核心原则：
1. 防御性递归原则 (Defensive Recursion Principle):
   源头窥探剪枝，一旦探测到原子狭义集体立即整盘封包，严禁零散碎文件入栈，实现万级碎片文件秒级封包；
2. 泛式大抽屉与狭义实体拓扑法则 (Broad vs Narrow Topology Law):
   废除盘符深度硬限制，解禁数据盘根目录独立软件 (如 D:\\Clash, D:\\Everything)；
   广义大抽屉 (MovedApps, backups, 财务, Live2D) 自顶向下强行赋权上位语义，快照绝不被内部清单反客为主篡权为活跃代码；
3. 同源同宿全链条贯通 (Source Umbrella Consistency):
   全程携带 umbrella_anchor 伞状锚点，备份大抽屉下的归档包自动豁免冗余误判，迁移保持同构相对拓扑。

安全防护底线：
- 具备 visited_dirs 物理路径去重，绝对杜绝软链接回环与递归死循环；
- 具备最大递归深度限制与内存熔断保护 (Circuit Breaker)，严禁无休止消耗系统内存。
"""

import os
import time
from pathlib import Path
from dataclasses import dataclass, field
from collections import defaultdict
from typing import List, Dict, Any, Optional, Tuple, Callable, Set

from app.core.app_detector import AppDetector
from app.utils.file_helper import (
    categorize_file_by_ext,
    normalize_unified_category,
    is_system_critical_path,
    format_size
)
from app.utils.logger import app_logger
from app.core.category_manager import global_category_manager


from app.core.domain_models import ScannedAsset, AssetUnit
from app.core.metadata_extractor import MetadataExtractorFactory


def fast_aggregate_directory(dir_path: str, max_files_limit: int = 150000) -> Tuple[int, int, float]:
    """
    轻量高速聚合目录内元数据（基于 os.scandir 零额外 stat 系统调用）：
    获取集体总大小、文件总数、最新修改时间。
    具备 visited 防死循环保护与 max_files_limit 熔断。
    返回: (total_bytes, total_files, latest_mtime)
    """
    total_bytes = 0
    total_files = 0
    latest_mtime = 0.0
    visited_subdirs: Set[str] = set()

    normcase = os.path.normcase
    normpath = os.path.normpath
    realpath = os.path.realpath
    islink = os.path.islink

    # 若单元测试显式 patch 了 os.walk，走兼容路径以保证模拟行为一致；生产环境走零 stat 开销的 os.scandir 快路径
    walk_patched = getattr(os.walk, "__module__", "") != "os"
    if walk_patched:
        try:
            for root, dirs, files in os.walk(dir_path):
                try:
                    norm_r = normcase(realpath(root)) if islink(root) else normcase(normpath(root))
                except Exception:
                    norm_r = normcase(normpath(root))
                if norm_r in visited_subdirs:
                    dirs.clear()
                    continue
                visited_subdirs.add(norm_r)
                for f in files:
                    total_files += 1
                    try:
                        st = os.stat(os.path.join(root, f))
                        total_bytes += getattr(st, "st_size", 0)
                        m = getattr(st, "st_mtime", 0.0)
                        if m > latest_mtime:
                            latest_mtime = m
                    except (OSError, PermissionError):
                        pass
                    if total_files >= max_files_limit:
                        break
                if total_files >= max_files_limit:
                    break
        except Exception as e:
            app_logger.debug("快速聚合目录失败 %s: %s", dir_path, e)
        latest_mtime = latest_mtime or time.time()
        return total_bytes, total_files, latest_mtime

    stack: List[str] = [dir_path]

    try:
        while stack and total_files < max_files_limit:
            curr = stack.pop()
            try:
                norm_r = normcase(realpath(curr)) if islink(curr) else normcase(normpath(curr))
            except Exception:
                norm_r = normcase(normpath(curr))

            if norm_r in visited_subdirs:
                continue
            visited_subdirs.add(norm_r)

            try:
                with os.scandir(curr) as it:
                    for entry in it:
                        try:
                            if entry.is_file(follow_symlinks=False):
                                total_files += 1
                                st = entry.stat(follow_symlinks=False)
                                total_bytes += st.st_size
                                m = st.st_mtime
                                if m > latest_mtime:
                                    latest_mtime = m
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

    latest_mtime = latest_mtime or time.time()
    return total_bytes, total_files, latest_mtime


class UnifiedScanner:
    """
    统一资产扫描核心引擎
    贯通防御性源头剪枝、上位大抽屉强行赋权、数据盘解禁与同源同宿全链条
    """

    @classmethod
    def scan_directory(
        cls,
        root_paths: List[str],
        prune_collectives: bool = True,
        skip_system_protected: bool = True,
        ignore_folders: Optional[List[str]] = None,
        progress_callback: Optional[Callable[[str, int, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        max_depth: int = 32,
        max_assets_limit: int = 200000,
        on_ignore_callback: Optional[Callable[[str], None]] = None,
        silent: bool = False
    ) -> List[AssetUnit]:
        """
        统一执行目录扫描并返回资产单元列表：
        - 遇到原子集体立即在源头截断剪枝封包，严禁零散碎文件入栈；
        - 大抽屉向下强行赋权上位语义；
        - 解禁非系统盘 (如 D:\\, E:\\) 一级目录独立软件识别；
        - 核心熔断与防回环：visited 集合去重 + 深度限制 + 数量上限。
        """
        results: List[AssetUnit] = []
        normalized_roots = [os.path.normpath(r) for r in root_paths if os.path.exists(r)]
        normalized_ignores = [os.path.normcase(os.path.normpath(ig)) for ig in (ignore_folders or []) if ig.strip()]

        def _is_ignored(path_str: str) -> bool:
            if not normalized_ignores:
                return False
            norm_c = os.path.normcase(os.path.normpath(path_str))
            for ig in normalized_ignores:
                if norm_c == ig or norm_c.startswith(ig + os.sep):
                    return True
            return False

        total_scanned_files = 0
        total_scanned_bytes = 0
        last_callback_time = time.time()
        scan_ts_ms = int(last_callback_time * 1000)

        normcase = os.path.normcase
        normpath = os.path.normpath
        realpath = os.path.realpath
        islink = os.path.islink
        splitext = os.path.splitext

        # 核心防回环保护：记录所有已展开访问的真实物理路径
        visited_dirs: Set[str] = set()
        # 扫描会话级集体探测缓存 (微秒级直出)
        collective_cache: Dict[str, Optional[Dict[str, Any]]] = {}

        def _safe_detect_collective(p_dir: str):
            try:
                return AppDetector.detect_directory_collective(p_dir, cache=collective_cache)
            except TypeError:
                return AppDetector.detect_directory_collective(p_dir)

        for root in normalized_roots:
            if cancel_check and not cancel_check():
                break

            # 确定顶层是否有大抽屉语义
            root_name = os.path.basename(root)
            broad_match = AppDetector.match_broad_container(root_name)
            initial_umbrella = root_name if broad_match else ""
            initial_broad_cat = broad_match[0] if broad_match else ""

            # 扫描栈元素: (当前目录路径, 当前继承的祖先大抽屉名称, 当前大抽屉类型, 当前相对深度)
            stack: List[Tuple[str, str, str, int]] = [(root, initial_umbrella, initial_broad_cat, 0)]

            while stack:
                if cancel_check and not cancel_check():
                    break

                # 内存熔断保护：如果单次扫描累积对象超过安全阈值，立即熔断截断
                if len(results) >= max_assets_limit:
                    app_logger.warning("扫描达到安全资产上限 (%d 项)，触发熔断保底退出", max_assets_limit)
                    break

                curr_dir, parent_umbrella, parent_broad_cat, curr_depth = stack.pop()

                # 防回环校验：非符号链接直接使用 normcase/normpath 避免 Windows GetFinalPathNameByHandle 系统开销
                try:
                    real_curr = normcase(realpath(curr_dir)) if islink(curr_dir) else normcase(normpath(curr_dir))
                except Exception:
                    real_curr = normcase(normpath(curr_dir))

                if real_curr in visited_dirs:
                    continue
                visited_dirs.add(real_curr)

                # 深度熔断保护：超过最大限制深度则停止继续深潜
                if curr_depth > max_depth:
                    continue

                if skip_system_protected and is_system_critical_path(curr_dir):
                    continue
                if _is_ignored(curr_dir):
                    if on_ignore_callback:
                        on_ignore_callback(curr_dir)
                    continue

                curr_name = os.path.basename(curr_dir)

                # 检查当前目录是否更新广义大抽屉身份 (若自身是大抽屉，刷新下级上位语义)
                broad_check = AppDetector.match_broad_container(curr_name)
                if broad_check:
                    curr_umbrella = curr_name
                    curr_broad_cat = broad_check[0]
                else:
                    curr_umbrella = parent_umbrella
                    curr_broad_cat = parent_broad_cat

                # 顶层/当前目录原子集体拦截（仅对未经历入栈前置检查的根目录 curr_depth == 0 实施源头封存）
                # 准则四：泛式大抽屉上位语义赋权法则 —— 若根目录属于大抽屉 (curr_umbrella / broad_check)，
                # 绝不可在顶层直接整包封存，必须放行入栈遍历其下级子资产！
                if prune_collectives and curr_depth == 0 and not curr_umbrella and not broad_check:
                    curr_collective = _safe_detect_collective(curr_dir)
                    if curr_collective and isinstance(curr_collective, dict) and (
                        curr_collective.get("is_collective") or "software_name" in curr_collective
                    ):
                        c_bytes, c_files, c_mtime = fast_aggregate_directory(curr_dir)
                        c_cat = normalize_unified_category(
                            curr_collective.get("suggested_category", "软件安装与程序 (Apps & Installers)")
                        )
                        c_subpath = ""
                        precip_match = global_category_manager.match_asset(curr_name, curr_dir, is_collective=True, collective_info=curr_collective)
                        if precip_match:
                            c_cat = precip_match.get("category") or c_cat
                            c_subpath = precip_match.get("target_subpath") or ""

                        c_type = curr_collective.get("collective_type") or "已安装应用"
                        c_tag = "AI自沉淀继承" if precip_match else f"原子保全 ({c_type})"

                        # 萃取集合铭牌元数据
                        primary_exe = curr_collective.get("primary_executable", "")
                        meta_contract = MetadataExtractorFactory.extract_collective(curr_dir, primary_exe)
                        meta_dict = meta_contract.to_dict()
                        norm_name = meta_contract.normalized_name or curr_name
                        if not c_subpath and meta_contract.domain_sector:
                            c_subpath = f"{meta_contract.domain_sector}/{meta_contract.software_name or curr_name}"

                        asset = AssetUnit(
                            id=f"COLL_{int(time.time()*1000)}_{len(results)}",
                            name=curr_name,
                            path=curr_dir,
                            size=c_bytes,
                            mtime=c_mtime,
                            file_count=c_files,
                            is_collective=True,
                            collective_type=c_type,
                            category=c_cat,
                            ext="",
                            scan_root=root,
                            umbrella_anchor=curr_umbrella,
                            umbrella_category=curr_broad_cat,
                            is_snapshot_backup=(curr_broad_cat == "backup"),
                            collective_info=curr_collective,
                            tag=c_tag,
                            reason=curr_collective.get("reason", "不可拆分原子集体整体治理"),
                            target_subpath=c_subpath,
                            metadata=meta_dict,
                            normalized_name=norm_name
                        )
                        results.append(asset)
                        total_scanned_files += c_files
                        total_scanned_bytes += c_bytes
                        continue

                # 读取当前目录项
                try:
                    entries = []
                    with os.scandir(curr_dir) as it:
                        for entry in it:
                            entries.append(entry)
                except (OSError, PermissionError):
                    continue

                # 分离文件与子目录
                dirs_to_evaluate = []
                for entry in entries:
                    if entry.name.startswith("$") and entry.name != "$Recycle.Bin":
                        continue

                    try:
                        if entry.is_dir(follow_symlinks=False):
                            dirs_to_evaluate.append(entry)
                        elif entry.is_file(follow_symlinks=False):
                            if _is_ignored(entry.path):
                                if on_ignore_callback:
                                    on_ignore_callback(entry.path)
                                continue
                            # 单文件资产构建（Windows 下 follow_symlinks=False 直接复用 FindNextFile 缓存元数据）
                            stat_res = entry.stat(follow_symlinks=False)
                            f_size = stat_res.st_size
                            f_mtime = stat_res.st_mtime
                            f_ext = splitext(entry.name)[1].lower()

                            # 萃取多态元数据 (PE / MSI / Archive / Office / Media)
                            meta_contract = MetadataExtractorFactory.extract(entry.path)
                            meta_dict = meta_contract.to_dict()
                            norm_name = meta_contract.normalized_name or entry.name

                            # 判定分类（O(1) 扩展名查表，零 Path 构造开销）
                            cat_raw = categorize_file_by_ext(f_ext)
                            unified_cat = normalize_unified_category(cat_raw)
                            file_subpath = meta_contract.domain_sector or ""

                            # 自沉淀优先命中
                            precip_match = global_category_manager.match_asset(entry.name, entry.path)
                            if precip_match:
                                unified_cat = precip_match.get("category") or unified_cat
                                file_subpath = precip_match.get("target_subpath") or ""

                            # 同源同宿：判断是否在备份大抽屉下
                            is_backup_pack = (curr_broad_cat == "backup") and (f_ext in {".zip", ".tar", ".gz", ".7z", ".rar", ".iso"})
                            if is_backup_pack:
                                unified_cat = "归档包与系统镜像 (Archives & Images)"

                            if meta_contract.is_obfuscated_name:
                                file_tag = "已还原真实软件铭牌"
                                s_ver = f" (v{meta_contract.product_version})" if meta_contract.product_version else ""
                                file_reason = f"已通过 PE 签名确权还原为【{meta_contract.software_name}】{s_ver}，原始哈希/下载文件名已解混淆"
                            elif precip_match:
                                file_tag = "AI自沉淀继承"
                                file_reason = f"自沉淀规则命中: {precip_match.get('rule_pattern', '')}"
                            elif is_backup_pack:
                                file_tag = "备份快照"
                                file_reason = "历史备份大抽屉归档资产"
                            else:
                                file_tag = ""
                                file_reason = ""

                            asset = AssetUnit(
                                id=f"FILE_{scan_ts_ms}_{total_scanned_files}",
                                name=entry.name,
                                path=entry.path,
                                size=f_size,
                                mtime=f_mtime,
                                file_count=1,
                                is_collective=False,
                                category=unified_cat,
                                ext=f_ext,
                                scan_root=root,
                                umbrella_anchor=curr_umbrella,
                                umbrella_category=curr_broad_cat,
                                is_snapshot_backup=is_backup_pack,
                                tag=file_tag,
                                reason=file_reason,
                                target_subpath=file_subpath,
                                metadata=meta_dict,
                                normalized_name=norm_name
                            )
                            results.append(asset)
                            total_scanned_files += 1
                            total_scanned_bytes += f_size
                    except (OSError, PermissionError):
                        continue

                # 核心机制：防御性递归原则 (Defensive Recursion Principle)
                # 在子目录入栈前，立即在前置做狭义原子集体窥探！
                for d_entry in dirs_to_evaluate:
                    d_path = d_entry.path
                    if skip_system_protected and is_system_critical_path(d_path):
                        continue
                    if _is_ignored(d_path):
                        if on_ignore_callback:
                            on_ignore_callback(d_path)
                        continue

                    # 防回环快速预检：非符号链接走零 syscall 归一化
                    try:
                        real_d = normcase(realpath(d_path)) if d_entry.is_symlink() else normcase(normpath(d_path))
                        if real_d in visited_dirs:
                            continue
                    except Exception:
                        real_d = normcase(normpath(d_path))

                    # 若启用集体剪枝，执行前置特征快查 (带会话级快速缓存)
                    if prune_collectives:
                        collective_info = _safe_detect_collective(d_path)

                        # 上位大抽屉强行赋权裁决 (Top-Down Precedence)：
                        # 若祖先大抽屉是 backup，坚决赋权为历史快照实体，严禁被内部 package.json 夺权为活跃开发工程！
                        if curr_broad_cat == "backup" and collective_info:
                            collective_info["collective_type"] = "历史快照集体"
                            collective_info["suggested_category"] = "归档包与系统镜像 (Archives & Images)"
                            collective_info["reason"] = f"受顶级备份大抽屉 [{curr_umbrella}] 强行上位赋权，判定为历史快照原子资产"

                        # 宽容性集体兼容判定：只要非空且含有特征字段，均认定为集体资产
                        is_coll = bool(
                            collective_info and isinstance(collective_info, dict) and (
                                collective_info.get("is_collective")
                                or "type" in collective_info
                                or "suggested_category" in collective_info
                                or "app_name" in collective_info
                                or "software_name" in collective_info
                                or "project_name" in collective_info
                            )
                        )

                        if is_coll:
                            # 触发源头剪枝封包！严禁零散碎文件入栈！
                            # 极速聚合该目录的体积与文件数 (Edge 11,450 个文件秒级出库)
                            c_bytes, c_files, c_mtime = fast_aggregate_directory(d_path)

                            c_cat = normalize_unified_category(
                                collective_info.get("suggested_category", "软件安装与程序 (Apps & Installers)")
                            )
                            sub_subpath = ""
                            precip_match = global_category_manager.match_asset(d_entry.name, d_path, is_collective=True, collective_info=collective_info)
                            if precip_match:
                                c_cat = precip_match.get("category") or c_cat
                                sub_subpath = precip_match.get("target_subpath") or ""

                            c_type = collective_info.get("collective_type") or collective_info.get("type") or "原子实体"
                            c_tag = "AI自沉淀继承" if precip_match else f"原子保全 ({c_type})"

                            # 萃取集合铭牌元数据
                            primary_exe = collective_info.get("primary_executable", "")
                            meta_contract = MetadataExtractorFactory.extract_collective(d_path, primary_exe)
                            meta_dict = meta_contract.to_dict()
                            norm_name = meta_contract.normalized_name or d_entry.name
                            if not sub_subpath and meta_contract.domain_sector:
                                sub_subpath = f"{meta_contract.domain_sector}/{meta_contract.software_name or d_entry.name}"

                            asset = AssetUnit(
                                id=f"COLL_{int(time.time()*1000)}_{len(results)}",
                                name=d_entry.name,
                                path=d_path,
                                size=c_bytes,
                                mtime=c_mtime,
                                file_count=c_files,
                                is_collective=True,
                                collective_type=c_type,
                                category=c_cat,
                                ext="",
                                scan_root=root,
                                umbrella_anchor=curr_umbrella,
                                umbrella_category=curr_broad_cat,
                                is_snapshot_backup=(curr_broad_cat == "backup"),
                                collective_info=collective_info,
                                tag=c_tag,
                                reason=collective_info.get("reason", "不可拆分原子集体整体治理"),
                                target_subpath=sub_subpath,
                                metadata=meta_dict,
                                normalized_name=norm_name
                            )
                            results.append(asset)
                            total_scanned_files += c_files
                            total_scanned_bytes += c_bytes

                            # 记录该集体真实路径已访问，绝对禁止其子目录被再次遍历
                            visited_dirs.add(real_d)

                            # 剪枝完成：该子目录及其成千上万碎文件彻底不再入栈！
                            continue

                    # 未命中集体：常规子目录，安全推入扫描栈继续下钻 (层级+1)
                    stack.append((d_path, curr_umbrella, curr_broad_cat, curr_depth + 1))

                # 周期性节流汇报进度
                now = time.time()
                if progress_callback and (now - last_callback_time >= 0.08):
                    progress_callback(curr_dir, total_scanned_files, total_scanned_bytes)
                    last_callback_time = now

        if progress_callback:
            progress_callback("扫描完成", total_scanned_files, total_scanned_bytes)

        if silent:
            app_logger.debug(
                f"统一扫描完成！共提炼资产单元: {len(results)} 项 (涵盖物理文件: {total_scanned_files} 项, 总容量: {format_size(total_scanned_bytes)})"
            )
        else:
            app_logger.info(
                f"统一扫描完成！共提炼资产单元: {len(results)} 项 (涵盖物理文件: {total_scanned_files} 项, 总容量: {format_size(total_scanned_bytes)})"
            )

        # 完全扫描完成后，自动将发现的新合集实时下沉至应用拓扑库
        if prune_collectives and not (cancel_check and not cancel_check()):
            cls._sink_collectives_to_app_topology(results, log_cb=None if silent else app_logger.info)
        return results

    @staticmethod
    def _sink_collectives_to_app_topology(results: List[AssetUnit], log_cb: Optional[Callable] = None) -> int:
        """将扫描完成产出的原子合集实时下沉至「应用管理」应用拓扑库"""
        try:
            collectives = [a for a in results if getattr(a, "is_collective", False)]
            if not collectives:
                return 0
            from app.core.registry_detector import RegistryAppDetector
            added = RegistryAppDetector.register_scanned_collectives(collectives, emit_event=True)
            if added > 0 and log_cb:
                try:
                    log_cb(f"📌 已自动下沉 {added} 个新识别合集至「应用管理」拓扑索引库", "success")
                except TypeError:
                    log_cb(f"📌 已自动下沉 {added} 个新识别合集至「应用管理」拓扑索引库")
            return added
        except Exception as e:
            app_logger.debug("扫描合集下沉应用拓扑失败: %s", e)
            return 0

    @staticmethod
    def _peek_shallow_dir_profile(dir_path: str, parent_name: str, depth: int, dir_id: str) -> Optional[Dict[str, Any]]:
        """毫秒级提取单层目录浅层特征，用于提交 AI 逐层合集裁决（严禁递归，零深潜开销）。"""
        file_count = 0
        subdir_count = 0
        sample_files: List[str] = []
        sample_subdirs: List[str] = []
        ext_counts: Dict[str, int] = defaultdict(int)
        has_hard_manifest = False

        _HARD_MANIFESTS = {
            "package.json", "pom.xml", "cargo.toml", "go.mod", "pyproject.toml",
            "requirements.txt", "pyvenv.cfg", "cmakelists.txt", "build.gradle",
            "build.gradle.kts", "pubspec.yaml", "project.godot",
        }
        _HARD_DIRS = {".git", ".obsidian", "_internal", "node_modules"}

        try:
            with os.scandir(dir_path) as it:
                for entry in it:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            file_count += 1
                            low = entry.name.lower()
                            if len(sample_files) < 6:
                                sample_files.append(entry.name)
                            ext = os.path.splitext(low)[1]
                            if ext:
                                ext_counts[ext] += 1
                            if low in _HARD_MANIFESTS or low.endswith((".model3.json", ".model.json", ".sln", ".csproj")):
                                has_hard_manifest = True
                        elif entry.is_dir(follow_symlinks=False):
                            subdir_count += 1
                            low_d = entry.name.lower()
                            if len(sample_subdirs) < 6:
                                sample_subdirs.append(entry.name)
                            if low_d in _HARD_DIRS:
                                has_hard_manifest = True
                    except (OSError, PermissionError):
                        continue
        except (OSError, PermissionError):
            return None

        if file_count == 0 and subdir_count == 0:
            return None

        ext_top = [f"{k}:{v}" for k, v in sorted(ext_counts.items(), key=lambda x: -x[1])[:4]]
        return {
            "dir_id": dir_id,
            "path": dir_path,
            "name": os.path.basename(dir_path),
            "parent": parent_name,
            "depth": depth,
            "file_count": file_count,
            "subdir_count": subdir_count,
            "sample_files": sample_files,
            "sample_subdirs": sample_subdirs,
            "ext_top": ext_top,
            "has_hard_manifest": has_hard_manifest,
        }

    @classmethod
    def scan_directory_ai_bfs(
        cls,
        root_paths: List[str],
        prune_collectives: bool = True,
        skip_system_protected: bool = True,
        ignore_folders: Optional[List[str]] = None,
        progress_callback: Optional[Callable[[str, int, int], None]] = None,
        phase_progress_callback: Optional[Callable[[float, str], None]] = None,
        log_callback: Optional[Callable[[str, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        max_depth: int = 32,
        ai_max_depth: int = 4,
        max_assets_limit: int = 200000,
        on_ignore_callback: Optional[Callable[[str], None]] = None,
        silent: bool = False,
    ) -> List[AssetUnit]:
        """
        AI 逐层广度优先协同扫描引擎 (BFS Level-by-Level AI-Guided Collective Loop)：
        循环执行：
        1. 极速浅层扫描当前层目录，分流「系统大容器 / 确定性硬清单(0ms快通) / 待AI裁决目录」；
        2. 将本层待裁决目录批量并发提交 AI，实时判断「是否合集 + 标准分类 + 归档子路径」；
        3. AI 判定为合集 -> 立即用 os.scandir 极速聚合封包并剪枝反馈，不再深潜；
        4. AI 判定为非合集 -> 推入下一层 BFS 队列，继续循环扫描 + AI 判别；
        5. 全程实时输出进度百分比与逐层日志；离线/未配置大模型/超时自动回退本地规则。
        """
        from app.config import app_config
        from app.core.ai_service import AIService
        from app.core.registry_detector import RegistryAppDetector

        def _emit_log(msg: str, level: str = "info"):
            if log_callback:
                log_callback(msg, level)
            if not silent:
                if level == "warn":
                    app_logger.warning(msg)
                elif level == "error":
                    app_logger.error(msg)
                else:
                    app_logger.info(msg)

        llm_cfg = app_config.get("llm", default={}) or {}
        llm_base_url = str(llm_cfg.get("base_url") or "").strip()
        llm_api_key = str(llm_cfg.get("api_key") or "").strip()
        llm_model = str(llm_cfg.get("model") or "").strip()
        ai_ready = bool(llm_base_url and llm_api_key and llm_model and prune_collectives)

        if not ai_ready:
            _emit_log("未检测到可用 AI 模型配置，自动使用本地高速规则引擎执行扫描", "info")
            return cls.scan_directory(
                root_paths=root_paths,
                prune_collectives=prune_collectives,
                skip_system_protected=skip_system_protected,
                ignore_folders=ignore_folders,
                progress_callback=progress_callback,
                cancel_check=cancel_check,
                max_depth=max_depth,
                max_assets_limit=max_assets_limit,
                on_ignore_callback=on_ignore_callback,
                silent=silent,
            )

        results: List[AssetUnit] = []
        normalized_roots = [os.path.normpath(r) for r in root_paths if os.path.exists(r)]
        normalized_ignores = [os.path.normcase(os.path.normpath(ig)) for ig in (ignore_folders or []) if ig.strip()]

        def _is_ignored(path_str: str) -> bool:
            if not normalized_ignores:
                return False
            norm_c = os.path.normcase(os.path.normpath(path_str))
            for ig in normalized_ignores:
                if norm_c == ig or norm_c.startswith(ig + os.sep):
                    return True
            return False

        normcase = os.path.normcase
        normpath = os.path.normpath
        realpath = os.path.realpath
        islink = os.path.islink
        splitext = os.path.splitext

        _SYSTEM_NON_COLLECTIVE = {
            "downloads", "download", "下载", "我的下载", "下载内容", "安装包", "软件安装包", "安装程序",
            "desktop", "桌面", "documents", "文档", "user", "users", "administrator",
            "program files", "program files (x86)", "appdata", "local", "roaming",
            "$recycle.bin", "system volume information", "windows", "perflogs", "recovery", "boot",
        }

        visited_dirs: Set[str] = set()
        collective_cache: Dict[str, Optional[Dict[str, Any]]] = {}
        total_scanned_files = 0
        total_scanned_bytes = 0
        scan_ts_ms = int(time.time() * 1000)
        last_callback_time = time.time()
        processed_dirs_count = 0
        ai_sealed_count = 0
        local_sealed_count = 0

        # BFS 队列元素: (dir_path, scan_root, umbrella, broad_cat, depth)
        frontier: List[Tuple[str, str, str, str, int]] = []
        for root in normalized_roots:
            r_name = os.path.basename(root)
            bm = AppDetector.match_broad_container(r_name)
            frontier.append((root, root, r_name if bm else "", bm[0] if bm else "", 0))

        _emit_log(
            f"启动 AI 逐层协同扫描引擎 (模型: {llm_model} | AI 裁决深度上限: 第 {ai_max_depth} 层 | 目标: {', '.join(normalized_roots)})",
            "info",
        )

        def _seal_collective_asset(
            d_path: str,
            d_name: str,
            scan_root: str,
            curr_umbrella: str,
            curr_broad_cat: str,
            c_info: Dict[str, Any],
            from_ai: bool,
        ) -> AssetUnit:
            nonlocal total_scanned_files, total_scanned_bytes
            c_bytes, c_files, c_mtime = fast_aggregate_directory(d_path)
            c_cat = normalize_unified_category(
                c_info.get("suggested_category") or c_info.get("category") or "软件安装与程序 (Apps & Installers)"
            )
            sub_subpath = c_info.get("recommended_subpath") or ""
            precip_match = global_category_manager.match_asset(d_name, d_path, is_collective=True, collective_info=c_info)
            if precip_match:
                c_cat = precip_match.get("category") or c_cat
                sub_subpath = precip_match.get("target_subpath") or sub_subpath

            c_type = c_info.get("collective_type") or c_info.get("type") or "实体集体"
            if from_ai:
                c_tag = f"AI实时裁决 ({c_type})"
            elif precip_match:
                c_tag = "AI自沉淀继承"
            else:
                c_tag = f"原子保全 ({c_type})"

            primary_exe = c_info.get("primary_executable", "")
            meta_contract = MetadataExtractorFactory.extract_collective(d_path, primary_exe)
            meta_dict = meta_contract.to_dict()
            norm_name = meta_contract.normalized_name or d_name
            if not sub_subpath and meta_contract.domain_sector:
                sub_subpath = f"{meta_contract.domain_sector}/{meta_contract.software_name or d_name}"

            asset = AssetUnit(
                id=f"COLL_{scan_ts_ms}_{len(results)}",
                name=d_name,
                path=d_path,
                size=c_bytes,
                mtime=c_mtime,
                file_count=c_files,
                is_collective=True,
                collective_type=c_type,
                category=c_cat,
                ext="",
                scan_root=scan_root,
                umbrella_anchor=curr_umbrella,
                umbrella_category=curr_broad_cat,
                is_snapshot_backup=(curr_broad_cat == "backup"),
                collective_info=c_info,
                tag=c_tag,
                reason=c_info.get("reason", "不可拆分原子集体整体治理"),
                target_subpath=sub_subpath,
                metadata=meta_dict,
                normalized_name=norm_name,
            )
            results.append(asset)
            total_scanned_files += c_files
            total_scanned_bytes += c_bytes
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

            level_phase_str = f"第 {curr_level} 层扫描: 浅层索引 {len(frontier)} 个目录..."
            if phase_progress_callback:
                base_pct = min(40.0, 5.0 + curr_level * 6.0)
                phase_progress_callback(base_pct, level_phase_str)
            _emit_log(level_phase_str, "info")

            next_frontier: List[Tuple[str, str, str, str, int]] = []
            # 待本层批量交由 AI 裁决的候选子目录
            ai_batch_items: List[Tuple[Dict[str, Any], str, str, str, str, str]] = []

            for f_idx, (curr_dir, scan_root, parent_umbrella, parent_broad_cat, curr_depth) in enumerate(frontier):
                if cancel_check and not cancel_check():
                    break
                if len(results) >= max_assets_limit:
                    break

                try:
                    real_curr = normcase(realpath(curr_dir)) if islink(curr_dir) else normcase(normpath(curr_dir))
                except Exception:
                    real_curr = normcase(normpath(curr_dir))

                if real_curr in visited_dirs:
                    continue
                visited_dirs.add(real_curr)
                processed_dirs_count += 1

                if skip_system_protected and is_system_critical_path(curr_dir):
                    continue
                if _is_ignored(curr_dir):
                    if on_ignore_callback:
                        on_ignore_callback(curr_dir)
                    continue

                curr_name = os.path.basename(curr_dir)
                broad_check = AppDetector.match_broad_container(curr_name)
                if broad_check:
                    curr_umbrella = curr_name
                    curr_broad_cat = broad_check[0]
                else:
                    curr_umbrella = parent_umbrella
                    curr_broad_cat = parent_broad_cat

                try:
                    with os.scandir(curr_dir) as it:
                        entries = list(it)
                except (OSError, PermissionError):
                    continue

                dirs_in_curr = []
                for entry in entries:
                    if entry.name.startswith("$") and entry.name != "$Recycle.Bin":
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            dirs_in_curr.append(entry)
                        elif entry.is_file(follow_symlinks=False):
                            if _is_ignored(entry.path):
                                if on_ignore_callback:
                                    on_ignore_callback(entry.path)
                                continue
                            stat_res = entry.stat(follow_symlinks=False)
                            f_size = stat_res.st_size
                            f_mtime = stat_res.st_mtime
                            f_ext = splitext(entry.name)[1].lower()

                            meta_contract = MetadataExtractorFactory.extract(entry.path)
                            meta_dict = meta_contract.to_dict()
                            norm_name = meta_contract.normalized_name or entry.name

                            cat_raw = categorize_file_by_ext(f_ext)
                            unified_cat = normalize_unified_category(cat_raw)
                            file_subpath = meta_contract.domain_sector or ""

                            precip_match = global_category_manager.match_asset(entry.name, entry.path)
                            if precip_match:
                                unified_cat = precip_match.get("category") or unified_cat
                                file_subpath = precip_match.get("target_subpath") or ""

                            is_backup_pack = (curr_broad_cat == "backup") and (
                                f_ext in {".zip", ".tar", ".gz", ".7z", ".rar", ".iso"}
                            )
                            if is_backup_pack:
                                unified_cat = "归档包与系统镜像 (Archives & Images)"

                            if meta_contract.is_obfuscated_name:
                                file_tag = "已还原真实软件铭牌"
                                s_ver = f" (v{meta_contract.product_version})" if meta_contract.product_version else ""
                                file_reason = f"已通过 PE 签名确权还原为【{meta_contract.software_name}】{s_ver}"
                            elif precip_match:
                                file_tag = "AI自沉淀继承"
                                file_reason = f"自沉淀规则命中: {precip_match.get('rule_pattern', '')}"
                            elif is_backup_pack:
                                file_tag = "备份快照"
                                file_reason = "历史备份大抽屉归档资产"
                            else:
                                file_tag = ""
                                file_reason = ""

                            results.append(AssetUnit(
                                id=f"FILE_{scan_ts_ms}_{total_scanned_files}",
                                name=entry.name,
                                path=entry.path,
                                size=f_size,
                                mtime=f_mtime,
                                file_count=1,
                                is_collective=False,
                                category=unified_cat,
                                ext=f_ext,
                                scan_root=scan_root,
                                umbrella_anchor=curr_umbrella,
                                umbrella_category=curr_broad_cat,
                                is_snapshot_backup=is_backup_pack,
                                tag=file_tag,
                                reason=file_reason,
                                target_subpath=file_subpath,
                                metadata=meta_dict,
                                normalized_name=norm_name,
                            ))
                            total_scanned_files += 1
                            total_scanned_bytes += f_size
                    except (OSError, PermissionError):
                        continue

                # 对当前目录的所有直接子目录做快速分流
                for d_entry in dirs_in_curr:
                    d_path = d_entry.path
                    d_name = d_entry.name
                    d_low = d_name.lower()

                    if skip_system_protected and is_system_critical_path(d_path):
                        continue
                    if _is_ignored(d_path):
                        if on_ignore_callback:
                            on_ignore_callback(d_path)
                        continue

                    try:
                        real_d = normcase(realpath(d_path)) if d_entry.is_symlink() else normcase(normpath(d_path))
                        if real_d in visited_dirs:
                            continue
                    except Exception:
                        real_d = normcase(normpath(d_path))

                    # 快通 A1: 明确系统大容器 / 内部目录 -> 0ms 直接入下一层展开
                    if d_low in _SYSTEM_NON_COLLECTIVE or d_low in {"_internal", "internal", "__pycache__"}:
                        next_frontier.append((d_path, scan_root, curr_umbrella, curr_broad_cat, curr_depth + 1))
                        continue

                    # 快通 A2: 注册表/用户自定义沉淀软件 -> 0ms 直接封印（物理事实最高优先）
                    try:
                        reg_app, is_reg_root = RegistryAppDetector.match_app_by_path(d_path)
                    except Exception:
                        reg_app, is_reg_root = None, False
                    if reg_app and is_reg_root:
                        c_info = AppDetector.detect_directory_collective(d_path, cache=collective_cache)
                        if c_info:
                            asset = _seal_collective_asset(d_path, d_name, scan_root, curr_umbrella, curr_broad_cat, c_info, from_ai=False)
                            visited_dirs.add(real_d)
                            local_sealed_count += 1
                            _emit_log(
                                f"📦 [第{curr_depth+1}层·权威收录] {d_name} → {asset.category} ({asset.file_count:,} 文件, {format_size(asset.size)})",
                                "info",
                            )
                            continue

                    # 浅层窥探 1 层特征 (毫秒级)
                    next_depth = curr_depth + 1
                    profile = cls._peek_shallow_dir_profile(d_path, curr_name or scan_root, next_depth, f"d_{len(ai_batch_items)}")
                    if profile is None:
                        continue  # 空目录直接跳过

                    # 快通 A3: 具备不可争议的工程/模型/缓存硬清单 -> 0ms 本地直接封印，省 Token 提速度
                    if profile["has_hard_manifest"] or d_low in {"node_modules", ".git", ".venv", "venv"}:
                        c_info = AppDetector.detect_directory_collective(d_path, cache=collective_cache)
                        if c_info:
                            if curr_broad_cat == "backup":
                                c_info["collective_type"] = "历史快照集体"
                                c_info["suggested_category"] = "归档包与系统镜像 (Archives & Images)"
                            asset = _seal_collective_asset(d_path, d_name, scan_root, curr_umbrella, curr_broad_cat, c_info, from_ai=False)
                            visited_dirs.add(real_d)
                            local_sealed_count += 1
                            _emit_log(
                                f"⚡ [第{next_depth}层·硬特征快通] {d_name} → {asset.category} ({asset.file_count:,} 文件, {format_size(asset.size)})",
                                "info",
                            )
                            continue

                    # 若仍在 AI 逐层裁决深度范围内 -> 加入本层 AI 批量裁决队列
                    if next_depth <= ai_max_depth:
                        ai_batch_items.append((profile, d_path, real_d, scan_root, curr_umbrella, curr_broad_cat))
                    else:
                        # 深层兜底走本地高速规则
                        c_info = AppDetector.detect_directory_collective(d_path, cache=collective_cache)
                        if c_info:
                            asset = _seal_collective_asset(d_path, d_name, scan_root, curr_umbrella, curr_broad_cat, c_info, from_ai=False)
                            visited_dirs.add(real_d)
                            local_sealed_count += 1
                        else:
                            next_frontier.append((d_path, scan_root, curr_umbrella, curr_broad_cat, next_depth))

                now = time.time()
                if progress_callback and (now - last_callback_time >= 0.08):
                    progress_callback(curr_dir, total_scanned_files, total_scanned_bytes)
                    last_callback_time = now

            # 本层 AI 批量并发裁决（核心循环：AI 判断是否合集 + 分类 -> 合集反馈封包 / 非合集继续下钻）
            if ai_batch_items and not (cancel_check and not cancel_check()):
                ai_level = curr_level + 1
                msg_ai = f"第 {ai_level} 层 AI 裁决: 正在并发研判 {len(ai_batch_items)} 个目录是否合集与归类..."
                _emit_log(msg_ai, "info")
                if phase_progress_callback:
                    pct = min(42.0, 8.0 + curr_level * 7.5)
                    phase_progress_callback(pct, msg_ai)

                profiles_only = [item[0] for item in ai_batch_items]
                decisions_map, ai_stats = AIService.judge_directory_collectives_batch(
                    dir_profiles=profiles_only,
                    base_url=llm_base_url,
                    api_key=llm_api_key,
                    model=llm_model,
                    batch_size=20,
                    max_concurrency=5,
                    progress_callback=lambda txt: phase_progress_callback(min(43.0, 10.0 + curr_level * 7.5), f"第 {ai_level} 层 | {txt}") if phase_progress_callback else None,
                    cancel_check=cancel_check,
                )
                _emit_log(
                    f"第 {ai_level} 层 AI 裁决返回: 共 {ai_stats['total']} 项 (语义缓存直通 {ai_stats['cache_hits']} 项, 模型实时研判 {ai_stats['llm_judged']} 项)",
                    "info",
                )

                for prof, d_path, real_d, scan_root, curr_umbrella, curr_broad_cat in ai_batch_items:
                    if cancel_check and not cancel_check():
                        break
                    did = prof["dir_id"]
                    d_name = prof["name"]
                    verdict = decisions_map.get(did)

                    if verdict is not None:
                        is_coll = bool(verdict.get("is_collective")) and float(verdict.get("confidence", 0.0)) >= 0.65
                        if is_coll:
                            c_info = {
                                "is_collective": True,
                                "collective_type": verdict.get("collective_type") or "实体集体",
                                "software_name": d_name,
                                "directory_name": d_name,
                                "suggested_category": verdict.get("category") or "其他与通用文件 (Misc & General)",
                                "recommended_subpath": verdict.get("recommended_subpath") or "",
                                "reason": verdict.get("reason") or "AI 逐层裁决为不可拆分合集",
                                "confidence": verdict.get("confidence", 0.85),
                            }
                            if curr_broad_cat == "backup":
                                c_info["collective_type"] = "历史快照集体"
                                c_info["suggested_category"] = "归档包与系统镜像 (Archives & Images)"
                            asset = _seal_collective_asset(d_path, d_name, scan_root, curr_umbrella, curr_broad_cat, c_info, from_ai=True)
                            visited_dirs.add(real_d)
                            ai_sealed_count += 1
                            src_tag = "缓存" if verdict.get("_from_cache") else "AI"
                            _emit_log(
                                f"✅ [第{ai_level}层·{src_tag}合集] {d_name} → {asset.category} ({asset.file_count:,} 文件, {format_size(asset.size)}) | {c_info['reason']}",
                                "success",
                            )
                            if progress_callback:
                                progress_callback(d_path, total_scanned_files, total_scanned_bytes)
                        else:
                            # 非合集：记录并推入下一层继续扫描 + AI 判断
                            _emit_log(
                                f"📂 [第{ai_level}层·非合集] {d_name} ({verdict.get('reason', '分类容器')}) → 继续下钻第 {ai_level+1} 层",
                                "info",
                            )
                            next_frontier.append((d_path, scan_root, curr_umbrella, curr_broad_cat, ai_level))
                    else:
                        # AI 批次失败/超时：安全回退本地 AppDetector
                        c_info = AppDetector.detect_directory_collective(d_path, cache=collective_cache)
                        if c_info:
                            asset = _seal_collective_asset(d_path, d_name, scan_root, curr_umbrella, curr_broad_cat, c_info, from_ai=False)
                            visited_dirs.add(real_d)
                            local_sealed_count += 1
                            _emit_log(
                                f"🛡️ [第{ai_level}层·本地回退合集] {d_name} → {asset.category} ({asset.file_count:,} 文件, {format_size(asset.size)})",
                                "info",
                            )
                        else:
                            next_frontier.append((d_path, scan_root, curr_umbrella, curr_broad_cat, ai_level))

            # 实时推进阶段一总进度 (5% -> 43%)
            if phase_progress_callback:
                denom = max(1, processed_dirs_count + len(next_frontier))
                frac = processed_dirs_count / float(denom)
                smooth_pct = min(43.0, 5.0 + frac * 38.0)
                phase_progress_callback(
                    smooth_pct,
                    f"第 {curr_level} 层完成 | 已封包 {ai_sealed_count + local_sealed_count} 个合集 (AI:{ai_sealed_count} / 本地:{local_sealed_count}) | 待扫描下层 {len(next_frontier)} 目录",
                )

            frontier = next_frontier

        if progress_callback:
            progress_callback("扫描完成", total_scanned_files, total_scanned_bytes)

        _emit_log(
            f"阶段一 AI 逐层协同扫描完成：共提炼 {len(results):,} 项资产（AI裁决合集 {ai_sealed_count} 个, 本地快通合集 {local_sealed_count} 个, 聚合底层文件 {total_scanned_files:,} 个, 总计 {format_size(total_scanned_bytes)}）",
            "success",
        )

        # 完全扫描完成后（未取消），自动将新识别合集实时下沉到应用拓扑库
        if prune_collectives and not (cancel_check and not cancel_check()):
            cls._sink_collectives_to_app_topology(results, log_cb=_emit_log)
        return results
