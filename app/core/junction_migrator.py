"""
NTFS 目录联接 (Junction) 原子迁移与台账管理引擎：
1. NTFS 文件系统校验 + 1.1x 目标盘空间校验 + 高危系统黑名单拦截
2. Windows Restart Manager (rstrtmgr.dll) 占用进程定位
3. 5 步原子迁移事务：拷贝临时目录 -> 原地重命名全树锁检测 -> 目标就位 -> mklink /J -> 回收站清理与台账落盘
4. 一键安全恢复（仅用 os.rmdir 拆除 Junction 壳，严禁对 Junction 调用 rmtree）
5. 幽灵联接扫描/清理与台账独立备份/导入导出
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.config import app_config
from app.core.offline_rules import is_in_system_blacklist
from app.utils.file_helper import is_system_critical_path
from app.utils.logger import app_logger

MIGRATION_RECORDS_FILE = Path.home() / ".disk_space_analyzer" / "migration_records.json"
MIGRATION_RECORDS_BACKUP_FILE = Path.home() / ".disk_space_analyzer" / "migration_records.backup.json"


@dataclass
class MigrationRecord:
    record_id: str
    name: str
    item_type: str  # "应用" | "文件夹" | "应用数据"
    source_path: str
    target_path: str
    size_bytes: int
    migrated_at: str
    status: str = "active"  # active | restored

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def is_junction_path(path_str: str) -> bool:
    """准确判断路径是否为 NTFS 目录联接或符号链接"""
    if not path_str or not os.path.lexists(path_str):
        return False
    fn = getattr(os.path, "isjunction", None)
    if callable(fn):
        try:
            if fn(path_str):
                return True
        except OSError:
            pass
    if sys.platform == "win32":
        try:
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path_str))
            # FILE_ATTRIBUTE_REPARSE_POINT = 0x400
            if attrs != -1 and (attrs & 0x400):
                return True
        except Exception:
            pass
    return os.path.islink(path_str)


def resolve_junction_target(path_str: str) -> str:
    """解析 Junction 指向的真实物理目录"""
    try:
        return os.path.normpath(os.path.realpath(path_str))
    except Exception:
        return ""


def get_volume_filesystem(drive_or_path: str) -> str:
    """返回 Windows 目标盘文件系统名称（如 'NTFS'）"""
    if sys.platform != "win32":
        return "NTFS"
    try:
        drive, _ = os.path.splitdrive(os.path.abspath(drive_or_path))
        root = (drive + "\\") if drive else os.path.abspath(drive_or_path)
        fs_buf = ctypes.create_unicode_buffer(64)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), None, 0, None, None, None, fs_buf, len(fs_buf)
        )
        return fs_buf.value.upper() if ok else ""
    except Exception:
        return ""


def dir_size_fast(dir_path: str, max_files: int = 200000) -> int:
    total = 0
    cnt = 0
    stack = [dir_path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if not is_junction_path(entry.path):
                            stack.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                        cnt += 1
                        if cnt >= max_files:
                            return total
        except (OSError, PermissionError):
            continue
    return total


def detect_locking_processes(dir_path: str, max_sample_files: int = 200) -> List[Dict[str, Any]]:
    """使用 Windows Restart Manager API 检测占用目录内文件的进程列表"""
    if sys.platform != "win32" or not os.path.isdir(dir_path):
        return []
    sample_files: List[str] = []
    stack = [dir_path]
    while stack and len(sample_files) < max_sample_files:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for ent in it:
                    if ent.is_file(follow_symlinks=False):
                        sample_files.append(ent.path)
                        if len(sample_files) >= max_sample_files:
                            break
                    elif ent.is_dir(follow_symlinks=False) and not is_junction_path(ent.path):
                        stack.append(ent.path)
        except (OSError, PermissionError):
            continue
    if not sample_files:
        return []

    try:
        rstrtmgr = ctypes.windll.rstrtmgr
        session = wintypes.DWORD(0)
        key_buf = ctypes.create_unicode_buffer(64)
        if rstrtmgr.RmStartSession(ctypes.byref(session), 0, key_buf) != 0:
            return []
        try:
            arr = (ctypes.c_wchar_p * len(sample_files))(*sample_files)
            if rstrtmgr.RmRegisterResources(session, len(sample_files), arr, 0, None, 0, None) != 0:
                return []

            class RM_UNIQUE_PROCESS(ctypes.Structure):
                _fields_ = [("dwProcessId", wintypes.DWORD), ("ProcessStartTime", wintypes.FILETIME)]

            class RM_PROCESS_INFO(ctypes.Structure):
                _fields_ = [
                    ("Process", RM_UNIQUE_PROCESS),
                    ("strAppName", wintypes.WCHAR * 256),
                    ("strServiceShortName", wintypes.WCHAR * 64),
                    ("ApplicationType", ctypes.c_int),
                    ("AppStatus", wintypes.ULONG),
                    ("TSSessionId", wintypes.DWORD),
                    ("bRestartable", wintypes.BOOL),
                ]

            needed = wintypes.UINT(0)
            count = wintypes.UINT(0)
            reasons = wintypes.DWORD(0)
            rc = rstrtmgr.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
            if rc != 234 or needed.value == 0:  # ERROR_MORE_DATA = 234
                return []
            buf = (RM_PROCESS_INFO * needed.value)()
            count.value = needed.value
            if rstrtmgr.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), buf, ctypes.byref(reasons)) != 0:
                return []
            seen = set()
            procs = []
            for i in range(count.value):
                pid = int(buf[i].Process.dwProcessId)
                name = str(buf[i].strAppName or "").strip() or f"PID:{pid}"
                if pid not in seen:
                    seen.add(pid)
                    procs.append({"pid": pid, "name": name})
            return procs
        finally:
            rstrtmgr.RmEndSession(session)
    except Exception:
        return []


def _create_junction(link_path: str, target_path: str) -> Tuple[bool, str]:
    """创建 NTFS 目录联接 (无需管理员权限)"""
    cmd = ["cmd", "/c", "mklink", "/J", link_path, target_path]
    try:
        res = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0 and is_junction_path(link_path):
            return True, ""
        return False, (res.stderr or res.stdout or f"mklink exit={res.returncode}").strip()
    except Exception as e:
        return False, str(e)


def _remove_junction_shell(link_path: str) -> None:
    """安全拆除 Junction 壳（绝对禁止对 Junction 调用 rmtree）"""
    if not os.path.lexists(link_path):
        return
    if not is_junction_path(link_path):
        raise RuntimeError(f"安全拦截: 路径并非目录联接，拒绝按 Junction 拆除: {link_path}")
    os.rmdir(link_path)


def _send_to_recycle_or_remove(path_str: str, use_recycle: bool = True) -> None:
    if not os.path.lexists(path_str):
        return
    if use_recycle:
        try:
            from send2trash import send2trash
            send2trash(os.path.normpath(path_str))
            return
        except Exception:
            pass
    shutil.rmtree(path_str, ignore_errors=True)


class JunctionMigrator:
    """无损目录联接迁移与台账管理服务"""

    @classmethod
    def _records_path(cls, persist_file: Optional[Path] = None) -> Path:
        return persist_file or MIGRATION_RECORDS_FILE

    @classmethod
    def load_records(cls, persist_file: Optional[Path] = None) -> List[Dict[str, Any]]:
        target = cls._records_path(persist_file)
        if not target.exists():
            return []
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    @classmethod
    def save_records(cls, records: List[Dict[str, Any]], persist_file: Optional[Path] = None) -> bool:
        target = cls._records_path(persist_file)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
            return True
        except Exception as e:
            app_logger.error("保存迁移记录失败: %s", e)
            return False

    @classmethod
    def backup_records(cls, backup_file: Optional[Path] = None, persist_file: Optional[Path] = None) -> Path:
        records = cls.load_records(persist_file)
        dest = backup_file or Path(str(app_config.get("migration.backup_file", default=str(MIGRATION_RECORDS_BACKUP_FILE))))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
        return dest

    @classmethod
    def export_records(cls, out_path: Path, persist_file: Optional[Path] = None) -> int:
        records = cls.load_records(persist_file)
        out_path.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
        return len(records)

    @classmethod
    def import_records(cls, in_path: Path, persist_file: Optional[Path] = None) -> int:
        imported = json.loads(in_path.read_text(encoding="utf-8"))
        if not isinstance(imported, list):
            return 0
        existing = cls.load_records(persist_file)
        by_id = {str(r.get("record_id")): r for r in existing if r.get("record_id")}
        added = 0
        for rec in imported:
            rid = str(rec.get("record_id") or "")
            if rid and rid not in by_id:
                by_id[rid] = rec
                added += 1
        cls.save_records(list(by_id.values()), persist_file=persist_file)
        return added

    @classmethod
    def preflight_check(
        cls, source_path: str, dest_root: str, check_locks: bool = True
    ) -> Dict[str, Any]:
        src = os.path.normpath(source_path)
        dst_root = os.path.normpath(dest_root)
        if not os.path.isdir(src):
            return {"ok": False, "error": f"源目录不存在: {src}"}
        if is_junction_path(src):
            return {"ok": False, "error": f"源目录已是迁移联接点，无需重复迁移: {src}"}
        if is_system_critical_path(src) or is_in_system_blacklist(src):
            return {"ok": False, "error": f"安全拦截: 路径受系统依赖/黑名单保护，禁止迁移: {src}"}

        src_drive = os.path.splitdrive(os.path.abspath(src))[0].lower()
        dst_drive = os.path.splitdrive(os.path.abspath(dst_root))[0].lower()
        if src_drive and dst_drive and src_drive == dst_drive:
            return {"ok": False, "error": "目标目录与源目录位于同一盘符，无法释放该盘空间"}

        fs_name = get_volume_filesystem(dst_root)
        if fs_name and fs_name != "NTFS":
            return {"ok": False, "error": f"目标盘文件系统为 {fs_name}，NTFS 目录联接仅支持 NTFS 分区"}

        size_bytes = dir_size_fast(src)
        try:
            os.makedirs(dst_root, exist_ok=True)
            free_bytes = shutil.disk_usage(dst_root).free
        except Exception as e:
            return {"ok": False, "error": f"无法访问目标目录 {dst_root}: {e}"}

        if free_bytes < int(size_bytes * 1.1) + 1024 * 1024:
            return {"ok": False, "error": f"目标盘剩余空间不足（需约 {size_bytes // (1024*1024)} MB，可用 {free_bytes // (1024*1024)} MB）"}

        locks = detect_locking_processes(src) if check_locks else []
        if locks:
            names = ", ".join(f"{p['name']}({p['pid']})" for p in locks[:5])
            return {"ok": False, "error": f"检测到文件正被以下进程占用，请先关闭后重试: {names}", "locking_processes": locks}

        target_path = os.path.join(dst_root, os.path.basename(src))
        if os.path.lexists(target_path):
            return {"ok": False, "error": f"目标目录已存在同名文件夹: {target_path}"}

        return {"ok": True, "size_bytes": size_bytes, "target_path": target_path}

    @classmethod
    def migrate_directory(
        cls,
        source_path: str,
        dest_root: str,
        item_name: str = "",
        item_type: str = "应用数据",
        check_locks: bool = True,
        use_recycle_bin: bool = True,
        persist_file: Optional[Path] = None,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """执行 5 步原子 NTFS Junction 迁移"""
        src = os.path.normpath(source_path)
        pre = cls.preflight_check(src, dest_root, check_locks=check_locks)
        if not pre["ok"]:
            return pre

        target_path = pre["target_path"]
        size_bytes = pre["size_bytes"]
        staging_target = f"{target_path}.__migrating_{uuid.uuid4().hex[:6]}__"
        backup_src = f"{src}.__backup_{uuid.uuid4().hex[:6]}__"

        try:
            if progress_cb:
                progress_cb("步骤 1/4: 正在安全复制数据到目标盘...")
            shutil.copytree(src, staging_target, symlinks=True)

            if progress_cb:
                progress_cb("步骤 2/4: 正在执行原子占用锁校验...")
            try:
                os.rename(src, backup_src)
            except OSError as e:
                shutil.rmtree(staging_target, ignore_errors=True)
                return {"ok": False, "error": f"源目录存在进程占用，已安全中止且未改动原数据: {e}"}

            if progress_cb:
                progress_cb("步骤 3/4: 正在创建 NTFS 目录联接 (mklink /J)...")
            os.rename(staging_target, target_path)
            ok_link, err_link = _create_junction(src, target_path)
            if not ok_link:
                # 回滚：恢复原目录并清理目标
                try:
                    if os.path.lexists(src):
                        _remove_junction_shell(src)
                    os.rename(backup_src, src)
                    shutil.rmtree(target_path, ignore_errors=True)
                except Exception:
                    pass
                return {"ok": False, "error": f"创建目录联接失败，已完整回滚: {err_link}"}

            if progress_cb:
                progress_cb("步骤 4/4: 正在清理原备份并写入迁移台账...")
            _send_to_recycle_or_remove(backup_src, use_recycle=use_recycle_bin)

            rec = MigrationRecord(
                record_id=f"MIG_{int(time.time())}_{uuid.uuid4().hex[:6]}",
                name=item_name or os.path.basename(src),
                item_type=item_type,
                source_path=src,
                target_path=target_path,
                size_bytes=size_bytes,
                migrated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                status="active",
            )
            records = cls.load_records(persist_file)
            records.insert(0, rec.to_dict())
            cls.save_records(records, persist_file=persist_file)
            return {"ok": True, "record": rec.to_dict()}
        except Exception as e:
            if os.path.exists(backup_src) and not os.path.lexists(src):
                try:
                    os.rename(backup_src, src)
                except Exception:
                    pass
            shutil.rmtree(staging_target, ignore_errors=True)
            return {"ok": False, "error": f"迁移异常已回滚: {e}"}

    @classmethod
    def restore_migration(
        cls,
        record_id: Optional[str] = None,
        source_path: Optional[str] = None,
        use_recycle_bin: bool = True,
        persist_file: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """一键安全恢复：拆除原路径 Junction 壳（绝对不用 rmtree），将数据搬回原路径"""
        records = cls.load_records(persist_file)
        target_rec = None
        for r in records:
            if (record_id and r.get("record_id") == record_id) or (
                source_path and os.path.normcase(os.path.normpath(r.get("source_path", ""))) == os.path.normcase(os.path.normpath(source_path))
            ):
                if r.get("status", "active") == "active":
                    target_rec = r
                    break

        src = os.path.normpath(target_rec["source_path"]) if target_rec else os.path.normpath(source_path or "")
        dst = os.path.normpath(target_rec["target_path"]) if target_rec else resolve_junction_target(src)
        if not src or not dst or not os.path.isdir(dst):
            return {"ok": False, "error": f"未找到可恢复的目标数据目录: {dst}"}

        src_drive = os.path.splitdrive(os.path.abspath(src))[0]
        free_src = shutil.disk_usage(src_drive + "\\").free if src_drive else shutil.disk_usage(os.path.dirname(src)).free
        need_bytes = dir_size_fast(dst)
        if free_src < int(need_bytes * 1.05):
            return {"ok": False, "error": "原盘符可用空间不足，无法恢复"}

        staging_back = f"{src}.__restoring_{uuid.uuid4().hex[:6]}__"
        try:
            shutil.copytree(dst, staging_back, symlinks=True)
            if os.path.lexists(src):
                if is_junction_path(src):
                    _remove_junction_shell(src)
                else:
                    shutil.rmtree(staging_back, ignore_errors=True)
                    return {"ok": False, "error": f"原路径已被非联接实体占用: {src}"}
            os.rename(staging_back, src)
            _send_to_recycle_or_remove(dst, use_recycle=use_recycle_bin)

            if target_rec:
                target_rec["status"] = "restored"
                cls.save_records(records, persist_file=persist_file)
            return {"ok": True, "restored_path": src}
        except Exception as e:
            shutil.rmtree(staging_back, ignore_errors=True)
            return {"ok": False, "error": f"恢复失败: {e}"}

    @classmethod
    def archive_migrated_record(
        cls,
        record_id: str,
        archive_root: str,
        persist_file: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """将已迁移的目录归档入冷库，并安全拆除原路径 Junction 壳"""
        records = cls.load_records(persist_file)
        target_rec = next((r for r in records if r.get("record_id") == record_id and r.get("status", "active") == "active"), None)
        if not target_rec:
            return {"ok": False, "error": "未找到有效迁移记录"}
        src = os.path.normpath(str(target_rec.get("source_path") or ""))
        dst = os.path.normpath(str(target_rec.get("target_path") or ""))
        if not dst or not os.path.isdir(dst):
            return {"ok": False, "error": f"目标数据目录不存在: {dst}"}

        arch_base = os.path.normpath(archive_root)
        os.makedirs(arch_base, exist_ok=True)
        dest_dir = os.path.join(arch_base, os.path.basename(dst))
        if os.path.lexists(dest_dir):
            dest_dir = os.path.join(arch_base, f"{os.path.basename(dst)}_{int(time.time())}")
        try:
            shutil.move(dst, dest_dir)
            if src and os.path.lexists(src) and is_junction_path(src):
                _remove_junction_shell(src)
            target_rec["status"] = "archived"
            target_rec["target_path"] = dest_dir
            cls.save_records(records, persist_file=persist_file)
            return {"ok": True, "archived_path": dest_dir}
        except Exception as e:
            return {"ok": False, "error": f"归档失败: {e}"}

    @classmethod
    def scan_phantom_links(cls, persist_file: Optional[Path] = None) -> List[Dict[str, Any]]:
        """扫描已失效/目标已丢失的幽灵迁移记录与无效联接"""
        phantoms = []
        for r in cls.load_records(persist_file):
            if r.get("status", "active") != "active":
                continue
            src = str(r.get("source_path") or "")
            dst = str(r.get("target_path") or "")
            src_exists = os.path.lexists(src)
            dst_exists = os.path.isdir(dst)
            if not src_exists or not dst_exists or not is_junction_path(src):
                reason = "目标数据目录已丢失" if not dst_exists else ("原联接已不存在" if not src_exists else "原路径不再是联接点")
                phantoms.append({**r, "phantom_reason": reason})
        return phantoms

    @classmethod
    def clean_phantom_links(cls, persist_file: Optional[Path] = None) -> int:
        phantoms = cls.scan_phantom_links(persist_file)
        bad_ids = {p.get("record_id") for p in phantoms}
        if not bad_ids:
            return 0
        for p in phantoms:
            src = str(p.get("source_path") or "")
            if src and os.path.lexists(src) and is_junction_path(src) and not os.path.isdir(str(p.get("target_path") or "")):
                try:
                    _remove_junction_shell(src)
                except Exception:
                    pass
        records = [r for r in cls.load_records(persist_file) if r.get("record_id") not in bad_ids]
        cls.save_records(records, persist_file=persist_file)
        return len(bad_ids)
