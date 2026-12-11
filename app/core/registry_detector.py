"""
app/core/registry_detector.py
Windows 注册表已安装软件拓扑索引与前缀匹配引擎
通过毫秒级解析 HKLM/HKCU 注册表，构建权威软件根目录索引树，
从源头终结多层嵌套应用 (如 EdgeWebView) 内部碎片文件泄露问题。
"""
import os
import sys
import json
from pathlib import Path
from dataclasses import dataclass
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Set, Any, Union
from app.utils.logger import app_logger


CUSTOM_APPS_PERSIST_FILE = Path.home() / ".disk_space_analyzer" / "custom_apps.json"
SCANNED_COLLECTIVES_PERSIST_FILE = Path.home() / ".disk_space_analyzer" / "scanned_collectives.json"

_TOPOLOGY_EXCLUDED_DIR_NAMES = {
    "node_modules", "__pycache__", ".venv", "venv", ".git", ".svn", ".hg",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "cache", "caches",
    "temp", "tmp", "logs", "log", "dist", "build", "target", "out",
    "obj", "bin", "debug", "release", "$recycle.bin", "system volume information",
}


def load_scanned_collective_entries(persist_file: Optional[Path] = None) -> List[Dict[str, str]]:
    """读取扫描自动下沉的应用/合集拓扑记录"""
    target_file = persist_file or SCANNED_COLLECTIVES_PERSIST_FILE
    try:
        if target_file.exists():
            with open(target_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    entries: List[Dict[str, str]] = []
                    seen: Set[str] = set()
                    for item in data:
                        if not isinstance(item, dict):
                            continue
                        p = os.path.normpath(str(item.get("path", "")).strip())
                        if not p or p == ".":
                            continue
                        low = os.path.normcase(p)
                        if low in seen:
                            continue
                        seen.add(low)
                        entries.append({
                            "path": p,
                            "name": str(item.get("name", "")).strip() or os.path.basename(p),
                            "publisher": str(item.get("publisher", "")).strip() or "AI 扫描自动下沉",
                            "version": str(item.get("version", "")).strip(),
                            "category": str(item.get("category", "")).strip(),
                        })
                    return entries
    except Exception as e:
        app_logger.debug("读取扫描下沉合集持久化文件失败: %s", e)
    return []


def save_scanned_collective_entries(entries: List[Dict[str, str]], persist_file: Optional[Path] = None) -> bool:
    """持久化扫描自动下沉的应用/合集拓扑记录"""
    target_file = persist_file or SCANNED_COLLECTIVES_PERSIST_FILE
    try:
        target_file.parent.mkdir(parents=True, exist_ok=True)
        unique_entries: List[Dict[str, str]] = []
        seen: Set[str] = set()
        for item in entries:
            if not isinstance(item, dict):
                continue
            p = os.path.normpath(str(item.get("path", "")).strip())
            if not p or p == ".":
                continue
            low = os.path.normcase(p)
            if low in seen:
                continue
            seen.add(low)
            unique_entries.append({
                "path": p,
                "name": str(item.get("name", "")).strip() or os.path.basename(p),
                "publisher": str(item.get("publisher", "")).strip() or "AI 扫描自动下沉",
                "version": str(item.get("version", "")).strip(),
                "category": str(item.get("category", "")).strip(),
            })
        with open(target_file, "w", encoding="utf-8") as f:
            json.dump(unique_entries, f, indent=2, ensure_ascii=False)
        return True
    except Exception as e:
        app_logger.error("保存扫描下沉合集持久化文件失败: %s", e)
        return False


def load_standalone_custom_apps() -> List[str]:
    """从独立持久化文件中加载自定义应用目录路径列表 (双保险保障)"""
    entries = load_standalone_custom_app_entries()
    return [e["path"] for e in entries if e.get("path")]


def load_standalone_custom_app_entries() -> List[Dict[str, str]]:
    """从独立持久化文件中加载自定义应用完整元数据列表 (含路径与自定义外显名称)"""
    try:
        if CUSTOM_APPS_PERSIST_FILE.exists():
            with open(CUSTOM_APPS_PERSIST_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    entries: List[Dict[str, str]] = []
                    seen: Set[str] = set()
                    for item in data:
                        if isinstance(item, dict):
                            p = os.path.normpath(str(item.get("path", "")).strip())
                            n = str(item.get("name", "")).strip() or os.path.basename(p)
                        else:
                            p = os.path.normpath(str(item).strip())
                            n = os.path.basename(p)
                        if p and p != ".":
                            low = os.path.normcase(p)
                            if low not in seen:
                                seen.add(low)
                                entries.append({"path": p, "name": n})
                    return entries
    except Exception as e:
        app_logger.debug("读取独立自定义应用持久化文件失败: %s", e)
    return []


def save_standalone_custom_apps(custom_items: List[Any]) -> bool:
    """原子保存自定义应用至独立专属持久化文件 (支持路径字符串或包含 name 的字典)"""
    try:
        CUSTOM_APPS_PERSIST_FILE.parent.mkdir(parents=True, exist_ok=True)
        unique_entries = []
        seen = set()
        for item in custom_items:
            if isinstance(item, dict):
                p = os.path.normpath(str(item.get("path", "")).strip())
                n = str(item.get("name", "")).strip() or os.path.basename(p)
            else:
                p = os.path.normpath(str(item).strip())
                n = os.path.basename(p)
            if p and p != ".":
                low = os.path.normcase(p)
                if low not in seen:
                    seen.add(low)
                    unique_entries.append({"path": p, "name": n})
        with open(CUSTOM_APPS_PERSIST_FILE, "w", encoding="utf-8") as f:
            json.dump(unique_entries, f, indent=4, ensure_ascii=False)
        return True
    except Exception as e:
        app_logger.error("保存独立自定义应用持久化文件失败: %s", e)
        return False

GENERIC_SUBDIRS = {
    "application", "app", "bin", "core", "programs",
    "x64", "x86", "win64", "win32", "release", "client"
}

COMMON_PARENTS = {
    "program files", "program files (x86)", "appdata", "local",
    "roaming", "microsoft", "programs", "windows", "common files",
    "system32", "syswow64", "users"
}

WINDOWS_INBOX_COMPONENTS = [
    {
        "name": "WindowsPowerShell (x86)",
        "paths": [r"C:\Program Files (x86)\WindowsPowerShell"],
        "publisher": "Microsoft Corporation"
    },
    {
        "name": "WindowsPowerShell",
        "paths": [r"C:\Program Files\WindowsPowerShell"],
        "publisher": "Microsoft Corporation"
    },
    {
        "name": "Windows Defender",
        "paths": [r"C:\Program Files\Windows Defender", r"C:\Program Files (x86)\Windows Defender"],
        "publisher": "Microsoft Corporation"
    },
    {
        "name": "Windows Media Player",
        "paths": [r"C:\Program Files\Windows Media Player", r"C:\Program Files (x86)\Windows Media Player"],
        "publisher": "Microsoft Corporation"
    },
    {
        "name": "Windows Mail",
        "paths": [r"C:\Program Files\Windows Mail"],
        "publisher": "Microsoft Corporation"
    },
    {
        "name": ".NET Runtime",
        "paths": [r"C:\Program Files\dotnet"],
        "publisher": "Microsoft Corporation"
    }
]


@dataclass
class InstalledAppInfo:
    """已安装软件元数据"""
    name: str
    install_root: str
    publisher: str = ""
    version: str = ""
    source: str = "registry"  # registry | custom | ai_catalog
    icon_path: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {
            "name": self.name,
            "install_root": self.install_root,
            "publisher": self.publisher,
            "version": self.version,
            "source": self.source,
            "icon_path": self.icon_path
        }


class RegistryAppDetector:
    """Windows 注册表与自定义软件库检测引擎"""

    _cached_apps: Optional[Dict[str, InstalledAppInfo]] = None
    _cached_roots_sorted: Optional[List[Tuple[str, InstalledAppInfo]]] = None
    _custom_dirs: Dict[str, str] = {}
    _custom_names: Dict[str, str] = {}

    @classmethod
    def set_custom_apps(cls, custom_dirs: List[Any]):
        """设置用户手动添加的独立应用目录并双保险持久化 (支持字典或路径字符串)"""
        cls._custom_dirs = {}
        cls._custom_names = {}
        entries_to_save = []
        for item in custom_dirs:
            if isinstance(item, dict):
                p = os.path.normpath(str(item.get("path", "")).strip())
                n = str(item.get("name", "")).strip() or os.path.basename(p)
            else:
                p = os.path.normpath(str(item).strip())
                n = os.path.basename(p)
            if p and p != ".":
                low = os.path.normcase(p)
                cls._custom_dirs[low] = p
                cls._custom_names[low] = n
                entries_to_save.append({"path": p, "name": n})

        # 独立持久化双保险
        save_standalone_custom_apps(entries_to_save)
        # 重置缓存以重新合并
        cls._cached_apps = None
        cls._cached_roots_sorted = None

    @classmethod
    def get_installed_apps(cls, force_reload: bool = False) -> Dict[str, InstalledAppInfo]:
        """
        获取全部已知已安装应用映射字典：
        Key: 标准化小写路径 (normcase)
        Value: InstalledAppInfo
        """
        if cls._cached_apps is not None and not force_reload:
            return cls._cached_apps
        cls._cached_roots_sorted = None

        apps: Dict[str, InstalledAppInfo] = {}

        if sys.platform == "win32":
            try:
                import winreg
                keys = [
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")
                ]

                for root, subkey in keys:
                    try:
                        with winreg.OpenKey(root, subkey) as k:
                            num_subkeys = winreg.QueryInfoKey(k)[0]
                            for i in range(num_subkeys):
                                try:
                                    sub_name = winreg.EnumKey(k, i)
                                    with winreg.OpenKey(k, sub_name) as ak:
                                        cls._extract_app_from_reg_key(winreg, ak, apps)
                                except Exception:
                                    pass
                    except Exception as e:
                        app_logger.debug("读取注册表项失败 %s: %s", subkey, e)

            except ImportError:
                pass

        # 注入 Windows 原生系统预置组件库
        for comp in WINDOWS_INBOX_COMPONENTS:
            for p_str in comp["paths"]:
                if os.path.exists(p_str):
                    norm_k = os.path.normcase(os.path.normpath(p_str))
                    if norm_k not in apps:
                        apps[norm_k] = InstalledAppInfo(
                            name=comp["name"],
                            install_root=os.path.normpath(p_str),
                            publisher=comp["publisher"],
                            source="system_builtin"
                        )

        # 合并用户自定义独立软件目录 (双保险读取: app_config + 独立持久化文件 custom_apps.json)
        all_custom_entries: Dict[str, Tuple[str, str]] = {}
        try:
            from app.config import app_config
            cfg_dirs = app_config.get("custom_app_dirs", default=[])
            if isinstance(cfg_dirs, list):
                for item in cfg_dirs:
                    if isinstance(item, dict):
                        p = os.path.normpath(str(item.get("path", "")).strip())
                        n = str(item.get("name", "")).strip() or os.path.basename(p)
                    else:
                        p = os.path.normpath(str(item).strip())
                        n = os.path.basename(p)
                    if p and p != ".":
                        all_custom_entries[os.path.normcase(p)] = (p, n)
        except Exception:
            pass

        standalone_entries = load_standalone_custom_app_entries()
        for e in standalone_entries:
            p = e["path"]
            n = e["name"]
            if p and p != ".":
                all_custom_entries[os.path.normcase(p)] = (p, n)

        cls._custom_dirs = {}
        cls._custom_names = {}
        for low_p, (orig_p, name) in all_custom_entries.items():
            cls._custom_dirs[low_p] = orig_p
            cls._custom_names[low_p] = name
            apps[low_p] = InstalledAppInfo(
                name=name,
                install_root=orig_p,
                publisher="用户自定义沉淀",
                source="custom"
            )

        # 合并扫描自动下沉的 AI/本地合集拓扑记录（不覆盖注册表/系统内置/用户自定义权威项）
        scanned_entries = load_scanned_collective_entries()
        for entry in scanned_entries:
            orig_p = entry["path"]
            low_p = os.path.normcase(orig_p)
            if low_p not in apps:
                apps[low_p] = InstalledAppInfo(
                    name=entry["name"],
                    install_root=orig_p,
                    publisher=entry.get("publisher") or "AI 扫描自动下沉",
                    version=entry.get("version") or "",
                    source="ai_scanned"
                )

        cls._cached_apps = apps
        app_logger.info("已加载已安装软件拓扑索引: 共 %d 款软件", len(apps))
        return apps

    @classmethod
    def register_scanned_collectives(
        cls,
        collectives: List[Any],
        emit_event: bool = True,
        persist_file: Optional[Path] = None,
    ) -> int:
        """
        扫描完毕后自动将新发现的原子合集实时下沉到应用拓扑索引库：
        - 过滤临时/缓存目录（node_modules / __pycache__ / cache 等），避免污染拓扑；
        - 保留注册表/系统内置/用户自定义高优先级项不被覆盖；
        - 持久化并广播 event_bus.app_topology_updated 供「应用管理」看板实时刷新。
        """
        if not collectives:
            return 0

        import tempfile
        target_file = persist_file or SCANNED_COLLECTIVES_PERSIST_FILE
        is_default_store = (target_file == Path.home() / ".disk_space_analyzer" / "scanned_collectives.json")
        sys_temp_norm = os.path.normcase(os.path.normpath(tempfile.gettempdir()))

        # 获取已有权威应用索引（不丢失已有 registry / system_builtin / custom）
        existing_apps = cls.get_installed_apps(force_reload=False)
        existing_entries = load_scanned_collective_entries(persist_file=target_file)
        entry_map: Dict[str, Dict[str, str]] = {
            os.path.normcase(os.path.normpath(e["path"])): e for e in existing_entries
        }

        added_count = 0
        for item in collectives:
            if isinstance(item, dict):
                p = str(item.get("path") or "").strip()
                name = str(item.get("name") or "").strip()
                c_info = item.get("collective_info") or {}
                c_type = str(item.get("collective_type") or c_info.get("collective_type") or c_info.get("type") or "").strip()
                cat = str(item.get("category") or c_info.get("suggested_category") or "").strip()
                is_coll = bool(item.get("is_directory_collective") or item.get("is_collective"))
            else:
                p = str(getattr(item, "path", "") or "").strip()
                name = str(getattr(item, "name", "") or "").strip()
                c_info = getattr(item, "collective_info", None) or {}
                c_type = str(getattr(item, "collective_type", "") or c_info.get("collective_type") or c_info.get("type") or "").strip()
                cat = str(getattr(item, "category", "") or "").strip()
                is_coll = bool(getattr(item, "is_collective", False))

            if not is_coll or not p:
                continue

            norm_p = os.path.normpath(p)
            low_p = os.path.normcase(norm_p)
            base_low = os.path.basename(norm_p).lower()

            # 过滤盘符根与无效路径
            if len(low_p) <= 3 or not os.path.splitdrive(low_p)[1].strip(os.sep):
                continue
            # 过滤默认全局库下的测试/系统临时目录，防止单元测试污染用户真实拓扑
            if is_default_store and (
                low_p.startswith(sys_temp_norm + os.sep)
                or "pytest-of-" in low_p
            ):
                continue
            # 过滤纯缓存/构建产物/临时目录
            if (
                base_low in _TOPOLOGY_EXCLUDED_DIR_NAMES
                or bool(c_info.get("is_cache"))
                or "缓存" in cat
                or "缓存" in c_type
                or "垃圾" in cat
            ):
                continue

            # 若已在注册表、系统预置或用户自定义列表中，跳过（权威优先）
            prev_app = existing_apps.get(low_p)
            if prev_app and prev_app.source in ("registry", "system_builtin", "custom"):
                continue

            display_name = str(c_info.get("software_name") or c_info.get("app_name") or name or os.path.basename(norm_p)).strip()
            publisher_label = c_type or (cat.split("(")[0].strip() if cat else "AI 扫描自动下沉")
            new_entry = {
                "path": norm_p,
                "name": display_name,
                "publisher": f"AI下沉 · {publisher_label}" if publisher_label else "AI 扫描自动下沉",
                "version": str(c_info.get("version") or "").strip(),
                "category": cat,
            }

            if low_p not in entry_map:
                entry_map[low_p] = new_entry
                added_count += 1
            else:
                # 补全更丰富的名称/类型信息
                old = entry_map[low_p]
                if new_entry["publisher"] != old.get("publisher") or new_entry["name"] != old.get("name"):
                    entry_map[low_p] = new_entry

        if added_count > 0:
            save_scanned_collective_entries(list(entry_map.values()), persist_file=target_file)
            cls._cached_apps = None
            cls._cached_roots_sorted = None
            total_now = len(cls.get_installed_apps(force_reload=True))
            app_logger.info("已自动下沉 %d 个新扫描合集至应用拓扑库 (当前总收录 %d 款)", added_count, total_now)
            if emit_event:
                try:
                    from app.core.events import event_bus
                    event_bus.publish_app_topology_updated(added_count, total_now)
                except Exception:
                    pass
        return added_count

    @classmethod
    def remove_scanned_collective(cls, app_path: str, persist_file: Optional[Path] = None) -> bool:
        """从扫描下沉应用拓扑记录中移除指定路径"""
        target_file = persist_file or SCANNED_COLLECTIVES_PERSIST_FILE
        low_p = os.path.normcase(os.path.normpath(app_path))
        entries = load_scanned_collective_entries(persist_file=target_file)
        updated = [e for e in entries if os.path.normcase(os.path.normpath(e["path"])) != low_p]
        if len(updated) == len(entries):
            return False
        save_scanned_collective_entries(updated, persist_file=target_file)
        cls._cached_apps = None
        cls._cached_roots_sorted = None
        return True

    @classmethod
    def _extract_app_from_reg_key(cls, winreg, ak, apps_dict: Dict[str, InstalledAppInfo]):
        def _val(val_name: str):
            try:
                v, _ = winreg.QueryValueEx(ak, val_name)
                return v
            except Exception:
                return None

        dname = _val("DisplayName")
        if not dname or not str(dname).strip():
            return

        loc = _val("InstallLocation")
        icon = _val("DisplayIcon")
        uninst = _val("UninstallString")
        pub = _val("Publisher") or ""
        ver = _val("DisplayVersion") or ""

        app_dir = None
        if loc and os.path.isdir(str(loc)):
            app_dir = str(loc)
        elif icon:
            p = str(icon).split(",")[0].strip("\"' ")
            if os.path.isfile(p):
                app_dir = os.path.dirname(p)
        elif uninst:
            p = str(uninst).split(",")[0].strip("\"' ")
            if os.path.isfile(p):
                app_dir = os.path.dirname(p)

        if not app_dir:
            return

        norm = os.path.normpath(app_dir)
        base_sub = os.path.basename(norm).lower()
        parent_p = os.path.dirname(norm)
        parent_base = os.path.basename(parent_p).lower()

        # 智能收拢通用子目录：若处于 Application/bin 等通用子目录，且父目录不是公共大抽屉，收拢至父级作为软件根
        if base_sub in GENERIC_SUBDIRS and parent_base not in COMMON_PARENTS:
            final_root = parent_p
        else:
            final_root = norm

        norm_final = os.path.normcase(os.path.normpath(final_root))
        # 排除盘符根目录 (如 C:\) 或只有驱动器的非法路径
        if len(norm_final) > 3 and os.path.splitdrive(norm_final)[1].strip(os.sep):
            apps_dict[norm_final] = InstalledAppInfo(
                name=str(dname).strip(),
                install_root=final_root,
                publisher=str(pub).strip(),
                version=str(ver).strip(),
                source="registry"
            )

    @classmethod
    def match_app_by_path(cls, dir_path: str) -> Optional[Tuple[InstalledAppInfo, bool]]:
        """
        根据物理目录路径匹配已安装应用：
        返回: (InstalledAppInfo, is_exact_root)
        - is_exact_root=True: 当前目录恰好就是该软件的安装根目录 (应在此处直接封包剪枝)
        - is_exact_root=False: 当前目录属于该软件的子目录 (说明此前扫描漏入或直接扫描了子目录)
        - 若当前目录是该软件的祖先大抽屉 (例如 C:\\Program Files (x86)\\Microsoft 是 EdgeWebView 的父目录)，
          则返回 None，允许扫描栈继续深入到具体的软件根目录！
        """
        apps = cls.get_installed_apps()
        norm_target = os.path.normcase(os.path.normpath(dir_path))

        # 1. 精确匹配当前目录是否为软件根
        if norm_target in apps:
            return apps[norm_target], True

        # 2. 预排序最长前缀优先，加速前缀快速匹配
        if cls._cached_roots_sorted is None:
            cls._cached_roots_sorted = sorted(apps.items(), key=lambda x: len(x[0]), reverse=True)

        for app_root_norm, info in cls._cached_roots_sorted:
            if norm_target.startswith(app_root_norm + os.sep):
                return info, False

        return None
