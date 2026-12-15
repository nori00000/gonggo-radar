"""Digest feedback ledger and weekly, advisory-only report."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


CALLBACK = re.compile(r"\Agrfb:([yn]):([0-9]{4}-W[0-9]{2}):([0-9]+)\Z")


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS cards (
            chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            thread_id INTEGER NOT NULL, week TEXT NOT NULL, item_id INTEGER NOT NULL,
            title TEXT NOT NULL, source TEXT NOT NULL, domain TEXT NOT NULL,
            keywords TEXT NOT NULL, PRIMARY KEY(chat_id, message_id));
        CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY, update_id INTEGER NOT NULL UNIQUE,
            chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            week TEXT NOT NULL, item_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,
            created_at TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS one_card_per_item ON cards(week,item_id);
    """)
    return db


def record_card(db, *, chat_id, message_id, thread_id, week, item_id,
                title, source, domain="", keywords=()):
    db.execute("""INSERT OR IGNORE INTO cards VALUES (?,?,?,?,?,?,?,?,?)""",
               (chat_id, message_id, thread_id, week, item_id, title,
                source, domain, json.dumps(list(keywords), ensure_ascii=False)))
    db.commit()


def ingest(db, update, *, owner_id, chat_id, thread_id):
    """Accept one owner update only when it names a recorded item card."""
    update_id = update.get("update_id")
    callback = update.get("callback_query") or {}
    message = callback.get("message") or update.get("message") or {}
    actor = callback.get("from") or message.get("from") or {}
    room = message.get("chat") or {}
    if not isinstance(update_id, int) or actor.get("id") != owner_id:
        return "denied"
    if room.get("id") != chat_id or message.get("message_thread_id") != thread_id:
        return "denied"
    if callback:
        match = CALLBACK.fullmatch(callback.get("data") or "")
        if not match:
            return "ignored"
        kind, week, item_id = match.groups()
        card_id = message.get("message_id")
        value = "relevant" if kind == "y" else "irrelevant"
    else:
        reply = message.get("reply_to_message") or {}
        if not reply or not isinstance(message.get("text"), str):
            return "ignored"
        card_id = reply.get("message_id")
        kind, value, week, item_id = "text", message["text"].strip()[:2000], None, None
        if not value:
            return "ignored"
    card = db.execute("SELECT * FROM cards WHERE chat_id=? AND message_id=?",
                      (chat_id, card_id)).fetchone()
    if card is None:
        return "unknown_card"
    if callback and (card["week"] != week or card["item_id"] != int(item_id)):
        return "denied"
    db.execute("""INSERT OR IGNORE INTO feedback
        (update_id,chat_id,message_id,week,item_id,user_id,kind,value,created_at)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        (update_id, chat_id, card_id, card["week"], card["item_id"],
         owner_id, kind, value, datetime.now(timezone.utc).isoformat()))
    changed = db.execute("SELECT changes()").fetchone()[0]
    db.commit()
    return "saved" if changed else "duplicate"


def report(db, week):
    cards = db.execute("SELECT * FROM cards WHERE week=? ORDER BY item_id", (week,)).fetchall()
    votes = db.execute("""SELECT f.value,c.source,c.domain,c.keywords FROM feedback f
        JOIN cards c ON c.chat_id=f.chat_id AND c.message_id=f.message_id
        WHERE f.id IN (SELECT MAX(id) FROM feedback WHERE week=? AND kind IN ('y','n')
            GROUP BY item_id,user_id)""", (week,)).fetchall()
    texts = db.execute("SELECT value FROM feedback WHERE week=? AND kind='text' ORDER BY id",
                       (week,)).fetchall()
    voted = db.execute("SELECT COUNT(DISTINCT item_id) FROM feedback WHERE week=? AND kind IN ('y','n')",
                       (week,)).fetchone()[0]
    source = defaultdict(Counter)
    domain = defaultdict(Counter)
    keyword = defaultdict(Counter)
    for row in votes:
        value = row["value"]
        source[row["source"]][value] += 1
        if row["domain"]:
            domain[row["domain"]][value] += 1
        for word in json.loads(row["keywords"]):
            keyword[word][value] += 1
    lines = [f"# 피드백 개선 제안 {week}", "",
             f"카드 {len(cards)}건 · 평가 {len(votes)}건 · 미응답 {max(0, len(cards)-voted)}건 · 자유 답장 {len(texts)}건", "",
             "## 조정안 (자동 반영 없음)", ""]
    for label, groups in (("소스 우선순위", source), ("도메인 가중치", domain), ("키워드 가중치", keyword)):
        lines.append(f"### {label}")
        if not groups:
            lines.append("판단할 피드백 없음")
        for name, counts in sorted(groups.items()):
            up, down = counts["relevant"], counts["irrelevant"]
            direction = "상향 검토" if up > down else "하향 검토" if down > up else "유지"
            lines.append(f"- {name}: 👍 {up} / 👎 {down} → {direction}")
        lines.append("")
    lines += ["## 자유 답장", ""]
    lines += [f"- {row['value'].replace(chr(10), ' ')}" for row in texts] or ["없음"]
    from .proposal_approval import history_lines
    lines += [""] + history_lines(db, week)
    lines += ["", "규칙 변경은 승인된 제안 PR의 데이터 파일과 CI를 확인한 뒤 반영한다.", ""]
    return "\n".join(lines)


def write_report(db, week, out_dir="docs/feedback"):
    path = Path(out_dir) / f"{week}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report(db, week), encoding="utf-8")
    return path
