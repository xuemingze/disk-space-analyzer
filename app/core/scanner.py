import os
import time
import heapq
import threading
from pathlib import Path
from collections import defaultdict
from typing import List, Dict, Any, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

from PySide6.QtCore import QThread, Signal, QObject

from app.config import app_config
from app.core.hash_cache import hash_cache
from app.core.unified_scanner import UnifiedScanner, AssetUnit
from app.utils.file_helper import (
    categorize_file_by_ext,
    normalize_unified_category,
    is_system_critical_path,
    get_heuristic_redundant_tag,
    calculate_file_hash,
    calculate_partial_hash,
    format_size
)
from app.utils.logger import app_logger


class BaseScanTask(QThread):
    """后台任务基类：提供统一的生命周期与状态控制(支持暂停/恢复/取消)"""
    error = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_running = True
        self._pause_event = threading.Event()
        self._pause_event.set()

    def pause(self):
        self._pause_event.clear()

    def resume(self):
        self._pause_event.set()

    def cancel(self):
        self._is_running = False
        self._pause_event.set()

    def check_pause_cancel(self) -> bool:
        if not self._is_running:
            return False
        self._pause_event.wait()
        return self._is_running


class DirectoryScanTask(BaseScanTask):
    """阶段一：轻量级目录遍历与元数据收集（支持 AI 逐层协同合集裁决与实时进度/日志流）"""
    progress_updated = Signal(str, object, object)
    phase_changed = Signal(str)
    phase1_progress_pct = Signal(float)
    log_emitted = Signal(str, str)
    finished_ok = Signal(dict)

    def __init__(
        self,
        target_paths,
        skip_system_protected,
        enable_duplicate_detection,
        ignore_folders=None,
        prune_collectives=True,
        min_top_file_size=300 * 1024 * 1024,
        enable_ai_layer_scan: bool = False,
        ai_max_depth: int = 4,
        parent=None,
    ):
        super().__init__(parent)
        self.target_paths = target_paths
        self.skip_system_protected = skip_system_protected
        self.enable_duplicate_detection = enable_duplicate_detection
        self.prune_collectives = prune_collectives
        self.min_top_file_size = min_top_file_size
        self.enable_ai_layer_scan = bool(enable_ai_layer_scan)
        self.ai_max_depth = max(1, int(ai_max_depth))
        import os
        self.ignore_folders = [os.path.normcase(os.path.normpath(p)) for p in (ignore_folders or []) if p.strip()]
        self.skipped_ignored_count = 0

    def _is_ignored(self, current_dir: str) -> bool:
        import os
        if not self.ignore_folders: return False
        c_norm = os.path.normcase(os.path.normpath(current_dir))
        for ig in self.ignore_folders:
            if c_norm == ig or c_norm.startswith(ig + os.sep):
                return True
        return False

    def run(self):
        try:
            p1_start = time.time()
            total_files = 0
            total_bytes = 0
            category_bytes = defaultdict(int)
            category_counts = defaultdict(int)
            top_heap = []
            size_candidates = defaultdict(list)
            all_scanned_files = []
            
            last_ui_update = time.time()
            throttle_interval = app_config.get("perf_options", "ui_throttle_ms", default=60) / 1000.0
            has_explicit_pct = False

            def _ui_callback(curr_path: str, cur_files: int, cur_bytes: int):
                now_t = time.time()
                nonlocal last_ui_update
                if now_t - last_ui_update >= throttle_interval:
                    self.progress_updated.emit(curr_path, cur_files, cur_bytes)
                    if not has_explicit_pct:
                        # 非 AI 逐层模式或底层快速遍历期间，提供平滑递增的阶段一实时进度 (5% -> 40%)
                        import math
                        smooth_pct = min(40.0, 5.0 + 35.0 * (1.0 - math.exp(-cur_files / 1500.0)))
                        self.phase1_progress_pct.emit(smooth_pct)
                    last_ui_update = now_t

            def _phase_pct_callback(pct: float, phase_text: str):
                nonlocal has_explicit_pct
                has_explicit_pct = True
                self.phase1_progress_pct.emit(float(pct))
                if phase_text:
                    self.phase_changed.emit(phase_text)

            def _log_callback(msg: str, level: str = "info"):
                self.log_emitted.emit(str(msg), str(level or "info"))

            def _on_ignore(p):
                self.skipped_ignored_count += 1

            self.phase1_progress_pct.emit(3.0)
            if self.enable_ai_layer_scan:
                asset_units = UnifiedScanner.scan_directory_ai_bfs(
                    root_paths=self.target_paths,
                    prune_collectives=self.prune_collectives,
                    skip_system_protected=self.skip_system_protected,
                    ignore_folders=self.ignore_folders,
                    progress_callback=_ui_callback,
                    phase_progress_callback=_phase_pct_callback,
                    log_callback=_log_callback,
                    cancel_check=lambda: self.check_pause_cancel(),
                    ai_max_depth=self.ai_max_depth,
                    on_ignore_callback=_on_ignore,
                )
            else:
                self.log_emitted.emit(
                    f"启动高速本地扫描引擎 (目标: {', '.join(self.target_paths)} | 忽略目录: {len(self.ignore_folders)} 条)",
                    "info",
                )
                asset_units = UnifiedScanner.scan_directory(
                    root_paths=self.target_paths,
                    prune_collectives=self.prune_collectives,
                    skip_system_protected=self.skip_system_protected,
                    ignore_folders=self.ignore_folders,
                    progress_callback=_ui_callback,
                    cancel_check=lambda: self.check_pause_cancel(),
                    on_ignore_callback=_on_ignore
                )
            self.phase1_progress_pct.emit(44.0)

            for asset in asset_units:
                if not self.check_pause_cancel():
                    return
                f_size = asset.size
                f_files = asset.file_count
                total_files += f_files
                total_bytes += f_size

                cat = asset.category
                category_bytes[cat] += f_size
                category_counts[cat] += 1

                subpath = asset.target_subpath or ""
                finfo = {
                    "name": asset.name, "path": asset.path, "size": f_size, "category": cat,
                    "mtime": asset.mtime, "ext": "" if asset.is_collective else asset.ext,
                    "scan_root": asset.scan_root or self.target_paths[0],
                    "umbrella_anchor": asset.umbrella_anchor, "is_snapshot_backup": asset.is_snapshot_backup,
                    "target_subpath": subpath, "suggested_archive_path": f"{cat}/{subpath}" if subpath else "",
                    "metadata": asset.metadata, "normalized_name": asset.normalized_name,
                }
                if asset.is_collective:
                    c_tag = asset.collective_type or "实体集体"
                    finfo.update({
                        "file_count": f_files,
                        "tag": asset.tag or f"原子保全 ({c_tag})",
                        "reason": asset.reason or "检测为不可拆分原子实体集体，整盘保全",
                        "phase_status": "阶段一AI逐层已裁决 (原子保全)" if (asset.tag and "AI实时裁决" in asset.tag) else "阶段一已归类 (原子保全)",
                        "is_directory_collective": True,
                        "collective_info": asset.collective_info,
                    })
                else:
                    heuristic = get_heuristic_redundant_tag(asset.path, asset.name, f_size)
                    if asset.is_snapshot_backup:
                        f_tag, f_reason, f_phase, f_is_rec = "备份快照资产", "属于历史备份大抽屉归档资产，免除冗余误判", "阶段一已归类 (同源同宿保全)", False
                    elif heuristic:
                        f_tag, f_reason, f_phase = heuristic[0], heuristic[1], f"规则识别 ({heuristic[0]})"
                        f_is_rec = heuristic[2] if len(heuristic) > 2 else False
                    else:
                        f_tag, f_reason, f_phase, f_is_rec = asset.tag or "独立资产项", asset.reason or f"标准{cat}单项文件", "阶段一已归类", False
                    finfo.update({"tag": f_tag, "reason": f_reason, "phase_status": f_phase, "is_recommended": f_is_rec})

                # 严格门槛：>= min_top_file_size (300MB) 入选 Top 100
                if f_size >= self.min_top_file_size:
                    if len(top_heap) < 100:
                        heapq.heappush(top_heap, (f_size, finfo["path"], finfo))
                    else:
                        if f_size > top_heap[0][0]:
                            heapq.heappushpop(top_heap, (f_size, finfo["path"], finfo))

                if self.enable_duplicate_detection and f_size > 1024:
                    size_candidates[f_size].append(finfo)

                all_scanned_files.append(finfo)

            p1_duration = round(time.time() - p1_start, 2)
            top_100_files = [item[2] for item in sorted(top_heap, key=lambda x: x[0], reverse=True)]
            dup_candidates_count = sum(len(group) for size, group in size_candidates.items() if len(group) > 1 and size > 1024)
            dup_candidate_groups_count = len([g for s, g in size_candidates.items() if len(g) > 1 and s > 1024])

            collective_items = [f for f in all_scanned_files if f.get("is_directory_collective")]
            standalone_items = [f for f in all_scanned_files if not f.get("is_directory_collective")]

            self.finished_ok.emit({
                "elapsed_seconds": p1_duration,
                "skipped_ignored_count": getattr(self, 'skipped_ignored_count', 0),
                "total_files": total_files,
                "total_bytes": total_bytes,
                "collective_count": len(collective_items),
                "standalone_file_count": len(standalone_items),
                "category_stats": {
                    cat: {"bytes": cb, "count": category_counts[cat], "percent": round((cb/total_bytes*100), 2) if total_bytes>0 else 0.0}
                    for cat, cb in sorted(category_bytes.items(), key=lambda x: x[1], reverse=True)
                },
                "top_100_files": top_100_files,
                "dup_candidate_files_count": dup_candidates_count,
                "dup_candidate_groups_count": dup_candidate_groups_count,
                "all_scanned_files": all_scanned_files,
                "size_candidates": size_candidates
            })
        except Exception as e:
            app_logger.exception("DirectoryScanTask error")
            self.error.emit(str(e))


class HashTask(BaseScanTask):
    """阶段二：并发哈希比对 (全局单一 ThreadPool 避免频繁创建销毁)"""
    phase2_progress = Signal(object, object, str, int, int, int)
    finished_ok = Signal(dict)

    def __init__(self, size_candidates, concurrency, hash_algorithm, parent=None):
        super().__init__(parent)
        self.size_candidates = size_candidates
        self.concurrency = concurrency
        self.hash_algorithm = hash_algorithm

    def run(self):
        try:
            p2_start = time.time()
            duplicate_groups = {}
            duplicate_wasted_bytes = 0
            file_to_duplicate_group = {}
            cache_hits = 0
            
            candidate_groups = [group for size, group in self.size_candidates.items() if len(group) > 1 and size > 1024]
            total_cand_groups = len(candidate_groups)
            total_cand_bytes = sum(g[0]["size"] * len(g) for g in candidate_groups)
            
            processed_cand_bytes = 0
            checked_groups_count = 0
            group_id_counter = 1
            hash_speed_timer = time.time()
            bytes_since_last_calc = 0
            
            use_cache = app_config.get("perf_options", "use_hash_cache", default=True)
            pending_cache_writes = []

            def _flush_cache_writes(force: bool = False):
                if not use_cache or not pending_cache_writes:
                    return
                if force or len(pending_cache_writes) >= 64:
                    hash_cache.put_hashes_batch(pending_cache_writes)
                    pending_cache_writes.clear()

            with ThreadPoolExecutor(max_workers=self.concurrency) as executor:
                for group in candidate_groups:
                    if not self.check_pause_cancel():
                        _flush_cache_writes(force=True)
                        return

                    # 1. 单次批量 SQL 查询获取该组全部缓存的 (sample_hash, full_hash)
                    cached_map = (
                        hash_cache.get_hashes_batch(
                            [(f["path"], f["size"], f["mtime"]) for f in group],
                            self.hash_algorithm
                        )
                        if use_cache else {}
                    )

                    # 2. 并发计算未命中缓存的采样局部哈希（原为串行，现充分压满 I/O 并发）
                    sample_hash_map = defaultdict(list)
                    partial_futures = {}
                    for finfo in group:
                        fpath = finfo["path"]
                        s_hash, _ = cached_map.get(fpath, (None, None))
                        if s_hash:
                            cache_hits += 1
                            sample_hash_map[s_hash].append(finfo)
                        else:
                            partial_futures[executor.submit(calculate_partial_hash, fpath)] = finfo

                    for future in as_completed(partial_futures):
                        if not self.check_pause_cancel():
                            _flush_cache_writes(force=True)
                            return
                        finfo = partial_futures[future]
                        s_hash = future.result()
                        if s_hash:
                            sample_hash_map[s_hash].append(finfo)
                            if use_cache:
                                pending_cache_writes.append(
                                    (finfo["path"], finfo["size"], finfo["mtime"], self.hash_algorithm, s_hash, None)
                                )

                    for s_hash, sample_group in sample_hash_map.items():
                        if not self.check_pause_cancel():
                            _flush_cache_writes(force=True)
                            return
                        if len(sample_group) <= 1:
                            continue

                        full_hash_map = defaultdict(list)
                        future_to_finfo = {}
                        for finfo in sample_group:
                            fpath = finfo["path"]
                            _, f_hash = cached_map.get(fpath, (None, None))
                            if f_hash:
                                cache_hits += 1
                                full_hash_map[f_hash].append(finfo)
                            else:
                                future = executor.submit(calculate_file_hash, fpath, self.hash_algorithm)
                                future_to_finfo[future] = finfo

                        for future in as_completed(future_to_finfo):
                            if not self.check_pause_cancel():
                                _flush_cache_writes(force=True)
                                return
                            finfo = future_to_finfo[future]
                            f_hash = future.result()
                            if f_hash:
                                full_hash_map[f_hash].append(finfo)
                                if use_cache:
                                    pending_cache_writes.append(
                                        (finfo["path"], finfo["size"], finfo["mtime"], self.hash_algorithm, None, f_hash)
                                    )

                        for f_hash, dup_files in full_hash_map.items():
                            if len(dup_files) > 1:
                                gid = f"DUP-{group_id_counter:04d}"
                                duplicate_groups[gid] = dup_files
                                group_id_counter += 1
                                single_size = dup_files[0]["size"]
                                duplicate_wasted_bytes += single_size * (len(dup_files) - 1)
                                for d_idx, df in enumerate(dup_files):
                                    file_to_duplicate_group[df["path"]] = {
                                        "group_id": gid, "is_original": (d_idx == 0),
                                        "copy_index": d_idx + 1, "total_copies": len(dup_files), "hash": f_hash
                                    }

                    _flush_cache_writes(force=False)

                    group_bytes = group[0]["size"] * len(group)
                    processed_cand_bytes += group_bytes
                    bytes_since_last_calc += group_bytes
                    checked_groups_count += 1

                    now = time.time()
                    if now - hash_speed_timer >= 0.5:
                        duration = now - hash_speed_timer
                        speed_bytes_sec = bytes_since_last_calc / duration
                        speed_str = f"{format_size(int(speed_bytes_sec))}/s"
                        remaining_bytes = max(0, total_cand_bytes - processed_cand_bytes)
                        eta_sec = int(remaining_bytes / speed_bytes_sec) if speed_bytes_sec > 0 else 0
                        self.phase2_progress.emit(processed_cand_bytes, total_cand_bytes, speed_str, eta_sec, checked_groups_count, total_cand_groups)
                        hash_speed_timer = now
                        bytes_since_last_calc = 0

            _flush_cache_writes(force=True)
                    
            self.finished_ok.emit({
                "elapsed_seconds": round(time.time() - p2_start, 2),
                "duplicate_groups_count": len(duplicate_groups),
                "duplicate_wasted_bytes": duplicate_wasted_bytes,
                "cache_hits": cache_hits,
                "file_to_duplicate_group": file_to_duplicate_group,
                "duplicate_groups": duplicate_groups
            })
        except Exception as e:
            app_logger.exception("HashTask error")
            self.error.emit(str(e))


class AggregateTask(BaseScanTask):
    """阶段三：结果汇总与启发式过滤"""
    finished_ok = Signal(dict)

    def __init__(self, target_paths, all_scanned_files, file_to_duplicate_group, duplicate_groups, total_start_time, p1_duration, p2_duration, cache_hits, parent=None):
        super().__init__(parent)
        self.target_paths = target_paths
        self.all_scanned_files = all_scanned_files
        self.file_to_duplicate_group = file_to_duplicate_group
        self.duplicate_groups = duplicate_groups
        self.total_start_time = total_start_time
        self.p1_duration = p1_duration
        self.p2_duration = p2_duration
        self.cache_hits = cache_hits

    def run(self):
        try:
            from app.core.offline_rules import (
                get_running_processes,
                evaluate_offline_governance,
                is_protected_user_or_system_path,
            )

            running_procs = get_running_processes()
            now_ts = time.time()
            redundant_list: List[Dict[str, Any]] = []
            reclaimable_bytes = 0
            optional_decide_bytes = 0

            def _make_redundant(finfo, tag, reason, phase_status, tier, risk, is_dup=False, dup_gid="", is_dup_copy=False, is_rec=False, **extra):
                entry = {
                    "name": finfo["name"], "path": finfo["path"], "size": finfo["size"],
                    "category": finfo["category"], "ext": finfo["ext"], "mtime": finfo["mtime"],
                    "scan_root": finfo.get("scan_root", ""), "tag": tag, "reason": reason,
                    "is_duplicate": is_dup, "duplicate_group_id": dup_gid,
                    "is_duplicate_copy": is_dup_copy, "is_recommended": is_rec,
                    "governance_tier": tier, "risk_level": risk, "phase_status": phase_status,
                }
                entry.update(extra)
                return entry

            for i, finfo in enumerate(self.all_scanned_files):
                if not self.check_pause_cancel():
                    return
                fpath = finfo["path"]
                is_collective = finfo.get("is_directory_collective", False)
                dup_info = self.file_to_duplicate_group.get(fpath)
                heuristic = get_heuristic_redundant_tag(fpath, finfo.get("name"), finfo.get("size", 0), running_procs=running_procs)
                is_duplicate = dup_info is not None
                is_duplicate_copy = is_duplicate and not dup_info["is_original"]
                is_protected = is_protected_user_or_system_path(fpath)

                if is_collective:
                    c_info = finfo.get("collective_info") or {}
                    ev = evaluate_offline_governance(
                        file_path=fpath, name=finfo.get("name", ""), size=int(finfo.get("size", 0)),
                        mtime=float(finfo.get("mtime", 0.0)), is_collective=True,
                        collective_info=c_info, running_procs=running_procs, now=now_ts,
                    )
                    finfo.update({"governance_tier": ev["tier"], "days_since_used": ev["days_since_used"], "running_apps": ev["running_apps"], "protected": ev["protected"]})
                    coll_extra = {"file_count": finfo.get("file_count", 1), "is_directory_collective": True, "collective_info": c_info, "days_since_used": ev["days_since_used"], "running_apps": ev["running_apps"]}

                    if is_duplicate_copy and not ev["protected"]:
                        redundant_list.append(_make_redundant(finfo, "重复软件/集体副本", f"与独立集体相同 ({dup_info['group_id']})", "哈希已确认 (实体集体)", "optional", "中风险", True, dup_info["group_id"], True, False, **coll_extra))
                        optional_decide_bytes += finfo["size"]
                    elif is_duplicate:
                        redundant_list.append(_make_redundant(finfo, "重复原件 (集体基准)", f"作为查重基准源 ({dup_info['group_id']})", "哈希已确认 (集体原件)", "keep", "高风险", True, dup_info["group_id"], False, False, **coll_extra))

                    is_cache = (
                        not ev["protected"] and ev["tier"] != "keep" and (
                            c_info.get("is_cache") is True or ev.get("regenerable") is True
                            or "缓存" in finfo["category"] or "Temp" in finfo["category"]
                            or (heuristic is not None and heuristic[0] in ("安全可清理", "需你决定 (依赖缓存)", "临时与日志", "冗余归档包"))
                        )
                    )
                    if is_cache and not is_duplicate:
                        is_rec = (ev["tier"] == "primary") or (c_info.get("risk_level") == "低风险" and ev["tier"] != "optional")
                        c_tag = "安全可清理 (缓存整体)" if is_rec else ("需你决定 (依赖缓存)" if ev["tier"] == "optional" else "临时运行缓存 (建议确认)")
                        c_reason = ev["reason"] or c_info.get("reason") or (heuristic[1] if heuristic else "检测为应用或依赖临时缓存目录整体")
                        redundant_list.append(_make_redundant(
                            finfo, c_tag, c_reason,
                            "离线规则定档 (首要清理)" if is_rec else "离线规则定档 (需你决定)",
                            "primary" if is_rec else "optional", "低风险" if is_rec else "中风险",
                            is_rec=is_rec, regenerable=bool(ev.get("regenerable", True)), **coll_extra,
                        ))
                        if is_rec:
                            reclaimable_bytes += finfo["size"]
                        else:
                            optional_decide_bytes += finfo["size"]
                    elif ev["tier"] == "optional" and not is_duplicate and finfo["size"] >= 300 * 1024 * 1024:
                        optional_decide_bytes += finfo["size"]
                    continue

                if is_duplicate or heuristic is not None:
                    tag = "重复副本" if is_duplicate_copy else ("重复原件" if is_duplicate else heuristic[0])
                    reason = f"与同组副本相同 ({dup_info['group_id']})" if is_duplicate_copy else (f"作为查重基准源 ({dup_info['group_id']})" if is_duplicate else heuristic[1])
                    h_rec = heuristic[2] if (heuristic and len(heuristic) > 2) else (heuristic is not None and heuristic[0] in ("安全可清理", "临时与日志", "冗余归档包", "软件安装程序", "已解压冗余归档包", "同步与历史副本"))
                    is_rec = (not is_protected) and (is_duplicate_copy or (h_rec and not is_duplicate))
                    g_tier = "keep" if (is_protected or (is_duplicate and not is_duplicate_copy)) else ("primary" if is_rec else "optional")
                    redundant_list.append(_make_redundant(
                        finfo, tag, reason, "哈希已确认" if is_duplicate else f"规则识别 ({tag})",
                        g_tier, "高风险" if g_tier == "keep" else ("低风险" if g_tier == "primary" else "中风险"),
                        is_duplicate, dup_info["group_id"] if dup_info else "", is_duplicate_copy, is_rec, protected=is_protected,
                    ))
                    if is_rec:
                        reclaimable_bytes += finfo["size"]
                    elif g_tier == "optional":
                        optional_decide_bytes += finfo["size"]

                if i % 2000 == 0:
                    time.sleep(0.001)

            total_elapsed = round(time.time() - self.total_start_time, 2)
            total_bytes = sum(f["size"] for f in self.all_scanned_files)
            
            collective_items = [f for f in self.all_scanned_files if f.get("is_directory_collective")]
            standalone_items = [f for f in self.all_scanned_files if not f.get("is_directory_collective")]

            self.finished_ok.emit({
                "target_paths": self.target_paths,
                "total_elapsed_seconds": total_elapsed,
                "phase1_duration": self.p1_duration,
                "total_files": sum(f.get("file_count", 1) for f in self.all_scanned_files),
                "total_assets": len(self.all_scanned_files),
                "total_bytes": total_bytes,
                "collective_count": len(collective_items),
                "standalone_file_count": len(standalone_items),
                "redundant_files": sorted(redundant_list, key=lambda x: x["size"], reverse=True),
                "duplicate_groups_count": len(self.duplicate_groups),
                "duplicate_wasted_bytes": sum(g[0]["size"] * (len(g)-1) for g in self.duplicate_groups.values()) if self.duplicate_groups else 0,
                "reclaimable_bytes": reclaimable_bytes,
                "optional_decide_bytes": optional_decide_bytes,
                "cache_hits": self.cache_hits
            })
        except Exception as e:
            app_logger.exception("AggregateTask error")
            self.error.emit(str(e))


class ScanWorker(QObject):
    """
    轻量级任务编排器 (Coordinator)
    不执行具体耗时工作，负责组装 Phase1 -> Phase2 -> Phase3，与主线程交互
    """
    phase1_completed = Signal(dict)
    phase1_progress_pct = Signal(float)
    phase2_progress = Signal(object, object, str, int, int, int)
    phase2_completed = Signal(dict)
    phase3_completed = Signal(dict)
    progress_updated = Signal(str, object, object)
    phase_changed = Signal(str)
    log_emitted = Signal(str, str)
    scan_error = Signal(str)

    def __init__(
        self,
        target_paths,
        enable_duplicate_detection=True,
        hash_algorithm="md5",
        skip_system_protected=True,
        concurrency=4,
        ignore_folders=None,
        task_id=None,
        prune_collectives=True,
        min_top_file_size=300 * 1024 * 1024,
        enable_ai_layer_scan: bool = False,
        ai_max_depth: int = 4,
        parent=None,
    ):
        super().__init__(parent)
        self.target_paths = target_paths
        self.enable_duplicate_detection = enable_duplicate_detection
        self.hash_algorithm = hash_algorithm
        self.skip_system_protected = skip_system_protected
        self.concurrency = concurrency
        self.ignore_folders = ignore_folders if ignore_folders is not None else app_config.get("ignore_folders", default=[])
        self.task_id = task_id
        self.prune_collectives = prune_collectives
        self.min_top_file_size = min_top_file_size
        self.enable_ai_layer_scan = bool(enable_ai_layer_scan)
        self.ai_max_depth = max(1, int(ai_max_depth))
        
        self.current_task: Optional[BaseScanTask] = None
        self._is_running = False
        self._is_canceled = False
        
        self.phase1_cache = {}
        self.total_start_time = 0

    def isRunning(self):
        return self._is_running

    def wait(self):
        if self.current_task and self.current_task.isRunning():
            self.current_task.wait()

    def pause(self):
        if self.current_task: self.current_task.pause()

    def resume(self):
        if self.current_task: self.current_task.resume()

    def cancel(self):
        self._is_canceled = True
        self._is_running = False
        if self.current_task:
            self.current_task.cancel()

    def start(self):
        self._is_running = True
        self._is_canceled = False
        self.total_start_time = time.time()
        init_phase = (
            "阶段 1/3: 正在启动 AI 逐层协同目录扫描与合集实时裁决..."
            if self.enable_ai_layer_scan
            else "阶段 1/3: 正在快速遍历目录与统计空间结构 (os.scandir 高速索引)..."
        )
        self.phase_changed.emit(init_phase)
        
        # 核心修复：扫描启动前，重新严格解析当前生效配置，避免复用旧快照
        from app.config import app_config
        from app.utils.logger import app_logger
        ignore_folders, source = app_config.get_with_source("ignore_folders", default=[])
        self.ignore_folders = ignore_folders
        
        app_logger.info(f"[ScanWorker] 启动扫描，目标路径: {self.target_paths}")
        app_logger.info(f"[ScanWorker] 加载忽略路径列表: {len(self.ignore_folders)} 条 (配置来源: {source})")
        self.log_emitted.emit(
            f"启动全景扫描 | 目标: {', '.join(self.target_paths)} | AI逐层裁决: {'开启' if self.enable_ai_layer_scan else '关闭'} | 哈希查重: {'开启' if self.enable_duplicate_detection else '关闭'}",
            "info",
        )
        
        self.current_task = DirectoryScanTask(
            self.target_paths, 
            self.skip_system_protected, 
            self.enable_duplicate_detection,
            ignore_folders=self.ignore_folders,
            prune_collectives=self.prune_collectives,
            min_top_file_size=self.min_top_file_size,
            enable_ai_layer_scan=self.enable_ai_layer_scan,
            ai_max_depth=self.ai_max_depth,
        )
        self.current_task.progress_updated.connect(self.progress_updated)
        self.current_task.phase_changed.connect(self.phase_changed)
        self.current_task.phase1_progress_pct.connect(self.phase1_progress_pct)
        self.current_task.log_emitted.connect(self.log_emitted)
        self.current_task.finished_ok.connect(self._on_phase1_finished)
        self.current_task.error.connect(self._on_error)
        self.current_task.start()

    def _on_phase1_finished(self, result: dict):
        if self._is_canceled: return
        
        self.phase1_cache = result
        self.log_emitted.emit(
            f"阶段一完成 (耗时 {result.get('elapsed_seconds', 0)}s) | 合集: {result.get('collective_count', 0)} 个 | 独立项: {result.get('standalone_file_count', 0)} 个 | 底层文件: {result.get('total_files', 0):,} 个 | 总容量: {format_size(result.get('total_bytes', 0))}",
            "success",
        )
        emit_result = {k: v for k, v in result.items() if k not in ["size_candidates"]}
        self.phase1_completed.emit(emit_result)
        
        if self.enable_duplicate_detection:
            dup_groups = result.get("dup_candidate_groups_count", 0)
            dup_files = result.get("dup_candidate_files_count", 0)
            self.log_emitted.emit(
                f"进入阶段二哈希比对：初筛候选 {dup_groups} 组 ({dup_files} 个文件)，算法: {self.hash_algorithm}，并发线程: {self.concurrency}",
                "info",
            )
            self.phase_changed.emit(f"阶段 2/3: 正在进行大小初筛与分块哈希深度比对 (并发数: {self.concurrency})...")
            self.current_task = HashTask(result["size_candidates"], self.concurrency, self.hash_algorithm)
            self.current_task.phase2_progress.connect(self.phase2_progress)
            self.current_task.finished_ok.connect(self._on_phase2_finished)
            self.current_task.error.connect(self._on_error)
            # 在 PyQt 中，信号触发为同步（QueuedConnection），这里启动新线程是无阻塞的，主线程能立刻返回处理其他事件
            self.current_task.start()
        else:
            self.log_emitted.emit("已关闭分块哈希查重，跳过阶段二直接汇总", "info")
            self._on_phase2_finished({"elapsed_seconds": 0, "duplicate_groups_count": 0, "duplicate_wasted_bytes": 0, "cache_hits": 0, "file_to_duplicate_group": {}, "duplicate_groups": {}})

    def _on_phase2_finished(self, result: dict):
        if self._is_canceled: return
        self.log_emitted.emit(
            f"阶段二哈希比对完成 (耗时 {result.get('elapsed_seconds', 0)}s) | 确认重复 {result.get('duplicate_groups_count', 0)} 组 (浪费 {format_size(result.get('duplicate_wasted_bytes', 0))}) | 缓存命中 {result.get('cache_hits', 0)} 次",
            "success",
        )
        self.phase2_completed.emit(result)
        
        self.phase_changed.emit("阶段 3/3: 正在汇总全景分析数据并生成智能治理建议...")
        self.current_task = AggregateTask(
            self.target_paths,
            self.phase1_cache["all_scanned_files"],
            result.get("file_to_duplicate_group", {}),
            result.get("duplicate_groups", {}),
            self.total_start_time,
            self.phase1_cache["elapsed_seconds"],
            result["elapsed_seconds"],
            result["cache_hits"]
        )
        self.current_task.finished_ok.connect(self._on_phase3_finished)
        self.current_task.error.connect(self._on_error)
        self.current_task.start()

    def _on_phase3_finished(self, result: dict):
        if self._is_canceled: return
        self._is_running = False
        result["all_scanned_files"] = self.phase1_cache.get("all_scanned_files", [])
        result["category_stats"] = self.phase1_cache.get("category_stats", {})
        result["top_100_files"] = self.phase1_cache.get("top_100_files", [])
        result["skipped_ignored_count"] = self.phase1_cache.get("skipped_ignored_count", 0)
        result["task_id"] = getattr(self, "task_id", "Unknown") or "Unknown"
        import datetime
        result["timestamp"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        self.log_emitted.emit(
            f"阶段三汇总完成 (总耗时 {result.get('total_elapsed_seconds', 0)}s) | 预估可释放 {format_size(result.get('reclaimable_bytes', 0) + result.get('duplicate_wasted_bytes', 0))}",
            "success",
        )
        
        self.current_task = None
        self.phase1_cache.clear() # 释放内存
        self.phase3_completed.emit(result)

    def _on_error(self, err: str):
        self._is_running = False
        self.current_task = None
        self.log_emitted.emit(f"扫描过程发生异常: {err}", "error")
        self.scan_error.emit(err)
