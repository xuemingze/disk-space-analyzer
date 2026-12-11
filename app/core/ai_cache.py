"""Thread-safe SQLite + in-memory LRU semantic cache for AI audit & classification results.

Eliminates redundant LLM latency and token cost when re-auditing unchanged assets,
directories, or similar-version clusters under the same model & policy fingerprint.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Optional

AI_CACHE_DB_PATH = Path.home() / ".disk_space_analyzer" / "ai_audit_cache.db"


class AISemanticAuditCache:
    """
    两级（内存 LRU + SQLite WAL 持久化）AI 语义审核缓存引擎：
    - 内存层：微秒级命中（最大 1024 条）
    - 持久化层：跨会话复用历史高置信度 AI 决策，TTL 自动过期
    """

    _instance: Optional["AISemanticAuditCache"] = None
    _init_lock = threading.Lock()

    def __new__(cls, db_path: Path = AI_CACHE_DB_PATH):
        with cls._init_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._setup(db_path)
            return cls._instance

    def _setup(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._mem_lock = threading.Lock()
        self._mem_lru: "OrderedDict[str, tuple[float, Dict[str, Any]]]" = OrderedDict()
        self._mem_capacity = 1024
        self._hits = 0
        self._misses = 0

    def _get_conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_audit_cache (
                    cache_key TEXT PRIMARY KEY,
                    task_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_cache_exp ON ai_audit_cache(expires_at);")
            conn.commit()
            self._local.conn = conn
        return conn

    @staticmethod
    def build_key(task_type: str, model: str, fingerprint: Any) -> str:
        """构造稳定的 SHA-256 语义缓存键"""
        raw = json.dumps(
            {"t": task_type, "m": (model or "").strip().lower(), "f": fingerprint},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, cache_key: str) -> Optional[Dict[str, Any]]:
        now = time.time()
        # 1. 内存 LRU 快速命中
        with self._mem_lock:
            entry = self._mem_lru.get(cache_key)
            if entry is not None:
                exp_ts, data = entry
                if exp_ts > now:
                    self._mem_lru.move_to_end(cache_key)
                    self._hits += 1
                    return json.loads(json.dumps(data, ensure_ascii=False))
                self._mem_lru.pop(cache_key, None)

        # 2. SQLite 持久化层回源
        try:
            conn = self._get_conn()
            row = conn.execute(
                "SELECT payload_json, expires_at FROM ai_audit_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if row:
                payload_json, exp_ts = row
                if exp_ts > now:
                    parsed = json.loads(payload_json)
                    with self._mem_lock:
                        self._mem_lru[cache_key] = (exp_ts, parsed)
                        self._mem_lru.move_to_end(cache_key)
                        while len(self._mem_lru) > self._mem_capacity:
                            self._mem_lru.popitem(last=False)
                        self._hits += 1
                    return json.loads(payload_json)
                conn.execute("DELETE FROM ai_audit_cache WHERE cache_key = ?", (cache_key,))
                conn.commit()
        except Exception:
            pass

        with self._mem_lock:
            self._misses += 1
        return None

    def put(
        self,
        cache_key: str,
        value: Dict[str, Any],
        task_type: str = "generic",
        ttl_seconds: int = 7 * 24 * 3600,
    ) -> None:
        if not isinstance(value, dict):
            return
        now = time.time()
        exp_ts = now + max(60, int(ttl_seconds))
        try:
            payload_json = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            with self._mem_lock:
                self._mem_lru[cache_key] = (exp_ts, json.loads(payload_json))
                self._mem_lru.move_to_end(cache_key)
                while len(self._mem_lru) > self._mem_capacity:
                    self._mem_lru.popitem(last=False)

            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO ai_audit_cache (cache_key, task_type, payload_json, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    task_type = excluded.task_type,
                    payload_json = excluded.payload_json,
                    expires_at = excluded.expires_at,
                    created_at = excluded.created_at;
                """,
                (cache_key, task_type, payload_json, exp_ts, now),
            )
            conn.commit()
        except Exception:
            pass

    def get_stats(self) -> Dict[str, int]:
        with self._mem_lock:
            return {"hits": self._hits, "misses": self._misses, "mem_entries": len(self._mem_lru)}

    def clear(self) -> None:
        with self._mem_lock:
            self._mem_lru.clear()
            self._hits = 0
            self._misses = 0
        try:
            conn = self._get_conn()
            conn.execute("DELETE FROM ai_audit_cache;")
            conn.commit()
        except Exception:
            pass


ai_audit_cache = AISemanticAuditCache()
