"""SQLite 分层记忆与双库防幻觉引擎（已确认记忆 vs 待审核候选记忆 + 自演化照护规则）。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


BASELINE_CONFIRMED: List[Dict[str, str]] = [
    {
        "category": "亲友关系",
        "title": "大侄女小敏",
        "content": "住在城南，上周来看望过陈爷爷并带了桃酥",
    },
    {
        "category": "生活偏好",
        "title": "戏曲爱好",
        "content": "最爱听越剧《梁祝·十八相送》，黄昏焦躁时听戏能很快安心",
    },
    {
        "category": "物品位置",
        "title": "老花镜",
        "content": "平时习惯放在客厅靠阳台的红木小茶几上",
    },
    {
        "category": "照护禁忌",
        "title": "尊严底线",
        "content": "非常反感别人说他“记性不好”或直接纠错，沟通要顺势共情、平等尊重",
    },
]

BASELINE_RULES: List[Dict[str, str]] = [
    {
        "rule_text": "情绪稳定优先于事实纠错，绝不生硬反驳或使用命令式、幼儿化语气",
        "source": "系统基线",
    },
    {
        "rule_text": "涉及用药剂量调整或疾病诊断时必须礼貌拦截，仅可读包装说明并建议核对医嘱",
        "source": "安全基线",
    },
    {
        "rule_text": "黄昏情绪低落或独处焦躁时，优先柔声安抚并建议播放越剧《梁祝》配合2700K暖光",
        "source": "亲情档案",
    },
]


class MemoryStore:
    """管理个人分层记忆、候选审核队列、自演化规则与事件日志。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._seed_if_empty()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS confirmed_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidate_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_utterance TEXT NOT NULL,
                    conflict_note TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS care_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rule_text TEXT NOT NULL,
                    source TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS event_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    detail_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _seed_if_empty(self) -> None:
        with self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM confirmed_memories").fetchone()[0]
            rules_count = conn.execute("SELECT COUNT(*) FROM care_rules").fetchone()[0]
            now = _now()
            if count == 0:
                for item in BASELINE_CONFIRMED:
                    conn.execute(
                        "INSERT INTO confirmed_memories (category, title, content, updated_at) VALUES (?, ?, ?, ?)",
                        (item["category"], item["title"], item["content"], now),
                    )
            if rules_count == 0:
                for r in BASELINE_RULES:
                    conn.execute(
                        "INSERT INTO care_rules (rule_text, source, active, created_at) VALUES (?, ?, 1, ?)",
                        (r["rule_text"], r["source"], now),
                    )

    def reset_to_baseline(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM confirmed_memories")
            conn.execute("DELETE FROM candidate_memories")
            conn.execute("DELETE FROM care_rules")
            conn.execute("DELETE FROM event_logs")
        self._seed_if_empty()
        self.log_event("system", "记忆库与照护规则已重置为陈爷爷初始基线")

    def list_confirmed(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, category, title, content, updated_at FROM confirmed_memories ORDER BY id DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def list_candidates(self, status: Optional[str] = "pending") -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT id, category, title, content, source_utterance, conflict_note, status, created_at "
                    "FROM candidate_memories WHERE status = ? ORDER BY id DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, category, title, content, source_utterance, conflict_note, status, created_at "
                    "FROM candidate_memories ORDER BY id DESC"
                ).fetchall()
            return [dict(r) for r in rows]

    def list_rules(self, active_only: bool = True) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if active_only:
                rows = conn.execute(
                    "SELECT id, rule_text, source, active, created_at FROM care_rules WHERE active = 1 ORDER BY id DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, rule_text, source, active, created_at FROM care_rules ORDER BY id DESC"
                ).fetchall()
            return [dict(r) for r in rows]

    def list_logs(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, event_type, summary, detail_json, created_at FROM event_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                try:
                    d["detail"] = json.loads(d.pop("detail_json") or "{}")
                except Exception:
                    d["detail"] = {}
                result.append(d)
            return result

    def log_event(
        self, event_type: str, summary: str, detail: Optional[Dict[str, Any]] = None
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO event_logs (event_type, summary, detail_json, created_at) VALUES (?, ?, ?, ?)",
                (event_type, summary, json.dumps(detail or {}, ensure_ascii=False), _now()),
            )
            return int(cur.lastrowid)

    def add_candidate(
        self,
        category: str,
        title: str,
        content: str,
        source_utterance: str,
    ) -> Optional[Dict[str, Any]]:
        """新增候选记忆，自动去重并标注与已确认记忆的冲突。"""
        title = title.strip()
        content = content.strip()
        if not title or not content:
            return None

        with self._connect() as conn:
            # 检查是否已有完全相同的待审核候选或已确认记忆
            dup_cand = conn.execute(
                "SELECT id FROM candidate_memories WHERE status = 'pending' AND title = ? AND content = ?",
                (title, content),
            ).fetchone()
            if dup_cand:
                return None

            dup_conf = conn.execute(
                "SELECT id, content FROM confirmed_memories WHERE title = ?",
                (title,),
            ).fetchone()
            conflict_note = ""
            if dup_conf:
                if dup_conf["content"] == content:
                    return None
                conflict_note = f"将更新原记忆：「{dup_conf['content']}」"

            cur = conn.execute(
                "INSERT INTO candidate_memories (category, title, content, source_utterance, conflict_note, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                (category, title, content, source_utterance, conflict_note, _now()),
            )
            new_id = int(cur.lastrowid)
            row = conn.execute(
                "SELECT id, category, title, content, source_utterance, conflict_note, status, created_at "
                "FROM candidate_memories WHERE id = ?",
                (new_id,),
            ).fetchone()

        self.log_event(
            "memory_candidate",
            f"冷路径异步提取候选记忆：【{title}】{content}",
            {"candidate_id": new_id, "conflict_note": conflict_note},
        )
        return dict(row) if row else None

    def approve_candidate(
        self,
        candidate_id: int,
        edited_title: Optional[str] = None,
        edited_content: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """家属审核通过：将候选记忆写入正式记忆库（冲突时按标题覆盖更新）。"""
        with self._connect() as conn:
            cand = conn.execute(
                "SELECT * FROM candidate_memories WHERE id = ?", (candidate_id,)
            ).fetchone()
            if not cand:
                return None

            final_title = (edited_title or cand["title"]).strip()
            final_content = (edited_content or cand["content"]).strip()
            now = _now()

            existing = conn.execute(
                "SELECT id FROM confirmed_memories WHERE title = ?", (final_title,)
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE confirmed_memories SET category = ?, content = ?, updated_at = ? WHERE id = ?",
                    (cand["category"], final_content, now, existing["id"]),
                )
                conf_id = existing["id"]
            else:
                cur = conn.execute(
                    "INSERT INTO confirmed_memories (category, title, content, updated_at) VALUES (?, ?, ?, ?)",
                    (cand["category"], final_title, final_content, now),
                )
                conf_id = int(cur.lastrowid)

            conn.execute(
                "UPDATE candidate_memories SET status = 'approved', title = ?, content = ? WHERE id = ?",
                (final_title, final_content, candidate_id),
            )
            confirmed_row = conn.execute(
                "SELECT id, category, title, content, updated_at FROM confirmed_memories WHERE id = ?",
                (conf_id,),
            ).fetchone()

        self.log_event(
            "memory_approved",
            f"家属已确认记忆入库：【{final_title}】{final_content}",
            {"candidate_id": candidate_id, "confirmed_id": conf_id},
        )
        return dict(confirmed_row) if confirmed_row else None

    def reject_candidate(self, candidate_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE candidate_memories SET status = 'rejected' WHERE id = ? AND status = 'pending'",
                (candidate_id,),
            )
            changed = cur.rowcount > 0
        if changed:
            self.log_event("memory_rejected", f"家属忽略候选记忆 #{candidate_id}")
        return changed

    def delete_confirmed(self, memory_id: int) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT title FROM confirmed_memories WHERE id = ?", (memory_id,)
            ).fetchone()
            cur = conn.execute("DELETE FROM confirmed_memories WHERE id = ?", (memory_id,))
            changed = cur.rowcount > 0
        if changed and row:
            self.log_event("memory_deleted", f"家属移除正式记忆：【{row['title']}】")
        return changed

    def add_rule(self, rule_text: str, source: str = "自演化飞轮") -> Optional[Dict[str, Any]]:
        rule_text = rule_text.strip()
        if not rule_text:
            return None
        with self._connect() as conn:
            dup = conn.execute(
                "SELECT id FROM care_rules WHERE rule_text = ? AND active = 1", (rule_text,)
            ).fetchone()
            if dup:
                return None
            cur = conn.execute(
                "INSERT INTO care_rules (rule_text, source, active, created_at) VALUES (?, ?, 1, ?)",
                (rule_text, source, _now()),
            )
            row = conn.execute(
                "SELECT id, rule_text, source, active, created_at FROM care_rules WHERE id = ?",
                (int(cur.lastrowid),),
            ).fetchone()
        self.log_event("rule_evolved", f"沉淀新照护规则：{rule_text}", {"source": source})
        return dict(row) if row else None

    def search_confirmed(self, query: str) -> List[Dict[str, Any]]:
        """轻量多关键词匹配检索已确认记忆（仅检索已确认库，彻底隔离候选库）。"""
        confirmed = self.list_confirmed()
        if not query.strip():
            return confirmed

        # 提取 2 字以上的连续片段及常见汉字词，做简单相关性打分
        clean = query.strip()
        bigrams = {clean[i : i + 2] for i in range(max(len(clean) - 1, 0))}
        scored: List[tuple[int, Dict[str, Any]]] = []
        for item in confirmed:
            haystack = f"{item['category']} {item['title']} {item['content']}"
            score = 0
            if item["title"] in clean:
                score += 10
            for bg in bigrams:
                if len(bg.strip()) >= 2 and bg in haystack:
                    score += 2
            if score > 0:
                scored.append((score, item))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored]
