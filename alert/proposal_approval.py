"""Owner-bound Telegram decisions and a fail-closed data-only PR merge gate."""

import json
import re
import secrets
import sqlite3
import subprocess
from datetime import datetime, timezone

from .rule_weights import validate_weights


CALLBACK = re.compile(r"\Agrpr:([ahr]):([A-Za-z0-9_-]{16,32})\Z")
RULE_FILE = "alert/rules/feedback_weights.json"
REPO = "nori00000/gonggo-radar"


def ensure_tables(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS proposals (
            week TEXT PRIMARY KEY, pr_number INTEGER NOT NULL UNIQUE,
            head_sha TEXT NOT NULL, chat_id INTEGER NOT NULL,
            thread_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            token TEXT NOT NULL UNIQUE, state TEXT NOT NULL,
            merge_sha TEXT, reason TEXT);
        CREATE TABLE IF NOT EXISTS proposal_decisions (
            update_id INTEGER PRIMARY KEY, week TEXT NOT NULL,
            action TEXT NOT NULL, user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL);
    """)


def register(db, *, week, pr_number, head_sha, chat_id, thread_id, message_id,
             token=None):
    ensure_tables(db)
    token = token or secrets.token_urlsafe(15)
    db.execute("""INSERT INTO proposals
        (week,pr_number,head_sha,chat_id,thread_id,message_id,token,state)
        VALUES (?,?,?,?,?,?,?,'pending')""",
        (week, pr_number, head_sha, chat_id, thread_id, message_id, token))
    db.commit()
    return token


def ingest(db, update, *, owner_id, chat_id, thread_id):
    """Persist an owner decision; merge is a separate reconciler step."""
    ensure_tables(db)
    callback = update.get("callback_query") or {}
    message = callback.get("message") or {}
    match = CALLBACK.fullmatch(callback.get("data") or "")
    actor = (callback.get("from") or {}).get("id")
    room = (message.get("chat") or {}).get("id")
    update_id = update.get("update_id")
    if not match:
        return "ignored"
    if (not isinstance(update_id, int) or actor != owner_id or room != chat_id
            or message.get("message_thread_id") != thread_id):
        return "denied"
    action, token = match.groups()
    proposal = db.execute("SELECT * FROM proposals WHERE token=?", (token,)).fetchone()
    if proposal is None:
        return "unknown_proposal"
    if (proposal["chat_id"] != chat_id or proposal["thread_id"] != thread_id
            or proposal["message_id"] != message.get("message_id")):
        return "denied"
    try:
        db.execute("""INSERT INTO proposal_decisions VALUES (?,?,?,?,?)""",
                   (update_id, proposal["week"], action, actor,
                    datetime.now(timezone.utc).isoformat()))
    except sqlite3.IntegrityError:
        return "duplicate"
    new_state = {"a": "approved_pending", "h": "held", "r": "rejected"}[action]
    db.execute("UPDATE proposals SET state=? WHERE week=? AND state IN ('pending','held','rejected','approved_pending')",
               (new_state, proposal["week"]))
    db.commit()
    return new_state


def _gh(*args):
    result = subprocess.run(("gh", *args), check=True, capture_output=True, text=True)
    return result.stdout.strip()


class GithubGate:
    def inspect(self, pr_number):
        fields = "headRefOid,baseRefName,state,isDraft,statusCheckRollup,headRefName,mergeCommit"
        info = json.loads(_gh("pr", "view", str(pr_number), "-R", REPO,
                              "--json", fields))
        files = json.loads(_gh("api", f"repos/{REPO}/pulls/{pr_number}/files",
                               "--paginate"))
        # Fetch the exact candidate blob, independent of the working tree.
        blob = json.loads(_gh("api", f"repos/{REPO}/contents/{RULE_FILE}"
                               f"?ref={info['headRefOid']}"))
        import base64
        data = json.loads(base64.b64decode(blob["content"]).decode("utf-8"))
        return info, files, data

    def ready_and_merge(self, pr_number, head_sha):
        _gh("pr", "ready", str(pr_number), "-R", REPO)
        # GitHub's merge endpoint checks the exact PR head SHA atomically.
        result = json.loads(_gh("api", "-X", "PUT",
                                f"repos/{REPO}/pulls/{pr_number}/merge",
                                "-f", "merge_method=squash", "-f", f"sha={head_sha}"))
        if not result.get("merged"):
            raise ValueError("GitHub did not confirm merge")
        return result["sha"]


def merge_eligibility(proposal, info, files, data):
    if (info["state"] != "OPEN" or info["baseRefName"] != "main"
            or info["headRefOid"] != proposal["head_sha"]
            or info["headRefName"] != f"feedback-rules-{proposal['week']}"):
        return "conductor_review", "PR 상태·브랜치·커밋 불일치"
    if len(files) != 1 or files[0].get("filename") != RULE_FILE or files[0].get("status") != "modified":
        return "conductor_review", "규칙 데이터 파일 외 변경 포함"
    try:
        validate_weights(data)
    except ValueError:
        return "conductor_review", "규칙 데이터 형식 오류"
    checks = info.get("statusCheckRollup") or []
    states = {check.get("name"): check.get("conclusion")
              for check in checks if check.get("__typename") == "CheckRun"}
    if not {"test", "lint"} <= states.keys():
        return "approved_pending", "필수 CI 결과 없음"
    if (any(state not in ("SUCCESS", "SKIPPED") for state in states.values())
            or any(check.get("state") != "SUCCESS" for check in checks
                   if check.get("__typename") == "StatusContext")):
        return "approved_pending", "CI 미완료 또는 실패"
    return "merge", ""


def reconcile(db, gate=None):
    ensure_tables(db)
    gate = gate or GithubGate()
    outcomes = []
    for proposal in db.execute("SELECT * FROM proposals WHERE state='approved_pending'").fetchall():
        try:
            info, files, data = gate.inspect(proposal["pr_number"])
            if (info["state"] == "MERGED" and info["headRefOid"] == proposal["head_sha"]
                    and len(files) == 1 and files[0].get("filename") == RULE_FILE
                    and files[0].get("status") == "modified"):
                validate_weights(data)
                merge_commit = info.get("mergeCommit") or {}
                if merge_commit.get("oid"):
                    db.execute("UPDATE proposals SET state='merged',merge_sha=? WHERE week=?",
                               (merge_commit["oid"], proposal["week"]))
                    db.commit()
                    outcomes.append((proposal["week"], "merged", ""))
                    continue
            action, reason = merge_eligibility(proposal, info, files, data)
            if action == "merge":
                merge_sha = gate.ready_and_merge(proposal["pr_number"], proposal["head_sha"])
                db.execute("UPDATE proposals SET state='merged',merge_sha=? WHERE week=?",
                           (merge_sha, proposal["week"]))
            elif action == "conductor_review":
                db.execute("UPDATE proposals SET state=?,reason=? WHERE week=?",
                           (action, reason, proposal["week"]))
            outcomes.append((proposal["week"], action, reason))
        except (subprocess.CalledProcessError, KeyError, ValueError) as exc:
            # A transient GitHub failure never grants merge authority.
            outcomes.append((proposal["week"], "approved_pending", type(exc).__name__))
        db.commit()
    return outcomes


def history_lines(db, week):
    ensure_tables(db)
    rows = db.execute("""SELECT d.action,d.created_at,p.pr_number,p.state,p.merge_sha
        FROM proposal_decisions d JOIN proposals p USING(week)
        WHERE d.week=? ORDER BY d.created_at,d.update_id""", (week,)).fetchall()
    lines = ["## 승인 이력", ""]
    lines += [f"- {row['created_at']}: PR #{row['pr_number']} "
              f"{ {'a':'승인','h':'보류','r':'거절'}[row['action']] } "
              f"({row['state']})" for row in rows] or ["기록 없음"]
    lines += ["", "## 되돌리기", ""]
    merged = [row for row in rows if row["merge_sha"]]
    lines += [f"- PR #{row['pr_number']}: `git revert {row['merge_sha']}` "
              "후 검증·PR로 반영" for row in merged] or [
                  "병합된 제안 없음. 병합 후 기록되는 squash 커밋에 `git revert <커밋 SHA>`를 적용하고 검증 PR을 만든다."]
    return lines
