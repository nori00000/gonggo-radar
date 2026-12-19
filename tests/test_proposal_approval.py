"""No-network approval journey and merge safety boundary."""

import json
import pytest

from alert.feedback import connect, ingest as feedback_ingest, record_card, report
from alert.analyzer import KeywordAnalyzer
from alert.classifier import DomainClassifier
from alert.models import Keyword, RawAnnouncement
from alert.proposal_approval import (RULE_FILE, ingest, merge_eligibility,
                                     reconcile, register)
from alert.proposal_generation import propose
from alert.rule_weights import load_weights, validate_weights


WEEK = "2026-W51"
HEAD = "a" * 40


def _update(update_id, action, token, *, owner=42, chat=-1001, thread=7,
            message_id=99):
    return {"update_id": update_id, "callback_query": {
        "id": f"callback-{update_id}", "data": f"grpr:{action}:{token}",
        "from": {"id": owner}, "message": {
            "message_id": message_id, "message_thread_id": thread,
            "chat": {"id": chat}}}}


def _db(tmp_path):
    return connect(tmp_path / "feedback.db")


def _proposal(db):
    return register(db, week=WEEK, pr_number=77, head_sha=HEAD,
                    chat_id=-1001, thread_id=7, message_id=99,
                    token="abcdefghijklmnop")


def _info(checks=None):
    return {"state": "OPEN", "baseRefName": "main", "headRefOid": HEAD,
            "headRefName": f"feedback-rules-{WEEK}", "isDraft": True,
            "statusCheckRollup": checks if checks is not None else [
                {"__typename": "CheckRun", "name": name, "conclusion": "SUCCESS"}
                for name in ("test", "lint")], }


class FakeGate:
    def __init__(self, info=None, files=None, data=None):
        self.info = info or _info()
        self.files = files if files is not None else [
            {"filename": RULE_FILE, "status": "modified"}]
        self.data = data or load_weights()
        self.merged = []

    def inspect(self, pr_number):
        return self.info, self.files, self.data

    def ready_and_merge(self, pr_number, head_sha):
        self.merged.append((pr_number, head_sha))
        return "b" * 40


def test_owner_approval_merges_only_green_data_pr(tmp_path):
    db = _db(tmp_path)
    token = _proposal(db)
    assert ingest(db, _update(1, "a", token, owner=99), owner_id=42,
                  chat_id=-1001, thread_id=7) == "denied"
    assert ingest(db, _update(2, "a", token, message_id=100), owner_id=42,
                  chat_id=-1001, thread_id=7) == "denied"
    assert ingest(db, _update(3, "a", token), owner_id=42,
                  chat_id=-1001, thread_id=7) == "approved_pending"
    assert ingest(db, _update(3, "a", token), owner_id=42,
                  chat_id=-1001, thread_id=7) == "duplicate"
    gate = FakeGate()
    assert reconcile(db, gate) == [(WEEK, "merge", "")]
    assert gate.merged == [(77, HEAD)]
    assert db.execute("SELECT state,merge_sha FROM proposals").fetchone()["merge_sha"] == "b" * 40
    assert "git revert " + "b" * 40 in report(db, WEEK)


def test_code_diff_goes_to_conductor_even_after_approval(tmp_path):
    db = _db(tmp_path)
    token = _proposal(db)
    ingest(db, _update(1, "a", token), owner_id=42, chat_id=-1001, thread_id=7)
    gate = FakeGate(files=[{"filename": RULE_FILE, "status": "modified"},
                           {"filename": "alert/main.py", "status": "modified"}])
    assert reconcile(db, gate)[0][1] == "conductor_review"
    assert not gate.merged
    assert db.execute("SELECT state FROM proposals").fetchone()[0] == "conductor_review"


def test_approval_waits_for_ci_and_rejection_records_only(tmp_path):
    db = _db(tmp_path)
    token = _proposal(db)
    ingest(db, _update(1, "a", token), owner_id=42, chat_id=-1001, thread_id=7)
    gate = FakeGate(info=_info(checks=[{"__typename": "CheckRun", "name": "test",
                                       "conclusion": "SUCCESS"}]))
    assert reconcile(db, gate)[0][1] == "approved_pending"
    assert not gate.merged
    assert ingest(db, _update(2, "r", token), owner_id=42,
                  chat_id=-1001, thread_id=7) == "rejected"
    assert reconcile(db, gate) == []
    assert db.execute("SELECT COUNT(*) FROM proposal_decisions").fetchone()[0] == 2


def test_invalid_or_stale_rule_pr_never_merges(tmp_path):
    db = _db(tmp_path)
    _proposal(db)
    proposal = db.execute("SELECT * FROM proposals").fetchone()
    for info, files, data in [
        (_info(), [{"filename": "alert/config.yaml", "status": "modified"}], load_weights()),
        ({**_info(), "headRefOid": "c" * 40}, [{"filename": RULE_FILE, "status": "modified"}], load_weights()),
        (_info(), [{"filename": RULE_FILE, "status": "modified"}], {"version": 1, "keywords": {"x": 9}, "domains": {}, "sources": {}}),
    ]:
        assert merge_eligibility(proposal, info, files, data)[0] == "conductor_review"


def test_vote_to_data_proposal_without_free_reply(tmp_path):
    db = _db(tmp_path)
    record_card(db, chat_id=-1001, message_id=10, thread_id=7, week=WEEK,
                item_id=12, title="AI 사업", source="bizinfo", domain="ai_digital",
                keywords=["지원사업"])
    feedback_ingest(db, {"update_id": 1, "callback_query": {
        "data": f"grfb:y:{WEEK}:12", "from": {"id": 42},
        "message": {"message_id": 10, "message_thread_id": 7,
                    "chat": {"id": -1001}}}}, owner_id=42, chat_id=-1001, thread_id=7)
    feedback_ingest(db, {"update_id": 2, "message": {
        "from": {"id": 42}, "chat": {"id": -1001}, "message_thread_id": 7,
        "text": "비공개 자유 의견", "reply_to_message": {"message_id": 10}}},
        owner_id=42, chat_id=-1001, thread_id=7)
    payload, changes = propose(db, WEEK, load_weights())
    assert ("sources", "bizinfo", 1.0, 1.05) in changes
    assert ("domains", "ai_digital", 1.0, 1.05) in changes
    assert "비공개 자유 의견" not in json.dumps(payload, ensure_ascii=False)
    assert validate_weights(payload) == payload


def test_merged_data_weights_apply_to_next_analyzer_and_classifier(monkeypatch):
    import alert.rule_weights as rules
    weighted = {"version": 1, "keywords": {"지원사업": 1.5},
                "domains": {"ai_digital": 1.5}, "sources": {"bizinfo": 1.5}}
    monkeypatch.setattr(rules, "load_weights", lambda: weighted)

    class KeywordDb:
        def get_keywords(self):
            return [Keyword("지원사업", "boost", 1.0)]

    analyzer = KeywordAnalyzer(KeywordDb())
    ann = RawAnnouncement(source="bizinfo", source_id="1", title="지원사업", url="https://example.org")
    assert analyzer.analyze(ann).relevance_score == pytest.approx(0.1125)
    domain, score = DomainClassifier().classify_text("AI융합 디지털전환 사업")
    assert domain == "ai_digital" and score > 0.2
