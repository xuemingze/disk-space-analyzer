"""
AI Token 实时计量与本地省 Token 统计引擎（线程安全 + JSON 持久化 + 实时信号通知）。
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


class TokenUsageTracker:
    """记录每次 AI 调用的 prompt/completion/total tokens 以及缓存/离线省下的 tokens。"""

    def __init__(self, store_path: Optional[Path] = None):
        self._lock = threading.Lock()
        self._store_path = store_path or (Path.home() / ".disk_space_analyzer" / "token_usage.json")
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []
        self._history: List[Dict[str, Any]] = []
        self._saved_tokens_today: int = 0
        self._saved_date: str = datetime.now().strftime("%Y-%m-%d")
        self._load()

    def _load(self):
        try:
            if self._store_path.exists():
                data = json.loads(self._store_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._history = list(data.get("history") or [])[-80:]
                    today = datetime.now().strftime("%Y-%m-%d")
                    if data.get("saved_date") == today:
                        self._saved_tokens_today = int(data.get("saved_tokens_today") or 0)
        except Exception:
            self._history = []

    def _save(self):
        try:
            self._store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "saved_date": self._saved_date,
                "saved_tokens_today": self._saved_tokens_today,
                "history": self._history[-80:],
            }
            self._store_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def subscribe(self, cb: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def unsubscribe(self, cb: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if cb in self._listeners:
                self._listeners.remove(cb)

    def _notify(self, snap: Dict[str, Any]):
        with self._lock:
            cbs = list(self._listeners)
        for cb in cbs:
            try:
                cb(snap)
            except Exception:
                pass

    def record_usage(
        self,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        task_desc: str = "",
        model: str = "",
    ) -> Dict[str, Any]:
        tot = int(total_tokens or (int(prompt_tokens) + int(completion_tokens)))
        if tot <= 0:
            return self.get_snapshot()
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            if self._saved_date != today:
                self._saved_date = today
                self._saved_tokens_today = 0
            self._history.append({
                "ts": time.time(),
                "date": today,
                "prompt": int(prompt_tokens),
                "completion": int(completion_tokens),
                "total": tot,
                "task": task_desc[:30],
                "model": model[:30],
            })
            if len(self._history) > 80:
                self._history = self._history[-80:]
            self._save()
        snap = self.get_snapshot()
        self._notify(snap)
        return snap

    def record_saved(self, estimated_tokens: int = 120) -> Dict[str, Any]:
        if estimated_tokens <= 0:
            return self.get_snapshot()
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            if self._saved_date != today:
                self._saved_date = today
                self._saved_tokens_today = 0
            self._saved_tokens_today += int(estimated_tokens)
            self._save()
        snap = self.get_snapshot()
        self._notify(snap)
        return snap

    def get_snapshot(self) -> Dict[str, Any]:
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            today_pts = [h for h in self._history if h.get("date") == today]
            today_total = sum(int(h.get("total", 0)) for h in today_pts)
            all_total = sum(int(h.get("total", 0)) for h in self._history)
            points = [int(h.get("total", 0)) for h in self._history[-24:]]
            # 累计曲线（展示消耗走势）
            cum_points: List[int] = []
            running = 0
            for v in points:
                running += v
                cum_points.append(running)
            last_item = self._history[-1] if self._history else {}
            return {
                "today_tokens": today_total,
                "recent_total_tokens": all_total,
                "saved_tokens_today": self._saved_tokens_today if self._saved_date == today else 0,
                "call_count_today": len(today_pts),
                "points": points,
                "cum_points": cum_points,
                "last_task": last_item.get("task", ""),
                "last_tokens": int(last_item.get("total", 0) or 0),
            }


token_usage_tracker = TokenUsageTracker()
