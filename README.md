# 🚀 Disk Space Panorama Analyzer & AI Smart Governance System

[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20(64--bit)-blueviolet.svg)](https://www.microsoft.com/windows)
[![Release: v2.0.7](https://img.shields.io/badge/Release-v2.0.7-orange.svg)](https://github.com/xuemingze/disk-space-analyzer/releases/latest)
[![AI Engine: BFS AI Adjudication](https://img.shields.io/badge/AI%20Engine-BFS%20Level--by--Level-F08328.svg)](#️-ai-llm-api-configuration-essential-since-v205)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![GUI: PySide6 / Qt6](https://img.shields.io/badge/GUI-Warm%20Light%20Qt6-blue.svg)](https://pypi.org/project/PySide6/)
[![Test Suite: 232+ Passed](https://img.shields.io/badge/Tests-232%2B%20Passing-brightgreen.svg)](./tests/)

> **A high-performance Windows desktop client for deep disk space analysis, BFS level-by-level AI collective adjudication, one-click smart archiving, and storage lifecycle governance.**  
> Say goodbye to red C: drive alerts, fragmented app/project folders, and duplicated gigabytes eating your disk.  
> **Warm Light + Orange overview dashboard, portable zero-install distribution, real-time progress bars, and live streaming task logs.**

[English Manual](./README.md) | [中文使用手册](./README_ZH.md)

> [!IMPORTANT]
> **v2.0.5 Architecture Notice — AI API Required for Core Engine**:  
> Starting from **`v2.0.5`**, every scanning module across the app (Panorama Scan, File Organizer, Automation Center, and Dedup & Merge) is unified under the new **BFS Level-by-Level AI-Guided Collective Adjudication** engine. Instead of only running at the final reporting stage, AI participates from the root directory downward—judging each folder's category and whether it is an indivisible collective (immediately sealing & pruning collectives, while expanding non-collective containers to the next level in a BFS loop), boosting collective accuracy by **50%+** in real-world testing.  
> **Configuring an OpenAI-compatible AI API (Base URL / API Key / Model) is therefore essential starting in `v2.0.5`** (paired with a 2-tier semantic cache and 0ms hard-manifest fast-path for speed and minimal token usage; falls back safely to local heuristic rules if unconfigured).

---

## ✨ What's New in v2.0.7

- **🌐 19-Category Software Platform Catalog & Path Inference (`software_platform_catalog.json`)**: Integrates 1,640+ software names and 930+ derived path aliases (`path_aliases`) with boundary-safe normalization and program-signal verification—delivering 0-token fast classification while avoiding false positives on pure document folders.
- **🤖 Bidirectional AI Knowledge Feedback & Real-Time App Manager Sync**:
  - Restructured **App Manager** into an expandable sidebar sub-menu: **User Precipitated (用户沉淀)**, **System Self-Check (系统自查)**, and **Platform Crawler (软件下载平台抓取)** with both **Manual Crawl** and **Scheduled Auto-Update** (daily / 7-day / 30-day).
  - Removed noisy scan-to-app-manager sinking; added **Batch AI Judge (`🤖 批量研判`)**, **Select All**, pagination, and real-time sync from AI Insight dialogs directly back into the table and platform knowledge base.
- **⚡ C: Drive Deep-Scan Pruning & Zero-Freeze 100k+ Table**:
  - AI adjudication caps cleanly at depth 4; depth 5+ automatically prunes unrelated folders/files and retains only software installers/archives (`.exe`/`.msi`/`.zip`/`.7z`/`.rar`) and Office documents.
  - 0ms fast-sealing for C: drive cache/data containers (`DXCache`/`GLCache`/`Code Cache`/`uv`/`pip`/`npm`/`WindowsApps`/`Packages`/`Search`) plus Qsync/Synology/Syncthing sync metadata ignoring.
  - Streamlined result columns (removed Panorama Category & Dedup Group, moved Modified Time forward) and eliminated `beginResetModel()` stalls on 100,000+ row selections.
- **🛡️ Atomic Config Recovery & Auto-Saved LLM Verification**: `ConfigManager` now uses `RLock` + `fsync` + `os.replace` atomic writes with automatic `.bak` self-healing; Settings automatically persists verified LLM API credentials right after a successful connection test or model fetch.

---

## 📥 Quick Download & 10-Second Setup

No Python installation or external dependencies required:

| Package Type | Highlights & Best For | Download |
| :--- | :--- | :---: |
| **`DiskSpaceAnalyzer-2.0.7-win64-portable.zip`** | **⭐ Recommended (Portable Zip)**. Extract anywhere and run `DiskSpaceAnalyzer.exe` with zero system clutter. | [⬇️ Download v2.0.7 Portable Zip](https://github.com/xuemingze/disk-space-analyzer/releases/latest/download/DiskSpaceAnalyzer-2.0.7-win64-portable.zip) |
| **`DiskSpaceAnalyzer-2.0.7-win64.exe`** | **Single-File Executable**. Zero-extraction standalone Windows binary. | [⬇️ Download v2.0.7 Single EXE](https://github.com/xuemingze/disk-space-analyzer/releases/latest/download/DiskSpaceAnalyzer-2.0.7-win64.exe) |

* 🖥️ **OS Support**: Windows 10 / 11 (64-bit);
* 🔑 **First-Run Setup**: Open **⚙️ Settings** on the left sidebar and enter an OpenAI-compatible AI API (DeepSeek, MiniMax, Qwen, OpenAI, or local Ollama) to unlock v2.0.5's full **BFS Level-by-Level AI Collective Adjudication**;
* 🔒 **Safety Guarantees**: Cleanup defaults to the **Windows Recycle Bin**; archiving creates **one-click rollback snapshots**; critical system directories are permanently protected.

---

## ⚙️ AI LLM API Configuration (Essential Since v2.0.5)

> [!WARNING]
> **Starting in `v2.0.5`, an OpenAI-compatible AI API is essential to unlock the BFS Level-by-Level AI Collective Adjudication engine.**  
> Built-in **2-tier semantic caching (Memory LRU + SQLite)** and **0ms hard-manifest fast-paths** ensure repeat scans hit cache with near-zero token cost.

```text
Open "Settings" on sidebar ──► Enter Base URL & API Key ──► Fetch Models & Test ──► Save
```

1. Click **"⚙️ Settings"** in the left navigation bar;
2. **Base URL**: Enter any OpenAI-compatible endpoint, such as:
   * DeepSeek: `https://api.deepseek.com/v1`
   * MiniMax: `https://api.minimaxi.com/v1`
   * Qwen (DashScope): `https://dashscope.aliyuncs.com/compatible-mode/v1`
   * Local Ollama: `http://localhost:11434/v1`
   * Official OpenAI: `https://api.openai.com/v1`
3. **API Key**: Enter your provider's API key;
4. Click **"🔄 Fetch Available Models"** and pick a fast, capable model;
5. Click **"⚡ Test Connection"** and **"Save Settings"**.

---

## 📖 5 Core Usage Workflows

### 1. Panorama Space Analysis & One-Click Archive / Safe Cleanup

```text
Select Drive/Folder ──► Click "Scan" (BFS AI Loop) ──► Review Results & Live Logs ──► "One-Click Archive" or "Clean"
```

1. **Overview Dashboard**: Launch directly into the overview card and click **"Scan"**, or toggle **"Scan Config ▾"** to pick drives, custom folders, default archive directory, and the **"AI Level-by-Level Collective Adjudication"** option (enabled by default);
2. **Live Progress & Streaming Logs**: Watch real-time percentage & phase updates from second 1, or open **Task Manager → View Logs** to inspect every BFS level's AI decisions and cache hits live;
3. **Review & Govern**: Inspect Space Distribution charts, Global Assets, Duplicates, Reclaimable Items, and Top 100 Large Assets:
   * **One-Click Archive**: Moves checked files and intact collectives in background threads according to AI-planned subpaths with full rollback snapshots;
   * **Clean Selected**: Safely sends redundant junk to the Windows Recycle Bin by default.

---

### 2. AI Smart File Organization

```text
Sidebar "File Organizer" ──► Pick Source & Archive Root ──► BFS AI Scan & Plan ──► Preview/Edit ──► Execute
```

1. Open **File Organizer** from the sidebar and select cluttered folders (e.g., `Downloads` or `Desktop`);
2. The unified **BFS AI scanner** seals intact apps/projects while planning clean 2~3 level directory hierarchies for loose files;
3. Review every proposed path in the preview dialog (`Double-Click` or **`F2`** to edit in-place) before confirming execution.

---

### 3. Zero-Space Duplicate Merging (NTFS Hardlinks)

```text
Sidebar "Dedup & Merge" ──► Add Folders ──► 3-Tier Concurrent Hashing ──► "NTFS Hardlink Merge" ──► Execute
```

1. Open **Dedup & Merge** and select one or more directories;
2. Protected by the unified BFS AI scanner so app collectives aren't broken, followed by `Size Pre-filter ➔ Partial Hash ➔ Concurrent Full Hash + SQLite Cache`;
3. Choose **NTFS Hardlink Merge** (reclaims physical storage immediately while keeping files usable at all original paths), Safe Archive, or Recycle Bin isolation.

---

### 4. App Manager & Auto-Sinking App Topology

```text
Any Full Scan Completes ──► New Collectives Auto-Sink ──► Inspect/Manage in "App Manager"
```

1. **App Manager** unifies 4 sources of application & collective topology: **Windows Registry**, **System Built-in**, **AI Auto-Sunk (`AI扫描下沉`)**, and **User Custom Rules**;
2. Whenever a full scan completes, newly identified portable apps, games, dev repos, and asset packs automatically sink into the topology store (excluding temporary/cache folders) and refresh live;
3. Double-click any entry to open its folder, run AI insights, or remove unwanted auto-sunk entries.

---

### 5. Automation Center (Quick Organize / Scheduler / Watcher)

All Automation Center submodules now share the unified **BFS Level-by-Level AI Collective Adjudication** engine:

1. **⚡ Quick Organize**: One-click cards for **Desktop**, **Downloads**, **Documents**, and **Pictures**, running asynchronously in the background with a live **execution progress bar & cancel button** at the bottom before opening the preview confirmation dialog;
2. **⏰ Scheduled Tasks**: Periodic directory inspections generating AI-backed proposals or safe archival;
3. **🛡️ Directory Watcher**: Monitors folders for newly settled files (reusing semantic cache at 0ms for steady-state polling) and proposes cleanups once I/O locks clear;
4. **🔒 In-Use Guard**: Skips files locked by active processes or Office/WPS temporary lock files;
5. **🌐 AI Audit & Topology Routing**: Inspect and manage the 3-tier routing knowledge base (`User Confirmed P1 ➔ AI Learned P2 ➔ System Built-in P3`).

---

## 💡 Shortcuts & Tips

| Action / Shortcut | Where | Description |
| :--- | :--- | :--- |
| **`F2`** or **Double-Click** | Table Column 3 (Planned Path) | Edit the planned archive subpath in-place and persist as a custom rule |
| **Double-Click** | Other Table Columns / App Manager | Reveal and highlight the file or folder in Windows File Explorer |
| **Right-Click** | Any Table Row | Open quick actions (One-Click Archive, Cascade Category, Promote to Collective, Open Folder) |
| **Multi-Token Search** | Table Filter Box | Instant space-separated `AND` filtering (e.g., `cache .mp4`) |
| **Maximize Tab / `Esc`** | Top-Right Tab Button | Expand data tables to fullscreen; press `Esc` to restore |

---

## ❓ FAQ

#### Q1: Can v2.0.5 run without an AI API?
> **A: It will safely fall back to local heuristics, but configuring an AI API is strongly recommended (essential for the core experience).**  
> Starting in `v2.0.5`, the **BFS Level-by-Level AI Collective Adjudication** loop relies on an OpenAI-compatible LLM API (including affordable providers or local Ollama) to judge folder collectives from root to leaf, improving accuracy by 50%+. Repeat scans hit the built-in 2-tier semantic cache at 0 token cost.

#### Q2: Is it safe to clean or archive files?
> **A: Yes.** Critical Windows system paths are permanently whitelisted, cleanup moves items to the Recycle Bin by default, and One-Click Archive writes rollback snapshots for one-click restoration.

#### Q3: Where are runtime logs stored?
> **A:** Live task logs stream directly inside **Task Manager → View Logs**; persistent log files and crash dumps are saved under `logs/` (`app.log`, `error.log`).

---

## 📄 License

Distributed under the [MIT License](LICENSE).
