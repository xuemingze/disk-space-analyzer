"""Windows 离线扫描兜底知识库与安全防误删引擎（三档定档、双向保护豁免、进程感知、闲置天数与目录指纹）。"""

from __future__ import annotations

import csv
import fnmatch
import io
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_CAT_TEMP = "系统运行与临时缓存 (System & Temp)"
_CAT_DEV = "代码项目与依赖 (Dev & Code)"
_CAT_SYS = "系统核心运行数据 (System Core)"

# (id, name, patterns, mode, tier, regenerable, apps, category, impact, exact_only)
_RAW_CACHE_RULES: List[Tuple[Any, ...]] = [
    ("jianying-cache", "剪映 / CapCut 缓存", ["%LOCALAPPDATA%/JianyingPro/User Data/Cache", "%LOCALAPPDATA%/CapCut/User Data/Cache"], "contents", "primary", True, ["JianyingPro.exe", "CapCut.exe"], _CAT_TEMP, "缩略图、音波与素材下载缓存，草稿工程不受影响，打开剪映时会自动重建", False),
    ("chrome-cache", "Chrome 浏览器缓存", ["%LOCALAPPDATA%/Google/Chrome/User Data/*/Cache", "%LOCALAPPDATA%/Google/Chrome/User Data/*/Code Cache"], "contents", "primary", True, ["chrome.exe"], _CAT_TEMP, "网页与脚本缓存，清理后自动重建，书签、密码与登录状态不受影响", False),
    ("edge-cache", "Edge 浏览器缓存", ["%LOCALAPPDATA%/Microsoft/Edge/User Data/*/Cache", "%LOCALAPPDATA%/Microsoft/Edge/User Data/*/Code Cache"], "contents", "primary", True, ["msedge.exe"], _CAT_TEMP, "网页与脚本缓存，清理后自动重建，书签、密码与登录状态不受影响", False),
    ("firefox-cache", "Firefox 浏览器缓存", ["%LOCALAPPDATA%/Mozilla/Firefox/Profiles/*/cache2"], "contents", "primary", True, ["firefox.exe"], _CAT_TEMP, "网页缓存，清理后自动重建，不影响收藏与账号数据", False),
    ("npm-cache", "npm 下载缓存", ["%LOCALAPPDATA%/npm-cache/_cacache", "%LOCALAPPDATA%/npm-cache", "%APPDATA%/npm-cache"], "whole", "primary", True, ["node.exe"], _CAT_DEV, "Node.js 包下载缓存，下次执行 npm install 时会自动重新拉取", False),
    ("npx-cache", "npx 临时包缓存", ["%LOCALAPPDATA%/npm-cache/_npx"], "whole", "primary", True, [], _CAT_DEV, "npx 临时下载的命令行工具，下次运行时会自动重新下载", False),
    ("yarn-cache", "Yarn 包缓存", ["%LOCALAPPDATA%/Yarn/Cache"], "whole", "primary", True, [], _CAT_DEV, "Yarn 包下载缓存，下次安装依赖会自动重新拉取", False),
    ("pnpm-store", "pnpm 全局依赖仓库", ["%LOCALAPPDATA%/pnpm/store"], "whole", "optional", True, [], _CAT_DEV, "多项目共享的硬链接依赖仓库，删除后各项目需重新执行 pnpm install", False),
    ("pip-cache", "pip 包缓存", ["%LOCALAPPDATA%/pip/Cache"], "whole", "primary", True, [], _CAT_DEV, "Python pip 下载缓存，下次安装包时会自动重新下载", False),
    ("uv-cache", "uv 包缓存", ["%LOCALAPPDATA%/uv/cache"], "whole", "primary", True, [], _CAT_DEV, "Python uv 包缓存，删除不影响已有虚拟环境，下次安装会重新下载", False),
    ("gradle-cache", "Gradle 构建缓存", ["~/.gradle/caches"], "whole", "primary", True, ["java.exe"], _CAT_DEV, "Gradle 依赖与构建缓存，下次编译会重新拉取依赖（首次略慢）", False),
    ("maven-repo", "Maven 本地依赖仓库", ["~/.m2/repository"], "whole", "optional", True, ["java.exe"], _CAT_DEV, "Maven 本地依赖仓库，虽可重新下载但体积较大、下次构建耗时较长", False),
    ("cargo-cache", "Cargo 下载缓存", ["~/.cargo/registry/cache"], "whole", "primary", True, ["cargo.exe"], _CAT_DEV, "Rust Cargo 包下载缓存，下次编译会自动重新拉取", False),
    ("go-build-cache", "Go 编译缓存", ["%LOCALAPPDATA%/go-build"], "whole", "primary", True, ["go.exe"], _CAT_DEV, "Go 增量编译缓存，清理后下次构建会自动重建", False),
    ("vscode-cache", "VS Code 编辑器缓存", ["%APPDATA%/Code/Cache", "%APPDATA%/Code/CachedData", "%APPDATA%/Code/CachedExtensionVSIXs"], "contents", "primary", True, ["Code.exe"], _CAT_TEMP, "编辑器运行缓存，插件与个人设置完全不受影响", False),
    ("cursor-cache", "Cursor 编辑器缓存", ["%APPDATA%/Cursor/Cache", "%APPDATA%/Cursor/CachedData"], "contents", "primary", True, ["Cursor.exe"], _CAT_TEMP, "Cursor 编辑器运行缓存，设置与插件不受影响", False),
    ("jetbrains-cache", "JetBrains IDE 索引缓存", ["%LOCALAPPDATA%/JetBrains/*/caches"], "whole", "primary", True, ["idea64.exe", "pycharm64.exe", "webstorm64.exe", "clion64.exe"], _CAT_TEMP, "IDE 代码索引缓存，下次打开工程时会自动重新建立索引", False),
    ("playwright-browsers", "Playwright 浏览器内核", ["%LOCALAPPDATA%/ms-playwright"], "whole", "optional", True, [], _CAT_DEV, "自动化测试使用的无头浏览器内核（体积较大），需要时可重新下载", False),
    ("puppeteer-browsers", "Puppeteer 浏览器内核", ["~/.cache/puppeteer"], "whole", "optional", True, [], _CAT_DEV, "自动化脚本使用的 Chromium 内核，清理后按需重新下载", False),
    ("user-temp", "用户临时文件 (Temp)", ["%TEMP%", "%LOCALAPPDATA%/Temp"], "contents", "primary", True, [], _CAT_TEMP, "程序运行遗留的临时文件，正在使用中的文件会自动跳过", True),
    ("crash-dumps", "程序崩溃转储 (CrashDumps)", ["%LOCALAPPDATA%/CrashDumps"], "contents", "primary", True, [], _CAT_TEMP, "程序异常崩溃留下的诊断转储文件，删除不影响日常使用", False),
    ("docker-wsl-data", "Docker / WSL 容器数据", ["%LOCALAPPDATA%/Docker/wsl"], "whole", "keep", False, ["Docker Desktop.exe"], _CAT_SYS, "包含容器镜像与数据卷，严禁直接删除文件，请在 Docker 内自行 prune", False),
]

WINDOWS_OFFLINE_CACHE_RULES: List[Dict[str, Any]] = [
    {
        "id": r[0], "name": r[1], "patterns": r[2], "mode": r[3], "tier": r[4],
        "regenerable": r[5], "apps": r[6], "category": r[7], "impact": r[8], "exact_only": r[9],
    }
    for r in _RAW_CACHE_RULES
]

PROTECTED_USER_AND_CREDENTIAL_PATTERNS: List[str] = [
    "~/.ssh", "~/.gnupg", "~/.claude", "~/.codex", "~/.ollama",
    "~/.cache/whisper", "~/.cache/huggingface", "~/.cache/torch", "~/OneDrive",
    "%LOCALAPPDATA%/JianyingPro/User Data/Projects",
    "%LOCALAPPDATA%/CapCut/User Data/Projects",
    "%LOCALAPPDATA%/Google/Chrome/User Data/Default/Login Data",
    "%LOCALAPPDATA%/Microsoft/Edge/User Data/Default/Login Data",
    "%LOCALAPPDATA%/Docker/wsl",
    "%ProgramData%", "%ProgramFiles%", "%ProgramFiles(x86)%",
]

PROTECT_EXEMPT_PATTERNS: List[str] = [
    "%LOCALAPPDATA%/Microsoft/Edge/User Data/*/Cache",
    "%LOCALAPPDATA%/Microsoft/Edge/User Data/*/Code Cache",
    "%LOCALAPPDATA%/Temp", "%TEMP%", "%SystemRoot%/Temp",
]


def _expand_win_path(raw: str) -> Path:
    return Path(os.path.normpath(os.path.expandvars(os.path.expanduser(raw))))


def _norm_parts(p: Path) -> Tuple[str, ...]:
    return tuple(os.path.normcase(part) for part in p.parts)


_COMPILED_EXEMPT_PARTS = [_norm_parts(_expand_win_path(r)) for r in PROTECT_EXEMPT_PATTERNS]
_COMPILED_PROTECTED_PARTS = [_norm_parts(_expand_win_path(r)) for r in PROTECTED_USER_AND_CREDENTIAL_PATTERNS]
_COMPILED_SYS_PREFIXES = (
    r"c:\windows", r"c:\programdata\microsoft\windows", r"c:\program files\common files",
    r"c:\recovery", r"c:\system volume information", r"c:\boot", r"c:\bootmgr",
)

_COMPILED_CACHE_RULES: List[Tuple[Dict[str, Any], bool, List[Tuple[Tuple[str, ...], str]]]] = []
for _rule in WINDOWS_OFFLINE_CACHE_RULES:
    _allow_desc = not bool(_rule.get("exact_only", False))
    _pats: List[Tuple[Tuple[str, ...], str]] = []
    for _raw in _rule["patterns"]:
        _tail = _raw
        for _pf in ("%LOCALAPPDATA%/", "%APPDATA%/", "%TEMP%/", "~/"):
            if _tail.startswith(_pf):
                _tail = _tail[len(_pf):]
                break
        _tn = os.path.normcase(os.path.normpath(_tail))
        _needle = (os.sep + _tn) if ("*" not in _tn and os.sep in _tn) else ""
        _pats.append((_norm_parts(_expand_win_path(_raw)), _needle))
    _COMPILED_CACHE_RULES.append((_rule, _allow_desc, _pats))


def _match_norm_parts(target_parts: Tuple[str, ...], pat_parts: Tuple[str, ...], allow_desc: bool = True) -> bool:
    if len(target_parts) < len(pat_parts) or (not allow_desc and len(target_parts) != len(pat_parts)):
        return False
    for tp, pp in zip(target_parts, pat_parts):
        if "*" in pp or "?" in pp or "[" in pp:
            if not fnmatch.fnmatchcase(tp, pp):
                return False
        elif tp != pp:
            return False
    return True


def is_protected_user_or_system_path(file_path: str, extra_protected: Optional[List[str]] = None) -> bool:
    """双向防误删保护检查（预编译零分配热路径，支持宽保护 + 精准缓存豁免）。"""
    if not file_path:
        return False
    norm_str = os.path.normpath(file_path)
    t_low = os.path.normcase(norm_str)
    t_parts = _norm_parts(Path(norm_str))

    for raw in (extra_protected or ()):
        if raw:
            p_parts = _norm_parts(_expand_win_path(str(raw)))
            if _match_norm_parts(t_parts, p_parts) or _match_norm_parts(p_parts, t_parts):
                return True

    exempt = any(_match_norm_parts(t_parts, ep) for ep in _COMPILED_EXEMPT_PARTS)
    for p_parts in _COMPILED_PROTECTED_PARTS:
        if _match_norm_parts(p_parts, t_parts) or (_match_norm_parts(t_parts, p_parts) and not exempt):
            return True
    if exempt:
        return False
    return any(t_low == sp or t_low.startswith(sp + os.sep) for sp in _COMPILED_SYS_PREFIXES)


_PROC_CACHE_LOCK = threading.Lock()
_PROC_CACHE_TS = 0.0
_PROC_CACHE_SET: Set[str] = set()


def get_running_processes(force_refresh: bool = False) -> Set[str]:
    """返回当前活跃进程名集合（小写，含带/不带 .exe，30s TTL 缓存）。"""
    global _PROC_CACHE_TS, _PROC_CACHE_SET
    now = time.time()
    with _PROC_CACHE_LOCK:
        if not force_refresh and _PROC_CACHE_SET and (now - _PROC_CACHE_TS) < 30.0:
            return set(_PROC_CACHE_SET)

    names: Set[str] = set()
    if sys.platform == "win32":
        try:
            proc = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=False, timeout=10, creationflags=_NO_WINDOW)
            raw_out = proc.stdout or b""
            try:
                decoded = raw_out.decode("utf-8")
            except UnicodeDecodeError:
                decoded = raw_out.decode("gbk", errors="replace")
            for row in csv.reader(io.StringIO(decoded)):
                if row and row[0]:
                    exe = row[0].strip().lower()
                    names.add(exe)
                    if exe.endswith(".exe"):
                        names.add(exe[:-4])
        except Exception:
            pass

    with _PROC_CACHE_LOCK:
        _PROC_CACHE_TS, _PROC_CACHE_SET = now, names
    return set(names)


def get_last_used_timestamp(path: str, fallback_mtime: float = 0.0) -> float:
    """快速估算文件/目录最近使用时间戳（目录仅浅扫首层最多 500 项）。"""
    try:
        st = os.stat(path)
        mt, at = float(st.st_mtime or 0.0), float(st.st_atime or 0.0)
        if os.path.isdir(path):
            latest = mt
            try:
                with os.scandir(path) as it:
                    for idx, child in enumerate(it):
                        if idx >= 500:
                            break
                        try:
                            latest = max(latest, float(child.stat(follow_symlinks=False).st_mtime or 0.0))
                        except OSError:
                            pass
            except OSError:
                pass
            return latest or fallback_mtime
        return max(mt, at) or fallback_mtime
    except OSError:
        return float(fallback_mtime or 0.0)


def calc_days_since_used(last_used_ts: float, now: Optional[float] = None) -> Optional[int]:
    if not last_used_ts or last_used_ts <= 0:
        return None
    return int(max(0.0, (now if now is not None else time.time()) - float(last_used_ts)) // 86400)


def compute_tree_fingerprint(path: str, time_limit: float = 15.0) -> Optional[List[float]]:
    """计算目录/文件内容指纹 [最晚修改时间, 条目总数]，权限异常或超时返回 None。"""
    deadline = time.time() + max(1.0, float(time_limit))
    try:
        st = os.lstat(path)
    except OSError:
        return None
    latest = float(st.st_mtime)
    if not os.path.isdir(path) or os.path.islink(path):
        return [latest, 1]

    count, stack = 0, [path]
    while stack:
        if time.time() > deadline:
            return None
        try:
            with os.scandir(stack.pop()) as it:
                for entry in it:
                    est = entry.stat(follow_symlinks=False)
                    count += 1
                    if est.st_mtime > latest:
                        latest = float(est.st_mtime)
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
        except OSError:
            return None
    return [latest, count]


def same_tree_fingerprint(fp_a: Any, fp_b: Any) -> bool:
    return (
        isinstance(fp_a, (list, tuple)) and isinstance(fp_b, (list, tuple))
        and len(fp_a) == len(fp_b) == 2
        and int(fp_a[1]) == int(fp_b[1])
        and abs(float(fp_a[0]) - float(fp_b[0])) < 1e-6
    )


def match_offline_cache_rule(file_path: str) -> Optional[Dict[str, Any]]:
    """检查路径是否命中 Windows 离线缓存规则知识库（预编译高速匹配）。"""
    if not file_path:
        return None
    norm_str = os.path.normpath(file_path)
    low_str = os.path.normcase(norm_str)
    t_parts = _norm_parts(Path(norm_str))
    for rule, allow_desc, compiled_pats in _COMPILED_CACHE_RULES:
        for p_parts, needle in compiled_pats:
            if _match_norm_parts(t_parts, p_parts, allow_desc):
                return rule
            if needle and (low_str.endswith(needle) or (allow_desc and (needle + os.sep) in low_str)):
                return rule
    return None


def _is_vcs_repo_dir(path: str) -> bool:
    try:
        p = Path(path)
        return p.name.lower() in {".git", ".svn", ".hg"} or (
            p.is_dir() and any((p / m).exists() for m in (".git", ".svn", ".hg"))
        )
    except OSError:
        return False


def _verdict(
    tier: str, title: str, reason: str, category: str, risk: str, rule_id: str,
    days_idle: Optional[int], is_rec: bool = False, regen: bool = False,
    running_apps: Optional[List[str]] = None, protected: bool = False,
) -> Dict[str, Any]:
    return {
        "tier": tier, "title": title, "reason": reason, "category": category,
        "risk_level": risk, "is_recommended": is_rec, "regenerable": regen,
        "running_apps": running_apps or [], "days_since_used": days_idle,
        "protected": protected, "rule_id": rule_id,
    }


def evaluate_offline_governance(
    file_path: str, name: str = "", size: int = 0, mtime: float = 0.0,
    is_collective: bool = False, collective_info: Optional[Dict[str, Any]] = None,
    running_procs: Optional[Set[str]] = None, now: Optional[float] = None,
) -> Dict[str, Any]:
    """离线三档治理评估（primary 首要清理 / optional 需你决定 / keep 严格保留）。"""
    c_info = collective_info or {}
    disp = name or os.path.basename(os.path.normpath(file_path))
    days = calc_days_since_used(get_last_used_timestamp(file_path, fallback_mtime=mtime), now=now)
    rule = match_offline_cache_rule(file_path)

    if is_protected_user_or_system_path(file_path):
        return _verdict(
            "keep", rule["name"] if rule else disp,
            rule["impact"] if rule else "属于系统核心或高敏个人保护目录（凭据/AI模型/工程草稿），永久禁止自动清理",
            rule["category"] if rule else _CAT_SYS, "高风险",
            rule["id"] if rule else "protected", days, protected=True,
        )

    if is_collective and _is_vcs_repo_dir(file_path):
        idle_note = f"（已闲置 {days} 天）" if (days is not None and days >= 30) else ""
        return _verdict("keep", disp, f"版本库/代码工程仓库，删除会丢失提交历史{idle_note}", _CAT_DEV, "高风险", "vcs-repo-keep", days)

    if rule:
        tier = rule["tier"]
        procs = running_procs if running_procs is not None else get_running_processes()
        active = [a for a in rule.get("apps", []) if a.lower() in procs or a.lower().removesuffix(".exe") in procs]
        reason = rule["impact"] + (f"（⚠️ 检测到 {', '.join(active)} 正在运行，建议先退出再清理）" if active else "")
        risk = "低风险" if tier == "primary" else ("中风险" if tier == "optional" else "高风险")
        return _verdict(tier, rule["name"], reason, rule["category"], risk, rule["id"], days, tier == "primary", bool(rule.get("regenerable", True)), active)

    if is_collective and c_info.get("is_cache") is True:
        tier = "primary" if c_info.get("risk_level") == "低风险" else "optional"
        reason = (c_info.get("reason") or "检测为可重建的应用或开发依赖缓存目录") + (f"（已闲置 {days} 天）" if days is not None and days >= 30 else "")
        return _verdict(tier, c_info.get("software_name") or disp, reason, c_info.get("suggested_category") or _CAT_TEMP, "低风险" if tier == "primary" else "中风险", "detected-cache-collective", days, tier == "primary", True)

    if is_collective:
        if days is not None and days < 30:
            return _verdict("keep", disp, f"近期活跃实体合集（{days} 天前使用过），建议保留", c_info.get("suggested_category") or "软件安装与程序 (Apps & Installers)", "中风险", "active-collective-keep", days)
        idle_txt = f"已闲置 {days} 天，" if days is not None else ""
        return _verdict("optional", disp, f"独立实体合集（{idle_txt}请确认不再需要后再归档或清理）", c_info.get("suggested_category") or "其他与通用文件 (Misc & General)", "中风险", "user-collective-optional", days)

    idle_txt = f"已闲置 {days} 天，" if (days is not None and days >= 30) else ""
    return _verdict("optional", disp, f"用户文件（{idle_txt}请确认不再需要后再清理或归档）", "其他与通用文件 (Misc & General)", "中风险", "user-file-optional", days)
