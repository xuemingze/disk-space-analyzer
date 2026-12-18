"""Windows 注册表、系统内置、系统自查与用户自定义应用拓扑索引引擎。"""

import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from app.utils.logger import app_logger

CUSTOM_APPS_PERSIST_FILE = Path.home() / ".disk_space_analyzer" / "custom_apps.json"
SCANNED_COLLECTIVES_PERSIST_FILE = Path.home() / ".disk_space_analyzer" / "scanned_collectives.json"
IGNORED_APPS_PERSIST_FILE = Path.home() / ".disk_space_analyzer" / "ignored_apps.json"

_TOPOLOGY_EXCLUDED_DIR_NAMES = {
    "node_modules", "__pycache__", ".venv", "venv", ".git", ".svn", ".hg",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "cache", "caches",
    "temp", "tmp", "logs", "log", "dist", "build", "target", "out",
    "obj", "bin", "debug", "release", "$recycle.bin", "system volume information",
}
GENERIC_SUBDIRS = {"application", "app", "bin", "core", "programs", "x64", "x86", "win64", "win32", "release", "client"}
COMMON_PARENTS = {"program files", "program files (x86)", "appdata", "local", "roaming", "microsoft", "programs", "windows", "common files", "system32", "syswow64", "users"}

WINDOWS_INBOX_COMPONENTS = [
    {"name": "WindowsPowerShell (x86)", "paths": [r"C:\Program Files (x86)\WindowsPowerShell"], "publisher": "Microsoft Corporation"},
    {"name": "WindowsPowerShell", "paths": [r"C:\Program Files\WindowsPowerShell"], "publisher": "Microsoft Corporation"},
    {"name": "Windows Defender", "paths": [r"C:\Program Files\Windows Defender", r"C:\Program Files (x86)\Windows Defender"], "publisher": "Microsoft Corporation"},
    {"name": "Windows Media Player", "paths": [r"C:\Program Files\Windows Media Player", r"C:\Program Files (x86)\Windows Media Player"], "publisher": "Microsoft Corporation"},
    {"name": "Windows Mail", "paths": [r"C:\Program Files\Windows Mail"], "publisher": "Microsoft Corporation"},
    {"name": ".NET Runtime", "paths": [r"C:\Program Files\dotnet"], "publisher": "Microsoft Corporation"},
]


def _normalize_entries(raw_items: List[Any], include_meta: bool = False) -> List[Dict[str, str]]:
    entries: List[Dict[str, str]] = []
    seen: Set[str] = set()
    for item in raw_items or []:
        if isinstance(item, dict):
            p = os.path.normpath(str(item.get("path", "")).strip())
            n = str(item.get("name", "")).strip() or os.path.basename(p)
        elif not include_meta:
            p = os.path.normpath(str(item).strip())
            n = os.path.basename(p)
        else:
            continue
        if not p or p == ".":
            continue
        low = os.path.normcase(p)
        if low in seen:
            continue
        seen.add(low)
        entry = {"path": p, "name": n}
        if include_meta and isinstance(item, dict):
            entry["publisher"] = str(item.get("publisher", "")).strip() or "AI 扫描自动下沉"
            entry["version"] = str(item.get("version", "")).strip()
            entry["category"] = str(item.get("category", "")).strip()
        entries.append(entry)
    return entries


def _read_json_entries(target: Path, include_meta: bool = False) -> List[Dict[str, str]]:
    try:
        if target.exists():
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return _normalize_entries(data, include_meta=include_meta)
    except Exception as e:
        app_logger.debug("读取应用拓扑持久化文件失败 %s: %s", target, e)
    return []


def _write_json_entries(target: Path, items: List[Any], include_meta: bool = False) -> bool:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        unique = _normalize_entries(items, include_meta=include_meta)
        target.write_text(json.dumps(unique, indent=2, ensure_ascii=False), encoding="utf-8")
        return True
    except Exception as e:
        app_logger.error("保存应用拓扑持久化文件失败 %s: %s", target, e)
        return False


def load_standalone_custom_app_entries() -> List[Dict[str, str]]:
    return _read_json_entries(CUSTOM_APPS_PERSIST_FILE, include_meta=False)


def load_standalone_custom_apps() -> List[str]:
    return [e["path"] for e in load_standalone_custom_app_entries() if e.get("path")]


def save_standalone_custom_apps(custom_items: List[Any]) -> bool:
    return _write_json_entries(CUSTOM_APPS_PERSIST_FILE, custom_items, include_meta=False)


def load_scanned_collective_entries(persist_file: Optional[Path] = None) -> List[Dict[str, str]]:
    return _read_json_entries(persist_file or SCANNED_COLLECTIVES_PERSIST_FILE, include_meta=True)


def load_ignored_app_paths(persist_file: Optional[Path] = None) -> Set[str]:
    target = persist_file or IGNORED_APPS_PERSIST_FILE
    try:
        if target.exists():
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return {os.path.normcase(os.path.normpath(str(x))) for x in data if str(x).strip()}
    except Exception:
        pass
    return set()


def save_ignored_app_paths(paths: Set[str], persist_file: Optional[Path] = None) -> bool:
    target = persist_file or IGNORED_APPS_PERSIST_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(sorted(paths), indent=2, ensure_ascii=False), encoding="utf-8")
        return True
    except Exception:
        return False


def save_scanned_collective_entries(entries: List[Dict[str, str]], persist_file: Optional[Path] = None) -> bool:
    return _write_json_entries(persist_file or SCANNED_COLLECTIVES_PERSIST_FILE, entries, include_meta=True)


@dataclass
class InstalledAppInfo:
    """已安装软件元数据"""
    name: str
    install_root: str
    publisher: str = ""
    version: str = ""
    source: str = "registry"  # registry | system_builtin | ai_scanned | custom
    icon_path: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {
            "name": self.name, "install_root": self.install_root, "publisher": self.publisher,
            "version": self.version, "source": self.source, "icon_path": self.icon_path,
        }


class RegistryAppDetector:
    """Windows 注册表、AI 扫描下沉与自定义软件库检测引擎"""

    _cached_apps: Optional[Dict[str, InstalledAppInfo]] = None
    _cached_roots_sorted: Optional[List[Tuple[str, InstalledAppInfo]]] = None
    _custom_dirs: Dict[str, str] = {}
    _custom_names: Dict[str, str] = {}

    @classmethod
    def set_custom_apps(cls, custom_dirs: List[Any]):
        entries = _normalize_entries(custom_dirs, include_meta=False)
        cls._custom_dirs = {os.path.normcase(e["path"]): e["path"] for e in entries}
        cls._custom_names = {os.path.normcase(e["path"]): e["name"] for e in entries}
        save_standalone_custom_apps(entries)
        cls._cached_apps = None
        cls._cached_roots_sorted = None

    @classmethod
    def get_installed_apps(cls, force_reload: bool = False) -> Dict[str, InstalledAppInfo]:
        if cls._cached_apps is not None and not force_reload:
            return cls._cached_apps
        cls._cached_roots_sorted = None
        apps: Dict[str, InstalledAppInfo] = {}

        if sys.platform == "win32":
            try:
                import winreg
                for root, subkey in (
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                ):
                    try:
                        with winreg.OpenKey(root, subkey) as k:
                            for i in range(winreg.QueryInfoKey(k)[0]):
                                try:
                                    with winreg.OpenKey(k, winreg.EnumKey(k, i)) as ak:
                                        cls._extract_app_from_reg_key(winreg, ak, apps)
                                except Exception:
                                    pass
                    except Exception as e:
                        app_logger.debug("读取注册表项失败 %s: %s", subkey, e)
            except ImportError:
                pass

        for comp in WINDOWS_INBOX_COMPONENTS:
            for p_str in comp["paths"]:
                if os.path.exists(p_str):
                    norm_k = os.path.normcase(os.path.normpath(p_str))
                    apps.setdefault(norm_k, InstalledAppInfo(
                        name=comp["name"], install_root=os.path.normpath(p_str),
                        publisher=comp["publisher"], source="system_builtin",
                    ))

        cfg_raw: List[Any] = []
        try:
            from app.config import app_config
            val = app_config.get("custom_app_dirs", default=[])
            if isinstance(val, list):
                cfg_raw = val
        except Exception:
            pass

        custom_entries = _normalize_entries(cfg_raw + load_standalone_custom_app_entries(), include_meta=False)
        cls._custom_dirs = {}
        cls._custom_names = {}
        for entry in custom_entries:
            low_p = os.path.normcase(entry["path"])
            cls._custom_dirs[low_p] = entry["path"]
            cls._custom_names[low_p] = entry["name"]
            apps[low_p] = InstalledAppInfo(name=entry["name"], install_root=entry["path"], publisher="用户自定义沉淀", source="custom")

        # 若存在历史“AI扫描下沉”脏数据文件，自动清空（已改为仅由系统自查 + 软件平台机制更新列表）
        if SCANNED_COLLECTIVES_PERSIST_FILE.exists():
            try:
                SCANNED_COLLECTIVES_PERSIST_FILE.write_text("[]", encoding="utf-8")
            except Exception:
                pass

        # 过滤用户手动移除/清空的条目
        ignored = load_ignored_app_paths()
        if ignored:
            apps = {k: v for k, v in apps.items() if k not in ignored}

        cls._cached_apps = apps
        app_logger.info("已加载已安装软件拓扑索引: 共 %d 款软件", len(apps))
        return apps

    @classmethod
    def clear_all_apps(cls) -> int:
        """一键清空当前应用管理列表（清空自定义项、下沉缓存并屏蔽当前已索引项，可通过系统自查恢复）"""
        current = cls.get_installed_apps(force_reload=False)
        ignored = load_ignored_app_paths() | set(current.keys())
        save_ignored_app_paths(ignored)
        save_standalone_custom_apps([])
        if SCANNED_COLLECTIVES_PERSIST_FILE.exists():
            try:
                SCANNED_COLLECTIVES_PERSIST_FILE.write_text("[]", encoding="utf-8")
            except Exception:
                pass
        try:
            from app.config import app_config
            app_config.set("custom_app_dirs", [], level="global")
        except Exception:
            pass
        cls._custom_dirs = {}
        cls._custom_names = {}
        cls._cached_apps = {}
        cls._cached_roots_sorted = []
        return len(current)

    @classmethod
    def remove_apps(cls, app_paths: List[str]) -> int:
        """从应用管理列表移除指定应用（支持自定义与系统索引项屏蔽）"""
        if not app_paths:
            return 0
        norm_targets = {os.path.normcase(os.path.normpath(p)) for p in app_paths if p}
        ignored = load_ignored_app_paths() | norm_targets
        save_ignored_app_paths(ignored)

        try:
            from app.config import app_config
            cfg_dirs = list(app_config.get("custom_app_dirs", default=[]))
            updated = [
                it for it in cfg_dirs
                if os.path.normcase(os.path.normpath(it.get("path") if isinstance(it, dict) else str(it))) not in norm_targets
            ]
            app_config.set("custom_app_dirs", updated, level="global")
            cls.set_custom_apps(updated)
        except Exception:
            pass
        cls._cached_apps = None
        cls._cached_roots_sorted = None
        return len(norm_targets)

    @classmethod
    def self_check_update_apps(cls) -> Dict[str, int]:
        """系统自带应用自查 + 软件平台兜底库更新列表（清空屏蔽记录与旧下沉脏数据并重新自查）"""
        save_ignored_app_paths(set())
        if SCANNED_COLLECTIVES_PERSIST_FILE.exists():
            try:
                SCANNED_COLLECTIVES_PERSIST_FILE.write_text("[]", encoding="utf-8")
            except Exception:
                pass
        apps = cls.get_installed_apps(force_reload=True)
        # 补充系统 App Paths 自查（仅真实独立应用目录）
        if sys.platform == "win32":
            try:
                import winreg
                for root, subkey in (
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
                    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
                ):
                    try:
                        with winreg.OpenKey(root, subkey) as k:
                            for i in range(winreg.QueryInfoKey(k)[0]):
                                try:
                                    exe_name = winreg.EnumKey(k, i)
                                    with winreg.OpenKey(k, exe_name) as ak:
                                        p_val = winreg.QueryValueEx(ak, "")[0]
                                        exe_p = str(p_val).strip("\"' ")
                                        if not exe_p or not os.path.isfile(exe_p):
                                            continue
                                        app_dir = os.path.dirname(os.path.normpath(exe_p))
                                        low_dir = os.path.normcase(app_dir)
                                        if len(low_dir) <= 3 or "\\windows\\" in low_dir or low_dir.endswith("\\windows"):
                                            continue
                                        if low_dir not in apps:
                                            disp = os.path.splitext(exe_name)[0]
                                            apps[low_dir] = InstalledAppInfo(
                                                name=disp, install_root=app_dir,
                                                publisher="系统应用自查", source="registry",
                                            )
                                except Exception:
                                    pass
                    except Exception:
                        pass
                cls._cached_apps = apps
                cls._cached_roots_sorted = None
            except ImportError:
                pass
        # 补充 %LOCALAPPDATA%\Programs 直接子目录（仅含可执行文件的独立应用）
        local_programs = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")
        if local_programs and os.path.isdir(local_programs):
            try:
                with os.scandir(local_programs) as it:
                    for ent in it:
                        if not ent.is_dir(follow_symlinks=False):
                            continue
                        norm_p = os.path.normpath(ent.path)
                        low_p = os.path.normcase(norm_p)
                        if low_p in apps:
                            continue
                        try:
                            with os.scandir(norm_p) as sub_it:
                                has_exe = any(s.is_file(follow_symlinks=False) and s.name.lower().endswith(".exe") for s in sub_it)
                        except Exception:
                            has_exe = False
                        if has_exe:
                            apps[low_p] = InstalledAppInfo(name=ent.name, install_root=norm_p, publisher="本地用户应用", source="registry")
                cls._cached_apps = apps
                cls._cached_roots_sorted = None
            except Exception:
                pass
        try:
            from app.core.events import event_bus
            event_bus.publish_app_topology_updated(0, len(apps))
        except Exception:
            pass
        return {"total": len(apps)}

    @classmethod
    def register_scanned_collectives(
        cls, collectives: List[Any], emit_event: bool = True, persist_file: Optional[Path] = None,
    ) -> int:
        """扫描完毕后自动将新发现的非缓存原子合集实时下沉到应用拓扑库并广播刷新。"""
        if not collectives:
            return 0
        target_file = persist_file or SCANNED_COLLECTIVES_PERSIST_FILE
        is_default_store = (target_file == Path.home() / ".disk_space_analyzer" / "scanned_collectives.json")
        sys_temp_norm = os.path.normcase(os.path.normpath(tempfile.gettempdir()))

        existing_apps = cls.get_installed_apps(force_reload=False)
        entry_map = {os.path.normcase(os.path.normpath(e["path"])): e for e in load_scanned_collective_entries(target_file)}
        added = 0

        for item in collectives:
            if isinstance(item, dict):
                p, name = str(item.get("path") or "").strip(), str(item.get("name") or "").strip()
                c_info = item.get("collective_info") or {}
                c_type = str(item.get("collective_type") or c_info.get("collective_type") or c_info.get("type") or "").strip()
                cat = str(item.get("category") or c_info.get("suggested_category") or "").strip()
                is_coll = bool(item.get("is_directory_collective") or item.get("is_collective"))
            else:
                p, name = str(getattr(item, "path", "") or "").strip(), str(getattr(item, "name", "") or "").strip()
                c_info = getattr(item, "collective_info", None) or {}
                c_type = str(getattr(item, "collective_type", "") or c_info.get("collective_type") or c_info.get("type") or "").strip()
                cat = str(getattr(item, "category", "") or "").strip()
                is_coll = bool(getattr(item, "is_collective", False))

            if not is_coll or not p:
                continue
            norm_p = os.path.normpath(p)
            low_p = os.path.normcase(norm_p)
            if len(low_p) <= 3 or not os.path.splitdrive(low_p)[1].strip(os.sep):
                continue
            if is_default_store and (low_p.startswith(sys_temp_norm + os.sep) or "pytest-of-" in low_p):
                continue
            if os.path.basename(norm_p).lower() in _TOPOLOGY_EXCLUDED_DIR_NAMES or c_info.get("is_cache") or "缓存" in cat or "缓存" in c_type or "垃圾" in cat:
                continue
            prev_app = existing_apps.get(low_p)
            if prev_app and prev_app.source in ("registry", "system_builtin", "custom"):
                continue

            disp = str(c_info.get("software_name") or c_info.get("app_name") or name or os.path.basename(norm_p)).strip()
            pub_lbl = c_type or (cat.split("(")[0].strip() if cat else "AI 扫描自动下沉")
            new_entry = {
                "path": norm_p, "name": disp,
                "publisher": f"AI下沉 · {pub_lbl}" if pub_lbl else "AI 扫描自动下沉",
                "version": str(c_info.get("version") or "").strip(), "category": cat,
            }
            if low_p not in entry_map:
                added += 1
            entry_map[low_p] = new_entry

        if added > 0:
            save_scanned_collective_entries(list(entry_map.values()), persist_file=target_file)
            cls._cached_apps = None
            cls._cached_roots_sorted = None
            total_now = len(cls.get_installed_apps(force_reload=True))
            app_logger.info("已自动下沉 %d 个新扫描合集至应用拓扑库 (当前总收录 %d 款)", added, total_now)
            if emit_event:
                try:
                    from app.core.events import event_bus
                    event_bus.publish_app_topology_updated(added, total_now)
                except Exception:
                    pass
        return added

    @classmethod
    def remove_scanned_collective(cls, app_path: str, persist_file: Optional[Path] = None) -> bool:
        target_file = persist_file or SCANNED_COLLECTIVES_PERSIST_FILE
        low_p = os.path.normcase(os.path.normpath(app_path))
        entries = load_scanned_collective_entries(target_file)
        updated = [e for e in entries if os.path.normcase(os.path.normpath(e["path"])) != low_p]
        if len(updated) == len(entries):
            return False
        save_scanned_collective_entries(updated, persist_file=target_file)
        cls._cached_apps = None
        cls._cached_roots_sorted = None
        return True

    @classmethod
    def _extract_app_from_reg_key(cls, winreg, ak, apps_dict: Dict[str, InstalledAppInfo]):
        def _val(name: str):
            try:
                return winreg.QueryValueEx(ak, name)[0]
            except Exception:
                return None

        dname = _val("DisplayName")
        if not dname or not str(dname).strip():
            return
        loc, icon, uninst = _val("InstallLocation"), _val("DisplayIcon"), _val("UninstallString")
        app_dir = str(loc) if (loc and os.path.isdir(str(loc))) else None
        if not app_dir:
            for raw in (icon, uninst):
                if raw:
                    p = str(raw).split(",")[0].strip("\"' ")
                    if os.path.isfile(p):
                        app_dir = os.path.dirname(p)
                        break
        if not app_dir:
            return

        norm = os.path.normpath(app_dir)
        parent_p = os.path.dirname(norm)
        final_root = parent_p if (os.path.basename(norm).lower() in GENERIC_SUBDIRS and os.path.basename(parent_p).lower() not in COMMON_PARENTS) else norm
        norm_final = os.path.normcase(os.path.normpath(final_root))
        if len(norm_final) > 3 and os.path.splitdrive(norm_final)[1].strip(os.sep):
            apps_dict[norm_final] = InstalledAppInfo(
                name=str(dname).strip(), install_root=final_root,
                publisher=str(_val("Publisher") or "").strip(),
                version=str(_val("DisplayVersion") or "").strip(), source="registry",
            )

    @classmethod
    def match_app_by_path(cls, dir_path: str) -> Optional[Tuple[InstalledAppInfo, bool]]:
        apps = cls.get_installed_apps()
        norm_target = os.path.normcase(os.path.normpath(dir_path))
        if norm_target in apps:
            return apps[norm_target], True
        if cls._cached_roots_sorted is None:
            cls._cached_roots_sorted = sorted(apps.items(), key=lambda x: len(x[0]), reverse=True)
        for app_root_norm, info in cls._cached_roots_sorted:
            if norm_target.startswith(app_root_norm + os.sep):
                return info, False
        return None
