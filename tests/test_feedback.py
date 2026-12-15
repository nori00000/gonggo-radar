from alert.feedback import connect, ingest, record_card, report


def test_preview_sends_button_card_and_binds_receipt(tmp_path, monkeypatch):
    import json
    import sqlite3
    from scripts import notify_digest

    announcements = tmp_path / "announcements.db"
    db = sqlite3.connect(announcements)
    db.execute("CREATE TABLE announcements (id INTEGER PRIMARY KEY, source TEXT, category TEXT, matched_keywords TEXT)")
    db.execute("INSERT INTO announcements VALUES (12,'ggeea','조경','[\"조경\"]')")
    db.commit()
    db.close()
    markdown = tmp_path / "2026-W51.md"
    markdown.write_text("# preview\n", encoding="utf-8")
    (tmp_path / "2026-W51.items.json").write_text(json.dumps({
        "week": "2026-W51", "items": [{"id": 12, "title": "조경 지원", "url": "https://example.com/12"}]}),
        encoding="utf-8")
    calls = []
    monkeypatch.setattr(notify_digest, "_post", lambda token, method, payload: (
        calls.append((method, payload)) or True, {"message_id": 77}, ""))
    feedback_db = tmp_path / "feedback.db"
    assert notify_digest.send_feedback_cards("test", -100, 5, markdown,
                                             announcements, feedback_db) == 1
    assert notify_digest.send_feedback_cards("test", -100, 5, markdown,
                                             announcements, feedback_db) == 0
    assert len(calls) == 1
    markup = json.loads(calls[0][1]["reply_markup"])
    assert markup["inline_keyboard"][0][0]["callback_data"] == "grfb:y:2026-W51:12"
    ledger = connect(feedback_db)
    assert ledger.execute("SELECT item_id FROM cards WHERE message_id=77").fetchone()[0] == 12
    ledger.close()


def test_callback_reply_and_report(tmp_path):
    db = connect(tmp_path / "feedback.db")
    record_card(db, chat_id=-100, message_id=77, thread_id=5,
                week="2026-W51", item_id=12, title="조경 지원",
                source="ggeea", domain="조경", keywords=["조경"])
    callback = {"update_id": 1, "callback_query": {
        "from": {"id": 42}, "data": "grfb:y:2026-W51:12",
        "message": {"message_id": 77, "chat": {"id": -100},
                    "message_thread_id": 5}}}
    assert ingest(db, callback, owner_id=42, chat_id=-100, thread_id=5) == "saved"
    assert ingest(db, callback, owner_id=42, chat_id=-100, thread_id=5) == "duplicate"
    reply = {"update_id": 2, "message": {
        "from": {"id": 42}, "chat": {"id": -100}, "message_thread_id": 5,
        "reply_to_message": {"message_id": 77}, "text": "도시녹화도 높여줘"}}
    assert ingest(db, reply, owner_id=42, chat_id=-100, thread_id=5) == "saved"
    body = report(db, "2026-W51")
    assert "미응답 0건" in body
    assert "ggeea: 👍 1 / 👎 0 → 상향 검토" in body
    assert "도시녹화도 높여줘" in body
    db.close()


def test_wrong_owner_or_card_cannot_store(tmp_path):
    db = connect(tmp_path / "feedback.db")
    record_card(db, chat_id=-100, message_id=77, thread_id=5,
                week="2026-W51", item_id=12, title="조경 지원", source="ggeea")
    update = {"update_id": 3, "callback_query": {
        "from": {"id": 43}, "data": "grfb:n:2026-W51:12",
        "message": {"message_id": 77, "chat": {"id": -100},
                    "message_thread_id": 5}}}
    assert ingest(db, update, owner_id=42, chat_id=-100, thread_id=5) == "denied"
    update["callback_query"]["from"]["id"] = 42
    update["callback_query"]["data"] = "grfb:n:2026-W51:13"
    assert ingest(db, update, owner_id=42, chat_id=-100, thread_id=5) == "denied"
    assert db.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 0
    db.close()
