import os
import re
import json
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional, Set
from collections import defaultdict

from app.utils.file_helper import (
    is_system_critical_path, format_size, categorize_file_by_ext, INSTALLER_PATTERN
)
from app.utils.logger import app_logger
from app.core.organize_models import (
    OrganizeOptions, OrganizeMode, extract_file_content_sample, sanitize_subpath
)
from app.core.domain_models import (
    ArchiveDestinationPath, HistorySuggestionProvider, ArchivePlanningUnit,
    TopologyRoutingTable, TopologyRole, TopologyPolicy, AIAssetPayloadBuilder,
    KnowledgeProvenance, MasterConflictResolver, MorphologyType
)

# 已知软件、工具链及生态的特征规则库（紧凑元组表展开为标准字典结构）
_KNOWN_APP_SPECS = (
    # (app_name, category, patterns, marker_files, default_risk, is_cache, rationale_template)
    # 1. Node.js & 前端工具链（注意：AppData\Roaming\npm 存放全局 CLI 安装程序，绝不是可随意清空的下载缓存！）
    ("Node.js / npm 缓存", "开发工具链/Node.js-npm", [r"\.npm", r"\npm-cache", r"\AppData\Local\npm-cache", r"\npm-cache\_cacache", r"\npm-cache\_npx"], ["package.json", "npm-shrinkwrap.json", ".npmrc", "package-lock.json"], "低风险", True, "命中 Node.js/npm 下载缓存目录"),
    ("pnpm / Yarn", "开发工具链/pnpm-Yarn", [r"\pnpm", r"\pnpm-store", r"\pnpm-cache", r"\.yarn", r"\yarn-cache", r"\yarn"], ["pnpm-lock.yaml", "yarn.lock", ".yarnrc"], "低风险", True, "命中 pnpm/Yarn 依赖包全局存储或缓存目录"),
    ("Node.js 依赖库 (node_modules)", "开发工具链/node_modules", [r"\node_modules"], ["package.json"], "低风险", True, "命中项目级 node_modules 第三方依赖库"),
    # 2. Python 生态与虚拟环境
    ("Python / pip / 虚拟环境", "开发工具链/Python环境与缓存", [r"\pip\cache", r"\.pip", r"\.virtualenvs", r"\.venv", r"\__pycache__", r"\site-packages", r"\.conda", r"\miniconda", r"\anaconda"], ["requirements.txt", "pyproject.toml", "Pipfile", "environment.yml", "setup.py"], "低风险", True, "命中 Python pip 包缓存、字节码缓存或虚拟环境目录"),
    # 3. VS Code / 现代智能 IDE
    ("Visual Studio Code", "IDE与编辑器/VSCode", [r"\.vscode", r"\Code\User\workspaceStorage", r"\Code\Cache", r"\Code\CachedData", r"\Code\Logs"], ["extensions.json", "settings.json"], "低风险", True, "命中 VS Code 扩展、工作区存储或缓存目录"),
    ("Cursor / Windsurf / JetBrains", "IDE与编辑器/智能开发工具", [r"\.cursor", r"\.windsurf", r"\.idea", r"\.atomcode", r"\.codex"], [], "低风险", True, "命中 AI IDE 或 JetBrains 工程配置与缓存"),
    # 4. Git / Docker
    ("Git 版本控制", "代码版本管理/Git", [r"\.git", r"\.github", r"\.git-credential-cache"], ["config", "HEAD", ".gitignore"], "需人工确认", False, "包含核心 Git 版本仓库，建议人工核实后归档"),
    ("Docker / 容器引擎", "虚拟化与容器/Docker", [r"\.docker", r"\docker\data", r"\wsl", r"\minikube"], ["daemon.json", "Dockerfile", "docker-compose.yml"], "需人工确认", False, "命中 Docker/WSL 镜像或容器运行配置"),
    # 5. Rust / Java / Go 编译生态
    ("Rust / Cargo", "开发工具链/Rust-Cargo", [r"\.cargo", r"\.rustup", r"\target\debug", r"\target\release"], ["Cargo.toml", "Cargo.lock"], "低风险", True, "命中 Rust Cargo 构建缓存或工具链"),
    ("Java Maven / Gradle", "开发工具链/Java构建工具", [r"\.m2\repository", r"\.gradle\caches", r"\.gradle\wrapper"], ["pom.xml", "build.gradle", "settings.gradle"], "低风险", True, "命中 Maven/Gradle 本地依赖仓库或缓存"),
    ("Go 工具链", "开发工具链/Go-Pkg", [r"\go\pkg\mod", r"\go\pkg\sumdb"], ["go.mod", "go.sum"], "低风险", True, "命中 Go 模块下载缓存"),
    # 6. 社交与办公通讯
    ("微信 (WeChat)", "通讯软件数据/微信", [r"\WeChat Files", r"\Tencent\WeChat", r"\Tencent\MicroMsg"], ["AccInfo.dat", "Msg", "FileStorage"], "需人工确认", False, "命中微信用户聊天记录、接收文件或缓存"),
    ("腾讯 QQ / TIM", "通讯软件数据/QQ", [r"\Tencent\QQ", r"\Tencent\TIM", r"\QQPCMgr"], [], "需人工确认", False, "命中 QQ/TIM 用户数据或接收文件目录"),
    ("钉钉 (DingTalk)", "办公协同软件/钉钉", [r"\DingDing", r"\DingTalk"], [], "需人工确认", False, "命中钉钉办公协同客户端缓存与文件"),
    ("飞书 (Lark)", "办公协同软件/飞书", [r"\Lark", r"\Feishu"], [], "需人工确认", False, "命中飞书协同客户端运行数据"),
    # 7. 浏览器 / 设计创作 / 系统缓存
    ("Google Chrome / Edge 浏览器", "浏览器数据/Chrome-Edge", [r"\Google\Chrome\User Data", r"\Microsoft\Edge\User Data", r"\BraveSoftware"], ["Bookmarks", "Preferences", "History"], "需人工确认", False, "命中浏览器用户配置文件或扩展数据"),
    ("Adobe 系列设计软件", "设计与创作/Adobe", [r"\Adobe\Photoshop", r"\Adobe\Premiere", r"\Adobe\Common", r"\Adobe\After Effects"], [], "中风险", False, "命中 Adobe 创意套件工程缓存或媒体暂存"),
    ("Blender / 3D 渲染工具", "设计与创作/Blender", [r"\Blender Foundation\Blender"], [], "低风险", False, "命中 Blender 3D 建模配置与插件"),
    ("系统与应用临时缓存", "系统临时与日志/Temp", [r"\AppData\Local\Temp", r"\Windows\Temp", r"\repair-backups", r"\.cache\codex-runtimes", r"\AppData\Local\uv\cache", r"\.cache\uv", r"\.cache\puppeteer", r"\.cache\ms-playwright", r"\.cache\huggingface", r"\.pytest_cache", r"\.mypy_cache", r"\.ruff_cache"], [], "低风险", True, "命中系统、浏览器运行时或开发工具链标准缓存目录"),
)

KNOWN_APP_PATTERNS = [
    {
        "app_name": name, "category": cat, "patterns": pats, "marker_files": markers,
        "default_risk": risk, "is_cache": is_cache, "rationale_template": rat,
    }
    for name, cat, pats, markers, risk, is_cache, rat in _KNOWN_APP_SPECS
]


def _extract_pe_version_info(exe_path: str) -> Tuple[str, str]:
    """提取 Windows PE 可执行文件的 ProductName 和 FileDescription（外显软件铭牌信息）。"""
    vals = {"ProductName": "", "FileDescription": ""}
    try:
        import win32api
        for lang, codepage in (win32api.GetFileVersionInfo(exe_path, "\\VarFileInfo\\Translation") or ()):
            prefix = f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\"
            for field in ("ProductName", "FileDescription"):
                if not vals[field]:
                    try:
                        v = win32api.GetFileVersionInfo(exe_path, prefix + field)
                        if v:
                            vals[field] = str(v).strip()
                    except Exception:
                        pass
            if vals["ProductName"] or vals["FileDescription"]:
                break
    except Exception:
        pass
    return (
        re.sub(r'[^\w\s\-.\(\)]', '', vals["ProductName"]).strip(),
        re.sub(r'[^\w\s\-.\(\)]', '', vals["FileDescription"]).strip(),
    )


# 广义分类容器特征词典（大抽屉 / 顶层分类大区）
BROAD_CONTAINER_TAXONOMY: Dict[str, Dict[str, Any]] = {
    "project": {
        "keywords": {"项目", "工程", "开发", "代码", "源码", "workspace", "projects", "repos", "repositories", "code", "dev"},
        "suggested_category": "代码项目与依赖 (Dev & Code)",
        "subpath_prefix": "工程项目",
        "description": "开发工程、代码库与工作区容器"
    },
    "app": {
        "keywords": {
            "软件", "应用", "工具", "程序", "客户端", "绿色软件", "便携软件", "安装包", "软件安装包", "安装程序", "软件下载", "下载安装", "我的安装包",
            "apps", "software", "tools", "utilities", "applications", "programs", "movedapps", "softwares", "myapps", "portable", "app", "tool",
            "installer", "installers", "packages", "package", "setup", "setups"
        },
        "suggested_category": "软件安装与镜像 (Apps & Installers)",
        "subpath_prefix": "应用软件",
        "description": "独立应用、安装程序与绿色工具包"
    },
    "media": {
        "keywords": {"多媒体", "媒体", "视频", "影视", "电影", "电视剧", "动漫", "动画", "音乐", "音频", "录音", "videos", "movies", "tv", "media", "music", "audio"},
        "suggested_category": "音视频与多媒体 (Media & Videos)",
        "subpath_prefix": "影音媒体",
        "description": "影视剧集、音视频剪辑与录音素材"
    },
    "design": {
        "keywords": {"设计", "素材", "图片", "图像", "照片", "壁纸", "插画", "模型", "贴图", "资产", "live2d", "live2d模型", "ai模型", "checkpoint", "lora", "角色素材", "design", "assets", "images", "photos", "textures", "models"},
        "suggested_category": "图像设计与素材 (Design & Assets)",
        "subpath_prefix": "设计资产",
        "description": "平面美术、UI设计、三维模型与视觉素材"
    },
    "game": {
        "keywords": {"游戏", "单机游戏", "网络游戏", "模拟器", "手游", "端游", "games", "gaming", "game"},
        "suggested_category": "游戏娱乐与资产 (Games & Entertainment)",
        "subpath_prefix": "游戏项目",
        "description": "独立游戏、单机游戏与游戏本体资产"
    },
    "finance": {
        "keywords": {"财务", "合同", "商务", "订单", "薪酬", "工资", "税务", "发票", "报销", "账单", "送货单", "对账单", "finance", "contracts", "invoices", "bills", "accounting"},
        "suggested_category": "文档与电子书 (Documents & Books)",
        "subpath_prefix": "财务商务",
        "description": "商务合同、财务报表、发票凭证与税务单据"
    },
    "docs": {
        "keywords": {"文档", "资料", "文稿", "文章", "报告", "学习", "教程", "课件", "笔记", "书籍", "电子书", "论文", "学术", "docs", "documents", "books", "study", "learning"},
        "suggested_category": "文档与电子书 (Documents & Books)",
        "subpath_prefix": "知识文档",
        "description": "学术论文、知识文档、学习课件与业务报告"
    },
    "backup": {
        "keywords": {"备份", "归档", "历史", "快照", "backup", "backups", "archive", "archives", "snapshots", "snapshot", "bak"},
        "suggested_category": "归档包与系统镜像 (Archives & Images)",
        "subpath_prefix": "归档备份",
        "description": "历史备份包、系统快照与归档数据"
    }
}

NARROW_ENTITY_SUFFIX_PATTERN = re.compile(
    r"^(.+?)(项目|工程|系统|平台|助手|工具|客户端|设计|查重|初稿|终稿|报告|汇总|方案|复盘|模版|清单|明细|账套|对账|流水|合集|三部曲|全集|汉化版|免安装版|绿色版|特别版|完整版|正式版|发票|账单|送货单|模型|素材|角色|\d+月.*|v\d+.*|\d{4}.*)$",
    re.IGNORECASE
)


# 通用占位/暂存/杂项目录名：严禁在广义容器下被盲目整体封印为“业务实体集体”
_GENERIC_NON_ENTITY_NAMES = {
    "新建文件夹", "new folder", "temp", "tmp", "cache", "caches", "logs", "log",
    "misc", "other", "others", "未分类", "待整理", "杂项", "临时", "临时文件",
    "回收站", "trash", "recycle", "test", "tests", "demo", "demos", "sample", "samples"
}
_GENERIC_NEW_FOLDER_RE = re.compile(r"^(新建文件夹|new\s*folder)(\s*\(\d+\)|\s*\d+)?$", re.I)
_YEAR_OR_QUARTER_GROUP_RE = re.compile(r"^(19|20)\d{2}(年)?$|^q[1-4]$|^第[一二三四1-4]季度$", re.I)
_VERSION_WRAPPER_RE = re.compile(r"(v\d+|_v\d+|-\d+\.\d+|\b(19|20)\d{2}\b|^q[1-4]$)", re.I)


class AppDetector:
    """
    负责智能识别文件/目录所属的 App、软件或工具链，
    并将文件集合按照父目录/工具根目录聚合为原子处理单元（Atomic Directory Groups）。
    """

    @classmethod
    def match_broad_container(cls, name: str) -> Optional[Tuple[str, Dict[str, Any]]]:
        """
        判断一个目录名是否属于“广义分类容器”（如：项目、多媒体、电影、游戏、设计、财务、学习）。
        优化：ASCII 英文词干要求完整词边界匹配，杜绝 vscode/webapp/device/apple/pygame 等误判为大抽屉。
        返回: (分类标识, 分类配置字典) 或 None
        """
        if not name:
            return None
        n_clean = name.strip().lower()
        # 若带有明确日期、月份、版本（如 10月发票, 2026财务, v1.0, 7月），说明是具体业务账套或实例，绝非广义大抽屉容器
        if re.search(r"(\d+月|\d{4}|v\d+|_v\d+)", n_clean):
            return None
        if n_clean.startswith("新建") or _GENERIC_NEW_FOLDER_RE.match(n_clean):
            return None

        # 仅复数/明确容器类英文词允许在 2 词组合（如 my_apps, dev-projects）中作为后缀命中；
        # 单数词（如 app, tool, live2d, code, dev）仅允许整名精确匹配，杜绝 test_app / live2d_character 被误判为大抽屉
        _PLURAL_CONTAINER_ASCII = {
            "apps", "software", "softwares", "tools", "utilities", "applications", "programs",
            "installers", "packages", "setups", "projects", "repos", "repositories", "workspace",
            "videos", "movies", "assets", "images", "photos", "textures", "models",
            "games", "contracts", "invoices", "bills", "docs", "documents", "books",
            "backups", "archives", "snapshots"
        }
        ascii_tokens = [t for t in re.split(r"[\s_\-\.]+", n_clean) if t]

        for key, info in BROAD_CONTAINER_TAXONOMY.items():
            if n_clean in info["keywords"]:
                return key, info
            for kw in info["keywords"]:
                if len(kw) < 2:
                    continue
                if kw.isascii():
                    if len(ascii_tokens) == 2 and ascii_tokens[1] == kw and kw in _PLURAL_CONTAINER_ASCII:
                        return key, info
                else:
                    # 中文广义容器允许短前后缀组合（如 我的项目、学术资料、软件安装包、设计素材）
                    if (n_clean == kw or n_clean.endswith(kw) or n_clean.startswith(kw)) and len(n_clean) <= len(kw) + 3:
                        return key, info
        return None

    @classmethod
    def is_narrow_entity(cls, name: str, parent_broad_key: Optional[str] = None) -> bool:
        """
        判断一个子目录是否属于“狭义业务实体”（如：***项目、***设计、***查重、具体的软件名或影视名）。
        """
        if not name or len(name) < 2:
            return False
        # 如果子目录自身也是纯广义词（如 多媒体/视频），则不是狭义实体
        if cls.match_broad_container(name):
            return False
        # 1. 命中特定实体后缀（项目、工程、系统、平台、设计、查重、方案等）
        if NARROW_ENTITY_SUFFIX_PATTERN.match(name):
            return True
        # 2. 如果父级是已确认的广义容器，且子级名称具有实体命名长度
        if parent_broad_key and len(name) >= 2:
            return True
        return False

    @classmethod
    def detect_directory_collective(cls, dir_path: str | Path, cache: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """
        自顶向下防御式探测：检测指定目录是否属于不可拆分的“软件/工程/工具链原子集体”。
        若命中，返回提炼的外显身份卡片（Software Identity Card），供剪枝与高层归类使用。
        支持传入会话级轻量高速缓存 cache。
        """
        norm_dir = os.path.normpath(str(dir_path))
        if cache is not None and norm_dir in cache:
            return cache[norm_dir]

        res = cls._do_detect_directory_collective(norm_dir)
        if cache is not None:
            cache[norm_dir] = res
        return res

    @staticmethod
    def _make_collective(
        dname: str,
        collective_type: str,
        software_name: str,
        signature_type: str,
        suggested_category: str,
        recommended_subpath: str,
        reason: str,
        *,
        primary_executable: str = "",
        product_title: Optional[str] = None,
        manifest_project_name: Optional[str] = None,
        confidence: float = 0.95,
        risk_level: Optional[str] = "需人工确认",
        require_confirmation: Optional[bool] = True,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        res: Dict[str, Any] = {
            "is_collective": True,
            "collective_type": collective_type,
            "software_name": software_name,
            "directory_name": dname,
            "primary_executable": primary_executable,
            "product_title": dname if product_title is None else product_title,
            "manifest_project_name": dname if manifest_project_name is None else manifest_project_name,
            "signature_type": signature_type,
            "suggested_category": suggested_category,
            "recommended_subpath": recommended_subpath,
            "reason": reason,
            "confidence": confidence,
        }
        if risk_level is not None:
            res["risk_level"] = risk_level
        if require_confirmation is not None:
            res["require_confirmation"] = require_confirmation
        if extra:
            res.update(extra)
        return res

    @classmethod
    def _do_detect_directory_collective(cls, norm_dir: str) -> Optional[Dict[str, Any]]:
        try:
            p = Path(norm_dir)
        except Exception:
            return None

        if not os.path.isdir(norm_dir) or len(p.parts) <= 1 or is_system_critical_path(str(p)):
            return None

        dname = p.name
        dname_lower = dname.lower()

        # 0.2 Windows 注册表与自定义沉淀软件权威匹配 (物理事实第一优先，绝对优先于大抽屉与盘符启发式)
        try:
            from app.core.registry_detector import RegistryAppDetector
            matched_app, is_root = RegistryAppDetector.match_app_by_path(str(p))
            if matched_app and is_root:
                is_custom = matched_app.source == "custom"
                return cls._make_collective(
                    dname,
                    "用户自定义集体" if is_custom else "已安装应用",
                    matched_app.name,
                    "Custom User Collective" if is_custom else "Windows Installed Software",
                    "软件安装与程序 (Apps & Installers)",
                    f"应用软件/{matched_app.name}",
                    f"用户自定义沉淀集合 [{matched_app.name}]，原子保全封印" if is_custom else f"Windows 注册表权威收录软件 [{matched_app.name}]，整包封印",
                    product_title=matched_app.name,
                    manifest_project_name=matched_app.name,
                    confidence=1.0 if is_custom else 0.99,
                    risk_level=None,
                    require_confirmation=None,
                    extra={"publisher": matched_app.publisher or ("用户自定义沉淀" if is_custom else "")},
                )
        except Exception as e:
            app_logger.debug("注册表应用匹配检测异常: %s", e)

        # 0.3 系统核心保留大容器、C盘一级根目录、广义分类大抽屉、内部依赖目录
        SYSTEM_CONTAINER_NAMES = {
            "downloads", "download", "下载", "我的下载", "下载内容", "安装包", "软件安装包", "安装程序", "软件下载", "临时下载",
            "desktop", "桌面", "documents", "文档", "user", "users", "administrator",
            "program files", "program files (x86)", "appdata", "local", "roaming",
            "$recycle.bin", "system volume information", "windows", "perflogs",
            "recovery", "boot", "_internal", "internal", "__pycache__",
        }
        if (
            dname_lower in SYSTEM_CONTAINER_NAMES
            or (len(p.parts) == 2 and p.parts[0].lower().startswith("c:"))
            or cls.match_broad_container(dname)
        ):
            return None

        # 单次高速目录浅层窥探
        direct_files_lower: Set[str] = set()
        direct_dirs_lower: Set[str] = set()
        direct_dir_entries = []
        exe_files: List[Path] = []
        has_accompanying_dll = False
        model_file = None

        try:
            with os.scandir(norm_dir) as it:
                for entry in it:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            low_f = entry.name.lower()
                            direct_files_lower.add(low_f)
                            if low_f.endswith(".exe"):
                                exe_files.append(Path(entry.path))
                            elif low_f.endswith((".dll", ".pyd")):
                                has_accompanying_dll = True
                            if model_file is None and low_f.endswith((".model3.json", ".model.json", ".cdi3.json", ".physics3.json")):
                                model_file = entry.name
                        elif entry.is_dir(follow_symlinks=False):
                            direct_dirs_lower.add(entry.name.lower())
                            direct_dir_entries.append(entry)
                    except (OSError, PermissionError):
                        continue
        except (OSError, PermissionError):
            return None

        if not direct_files_lower and not direct_dirs_lower:
            return None

        # 1. 依赖生态与缓存工具链原子目录 (node_modules / .git / venv / KNOWN_APP_PATTERNS / Live2D)
        if dname_lower == "node_modules":
            return cls._make_collective(
                dname, "生态工具链/依赖集体", "Node.js 依赖库 (node_modules)", "Node.js Dependencies",
                "开发工具链/node_modules", "开发依赖/node_modules", "包含项目级 node_modules 第三方依赖库",
                product_title="Node.js Package Modules", manifest_project_name="node_modules",
                confidence=0.98, risk_level="低风险", require_confirmation=False,
            )
        if dname_lower == ".git":
            return cls._make_collective(
                dname, "代码版本管理集体", "Git 版本仓库 (.git)", "Git Version Control",
                "代码版本管理/Git", "版本管理/Git", "包含核心 Git 版本仓库，严禁拆分内部对象",
                product_title="Git Repository", manifest_project_name=".git", confidence=0.98,
            )
        if "pyvenv.cfg" in direct_files_lower or dname_lower in {".venv", "venv", ".virtualenvs"}:
            return cls._make_collective(
                dname, "运行环境集体", f"Python 虚拟环境 ({dname})", "Python venv/pyvenv.cfg",
                "开发工具链/Python环境与缓存", f"运行环境/Python/{dname}", "检测到 pyvenv.cfg 配置文件，属于独立 Python 虚拟环境",
                primary_executable="python.exe", product_title="Python Virtualenv", confidence=0.96,
            )

        norm_dir_lower = norm_dir.lower()
        for rule in KNOWN_APP_PATTERNS:
            for pat in rule["patterns"]:
                pat_clean = pat.lower().strip("\\/")
                matched_pat = (norm_dir_lower.endswith("\\" + pat_clean) or norm_dir_lower == pat_clean) if "\\" in pat_clean else (pat_clean == dname_lower)
                if matched_pat:
                    return cls._make_collective(
                        dname, "缓存集体" if rule.get("is_cache") else "生态工具链/依赖集体",
                        rule["app_name"], rule["app_name"], rule["category"], sanitize_subpath(rule["app_name"]),
                        rule["rationale_template"], product_title=rule["app_name"],
                        confidence=0.95, risk_level=rule["default_risk"],
                        require_confirmation=(rule["default_risk"] != "低风险"),
                        extra={"is_cache": bool(rule.get("is_cache"))},
                    )

        if model_file:
            return cls._make_collective(
                dname, "Live2D模型集体", f"{dname} (Live2D模型)", f"Live2D Model ({model_file})",
                "图像设计与素材 (Design & Assets)", f"Live2D模型/{sanitize_subpath(dname)}",
                f"检测到 Live2D 角色模型核心清单 {model_file}，属于不可拆分模型资产整体",
                product_title=f"Live2D Model ({dname})", confidence=0.98,
            )

        # 2. 父子语义广义-狭义落差拓扑佐证机制
        is_generic_placeholder = (
            dname_lower in _GENERIC_NON_ENTITY_NAMES
            or bool(_GENERIC_NEW_FOLDER_RE.match(dname_lower))
            or (bool(_YEAR_OR_QUARTER_GROUP_RE.match(dname_lower)) and not direct_files_lower and len(direct_dirs_lower) >= 2)
        )
        try:
            parent_name = p.parent.name
            parent_broad = cls.match_broad_container(parent_name)
            if not parent_broad and len(p.parents) >= 2 and _VERSION_WRAPPER_RE.search(parent_name):
                grand_name = p.parents[1].name
                parent_broad = cls.match_broad_container(grand_name)
                if parent_broad:
                    parent_name = grand_name

            if parent_broad and not is_generic_placeholder:
                broad_key, broad_info = parent_broad
                clean_name = sanitize_subpath(dname)
                prefix = broad_info.get("subpath_prefix", parent_name)

                non_installer_exes = [e for e in exe_files if not INSTALLER_PATTERN.search(e.name)]
                if broad_key == "app" and len(exe_files) >= 2 and not non_installer_exes and not has_accompanying_dll:
                    return None

                # (collective_type, sw_suffix, product_title, sig_lbl, reason_tail, confidence)
                _BROAD_SPEC = {
                    "backup": ("历史快照集体", "历史快照", f"Snapshot Backup ({dname})", "归档", "归档备份容器，当前目录 [{dname}] 强行继承历史快照上位语义，整盘原子保全", 0.99),
                    "app": ("独立软件集体", "应用软件", f"Application ({dname})", "应用", "应用软件容器，当前目录 [{dname}] 判定为独立应用实体，整盘原子保全", 0.98),
                    "finance": ("业务账套集体", "财务商务", dname, "财务", "财务商务容器，当前目录 [{dname}] 判定为业务账套不可拆分集体，整盘原子保全", 0.98),
                    "design": ("业务实体集体", prefix, dname, "设计", "设计资产容器，当前目录 [{dname}] 判定为狭义业务实体，整盘原子保全", 0.95),
                    "media": ("业务实体集体", prefix, dname, "多媒体", "影音媒体容器，当前目录 [{dname}] 判定为狭义业务实体，整盘原子保全", 0.95),
                    "docs": ("业务实体集体", prefix, dname, "文档", "知识文档容器，当前目录 [{dname}] 判定为狭义业务实体，整盘原子保全", 0.95),
                    "game": ("业务实体集体", prefix, dname, "游戏", "游戏资产容器，当前目录 [{dname}] 判定为狭义业务实体，整盘原子保全", 0.95),
                    "project": ("业务实体集体", prefix, dname, "工程", "工程项目大抽屉，当前目录 [{dname}] 判定为狭义业务实体，整盘原子保全", 0.95),
                }
                if broad_key in _BROAD_SPEC and (broad_key != "project" or NARROW_ENTITY_SUFFIX_PATTERN.match(dname)):
                    ctype, sw_suf, ptitle, sig_lbl, r_tail, conf = _BROAD_SPEC[broad_key]
                    return cls._make_collective(
                        dname, ctype, f"{dname} ({sw_suf})", f"广义{sig_lbl}容器佐证 ({parent_name} -> {dname})",
                        broad_info["suggested_category"], f"{prefix}/{clean_name}",
                        f"父级 [{parent_name}] 判定为{r_tail.format(dname=dname)}",
                        product_title=ptitle, confidence=conf,
                    )
        except Exception:
            pass

        # 3. 开发与创作工程清单 (Project Manifests)
        if "package.json" in direct_files_lower:
            proj_name, desc, fw = dname, "", "前端/Node"
            try:
                pj = json.loads((p / "package.json").read_text(encoding="utf-8", errors="ignore"))
                if isinstance(pj, dict):
                    proj_name = pj.get("name") or proj_name
                    desc = pj.get("description", "")
                    deps = {**pj.get("dependencies", {}), **pj.get("devDependencies", {})}
                    if "vue" in deps: fw = "Vue 前端"
                    elif "react" in deps or "next" in deps: fw = "React 前端"
                    elif "electron" in deps: fw = "Electron 客户端"
                    elif any(k in deps for k in ("express", "koa", "nest")): fw = "Node 后端服务"
                    elif "vite" in deps: fw = "Vite 前端"
            except Exception:
                pass
            return cls._make_collective(
                dname, "开发工程集体", f"{proj_name} ({fw})", f"Node.js ({fw})",
                "代码项目与依赖 (Dev & Code)", f"前端工程/{sanitize_subpath(proj_name)}",
                f"检测到 package.json 清单文件 (工程名: {proj_name})",
                product_title=f"{proj_name} - {desc}" if desc else proj_name, manifest_project_name=proj_name,
            )

        for m_file, regex, split_slash, sw_tag, sig, sub_pref, r_tpl in (
            ("pom.xml", r"<artifactId>(.*?)</artifactId>", False, "Java/Maven", "Java (Maven)", "Java工程", "检测到 pom.xml 构建配置 (构件: {n})"),
            ("cargo.toml", r'name\s*=\s*["\']([^"\']+)["\']', False, "Rust/Cargo", "Rust (Cargo)", "Rust工程", "检测到 Cargo.toml 清单 (包名: {n})"),
            ("go.mod", r'module\s+([^\s]+)', True, "Go/Golang", "Go (go.mod)", "Go工程", "检测到 go.mod 模块配置 (模块名: {n})"),
        ):
            if m_file in direct_files_lower:
                proj_id = dname
                try:
                    m = re.search(regex, (p / m_file).read_text(encoding="utf-8", errors="ignore"))
                    if m:
                        proj_id = m.group(1).strip().split("/")[-1] if split_slash else m.group(1).strip()
                except Exception:
                    pass
                return cls._make_collective(
                    dname, "开发工程集体", f"{proj_id} ({sw_tag})", sig,
                    "代码项目与依赖 (Dev & Code)", f"{sub_pref}/{sanitize_subpath(proj_id)}",
                    r_tpl.format(n=proj_id), product_title=proj_id, manifest_project_name=proj_id,
                )

        clean_n = sanitize_subpath(dname)
        _DEV_CAT = "代码项目与依赖 (Dev & Code)"
        for cond, ctype, sw_suf, sig, cat, sub_pref, reason, conf in (
            ("pyproject.toml" in direct_files_lower or "requirements.txt" in direct_files_lower, "开发工程集体", "Python 工程", "Python (requirements/pyproject)", _DEV_CAT, "Python工程", "检测到 Python 工程依赖配置文件", 0.92),
            ("cmakelists.txt" in direct_files_lower, "开发工程集体", "C/C++ CMake", "C/C++ (CMakeLists.txt)", _DEV_CAT, "C_CPP工程", "检测到 CMakeLists.txt 构建清单，属于 C/C++ 工程整体", 0.94),
            (any(f.endswith((".sln", ".csproj", ".vbproj")) for f in direct_files_lower), "开发工程集体", ".NET/C# 工程", ".NET Solution/Project", _DEV_CAT, "DotNet工程", "检测到 .sln/.csproj 解决方案文件，属于 .NET 开发工程整体", 0.94),
            ("build.gradle" in direct_files_lower or "build.gradle.kts" in direct_files_lower, "开发工程集体", "Gradle 工程", "Gradle Project", _DEV_CAT, "Java工程", "检测到 build.gradle 构建清单，属于 Java/Kotlin/Android 工程整体", 0.94),
            ("pubspec.yaml" in direct_files_lower, "开发工程集体", "Flutter/Dart", "Flutter (pubspec.yaml)", _DEV_CAT, "移动开发", "检测到 pubspec.yaml，属于 Flutter/Dart 工程整体", 0.94),
            (("assets" in direct_dirs_lower and "projectsettings" in direct_dirs_lower) or "project.godot" in direct_files_lower, "开发工程集体", f"{'Godot' if 'project.godot' in direct_files_lower else 'Unity'} 工程", f"{'Godot' if 'project.godot' in direct_files_lower else 'Unity'} Game Project", "游戏娱乐与资产 (Games & Entertainment)", "游戏工程", f"检测到 {'Godot' if 'project.godot' in direct_files_lower else 'Unity'} 引擎工程结构，整盘原子保全", 0.96),
            (".obsidian" in direct_dirs_lower, "业务实体集体", "Obsidian 知识库", "Obsidian Vault", "文档报表与账套 (Docs & Business)", "知识文档", "检测到 .obsidian 配置目录，属于不可拆分个人知识库整体", 0.96),
            (".git" in direct_dirs_lower, "开发工程集体", "Git 仓库工程", "Git Working Repository", _DEV_CAT, "代码仓库", "检测到根目录包含 .git 版本库，判定为完整代码工程集体，杜绝源码碎片散落", 0.95),
        ):
            if cond:
                return cls._make_collective(
                    dname, ctype, f"{dname} ({sw_suf})", sig, cat, f"{sub_pref}/{clean_n}", reason, confidence=conf
                )

        # 4. 独立绿色软件主程序与伴生运行时特征
        STRONG_APP_COMPANION_DIRS = {
            "_internal", "internal", "runtime", "resources", "res", "locales",
            "plugins", "platforms", "modules", "lib", "libs", "bin",
            "share", "translations", "jre", "jdk", "monobleedingedge",
            "swiftshader", "electron", "组件", "插件", "模块", "部件"
        }
        has_companion_folder = any(dn in STRONG_APP_COMPANION_DIRS for dn in direct_dirs_lower)
        has_sub_dll = False
        if not has_accompanying_dll:
            for d_entry in direct_dir_entries[:12]:
                try:
                    with os.scandir(d_entry.path) as sub_it:
                        if any(sub_e.is_file(follow_symlinks=False) and sub_e.name.lower().endswith((".dll", ".pyd", ".so", ".asar", ".pak")) for sub_e in sub_it):
                            has_sub_dll = True
                            break
                except (OSError, PermissionError):
                    pass

        if not exe_files and "bin" in direct_dirs_lower:
            try:
                with os.scandir(str(p / "bin")) as it_bin:
                    for entry in it_bin:
                        if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".exe"):
                            exe_files.append(Path(entry.path))
                            has_companion_folder = True
            except (OSError, PermissionError):
                pass

        if exe_files:
            helper_pattern = re.compile(r"^(unins\w*|uninstall|setup|install|update|crashpad\w*|elevate)\.exe$", re.I)
            non_installer_exes = [e for e in exe_files if not helper_pattern.match(e.name) and not INSTALLER_PATTERN.search(e.name)]
            has_pyinstaller = ("_internal" in direct_dirs_lower) or ("base_library.zip" in direct_files_lower)
            if not non_installer_exes and not has_accompanying_dll and not has_pyinstaller and not has_sub_dll:
                return None

            main_exes = non_installer_exes or [e for e in exe_files if not helper_pattern.match(e.name)] or exe_files
            if len(main_exes) >= 2:
                distinct_products = set()
                try:
                    from app.core.metadata_extractor import MetadataExtractorFactory
                    for me in main_exes[:10]:
                        s_name_base = re.sub(r'[\d._\-]+$', '', (MetadataExtractorFactory.extract(str(me)).software_name or me.stem).strip().lower()).strip()
                        if len(s_name_base) >= 2:
                            distinct_products.add(s_name_base)
                except Exception:
                    pass
                if len(distinct_products) >= 2:
                    return None

            best_exe = next((e for e in main_exes if e.stem.lower() in dname_lower or dname_lower in e.stem.lower()), main_exes[0])
            prod_title, file_desc = _extract_pe_version_info(str(best_exe))
            sw_name = prod_title or file_desc or best_exe.stem
            name_matches_dir = best_exe.stem.lower() in dname_lower or dname_lower in best_exe.stem.lower()
            has_lnk_or_asar = (p / f"{best_exe.stem}.lnk").exists() or (p / "electron.asar").exists()

            if any(k in dname_lower for k in ("安装包", "安装程序", "软件下载", "我的下载", "下载", "download", "downloads", "installer", "installers", "packages", "setup")):
                return None

            has_runtime = has_accompanying_dll or has_companion_folder or has_sub_dll or has_pyinstaller or has_lnk_or_asar
            if len(exe_files) >= 2 and not has_runtime and not name_matches_dir:
                return None

            if has_runtime or name_matches_dir:
                sig = f"PyInstaller 独立应用 ({best_exe.name})" if has_pyinstaller else f"独立应用 ({best_exe.name})"
                return cls._make_collective(
                    dname, "独立软件集体", sw_name, sig,
                    "软件安装与镜像 (Apps & Installers)", f"应用软件/{sanitize_subpath(sw_name)}",
                    f"检测到核心主程序 {best_exe.name} 及配套软件依赖/资源目录，判定为不可拆分独立软件整体",
                    primary_executable=best_exe.name, product_title=prod_title or file_desc or best_exe.name,
                    manifest_project_name=sw_name, confidence=0.98,
                )

        # 5. 财务/商务单据命名特征兜底
        if (
            not exe_files
            and any(k in dname for k in ("发票", "送货单", "对账单", "报销单", "明细", "账套", "对账", "流水", "清单"))
            and not re.search(r"(软件|app|tool|v\d+|_v\d+)", dname, re.I)
        ):
            return cls._make_collective(
                dname, "业务账套集体", f"{dname} (财务商务)", f"业务账套命名特征 ({dname})",
                "文档与电子书 (Documents & Books)", f"财务商务/{clean_n}",
                "目录名命中财务/商务单据关键特征，判定为业务账套不可拆分集体",
            )

        return None

    @classmethod
    def detect_app_for_path(cls, path_str: str) -> Dict[str, Any]:
        """
        基于路径特征、父级目录名称及特征标记文件，精准识别所属 App 或工具。
        若无法识别，则归为 '未识别工具/待分类'。
        """
        norm_path = os.path.normpath(path_str).lower()
        p = Path(path_str)

        # 0. 优先检测系统受保护核心目录与安全敏感凭证
        if is_system_critical_path(path_str):
            return {
                "app_name": "Windows 系统核心",
                "suggested_category": "系统关键/需人工确认",
                "reason": "系统受保护关键目录或底层核心文件",
                "confidence": 0.20,
                "risk_level": "高风险",
                "require_confirmation": True,
                "is_recognized": True
            }

        from app.core.organize_models import SENSITIVE_FILENAME_PATTERNS
        fname_lower = p.name.lower()
        if any(pattern.search(fname_lower) for pattern in SENSITIVE_FILENAME_PATTERNS):
            return {
                "app_name": "安全凭证与私钥",
                "suggested_category": "安全凭证与私钥",
                "reason": f"文件名 {p.name} 匹配安全凭证与敏感私钥特征",
                "confidence": 0.30,
                "risk_level": "高风险",
                "require_confirmation": True,
                "is_recognized": True
            }

        if p.suffix.lower() == ".raw" and any(k in fname_lower for k in ["dump", "memory", "segment", "hex", "bin"]):
            return {
                "app_name": "内存/底层二进制转储",
                "suggested_category": "未分类/待人工确认",
                "reason": "包含内存转储关键字与底层 raw 二进制特征",
                "confidence": 0.35,
                "risk_level": "需人工确认",
                "require_confirmation": True,
                "is_recognized": False
            }

        # 1. 优先匹配全局拓扑主路由表 (Master Routing Table - 遵循路由表主导准则)
        topo_master = TopologyRoutingTable.instance().match_master_rule(p.name)
        if topo_master:
            is_user_lock = (topo_master.provenance == KnowledgeProvenance.USER_CONFIRMED)
            return {
                "app_name": topo_master.pe_signature or p.stem,
                "suggested_category": topo_master.target_category,
                "reason": f"命中主路由规则 ({topo_master.provenance.value}): {topo_master.pattern}",
                "confidence": 0.98 if is_user_lock else 0.90,
                "risk_level": "低风险",
                "require_confirmation": False,
                "is_recognized": True,
                "recommended_subpath": topo_master.target_subpath_template
            }

        # 2. 其次匹配已知 App 规则库
        for rule in KNOWN_APP_PATTERNS:
            for pattern in rule["patterns"]:
                pattern_norm = os.path.normpath(pattern).lower()
                if pattern_norm in norm_path:
                    # 检查是否为关键系统受保护路径
                    if is_system_critical_path(path_str):
                        return {
                            "app_name": rule["app_name"],
                            "suggested_category": rule["category"],
                            "reason": f"{rule['rationale_template']} (受保护系统目录)",
                            "confidence": 0.45,
                            "risk_level": "需人工确认",
                            "require_confirmation": True,
                            "is_recognized": True
                        }
                    
                    return {
                        "app_name": rule["app_name"],
                        "suggested_category": rule["category"],
                        "reason": f"{rule['rationale_template']} (匹配路径特征: {pattern})",
                        "confidence": 0.95,
                        "risk_level": rule["default_risk"],
                        "require_confirmation": (rule["default_risk"] != "低风险"),
                        "is_recognized": True
                    }

        # 2. 检查父目录中是否存在标志性配置文件 (e.g. package.json, Cargo.toml)
        try:
            curr = p if p.is_dir() else p.parent
            for _ in range(3): # 向上探查最多 3 层
                if not curr or str(curr) == str(curr.parent):
                    break
                if (curr / "package.json").exists():
                    return {
                        "app_name": "Node.js / npm 项目",
                        "suggested_category": "开发项目工程/Node.js",
                        "reason": f"在父级目录 {curr.name} 中检测到 package.json 工程文件",
                        "confidence": 0.92,
                        "risk_level": "需人工确认",
                        "require_confirmation": True,
                        "is_recognized": True
                    }
                if (curr / "Cargo.toml").exists():
                    return {
                        "app_name": "Rust / Cargo 项目",
                        "suggested_category": "开发项目工程/Rust",
                        "reason": f"在父级目录 {curr.name} 中检测到 Cargo.toml 工程文件",
                        "confidence": 0.92,
                        "risk_level": "需人工确认",
                        "require_confirmation": True,
                        "is_recognized": True
                    }
                if (curr / "requirements.txt").exists() or (curr / "pyproject.toml").exists():
                    return {
                        "app_name": "Python 项目工程",
                        "suggested_category": "开发项目工程/Python",
                        "reason": f"在父级目录 {curr.name} 中检测到 Python 依赖定义文件",
                        "confidence": 0.90,
                        "risk_level": "需人工确认",
                        "require_confirmation": True,
                        "is_recognized": True
                    }
                curr = curr.parent
        except Exception:
            pass

        # 3. 启发式父目录探测 (例如 Downloads, Desktop, Documents, Videos, Pictures)
        from app.utils.file_helper import EXTENSION_CATEGORIES
        is_known_ext = any(p.suffix.lower() in ext_set for ext_set in EXTENSION_CATEGORIES.values())
        if not is_known_ext and p.suffix:
            return {
                "app_name": "未识别格式/待人工确认",
                "suggested_category": "未分类/待人工确认",
                "reason": f"未识别的文件格式 ({p.suffix})，需人工核对",
                "confidence": 0.35,
                "risk_level": "需人工确认",
                "require_confirmation": True,
                "is_recognized": False
            }

        parts_lower = [part.lower() for part in p.parts]
        if "downloads" in parts_lower or "desktop" in parts_lower or "documents" in parts_lower:
            from app.utils.file_helper import EXTENSION_CATEGORIES
            safe_download_categories = {"视频与音频", "压缩包与镜像", "安装包与程序", "文档与办公", "图像与设计", "代码与工程"}
            ext_category = None
            for cat_name, ext_set in EXTENSION_CATEGORIES.items():
                if p.suffix.lower() in ext_set:
                    ext_category = cat_name
                    break

            if ext_category and ext_category in safe_download_categories:
                return {
                    "app_name": "系统下载中心" if "downloads" in parts_lower else ("桌面快捷暂存" if "desktop" in parts_lower else "个人文档库"),
                    "suggested_category": "个人与通用/下载暂存" if "downloads" in parts_lower else ("个人与通用/桌面文件" if "desktop" in parts_lower else "个人与通用/文档库"),
                    "reason": f"位于用户个人常用目录，格式属于 {ext_category}",
                    "confidence": 0.85,
                    "risk_level": "低风险",
                    "require_confirmation": False,
                    "is_recognized": True
                }
            else:
                return {
                    "app_name": "未识别格式/待人工确认",
                    "suggested_category": "未分类/待人工确认",
                    "reason": f"文件扩展名 ({p.suffix}) 无法作为常规个人文件自动确认，需人工审核",
                    "confidence": 0.35,
                    "risk_level": "需人工确认",
                    "require_confirmation": True,
                    "is_recognized": False
                }

        # 4. 无法可靠识别所属 App 或工具
        return {
            "app_name": "未识别工具/待分类",
            "suggested_category": "未识别工具/待分类",
            "reason": f"未能明确匹配已知 App 签名或工具链特征 (父目录: {p.parent.name})",
            "confidence": 0.40,
            "risk_level": "需人工确认",
            "require_confirmation": True,
            "is_recognized": False
        }

    @classmethod
    def is_symlink_or_junction(cls, path_str: str) -> Tuple[bool, Optional[str]]:
        """
        检查是否为符号链接 (Symlink) 或 Windows NTFS 挂载目录 (Junction)。
        返回: (是否为链接, 实际指向目标路径)
        """
        try:
            p = Path(path_str)
            if p.is_symlink():
                target = os.readlink(path_str)
                return True, target
            
            # Windows Junction 检查 (通过 stat attributes 或 reparse point)
            if os.name == "nt" and os.path.exists(path_str):
                import ctypes
                FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
                attrs = ctypes.windll.kernel32.GetFileAttributesW(str(p))
                if attrs != -1 and (attrs & FILE_ATTRIBUTE_REPARSE_POINT):
                    return True, "NTFS Junction 挂载点"
        except Exception:
            pass
        return False, None

    @classmethod
    def _detect_umbrella_from_name(cls, name: str, known_umbrellas: Optional[Set[str]] = None) -> Optional[str]:
        """从文件或目录名称中检测匹配的泛目录关键词（用于游离孤儿散件归巢吸引）"""
        low = name.lower()
        if "live2d" in low:
            return "live2D"
        # 排除包含 setup, install, 软件, app 等应用安装程序关键字
        if "发票" in name and not any(k in low for k in ["setup", "install", "软件", "app", ".exe", "msi"]):
            return "发票"
        if known_umbrellas:
            for k in sorted(known_umbrellas, key=len, reverse=True):
                if len(k) >= 2 and k.lower() in low:
                    return k
        return None

    @classmethod
    def _normalize_umbrella_name(cls, top_dir: str, sub_name: str = "") -> Optional[str]:
        """规整源泛目录名称，去除末尾日期/版本后缀并归聚子级语义"""
        if not top_dir:
            return None

        topo_table = TopologyRoutingTable.instance()
        # 若 top_dir 命中原材料/中转容器 (如 共用文件, Downloads 等)，绝不可作为业务泛目录
        if topo_table.is_staging_bucket(top_dir):
            if sub_name and not topo_table.is_staging_bucket(sub_name):
                return cls._detect_umbrella_from_name(sub_name)
            return None

        low = top_dir.lower()
        if "live2d" in low:
            return "live2D"
        if "发票" in top_dir:
            return "发票"

        # 通用语义规整：去除末尾的日期、月份、版本号（如 '项目2025' -> '项目'，'发票9月' -> '发票'）
        base = re.sub(r'[\-_]?(?:20\d\d[-_]?\d*|v?\d+(?:\.\d+)*|\d+月).*$', '', top_dir, flags=re.I).strip()
        if base and len(base) >= 2:
            if topo_table.is_staging_bucket(base):
                return None
            return base
        return top_dir

    @classmethod
    def extract_source_umbrella(
        cls,
        item_path: str,
        scan_roots: Optional[List[str]] = None,
        known_umbrellas: Optional[Set[str]] = None
    ) -> Optional[str]:
        """
        从文件/目录路径提取所属的源泛目录锚点 (Source Umbrella Anchor)。
        例如：E:\\共用文件\\live2D\\西域舞女 -> 'live2D'
              E:\\共用文件\\发票\\7月发票 -> '发票'
              E:\\共用文件\\发票\\8月发票 -> '发票'
              E:\\共用文件\\08月送货单发票明细及汇总.xlsx -> '发票'
        """
        p = Path(item_path)
        norm_p_str = os.path.normpath(item_path)
        topo_table = TopologyRoutingTable.instance()

        # 1. 尝试匹配 scan_roots
        best_root = None
        if scan_roots:
            for r in scan_roots:
                if not r:
                    continue
                norm_r = os.path.normpath(r)
                if norm_p_str.lower().startswith(norm_r.lower()):
                    if best_root is None or len(norm_r) > len(best_root):
                        best_root = norm_r

        if best_root:
            try:
                rel = Path(norm_p_str).relative_to(Path(best_root))
                parts = rel.parts
                if len(parts) >= 2:
                    top_dir = parts[0]
                    sub_name = parts[1] if len(parts) > 1 else ""
                    return cls._normalize_umbrella_name(top_dir, sub_name)
                elif len(parts) == 1:
                    name = parts[0]
                    if topo_table.is_staging_bucket(name):
                        return None
                    detected = cls._detect_umbrella_from_name(name, known_umbrellas)
                    if detected:
                        return detected
                    try:
                        if (Path(best_root) / name).is_dir():
                            return cls._normalize_umbrella_name(name)
                    except Exception:
                        pass
            except Exception:
                pass

        # 2. 若未匹配到明确的 scan_root，回溯父目录层级推测
        if len(p.parts) >= 2:
            detected = cls._detect_umbrella_from_name(p.name, known_umbrellas)
            if detected:
                return detected
            if p.parent and len(p.parent.parts) >= 1:
                if topo_table.is_staging_bucket(p.parent.name) or topo_table.is_staging_bucket(str(p.parent)):
                    return None
                detected_parent = cls._detect_umbrella_from_name(p.parent.name, known_umbrellas)
                if detected_parent:
                    return detected_parent
                if len(p.parents) >= 2:
                    if topo_table.is_staging_bucket(p.parents[1].name) or topo_table.is_staging_bucket(str(p.parents[1])):
                        return None
                    detected_grand = cls._detect_umbrella_from_name(p.parents[1].name, known_umbrellas)
                    if detected_grand:
                        return detected_grand
                    return cls._normalize_umbrella_name(p.parent.name)

        return None

    @classmethod
    def reconcile_umbrella_consensus(
        cls,
        grouped_units: List[Dict[str, Any]],
        destination_root: str,
        options: Optional[OrganizeOptions] = None
    ) -> List[Dict[str, Any]]:
        """
        源路径同源同宿收敛器 (Cluster Consensus Reconciler)：
        对同一 source_umbrella (源泛目录锚点) 下的所有聚合单元与文件进行多数表决与同构保全，
        确保同源泛目录不分裂、同源同宿收敛到同一一级分类，且 recommended_subpath 保持同源泛目录基准。
        """
        if not grouped_units:
            return grouped_units

        dest_root_p = Path(destination_root)

        # 1. 按 source_umbrella 分组单元
        umbrella_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for unit in grouped_units:
            umb = unit.get("source_umbrella")
            # 排除已识别的独立软件集体与开发工程集体，App 主体不参与业务泛目录平移收敛
            c_info = unit.get("collective_info") or {}
            c_type = c_info.get("collective_type", "")
            if c_type in ["独立软件集体", "开发工程集体"]:
                continue
            if umb:
                umbrella_groups[umb].append(unit)

        # 2. 对每个泛目录集合执行共识收敛
        for umb, units in umbrella_groups.items():
            if not units:
                continue

            # 多数表决一级分类 (suggested_category)
            # 排除未分类/待确认项，优先采用具体业务分类
            cat_scores: Dict[str, float] = defaultdict(float)
            for u in units:
                cat = u.get("suggested_category", "")
                conf = float(u.get("confidence", 0.5))
                if cat and cat not in ["未分类/待人工确认", "未识别工具/待分类", "系统关键/需人工确认"]:
                    cat_scores[cat] += conf + 1.0  # 票数权重 + 置信度加成

            if cat_scores:
                consensus_cat = max(cat_scores.items(), key=lambda x: x[1])[0]
            else:
                consensus_cat = units[0].get("suggested_category", "文档与多媒体资产 (Docs & Media)")

            clean_umb = sanitize_subpath(umb)

            # 3. 将共识分类与泛目录子路径应用到同源的所有单元
            for u in units:
                old_cat = u.get("suggested_category", "")
                u["suggested_category"] = consensus_cat
                u["source_umbrella"] = umb
                u["recommended_subpath"] = clean_umb

                # 若分类发生收敛修正，记录佐证依据
                if old_cat != consensus_cat and old_cat not in ["", "未分类/待人工确认"]:
                    u["rationale"] = (u.get("rationale", "") + f" [同源泛目录 '{umb}' 共识收敛至 '{consensus_cat}']").strip()

                # 重新计算目标路径 (通过 ArchiveDestinationPath 彻底解决发票/发票重复段)
                root_p = Path(u["original_root"])
                is_dir = u.get("is_directory_group", False)

                dest_obj = ArchiveDestinationPath.build(
                    dest_root=dest_root_p,
                    category=consensus_cat,
                    subpath=clean_umb,
                    entity_name=root_p.name,
                    is_dir=is_dir
                )

                u["target_root"] = str(dest_obj)

                # 同步更新所有子项的目标路径
                for sub in u.get("sub_items", []):
                    sub_p_orig = sub.get("original_path", "")
                    if is_dir:
                        rel = sub.get("relative_path")
                        if not rel or rel == ".":
                            try:
                                rel = str(Path(sub_p_orig).relative_to(root_p))
                            except Exception:
                                rel = sub.get("name", Path(sub_p_orig).name)
                        sub["target_path"] = dest_obj.relative_join(rel)
                    else:
                        sub["target_path"] = dest_obj.relative_join(sub.get("name", Path(sub_p_orig).name))

        return grouped_units

    @staticmethod
    def _dominant_ext(items: List[Dict[str, Any]]) -> str:
        ext_counts: Dict[str, int] = defaultdict(int)
        for it in items:
            ext = Path(it.get("path") or it.get("original_path", "")).suffix.lower()
            if ext:
                ext_counts[ext] += 1
        return max(ext_counts.items(), key=lambda x: x[1])[0] if ext_counts else ""

    @classmethod
    def generate_heuristic_subpath(
        cls,
        group_key: str,
        items: List[Dict[str, Any]],
        app_info: Dict[str, Any],
        is_dir_group: bool,
        mode: OrganizeMode = OrganizeMode.COMPREHENSIVE,
        lang: str = "zh",
        source_umbrella: Optional[str] = None
    ) -> str:
        """根据整理模式与命名语言，生成高质量离线推荐多级子目录层级。"""
        is_en = (lang.lower() == "en")
        p = Path(group_key)

        if mode == OrganizeMode.BY_DATE:
            mtimes = []
            for it in items:
                m = it.get("mtime")
                if isinstance(m, (int, float)) and m > 0:
                    mtimes.append(m)
                else:
                    try:
                        fpath = it.get("path") or it.get("original_path", "")
                        if fpath and os.path.exists(fpath):
                            mtimes.append(os.path.getmtime(fpath))
                    except Exception:
                        pass
            if mtimes:
                import datetime
                dt = datetime.datetime.fromtimestamp(sorted(mtimes)[len(mtimes) // 2])
                return f"{dt.year}/{dt.strftime('%Y-%m')}"
            return "2026/2026-Q1"

        if mode == OrganizeMode.BY_PREFIX:
            names = [it.get("name", Path(it.get("path", "")).name) for it in items if it.get("name") or it.get("path")]
            if len(names) >= 2:
                prefix = re.sub(r'[\s_\-\.]+$', '', os.path.commonprefix(names)).strip()
                if len(prefix) >= 3 and not prefix.isdigit():
                    return sanitize_subpath(prefix)
            elif len(names) == 1 and names[0]:
                m = re.match(r'^([a-zA-Z\u4e00-\u9fa50-9]{3,})[_\-\s]', Path(names[0]).stem)
                if m:
                    return sanitize_subpath(m.group(1))

        if mode == OrganizeMode.BY_TYPE:
            top_ext = cls._dominant_ext(items)
            for exts, en_name, zh_name in (
                ((".pdf", ".doc", ".docx", ".wps", ".odt"), "Documents", "文档资料"),
                ((".xls", ".xlsx", ".csv", ".et"), "Spreadsheets", "财务表格"),
                ((".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".psd"), "Images", "图像图片"),
                ((".mp4", ".mkv", ".avi", ".mov", ".flv", ".mp3", ".wav"), "Media", "音视频"),
                ((".zip", ".rar", ".7z", ".tar", ".gz"), "Archives", "压缩包"),
                ((".exe", ".msi", ".iso", ".dmg"), "Installers", "安装程序"),
                ((".py", ".js", ".ts", ".html", ".css", ".java", ".cpp", ".rs", ".go"), "SourceCode", "代码工程"),
            ):
                if top_ext in exts:
                    return en_name if is_en else zh_name

        app_name = app_info.get("app_name", "")
        if mode == OrganizeMode.BY_APP and app_name and "未识别" not in app_name:
            return sanitize_subpath(app_name.split("(")[0].strip().replace("/", "-"))

        # 5. 综合整理模式：优先锚定源泛目录
        topo_table = TopologyRoutingTable.instance()
        if source_umbrella and not topo_table.is_staging_bucket(source_umbrella):
            clean_umb = sanitize_subpath(source_umbrella)
            if clean_umb and not topo_table.is_staging_bucket(clean_umb):
                return clean_umb

        names_text = (p.name + " " + " ".join(it.get("name", "") for it in items[:10])).lower()
        top_ext = cls._dominant_ext(items)
        is_installer_file = (not is_dir_group) and top_ext in {".exe", ".msi", ".dmg", ".pkg"}

        def _kw_hit(text: str, kws: Tuple[str, ...]) -> bool:
            for k in kws:
                if k.isascii() and len(k) <= 4 and k.isalpha():
                    if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", text):
                        return True
                elif k in text:
                    return True
            return False

        parent_candidate = p.name if p.is_dir() else p.parent.name
        parent_broad = cls.match_broad_container(parent_candidate) if not topo_table.is_staging_bucket(parent_candidate) else None
        if parent_broad and not is_installer_file:
            prefix = parent_broad[1]["subpath_prefix"]
            for kws, en_v, zh_suf in (
                (("invoice", "发票", "receipt", "报销", "税"), "Finance/Invoices", "发票"),
                (("contract", "合同", "agreement", "协议"), "Business/Contracts", "合同"),
                (("poster", "海报", "banner", "kv", "视觉"), "Design/Posters", "海报"),
                (("icon", "图标", "logo"), "Design/Icons", "图标"),
                (("paper", "论文", "查重"), "Docs/Thesis", "论文查重"),
            ):
                if _kw_hit(names_text, kws):
                    return en_v if is_en else f"{prefix}/{zh_suf}"

        if not is_installer_file:
            for kws, en_v, zh_v in (
                (("invoice", "发票", "receipt", "报销", "税"), "Finance/Invoices", "财务/发票"),
                (("送货单", "对账单", "财务", "经控", "guding", "固定资产", "明细及汇总", "核算"), "Finance/Accounting", "财务/送货单与台账"),
                (("it设备", "循环电脑", "电脑", "打印机", "复印机", "报价", "资产管理", "设备配备"), "Assets/IT_Hardware", "资产管理/IT设备与采购"),
                (("contract", "合同", "agreement", "协议"), "Business/Contracts", "商务/合同"),
                (("oa流程", "申请表", "交接表", "账号交接", "工作进展", "进展表", "备忘录"), "Office/Workflows", "办公/流程与协同"),
                (("resume", "简历", "cv"), "HR/Resumes", "人事/简历"),
                (("report", "汇报", "总结", "方案", "规划", "prd", "手册", "指南", "纪要"), "Office/Reports", "办公/方案汇报"),
                (("screenshot", "截图", "snip"), "Screenshots", "屏幕截图"),
                (("cache", "缓存", "dump", "temp", "临时", "scratch", "autosave"), "Caches/Temp", "缓存与临时"),
                (("log", "日志", "crash", "trace"), "Logs", "运行日志"),
                (("secret", "credential", "id_rsa", ".env", "token", "password", "key", "pem", "kdbx"), "Security/Credentials", "安全凭证/密钥"),
                (("system32", "kernel32", "syswow64", "bootmgfw", "ntdll", "regedit", "cmd.exe", "hosts"), "System/Components", "系统核心组件"),
            ):
                if _kw_hit(names_text, kws):
                    return en_v if is_en else zh_v

        # 独立单文件严禁把自身文件名（含副本/年份变体）当作子目录名（避免生成 1 文件 1 目录的碎片结构）
        if app_name and "未识别" not in app_name:
            from app.core.offline_rules import normalize_family_stem
            clean_app = sanitize_subpath(app_name.split("(")[0].strip().replace("/", "-"))
            stem_a = normalize_family_stem(clean_app).lower()
            stem_b = normalize_family_stem(p.stem).lower()
            if clean_app and (is_dir_group or (stem_a and stem_a != stem_b and clean_app.lower() != sanitize_subpath(p.stem).lower())):
                return clean_app

        for exts, en_v, zh_v in (
            ((".pdf", ".doc", ".docx", ".wps", ".odt", ".txt", ".md"), "Documents", "文档资料"),
            ((".xls", ".xlsx", ".csv", ".et"), "Spreadsheets", "财务表格"),
            ((".ppt", ".pptx", ".dps"), "Presentations", "演示汇报"),
            ((".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".psd", ".ai", ".cr2", ".arw"), "Media/Images", "媒体/图像设计"),
            ((".mp4", ".mkv", ".avi", ".mov", ".flv"), "Media/Videos", "媒体/视频素材"),
            ((".mp3", ".wav", ".flac", ".m4a"), "Media/Audio", "媒体/音频录音"),
            ((".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"), "Archives", "归档压缩包"),
            ((".exe", ".msi", ".dmg", ".pkg"), "Installers", "安装程序"),
            ((".iso", ".img"), "OS_Images", "系统镜像"),
            ((".py", ".js", ".ts", ".html", ".css", ".java", ".cpp", ".rs", ".go"), "SourceCode", "代码工程"),
            ((".log", ".tmp", ".dmp", ".dump"), "Logs_Temp", "日志与临时"),
        ):
            if top_ext in exts:
                return en_v if is_en else zh_v

        return ""

    @classmethod
    def group_files_by_parent_or_tool(
        cls,
        file_items: List[Dict[str, Any]],
        destination_root: str,
        options: Optional[OrganizeOptions] = None
    ) -> List[Dict[str, Any]]:
        """
        将散装文件列表按照“所属 App / 工具根目录”或“父目录树”聚合为整体处理单元。
        支持 OrganizeOptions（模式选择、中英文命名、内容抽样与细粒度子目录推荐）。
        """
        if options is None:
            options = OrganizeOptions()

        dest_root_path = Path(destination_root)
        
        # 解析扫描根集合 (scan_roots) 与已知泛目录索引
        scan_roots_set = set()
        for it in file_items:
            sr = it.get("scan_root")
            if sr:
                scan_roots_set.add(os.path.normpath(sr))
        if not scan_roots_set and file_items:
            all_valid_paths = [it.get("path") or it.get("original_path", "") for it in file_items if it.get("path") or it.get("original_path")]
            if all_valid_paths:
                try:
                    common_p = os.path.commonpath(all_valid_paths)
                    if common_p and len(Path(common_p).parts) > 1:
                        scan_roots_set.add(os.path.normpath(common_p))
                except Exception:
                    pass
        scan_roots_list = list(scan_roots_set)

        # 预先扫描发掘已存在的源泛目录集合 (known_umbrellas)
        known_umbrellas: Set[str] = set()
        for it in file_items:
            fpath = it.get("path") or it.get("original_path", "")
            if not fpath:
                continue
            umb = cls.extract_source_umbrella(fpath, scan_roots_list)
            if umb:
                known_umbrellas.add(umb)

        # 构建扫描文件集合内的项目工程根目录快速索引
        project_marker_names = {
            "package.json": ("Node.js", "代码项目与依赖 (Dev & Code)"),
            "cargo.toml": ("Rust / Cargo", "代码项目与依赖 (Dev & Code)"),
            "pyproject.toml": ("Python", "代码项目与依赖 (Dev & Code)"),
            "requirements.txt": ("Python", "代码项目与依赖 (Dev & Code)"),
            "pom.xml": ("Java / Maven", "代码项目与依赖 (Dev & Code)"),
            "build.gradle": ("Java / Gradle", "代码项目与依赖 (Dev & Code)"),
            "build.gradle.kts": ("Java / Gradle", "代码项目与依赖 (Dev & Code)"),
            "go.mod": ("Go / Golang", "代码项目与依赖 (Dev & Code)"),
            "cmakelists.txt": ("C++ / CMake", "代码项目与依赖 (Dev & Code)"),
            "dockerfile": ("Docker", "代码项目与依赖 (Dev & Code)"),
            "docker-compose.yml": ("Docker", "代码项目与依赖 (Dev & Code)"),
        }

        discovered_project_roots: Dict[str, Tuple[str, Tuple[str, str]]] = {}
        for it in file_items:
            fpath = it.get("path") or it.get("original_path", "")
            fname = (it.get("name") or Path(fpath).name).lower()
            if fname in project_marker_names:
                p = Path(fpath)
                p_parent = p.parent
                if p_parent and str(p_parent) != str(p_parent.parent):
                    discovered_project_roots[str(p_parent).lower()] = (str(p_parent), project_marker_names[fname])

        # 1. 查找每个文件所属的“最佳聚合根目录”
        file_to_group_root: Dict[str, str] = {}
        group_root_info: Dict[str, Dict[str, Any]] = {}

        common_container_names = {
            "downloads", "desktop", "documents", "misc", "finance", "contracts",
            "office", "videos", "audio", "assets", "installers", "design"
        }

        for item in file_items:
            fpath = item.get("path") or item.get("original_path", "")
            p = Path(fpath)

            # 0. 优先识别已被扫描层剪枝标记的“软件/工程/工具链原子集体”
            if item.get("is_directory_collective"):
                c_info = item.get("collective_info") or {}
                group_key = fpath
                file_to_group_root[fpath] = group_key
                group_root_info[group_key] = {
                    "root_path": group_key,
                    "is_directory_group": True,
                    "app_info": {
                        "app_name": c_info.get("software_name", item.get("name")),
                        "suggested_category": c_info.get("suggested_category", item.get("category", "代码项目与依赖 (Dev & Code)")),
                        "reason": c_info.get("reason", "识别为不可拆分独立软件/工程集体"),
                        "confidence": c_info.get("confidence", 0.95),
                        "risk_level": c_info.get("risk_level", "需人工确认"),
                        "require_confirmation": c_info.get("require_confirmation", True),
                        "is_recognized": True,
                        "recommended_subpath": c_info.get("recommended_subpath", ""),
                        "collective_info": c_info
                    },
                    "items": [item]
                }
                continue

            detected = cls.detect_app_for_path(fpath)
            
            # 尝试在祖先路径中定位工具根目录或工程根目录
            matched_tool_root = None
            matched_collective_info = None

            item_scan_root = item.get("scan_root")
            if not item_scan_root and scan_roots_list:
                for sr in scan_roots_list:
                    if fpath.lower().startswith(sr.lower()):
                        item_scan_root = sr
                        break

            # 1. 优先自顶向下检查祖先路径中最外层的“软件/工程集体”特征探测器 (detect_directory_collective)
            # 优先锚定最外层项目工程根，防止嵌套子工具(如 it-tool)被从父项目集体中撕裂 (严格限定在 scan_root 边界之内)
            for parent in reversed(list(p.parents)):
                if str(parent) == str(parent.parent) or len(parent.parts) <= 2:
                    continue
                if item_scan_root:
                    try:
                        parent.relative_to(Path(item_scan_root))
                    except ValueError:
                        continue
                c_cand = cls.detect_directory_collective(parent)
                if c_cand:
                    matched_tool_root = str(parent)
                    matched_collective_info = c_cand
                    detected = {
                        "app_name": c_cand.get("software_name", parent.name),
                        "suggested_category": c_cand.get("suggested_category", "代码项目与依赖 (Dev & Code)"),
                        "reason": c_cand.get("reason", f"在项目根目录 {parent.name} 中检测到软件/工程集体"),
                        "confidence": c_cand.get("confidence", 0.95),
                        "risk_level": c_cand.get("risk_level", "需人工确认"),
                        "require_confirmation": c_cand.get("require_confirmation", True),
                        "is_recognized": True,
                        "recommended_subpath": c_cand.get("recommended_subpath", ""),
                        "collective_info": c_cand
                    }
                    break

            # 2. 其次匹配已知 App 规则库 (例如 ~/.npm, ~/AppData/Local/pip/cache 等全局工具生态目录)
            if not matched_tool_root and detected["is_recognized"] and detected["app_name"] != "未识别工具/待分类":
                for parent in [p] + list(p.parents):
                    parent_str = str(parent)
                    for rule in KNOWN_APP_PATTERNS:
                        if rule["app_name"] == detected["app_name"]:
                            for pat in rule["patterns"]:
                                if pat.lower().strip("\\/") == parent.name.lower().strip("\\/"):
                                    matched_tool_root = parent_str
                                    break
                        if matched_tool_root:
                            break
                    if matched_tool_root:
                        break

            # 3. 再次匹配独立项目工程根目录索引
            if not matched_tool_root:
                for parent in [p] + list(p.parents):
                    if item_scan_root:
                        try:
                            parent.relative_to(Path(item_scan_root))
                        except ValueError:
                            continue
                    parent_str_lower = str(parent).lower()
                    if parent_str_lower in discovered_project_roots:
                        matched_proj_path, (proj_app, proj_cat) = discovered_project_roots[parent_str_lower]
                        matched_tool_root = matched_proj_path
                        if not detected["is_recognized"] or "未识别" in detected["app_name"]:
                            detected = {
                                "app_name": f"{proj_app}",
                                "suggested_category": proj_cat,
                                "reason": f"在父目录 {parent.name} 中检测到工程配置",
                                "confidence": 0.92,
                                "risk_level": "需人工确认",
                                "require_confirmation": True,
                                "is_recognized": True
                            }
                        break

            # 如果没有匹配到专门的工具根
            if matched_tool_root:
                group_key = matched_tool_root
                is_dir_group = True
            else:
                topo_table = TopologyRoutingTable.instance()
                p_parent_str = str(p.parent)
                p_parent_name = p.parent.name
                is_in_staging_container = (
                    topo_table.is_staging_bucket(p_parent_str, scan_roots=scan_roots_list) or
                    topo_table.is_staging_bucket(p_parent_name) or
                    p_parent_name.lower() in common_container_names or
                    len(p.parent.parts) <= 2 or
                    (item_scan_root and p_parent_str.lower() == item_scan_root.lower())
                )
                if not is_in_staging_container and p.parent and len(p.parent.parts) > 1:
                    group_key = str(p.parent)
                    is_dir_group = True
                else:
                    group_key = fpath
                    is_dir_group = False

            file_to_group_root[fpath] = group_key
            if group_key not in group_root_info:
                group_root_info[group_key] = {
                    "root_path": group_key,
                    "is_directory_group": is_dir_group,
                    "app_info": detected,
                    "items": []
                }
            group_root_info[group_key]["items"].append(item)

        # 为每个聚合单元计算源泛目录锚点 (source_umbrella) 并进行向心孤儿归巢 (Orphan Attraction)
        for group_key, gdata in group_root_info.items():
            c_info = gdata["app_info"].get("collective_info") or {}
            # 独立软件集体与开发工程集体作为独立App主体，不归入普通文件泛目录
            if c_info.get("collective_type") in ["独立软件集体", "开发工程集体"]:
                gdata["source_umbrella"] = None
                continue
            umb = cls.extract_source_umbrella(group_key, scan_roots_list, known_umbrellas)
            if not umb and not gdata["is_directory_group"] and gdata["items"]:
                first_name = gdata["items"][0].get("name", Path(group_key).name)
                umb = cls._detect_umbrella_from_name(first_name, known_umbrellas)
            gdata["source_umbrella"] = umb

        # 2. 生成结构化分组单元列表
        grouped_results: List[Dict[str, Any]] = []

        # 先按总大小从大到小排序，确保稳定编号
        sorted_keys = sorted(
            group_root_info.keys(),
            key=lambda k: sum(int(it.get("size", 0)) for it in group_root_info[k]["items"]),
            reverse=True
        )

        for idx, group_key in enumerate(sorted_keys):
            gdata = group_root_info[group_key]
            items_in_group = gdata["items"]
            root_p = Path(gdata["root_path"])
            app_info = gdata["app_info"]
            
            total_size = sum(int(it.get("size", 0)) for it in items_in_group)
            file_count = len(items_in_group)
            
            # 检查是否有符号链接
            is_link, link_target = cls.is_symlink_or_junction(gdata["root_path"])
            
            # 检查该组内是否有高风险文件或系统受保护文件
            has_critical = any(is_system_critical_path(it.get("path", "")) for it in items_in_group)
            
            if is_link:
                risk_level = "需人工确认"
                require_conf = True
                app_info["reason"] += f" (检测到挂载点/软链接: {link_target})"
                confidence = 0.50
            elif has_critical:
                risk_level = "高风险"
                require_conf = True
                app_info["reason"] += " (包含核心系统受保护路径)"
                confidence = 0.30
            else:
                risk_level = app_info["risk_level"]
                require_conf = app_info["require_confirmation"]
                confidence = app_info["confidence"]

            # 如果置信度低于阈值，强制要求人工确认
            if confidence < options.min_confidence:
                require_conf = True

            # 优先采用集体/软件已识别的推荐子路径 (如 应用软件/xxx)
            c_info = app_info.get("collective_info") or {}
            first_item = items_in_group[0] if items_in_group else {}
            group_metadata = first_item.get("metadata") or {}
            group_normalized_name = first_item.get("normalized_name") or ""
            if not group_metadata and gdata["is_directory_group"]:
                group_metadata = (c_info.get("metadata") or {})

            if c_info.get("recommended_subpath"):
                recommended_subpath = c_info["recommended_subpath"]
            elif group_metadata.get("domain_sector"):
                recommended_subpath = group_metadata.get("domain_sector")
            else:
                # 生成高质量的推荐子路径 (注入源泛目录锚点)
                recommended_subpath = cls.generate_heuristic_subpath(
                    group_key=group_key,
                    items=items_in_group,
                    app_info=app_info,
                    is_dir_group=gdata["is_directory_group"],
                    mode=options.mode,
                    lang=options.naming_language,
                    source_umbrella=gdata.get("source_umbrella")
                )

            # 建议目标路径 (通过 ArchiveDestinationPath 彻底消除相邻与包含重复嵌套，如发票/发票)
            cat_name = app_info["suggested_category"]
            dest_obj = ArchiveDestinationPath.build(
                dest_root=dest_root_path,
                category=cat_name,
                subpath=recommended_subpath,
                entity_name=root_p.name,
                is_dir=gdata["is_directory_group"]
            )
            target_base_dir = dest_obj.path

            # 内容样本抽取 (仅当明确开启时)
            content_samples = []
            if options.sample_content_enabled:
                for it in items_in_group[:2]:
                    fpath = it.get("path") or it.get("original_path", "")
                    sample = extract_file_content_sample(fpath, options.sample_content_max_bytes)
                    if sample:
                        content_samples.append({
                            "name": it.get("name", Path(fpath).name),
                            "sample": sample
                        })

            # 构建每个子项的原路径与目标相对路径
            sub_items_detail = []
            for it in items_in_group:
                it_path = it.get("path") or it.get("original_path", "")
                it_p = Path(it_path)
                try:
                    rel_to_root = it_p.relative_to(root_p) if gdata["is_directory_group"] else Path(it_p.name)
                except Exception:
                    rel_to_root = Path(it_p.name)
                
                target_file_path = target_base_dir / rel_to_root if gdata["is_directory_group"] else (target_base_dir / it_p.name)
                
                sub_items_detail.append({
                    "original_path": it_path,
                    "name": it.get("name", it_p.name),
                    "size": int(it.get("size", 0)),
                    "relative_path": str(rel_to_root),
                    "target_path": str(target_file_path),
                    "scan_root": it.get("scan_root", "")
                })

            file_count = sum(int(it.get("file_count", 1)) for it in items_in_group)
            group_unit = {
                "group_id": f"grp_{idx+1:04d}",
                "name": root_p.name or group_key,
                "original_root": gdata["root_path"],
                "scan_root": items_in_group[0].get("scan_root", "") if items_in_group else "",
                "source_umbrella": gdata.get("source_umbrella") or "",
                "target_root": str(target_base_dir),
                "is_directory_group": gdata["is_directory_group"],
                "is_symlink": is_link,
                "symlink_target": link_target or "",
                "app_name": app_info["app_name"],
                "suggested_category": cat_name,
                "recommended_subpath": recommended_subpath,
                "rationale": app_info["reason"],
                "confidence": confidence,
                "risk_level": risk_level,
                "require_confirmation": require_conf,
                "action": "归档" if not require_conf else "需确认",
                "file_count": file_count,
                "total_size": total_size,
                "content_samples": content_samples,
                "sub_items": sub_items_detail,
                "collective_info": app_info.get("collective_info"),
                "metadata": group_metadata,
                "normalized_name": group_normalized_name,
                "source": "离线规则"
            }
            grouped_results.append(group_unit)

        # 执行源路径同源同宿收敛与源路径同构保全
        grouped_results = cls.reconcile_umbrella_consensus(grouped_results, destination_root, options)
        return grouped_results
