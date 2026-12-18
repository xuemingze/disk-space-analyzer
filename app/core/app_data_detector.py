"""
应用数据双轨探测引擎（借鉴 Viap「应用本体 vs 应用数据」精准分流机制）：
按功能分组枚举高占用应用数据与 AI 工具数据目录，并支持检测是否已通过 NTFS Junction 迁移。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.junction_migrator import dir_size_fast, is_junction_path, resolve_junction_target
from app.core.software_catalog import match_software_catalog


def _home_sub(*parts: str) -> str:
    return os.path.normpath(os.path.join(str(Path.home()), *parts))


def _env_sub(var_name: str, *parts: str) -> str:
    base = os.environ.get(var_name, "")
    return os.path.normpath(os.path.join(base, *parts)) if base else ""


def _detect_wechat_data_dirs() -> List[str]:
    candidates: List[str] = []
    docs = _home_sub("Documents")
    for sub in ("WeChat Files", "xwechat_files"):
        p = os.path.join(docs, sub)
        if os.path.lexists(p):
            candidates.append(p)
    if sys.platform == "win32":
        try:
            import winreg
            for key_p in (r"Software\Tencent\WeChat", r"Software\Tencent\bugReport\WechatWindows"):
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_p) as k:
                        val, _ = winreg.QueryValueEx(k, "FileSavePath")
                        if val and str(val).strip() and str(val).strip() != "MyDocument:":
                            p = os.path.normpath(str(val).strip())
                            for sub in ("WeChat Files", "xwechat_files"):
                                sp = os.path.join(p, sub)
                                if os.path.lexists(sp) and sp not in candidates:
                                    candidates.append(sp)
                            if os.path.lexists(p) and p not in candidates:
                                candidates.append(p)
                except Exception:
                    pass
        except ImportError:
            pass
    return candidates


def _get_builtin_app_data_specs() -> List[Dict[str, Any]]:
    local_app = _env_sub("LOCALAPPDATA") or _home_sub("AppData", "Local")
    roaming_app = _env_sub("APPDATA") or _home_sub("AppData", "Roaming")
    docs = _home_sub("Documents")

    specs: List[Dict[str, Any]] = [
        # 社交软件
        {"group": "社交软件", "name": "微信", "paths": _detect_wechat_data_dirs()},
        {"group": "社交软件", "name": "QQ", "paths": [os.path.join(docs, "Tencent Files"), os.path.join(roaming_app, "Tencent", "QQ")]},
        {"group": "社交软件", "name": "钉钉", "paths": [os.path.join(roaming_app, "DingTalk"), os.path.join(local_app, "DingTalk")]},
        {"group": "社交软件", "name": "飞书", "paths": [os.path.join(roaming_app, "Feishu"), os.path.join(local_app, "Feishu"), os.path.join(roaming_app, "LarkShell")]},
        {"group": "社交软件", "name": "企业微信", "paths": [os.path.join(docs, "WXWork"), os.path.join(roaming_app, "Tencent", "WXWork")]},
        # AI 工具
        {"group": "AI 工具", "name": "Codex 数据", "paths": [_home_sub(".codex")]},
        {"group": "AI 工具", "name": "Gemini CLI 数据", "paths": [_home_sub(".gemini")]},
        {"group": "AI 工具", "name": "Claude 数据", "paths": [_home_sub(".claude")]},
        {"group": "AI 工具", "name": "WorkBuddy 数据", "paths": [_home_sub(".workbuddy")]},
        {"group": "AI 工具", "name": "Cursor 数据", "paths": [_home_sub(".cursor"), os.path.join(roaming_app, "Cursor")]},
        {"group": "AI 工具", "name": "OpenAI / ChatGPT", "paths": [os.path.join(local_app, "OpenAI")]},
        {"group": "AI 工具", "name": "ModelScope Hub", "paths": [_home_sub(".cache", "modelscope", "hub")]},
        {"group": "AI 工具", "name": "HuggingFace 缓存", "paths": [_home_sub(".cache", "huggingface")]},
        {"group": "AI 工具", "name": "Ollama 模型", "paths": [_home_sub(".ollama")]},
        # 浏览器与缓存
        {"group": "浏览器与缓存", "name": "Chrome 用户数据", "paths": [os.path.join(local_app, "Google", "Chrome", "User Data")]},
        {"group": "浏览器与缓存", "name": "Edge 用户数据", "paths": [os.path.join(local_app, "Microsoft", "Edge", "User Data")]},
        # 开发环境
        {"group": "开发环境", "name": "uv 缓存", "paths": [os.path.join(local_app, "uv", "cache")]},
        {"group": "开发环境", "name": "pip 缓存", "paths": [os.path.join(local_app, "pip", "Cache")]},
        {"group": "开发环境", "name": "npm 缓存", "paths": [os.path.join(roaming_app, "npm-cache"), os.path.join(local_app, "npm-cache")]},
        {"group": "开发环境", "name": "pnpm 存储", "paths": [os.path.join(local_app, "pnpm-store"), os.path.join(local_app, "pnpm")]},
        {"group": "开发环境", "name": "Cargo 缓存", "paths": [_home_sub(".cargo")]},
        {"group": "开发环境", "name": "Gradle 缓存", "paths": [_home_sub(".gradle")]},
        {"group": "开发环境", "name": "NuGet 缓存", "paths": [_home_sub(".nuget")]},
        # 创意设计
        {"group": "创意设计", "name": "剪映草稿与缓存", "paths": [os.path.join(local_app, "JianyingPro")]},
        {"group": "创意设计", "name": "Figma 数据", "paths": [os.path.join(roaming_app, "Figma")]},
        {"group": "创意设计", "name": "Adobe 缓存", "paths": [os.path.join(roaming_app, "Adobe", "Common")]},
        # 用户系统目录
        {"group": "用户系统目录", "name": "视频", "paths": [_home_sub("Videos")], "is_system_user_dir": True},
        {"group": "用户系统目录", "name": "下载", "paths": [_home_sub("Downloads")], "is_system_user_dir": True},
        {"group": "用户系统目录", "name": "文档", "paths": [docs], "is_system_user_dir": True},
    ]
    return specs


def scan_app_data_entries(
    custom_data_dirs: Optional[List[str]] = None,
    compute_size: bool = False,
    extra_specs: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    枚举可迁移的应用数据目录（已自动检测是否已被 NTFS Junction 迁移）。
    支持结合 AI/平台词库自动发现用户主目录下未在静态规则内的工具隐藏目录。
    """
    specs = extra_specs if extra_specs is not None else _get_builtin_app_data_specs()
    items: List[Dict[str, Any]] = []
    seen_paths = set()

    for spec in specs:
        grp = spec["group"]
        name = spec["name"]
        is_sys = bool(spec.get("is_system_user_dir", False))
        for raw_p in spec.get("paths") or []:
            if not raw_p:
                continue
            p = os.path.normpath(raw_p)
            low = os.path.normcase(p)
            if low in seen_paths or not os.path.lexists(p):
                continue
            seen_paths.add(low)
            migrated = is_junction_path(p)
            target = resolve_junction_target(p) if migrated else ""
            sz = dir_size_fast(target if (migrated and target) else p) if compute_size else 0
            items.append({
                "group": grp,
                "name": name,
                "path": p,
                "size_bytes": sz,
                "is_migrated": migrated,
                "migrated_target": target,
                "is_system_user_dir": is_sys,
                "item_type": "应用数据",
            })

    # 用户自定义添加的文件夹
    for raw_c in custom_data_dirs or []:
        p = os.path.normpath(str(raw_c).strip())
        low = os.path.normcase(p)
        if not p or low in seen_paths or not os.path.lexists(p):
            continue
        seen_paths.add(low)
        migrated = is_junction_path(p)
        target = resolve_junction_target(p) if migrated else ""
        sz = dir_size_fast(target if (migrated and target) else p) if compute_size else 0
        cat_hit = match_software_catalog(os.path.basename(p), p)
        grp = cat_hit["sub_category"] if cat_hit else "自定义文件夹"
        items.append({
            "group": grp,
            "name": os.path.basename(p),
            "path": p,
            "size_bytes": sz,
            "is_migrated": migrated,
            "migrated_target": target,
            "is_system_user_dir": False,
            "item_type": "文件夹",
        })

    return items
