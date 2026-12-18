"""
离线软件与游戏功能分类词库 + 路径名反推 + AI 研判知识反哺引擎（不含安装包或下载地址）。
用于：
1. 19 类软件功能 + 9 类游戏品类 + 反推路径别名（path_aliases）的 0 Token 秒级缓存命中；
2. 结合目录程序特征反推软件合集（Collective），同时防止纯文档目录误封包；
3. 接收 AI 逐层裁决新发现的路径别名并持久化反哺（越扫越准）。
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# (功能分类, 大类归属, 典型软件/游戏名称及常见英文别名)
_SOFTWARE_CATALOG_SPECS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("聊天社交", "软件", ("微信", "wechat", "weixin", "qq", "tim", "企业微信", "wecom", "钉钉", "dingtalk", "飞书", "feishu", "lark", "腾讯会议", "voov", "telegram", "discord", "slack", "zoom", "teams", "skype", "yy语音")),
    ("输入法", "软件", ("搜狗输入法", "搜狗拼音", "sogouinput", "sogoupinyin", "qq输入法", "qqpinyin", "qqinput", "讯飞输入法", "百度输入法", "baiduime", "手心输入法", "palminput", "小狼毫", "rime", "weasel", "微软拼音")),
    ("浏览器", "软件", ("google chrome", "chrome", "microsoft edge", "msedge", "qq浏览器", "qqbrowser", "360安全浏览器", "360极速浏览器", "360se", "夸克浏览器", "firefox", "火狐", "brave", "opera", "vivaldi", "centbrowser")),
    ("下载工具", "软件", ("迅雷", "thunder", "idm", "internet download manager", "motrix", "motrixnext", "aria2", "qbittorrent", "utorrent", "bitcomet", "free download manager", "百度网盘", "baidunetdisk", "阿里云盘", "夸克网盘", "quark", "115", "坚果云", "nutstore", "syncthing", "qsync", "qnap qsync", "qnapnetbak", "qnap_hdp")),
    ("视频软件", "软件", ("腾讯视频", "qqlive", "爱奇艺", "iqiyi", "优酷", "youku", "哔哩哔哩", "bilibili", "芒果tv", "抖音", "douyin", "potplayer", "vlc", "kmplayer", "mpv", "windows media player")),
    ("音乐软件", "软件", ("qq音乐", "qqmusic", "网易云音乐", "cloudmusic", "酷狗音乐", "kugou", "酷我音乐", "kuwo", "汽水音乐", "spotify", "foobar2000", "aimp", "moekoe music", "apple music")),
    ("图片图形", "软件", ("photoshop", "illustrator", "figma", "affinity", "lightroom", "gimp", "krita", "paint.net", "pixpin", "snipaste", "sharex", "faststone", "honeyview", "bandiview", "irfanview", "看图王", "美图秀秀")),
    ("安全防护", "软件", ("火绒", "huorong", "sysdiag", "360安全卫士", "360safe", "360杀毒", "腾讯电脑管家", "qqpcmgr", "金山毒霸", "kaspersky", "卡巴斯基", "eset", "bitdefender", "malwarebytes", "windows defender", "glasswire")),
    ("解压刻录", "软件", ("7-zip", "7z", "winrar", "bandizip", "peazip", "好压", "haozip", "360压缩", "快压", "ultraiso", "rufus", "ventoy", "imgburn", "nero")),
    ("系统工具", "软件", ("everything", "geek uninstaller", "hibit uninstaller", "revo uninstaller", "ccleaner", "dism++", "spacesniffer", "wiztree", "treesize", "process explorer", "process monitor", "sysinternals", "cpu-z", "gpu-z", "hwinfo", "aida64", "crystaldiskinfo", "图吧工具箱", "powertoys", "sandboxie", "向日葵", "sunlogin", "todesk", "anydesk", "uu远程", "gameviewer", "rustdesk", "wintun", "clash", "mihomo", "v2ray", "npcap", "winfsp", "windowscleaner")),
    ("驱动工具", "软件", ("nvidia", "geforce experience", "amd software", "adrenalin", "intel driver", "realtek", "驱动精灵", "驱动人生", "360驱动大师", "nvcleanstall", "snappy driver")),
    ("办公教育", "软件", ("wps office", "wps", "microsoft office", "winword", "excel", "powerpnt", "outlook", "notion", "obsidian", "typora", "xmind", "幕布", "有道云笔记", "印象笔记", "腾讯文档", "adobe acrobat", "foxit", "cajviewer", "zotero", "anki", "千问办公")),
    ("编程软件", "软件", ("visual studio code", "vscode", "visual studio", "pycharm", "intellij idea", "webstorm", "clion", "goland", "datagrip", "cursor", "windsurf", "qoder", "trae", "workbuddy", "codebuddy", "antigravity", "gemini cli", "git", "github", "python", "node.js", "nodejs", "docker", "postman", "apifox", "navicat", "dbeaver", "finalshell", "xshell", "mobaxterm", "tabby", "windows terminal", "beyond compare")),
    ("理财金融", "软件", ("同花顺", "东方财富", "大智慧", "通达信", "富途牛牛", "老虎证券", "金蝶", "用友", "财税助手")),
    ("剪辑工具", "软件", ("剪映", "jianyingpro", "capcut", "premiere", "after effects", "davinci resolve", "达芬奇", "vegas", "obs studio", "obs64", "bandicam", "camtasia", "格式工厂", "format factory", "handbrake", "ffmpeg")),
    ("助手工具", "软件", ("雷电模拟器", "mumu", "夜神模拟器", "bluestacks", "蓝叠", "uu加速器", "雷神加速器", "小黑盒", "cheat engine", "wemod", "afterburner", "rivatuner", "onedragon")),
    ("桌面美化", "软件", ("wallpaper engine", "translucenttb", "rainmeter", "startallback", "explorerpatcher", "fences", "桌面整理", "元气桌面", "桌面灵", "live2dviewerex", "vtube studio")),
    ("智能生成", "软件", ("豆包", "doubao", "chatgpt", "claude", "deepseek", "kimi", "gemini", "通义千问", "文心一言", "元宝", "cherry studio", "ollama", "lm studio", "comfyui", "stable diffusion", "midjourney")),
    ("其他应用", "软件", ("google earth", "百度地图", "filehub", "qnap")),
)

_GAME_CATALOG_SPECS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("角色扮演", "游戏", ("原神", "genshin", "崩坏", "星穹铁道", "starrail", "鸣潮", "wuthering", "绝区零", "zenless", "黑神话", "blackmyth", "艾尔登法环", "elden ring", "博德之门", "baldur", "巫师3", "witcher", "赛博朋克", "cyberpunk", "霍格沃茨", "hogwarts", "最终幻想", "剑网3", "逆水寒")),
    ("动作冒险", "游戏", ("只狼", "sekiro", "鬼泣", "devil may cry", "战神", "god of war", "荒野大镖客", "red dead", "gta", "刺客信条", "assassin", "古墓丽影", "tomb raider", "空洞骑士", "hollow knight", "死亡细胞")),
    ("飞行射击", "游戏", ("cs2", "counter-strike", "绝地求生", "pubg", "无畏契约", "valorant", "apex legends", "使命召唤", "call of duty", "战地", "battlefield", "穿越火线", "逃离塔科夫", "三角洲行动", "守望先锋", "overwatch")),
    ("体育竞速", "游戏", ("极限竞速", "forza", "fifa", "ea sports fc", "nba 2k", "实况足球", "efootball", "极品飞车", "need for speed")),
    ("休闲益智", "游戏", ("我的世界", "minecraft", "泰拉瑞亚", "terraria", "糖豆人", "fall guys", "蛋仔派对", "植物大战僵尸", "人类一败涂地")),
    ("MOBA", "游戏", ("英雄联盟", "league of legends", "dota 2", "dota2", "王者荣耀", "决战平安京", "风暴英雄")),
    ("模拟经营", "游戏", ("星露谷物语", "stardew", "城市天际线", "cities skylines", "戴森球计划", "dyson sphere", "模拟人生", "the sims", "欧洲卡车模拟", "euro truck", "动物园之星")),
    ("战争策略", "游戏", ("文明", "civilization", "群星", "stellaris", "全面战争", "total war", "帝国时代", "age of empires", "红色警戒", "red alert", "钢铁雄心", "hearts of iron")),
    ("平台工具", "游戏", ("steam", "epic games", "epicgames", "wegame", "ubisoft connect", "ea app", "battle.net", "战网", "gog galaxy", "playnite")),
)

# 预编译倒排索引：keyword(按长度降序) -> (sub_category, top_domain)
_CATALOG_INDEX: List[Tuple[str, str, str]] = []
_SEEN_INDEX_KEYS = set()
for _sub, _dom, _kws in (*_SOFTWARE_CATALOG_SPECS, *_GAME_CATALOG_SPECS):
    for _kw in _kws:
        _k_low = _kw.lower().strip()
        if _k_low and _k_low not in _SEEN_INDEX_KEYS:
            _SEEN_INDEX_KEYS.add(_k_low)
            _CATALOG_INDEX.append((_k_low, _sub, _dom))

_BASE_RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
_PLATFORM_JSON_PATH = _BASE_RESOURCE_DIR / "data" / "software_platform_catalog.json"
_AI_LEARNED_ALIASES_FILE = Path.home() / ".disk_space_analyzer" / "ai_learned_path_aliases.json"
_PLATFORM_EXTENDED_MAP: Dict[str, List[str]] = {}
_PLATFORM_PATH_ALIASES_MAP: Dict[str, List[str]] = {}

_GENERIC_NOISE_TOKENS = {
    "app", "apps", "bin", "core", "data", "dist", "docs", "file", "files", "game", "games",
    "help", "home", "lib", "libs", "log", "logs", "main", "misc", "new", "old", "out",
    "pro", "program", "programs", "release", "setup", "soft", "software", "src", "temp",
    "test", "tmp", "tool", "tools", "user", "users", "win", "win32", "win64", "work", "x64", "x86",
    "google", "microsoft", "alibaba", "tencent", "netease", "baidu", "adobe", "apple",
    "oracle", "intel", "amd", "nvidia", "sony",
}

_STRIP_SUFFIX_RE = re.compile(
    r"(?:^|[._\-\s])(v?\d+(?:\.\d+){1,3}|20\d{2}|x64|x86|amd64|arm64|win32|win64|setup|installer|portable|official|user|cn|zh)(?=$|[._\-\s])",
    re.I,
)
_PROGRAM_EXTS = {".exe", ".dll", ".msi", ".msp", ".sys", ".ocx", ".bat", ".cmd", ".ps1"}
_PROGRAM_SUBDIRS = {"bin", "app", "lib", "libs", "resources", "locales", "plugins", "platforms", "drivers", "core"}
_DOC_ONLY_EXTS = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pdf", ".txt", ".md", ".csv", ".jpg", ".png"}
_SOFTWARE_CONTAINER_PARENTS = {
    "program files", "program files (x86)", "programdata", "programs", "software",
    "soft", "tools", "apps", "green", "portable", "绿色软件", "常用软件", "装机必备",
}


def _normalize_compact(text: str) -> str:
    """剥离版本号/架构/安装后缀及分隔符，反推紧凑路径特征名。"""
    s = (text or "").lower().strip()
    for _ in range(3):
        s2 = _STRIP_SUFFIX_RE.sub(" ", s).strip()
        if s2 == s:
            break
        s = s2
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", s)


def _add_index_entry(kw: str, sub: str, dom: str) -> None:
    k_low = str(kw or "").lower().strip()
    if not k_low or k_low in _GENERIC_NOISE_TOKENS or k_low in _SEEN_INDEX_KEYS:
        return
    if "/" not in k_low and len(k_low) < 3 and k_low not in {"qq", "7z", "yy"}:
        return
    _SEEN_INDEX_KEYS.add(k_low)
    _CATALOG_INDEX.append((k_low, sub, dom))


for _sub, _dom, _kws in (*_SOFTWARE_CATALOG_SPECS, *_GAME_CATALOG_SPECS):
    for _kw in _kws:
        _add_index_entry(_kw, _sub, _dom)

if _PLATFORM_JSON_PATH.exists():
    try:
        _raw_cat = json.loads(_PLATFORM_JSON_PATH.read_text(encoding="utf-8")).get("categories", {})
        for _sub, _info in _raw_cat.items():
            _dom = str(_info.get("domain") or "软件")
            _names = _info.get("software_names") or []
            _aliases = _info.get("path_aliases") or []
            _PLATFORM_EXTENDED_MAP[_sub] = list(_names)
            _PLATFORM_PATH_ALIASES_MAP[_sub] = list(_aliases)
            for _nm in (*_names, *_aliases):
                _add_index_entry(_nm, _sub, _dom)
    except Exception:
        pass


def _load_ai_learned_aliases() -> None:
    if not _AI_LEARNED_ALIASES_FILE.exists():
        return
    try:
        items = json.loads(_AI_LEARNED_ALIASES_FILE.read_text(encoding="utf-8"))
        if isinstance(items, dict):
            for _kw, _meta in items.items():
                if isinstance(_meta, dict):
                    _add_index_entry(_kw, str(_meta.get("sub_category") or "其他应用"), str(_meta.get("domain") or "软件"))
    except Exception:
        pass


_load_ai_learned_aliases()
_CATALOG_INDEX.sort(key=lambda x: (1 if "/" in x[0] else 0, len(x[0])), reverse=True)

_DOMAIN_TO_STD_CATEGORY: Dict[Tuple[str, str], str] = {
    ("游戏", ""): "游戏娱乐与资产 (Games & Entertainment)",
    ("软件", "编程软件"): "代码项目与依赖 (Dev & Code)",
    ("软件", "智能生成"): "01_AI与模型工具",
    ("软件", "下载工具"): "02_云盘与同步",
    ("软件", "助手工具"): "03_游戏工具与优化",
    ("软件", "视频软件"): "05_下载与媒体",
    ("软件", "音乐软件"): "05_下载与媒体",
    ("软件", "剪辑工具"): "05_下载与媒体",
    ("软件", "图片图形"): "图像设计与模型 (Design & Models)",
    ("软件", "桌面美化"): "图像设计与模型 (Design & Models)",
    ("软件", "办公教育"): "06_办公与通讯",
    ("软件", "聊天社交"): "06_办公与通讯",
    ("软件", "系统工具"): "07_系统工具",
    ("软件", "驱动工具"): "07_系统工具",
    ("软件", "安全防护"): "07_系统工具",
}


def _keyword_matches(kw: str, raw_hay: str, slash_path: str, compact_name: str) -> bool:
    if "/" in kw:
        return kw in slash_path
    if kw.isascii() and kw.isalnum() and len(kw) <= 4:
        return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", raw_hay) is not None
    if kw in raw_hay:
        return True
    kw_compact = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", kw)
    return len(kw_compact) >= 5 and bool(compact_name) and kw_compact in compact_name


def match_software_catalog(name: str, path: str = "", publisher: str = "") -> Optional[Dict[str, str]]:
    """
    0 Token 离线匹配 19 类软件功能 / 9 类游戏品类词库（含反推路径别名与 AI 沉淀别名）。
    命中返回 {"sub_category": ..., "domain": "软件"|"游戏", "category": 标准大类, "matched_keyword": ...}。
    """
    base_name = os.path.basename(os.path.normpath(path)) if path else ""
    stem_name = os.path.splitext(name or base_name)[0]
    raw_hay = f"{name} {base_name} {publisher}".lower()
    if not raw_hay.strip():
        return None
    slash_path = (path or "").replace("\\", "/").lower()
    compact_name = _normalize_compact(stem_name)
    for kw, sub_cat, domain in _CATALOG_INDEX:
        if _keyword_matches(kw, raw_hay, slash_path, compact_name):
            std_cat = _DOMAIN_TO_STD_CATEGORY.get(
                (domain, sub_cat),
                "游戏娱乐与资产 (Games & Entertainment)" if domain == "游戏" else "软件安装与程序 (Apps & Installers)",
            )
            return {
                "sub_category": sub_cat,
                "domain": domain,
                "category": std_cat,
                "matched_keyword": kw,
            }
    return None


def infer_software_collective_hint(
    dir_name: str,
    dir_path: str = "",
    sample_files: Optional[Sequence[str]] = None,
    sample_subdirs: Optional[Sequence[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    结合软件平台名单反推与目录物理结构特征，判断目录是否为软件/游戏合集候选。
    返回包含 matched 信息与 has_program_signals 的字典；未命中词库则返回 None。
    """
    hit = match_software_catalog(dir_name, dir_path)
    if not hit:
        return None
    files_low = [str(f).lower() for f in (sample_files or ())]
    subdirs_low = {str(d).lower() for d in (sample_subdirs or ())}
    exts = {os.path.splitext(f)[1] for f in files_low if "." in f}
    parent_low = os.path.basename(os.path.dirname(os.path.normpath(dir_path))).lower() if dir_path else ""

    has_exe_or_bin = bool(exts & _PROGRAM_EXTS) or bool(subdirs_low & _PROGRAM_SUBDIRS)
    in_sw_container = parent_low in _SOFTWARE_CONTAINER_PARENTS
    doc_only = bool(exts) and exts.issubset(_DOC_ONLY_EXTS) and not has_exe_or_bin

    return {
        **hit,
        "has_program_signals": (has_exe_or_bin or (in_sw_container and not doc_only)),
        "is_doc_only": doc_only,
        "in_software_container": in_sw_container,
    }


def record_ai_learned_path_alias(
    dir_name: str,
    parent_name: str,
    sub_category: str,
    domain: str = "软件",
    persist_file: Optional[Path] = None,
) -> Optional[str]:
    """将 AI 研判确认的陌生软件目录名/厂商路径反哺至本地路径别名知识库，提升后续扫描命中率。"""
    d_clean = (dir_name or "").strip().lower()
    p_clean = (parent_name or "").strip().lower()
    if not d_clean or d_clean in _GENERIC_NOISE_TOKENS or len(d_clean) < 3:
        return None
    key = f"{p_clean}/{d_clean}" if (p_clean and p_clean not in _GENERIC_NOISE_TOKENS and ":" not in p_clean) else d_clean
    _add_index_entry(key, sub_category, domain)
    if key != d_clean and len(_normalize_compact(d_clean)) >= 4:
        _add_index_entry(d_clean, sub_category, domain)
    _CATALOG_INDEX.sort(key=lambda x: (1 if "/" in x[0] else 0, len(x[0])), reverse=True)

    target = persist_file or _AI_LEARNED_ALIASES_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        existing = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
        if not isinstance(existing, dict):
            existing = {}
        existing[key] = {"sub_category": sub_category, "domain": domain}
        target.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return key


def sync_ai_classification_to_catalog(
    name: str,
    path: str,
    sub_category: str,
    domain: str = "软件",
    official_name: str = "",
    sync_platform_json: bool = True,
) -> str:
    """
    将应用管理/AI 研判的权威分类实时同步回词库（最高优先级覆盖）及 software_platform_catalog.json，
    实现应用管理与扫描/AI 机制的双向协同与知识反哺。
    """
    sub_c = (sub_category or "").strip()
    if not sub_c:
        return ""
    dir_base = os.path.basename(os.path.normpath(path)) if path else ""
    parent_base = os.path.basename(os.path.dirname(os.path.normpath(path))) if path else ""
    raw_candidates = [official_name, name, dir_base]
    keys_added: List[str] = []

    for cand in raw_candidates:
        k = (cand or "").strip().lower()
        if not k or k in _GENERIC_NOISE_TOKENS or len(k) < 3:
            continue
        # 优先移除旧映射，确保 AI 研判新分类立刻生效
        _CATALOG_INDEX[:] = [item for item in _CATALOG_INDEX if item[0] != k]
        _SEEN_INDEX_KEYS.add(k)
        _CATALOG_INDEX.insert(0, (k, sub_c, domain))
        keys_added.append(k)

    learned_key = record_ai_learned_path_alias(dir_base or name, parent_base, sub_c, domain=domain)
    if learned_key:
        keys_added.append(learned_key)

    if sync_platform_json and _PLATFORM_JSON_PATH.exists():
        try:
            raw = json.loads(_PLATFORM_JSON_PATH.read_text(encoding="utf-8"))
            cats = raw.get("categories") or {}
            if sub_c in cats:
                sw_names = cats[sub_c].setdefault("software_names", [])
                aliases = cats[sub_c].setdefault("path_aliases", [])
                disp_name = (official_name or name or dir_base).strip()
                if disp_name and disp_name.lower() not in {str(x).lower() for x in sw_names}:
                    sw_names.append(disp_name)
                if dir_base and dir_base.lower() not in {str(x).lower() for x in aliases} and dir_base.lower() not in _GENERIC_NOISE_TOKENS:
                    aliases.append(dir_base.lower())
                raw["meta"]["total_software_names"] = sum(len(v.get("software_names", [])) for v in cats.values())
                raw["meta"]["total_path_aliases"] = sum(len(v.get("path_aliases", [])) for v in cats.values())
                _PLATFORM_JSON_PATH.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
                _PLATFORM_EXTENDED_MAP[sub_c] = list(sw_names)
                _PLATFORM_PATH_ALIASES_MAP[sub_c] = list(aliases)
        except Exception:
            pass
    return keys_added[0] if keys_added else (learned_key or "")


def get_platform_catalog_entries(limit_per_cat: int = 8) -> List[Dict[str, str]]:
    """导出软件下载平台融合名录，供应用管理展示“平台知识基态”（不局限于本机已安装软件）。"""
    out: List[Dict[str, str]] = []
    seen = set()
    for sub, names in _PLATFORM_EXTENDED_MAP.items():
        cnt = 0
        for n in names:
            k = str(n).strip()
            if not k or k.lower() in seen:
                continue
            seen.add(k.lower())
            out.append({"name": k, "sub_category": sub, "source": "platform_catalog"})
            cnt += 1
            if cnt >= limit_per_cat:
                break
    return out


def get_catalog_summary() -> Dict[str, List[str]]:
    """返回 {分类: [代表软件名...]} 供 UI 展示离线软件百科兜底库。"""
    summary = {sub: list(kws) for sub, _, kws in (*_SOFTWARE_CATALOG_SPECS, *_GAME_CATALOG_SPECS)}
    for sub, names in _PLATFORM_EXTENDED_MAP.items():
        if sub in summary:
            seen = {x.lower() for x in summary[sub]}
            for n in names:
                if n.lower() not in seen:
                    seen.add(n.lower())
                    summary[sub].append(n)
    return summary
