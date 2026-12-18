"""
归档冷库过期自动清理服务（将归档定位为“分类回收站/缓冲冷库”）：
严格基于归档快照台账 (manifest_*.json) 精确追踪过期文件，绝不误删用户手动存放的其他文件；
支持配置默认保留天数（默认 30 天）、系统回收站二次缓冲及黑名单保护。
"""
from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import app_config
from app.core.cleaner import ARCHIVE_MANIFEST_DIR
from app.core.offline_rules import is_in_system_blacklist
from app.utils.file_helper import is_system_critical_path
from app.utils.logger import app_logger


def _remove_target_safe(path_str: str, use_recycle_bin: bool = True) -> bool:
    if not path_str or not os.path.lexists(path_str):
        return False
    if is_system_critical_path(path_str) or is_in_system_blacklist(path_str):
        return False
    if use_recycle_bin:
        try:
            from send2trash import send2trash
            send2trash(os.path.normpath(path_str))
            return True
        except Exception:
            pass
    try:
        if os.path.isdir(path_str) and not os.path.islink(path_str):
            shutil.rmtree(path_str, ignore_errors=False)
        else:
            os.remove(path_str)
        return True
    except Exception:
        return False


def _prune_empty_parents(file_path: str, stop_root: str) -> None:
    if not stop_root:
        return
    norm_root = os.path.normcase(os.path.normpath(stop_root))
    cur = os.path.dirname(os.path.normpath(file_path))
    while cur and os.path.normcase(cur) != norm_root and len(cur) > len(norm_root):
        try:
            if os.path.isdir(cur) and not os.listdir(cur):
                os.rmdir(cur)
                cur = os.path.dirname(cur)
            else:
                break
        except Exception:
            break


def cleanup_expired_archives(
    retention_days: Optional[int] = None,
    use_recycle_bin: Optional[bool] = None,
    manifest_dir: Optional[Path] = None,
    now_ts: Optional[float] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    扫描归档快照清单，清理超过 retention_days 天的已归档文件。
    """
    enabled = bool(app_config.get("archive_auto_delete.enabled", default=True))
    if not force and not enabled:
        return {"enabled": False, "cleaned_files": 0, "cleaned_bytes": 0, "manifests_updated": 0}

    days = int(
        retention_days
        if retention_days is not None
        else (app_config.get("archive_auto_delete.retention_days", default=30) or 30)
    )
    days = max(1, days)
    recycle = bool(
        use_recycle_bin
        if use_recycle_bin is not None
        else app_config.get("archive_auto_delete.use_recycle_bin", default=True)
    )
    m_dir = manifest_dir or ARCHIVE_MANIFEST_DIR
    if not m_dir.exists():
        return {"enabled": enabled, "cleaned_files": 0, "cleaned_bytes": 0, "manifests_updated": 0}

    cutoff = (now_ts if now_ts is not None else time.time()) - days * 86400
    cleaned_files = 0
    cleaned_bytes = 0
    manifests_updated = 0

    for m_file in sorted(m_dir.glob("manifest_*.json")):
        try:
            data = json.loads(m_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("rollback_status") in ("ALL_ROLLED_BACK", "EXPIRED_CLEANED"):
            continue
        raw_ts = data.get("created_at")
        created_at = 0.0
        if isinstance(raw_ts, (int, float)):
            created_at = float(raw_ts)
        elif isinstance(raw_ts, str) and raw_ts.strip():
            try:
                created_at = float(raw_ts)
            except ValueError:
                try:
                    created_at = datetime.fromisoformat(raw_ts.strip().replace("Z", "+00:00")).timestamp()
                except Exception:
                    created_at = 0.0
        if created_at <= 0 or created_at > cutoff:
            continue

        dest_root = str(data.get("destination_root") or "")
        items: List[Dict[str, Any]] = data.get("items") or []
        any_cleaned = False
        for it in items:
            if not isinstance(it, dict):
                continue
            if it.get("status") not in (None, "success", "SUCCESS"):
                continue
            t_path = str(it.get("target_path") or it.get("dest_path") or it.get("destination_path") or "").strip()
            if not t_path or not os.path.lexists(t_path):
                continue
            sz = int(it.get("size") or 0)
            if not sz and os.path.isfile(t_path):
                try:
                    sz = os.path.getsize(t_path)
                except OSError:
                    sz = 0
            if _remove_target_safe(t_path, use_recycle_bin=recycle):
                it["expired_cleaned"] = True
                cleaned_files += 1
                cleaned_bytes += sz
                any_cleaned = True
                _prune_empty_parents(t_path, dest_root)

        if any_cleaned:
            data["rollback_status"] = "EXPIRED_CLEANED"
            data["expired_cleaned_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            try:
                m_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                manifests_updated += 1
            except Exception:
                pass

    if cleaned_files > 0:
        app_logger.info("归档过期自动清理完成（保留 %d 天）: 清理 %d 项，释放 %d 字节", days, cleaned_files, cleaned_bytes)
    return {
        "enabled": enabled,
        "retention_days": days,
        "cleaned_files": cleaned_files,
        "cleaned_bytes": cleaned_bytes,
        "manifests_updated": manifests_updated,
    }
