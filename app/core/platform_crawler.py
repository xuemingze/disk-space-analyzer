"""
软件下载平台目录抓取与定时/手动更新服务（仅抓取分类与软件名，不抓取安装包与下载地址）。
抓取结果与 AI 研判反哺结果融合写入 data/software_platform_catalog.json，并刷新本地倒排索引。
"""
from __future__ import annotations

import json
import re
import ssl
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from app.config import app_config
from app.core.software_catalog import _PLATFORM_JSON_PATH, _SOFTWARE_CATALOG_SPECS, _add_index_entry, _CATALOG_INDEX
from app.utils.logger import app_logger

_SUFFIX_RE = re.compile(
    r"(官方最新版|官方正式版|官方免费版|电脑最新版|电脑版|官方版|最新版|正式版|免费版|绿色版|免安装版|中文版|破解版|网页版|官网|官方|下载|v?\d+(?:\.\d+)+|\(\d+位\))$",
    re.I,
)
_NOISE_EXACT = {"安全", "下载", "官方", "官网", "更多", "软件", "免费", "绿色", "最新", "正式版", "比价器", "插件", "控件", "format"}
_DIRECT_CATS: Dict[str, List[Tuple[str, str]]] = {
    "聊天社交": [("聊天软件", "/sort/44/"), ("网络电话", "/sort/48/"), ("邮件收发", "/sort/46/")],
    "输入法": [("拼音输入", "/sort/32/"), ("五笔输入", "/sort/418/")],
    "浏览器": [("网页浏览", "/sort/38/")],
    "下载工具": [("下载工具", "/sort/41/"), ("FTP 工具", "/sort/45/")],
}
_TARGET_KEYWORDS: Dict[str, List[str]] = {
    "聊天社交": ["聊天", "网络电话", "邮件收发"],
    "输入法": ["拼音输入", "五笔输入"],
    "浏览器": ["网页浏览"],
    "下载工具": ["下载工具", "网盘", "FTP 工具"],
    "视频软件": ["视频播放", "网络电视"],
    "音乐软件": ["音频播放", "音乐"],
    "图片图形": ["图像处理", "看图软件", "图像浏览"],
    "安全防护": ["杀毒软件", "系统安全", "防火墙"],
    "解压刻录": ["压缩解压", "刻录软件", "虚拟光驱"],
    "系统工具": ["系统优化", "系统辅助", "卸载软件", "磁盘工具", "文件管理", "远程控制"],
    "驱动工具": ["显卡驱动", "网卡驱动", "驱动"],
    "办公教育": ["办公软件", "电子阅读", "翻译软件"],
    "编程软件": ["编程工具", "网页制作", "数据库类"],
    "理财金融": ["股票证券", "财务管理"],
    "剪辑工具": ["视频编辑", "视频转换", "音频编辑", "录屏"],
    "助手工具": ["安卓模拟器", "游戏辅助"],
    "桌面美化": ["桌面壁纸", "桌面工具"],
    "智能生成": [],
    "其他应用": ["商业贸易", "地图"],
}


def _clean_platform_name(raw: str) -> str:
    if "<img" in (raw or "").lower():
        return ""
    s = re.sub(r"<[^>]+>", "", raw or "").strip()
    s = re.sub(r"\s+", " ", s)
    for _ in range(4):
        s2 = _SUFFIX_RE.sub("", s).strip(" -_·|")
        if s2 == s:
            break
        s = s2
    low = s.lower()
    if len(s) < 2 or len(s) > 40 or low in _NOISE_EXACT:
        return ""
    if any(b in low for b in ("activex", "比价器", "flash插件", "flash控件", "小工具")):
        return ""
    return s


def _fetch_html(url: str, timeout: int = 10) -> str:
    ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def update_platform_catalog_from_web(
    progress_cb: Optional[Callable[[str], None]] = None,
    out_file: Optional[Path] = None,
) -> Dict[str, object]:
    """手动或定时抓取软件下载平台分类软件名目录，合并现有知识基态并刷新倒排索引。"""
    target_path = out_file or _PLATFORM_JSON_PATH
    if progress_cb:
        progress_cb("正在连接软件平台获取分类目录...")
    h_sort = _fetch_html("https://soft.onlinedown.net/sort/")
    raw_cats = re.findall(r'href=["\'](?:https?:)?//soft\.onlinedown\.net(/sort/\d+/)["\'][^>]*>([^<]{2,20})</a>', h_sort)
    if not raw_cats:
        raw_cats = re.findall(r'href=["\'](/sort/\d+/)["\'][^>]*>([^<]{2,20})</a>', h_sort)
    cat_map = {n.strip(): p for p, n in raw_cats}

    existing_cats: Dict[str, dict] = {}
    if target_path.exists():
        try:
            existing_cats = json.loads(target_path.read_text(encoding="utf-8")).get("categories", {})
        except Exception:
            existing_cats = {}

    results: Dict[str, dict] = {}
    for std_cat, dom, kws in _SOFTWARE_CATALOG_SPECS:
        prev = existing_cats.get(std_cat, {})
        merged_names = list(kws)
        seen_low = {x.lower() for x in merged_names}
        for old_n in prev.get("software_names", []):
            if str(old_n).lower() not in seen_low:
                seen_low.add(str(old_n).lower())
                merged_names.append(str(old_n))
        results[std_cat] = {
            "domain": dom,
            "platform_subcategories": list(prev.get("platform_subcategories", [])),
            "software_names": merged_names,
            "path_aliases": list(prev.get("path_aliases", [])),
        }

    tasks = []
    for std_cat, kws in _TARGET_KEYWORDS.items():
        matched = list(_DIRECT_CATS.get(std_cat, []))
        for kw in kws:
            for p_name, p_path in cat_map.items():
                if (kw in p_name or p_name in kw) and (p_name, p_path) not in matched:
                    matched.append((p_name, p_path))
        for sub_name, sub_path in matched[:5]:
            tasks.append((std_cat, sub_name, sub_path))

    def _crawl_one(std_c: str, sub_n: str, sub_p: str):
        hot_p = sub_p.rstrip("/") + "-hot/"
        found: List[str] = []
        for u in (f"https://soft.onlinedown.net{hot_p}", f"https://soft.onlinedown.net{sub_p}"):
            try:
                html = _fetch_html(u)
                start = html.find("listButton")
                if start == -1:
                    start = html.find("sortsList")
                end = html.find('class="page"', start) if start != -1 else -1
                chunk = html[start:end] if (start != -1 and end != -1) else (html[start:start + 30000] if start != -1 else "")
                for raw in re.findall(r'<a[^>]+href=["\'][^"\']*?/soft/\d+\.htm["\'][^>]*>(.*?)</a>', chunk, re.S):
                    cn = _clean_platform_name(raw)
                    if cn and cn not in found:
                        found.append(cn)
                if len(found) >= 25:
                    break
            except Exception:
                pass
        return std_c, sub_n, found

    if progress_cb:
        progress_cb(f"正在并发抓取 {len(tasks)} 个平台子分类目录...")
    added_count = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        for f in as_completed([ex.submit(_crawl_one, sc, sn, sp) for sc, sn, sp in tasks]):
            std_c, sub_n, found = f.result()
            if sub_n not in results[std_c]["platform_subcategories"]:
                results[std_c]["platform_subcategories"].append(sub_n)
            seen_low = {x.lower() for x in results[std_c]["software_names"]}
            for n in found:
                if n.lower() not in seen_low:
                    seen_low.add(n.lower())
                    results[std_c]["software_names"].append(n)
                    _add_index_entry(n, std_c, results[std_c]["domain"])
                    added_count += 1

    _CATALOG_INDEX.sort(key=lambda x: (1 if "/" in x[0] else 0, len(x[0])), reverse=True)
    total_names = sum(len(v["software_names"]) for v in results.values())
    total_aliases = sum(len(v["path_aliases"]) for v in results.values())
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    out_obj = {
        "meta": {
            "source": "华军软件园 (soft.onlinedown.net) 公开分类目录 + 本地高频与AI反哺名录",
            "exported_at": now_str,
            "total_categories": len(results),
            "total_software_names": total_names,
            "total_path_aliases": total_aliases,
        },
        "categories": results,
    }
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(json.dumps(out_obj, indent=2, ensure_ascii=False), encoding="utf-8")
    app_config.set("platform_catalog.last_updated_ts", time.time(), level="global")
    app_config.set("platform_catalog.last_updated_str", now_str, level="global")
    app_logger.info("软件下载平台目录更新完成: 新增 %d 项，总收录 %d 项", added_count, total_names)
    return {"added": added_count, "total": total_names, "updated_at": now_str}


def is_platform_auto_update_due() -> bool:
    if not bool(app_config.get("platform_catalog.auto_update_enabled", default=False)):
        return False
    interval_days = int(app_config.get("platform_catalog.interval_days", default=7) or 7)
    last_ts = float(app_config.get("platform_catalog.last_updated_ts", default=0.0) or 0.0)
    return (time.time() - last_ts) >= max(1, interval_days) * 86400
