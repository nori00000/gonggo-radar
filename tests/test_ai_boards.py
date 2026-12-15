"""Public board parsing and failure isolation without network access."""

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
import requests

from alert.business_match import suggested_entity
from alert.crawlers.ai_boards import BOARD_URLS, NipaAiCrawler, parse_board
from alert.digest.composer import item_line


@pytest.mark.parametrize("source,link,expected", [
    ("nipa_ai", '<a href="./nttDetail?bbsNo=4&nttNo=16592">AI바우처 공급기업 모집</a>', "16592"),
    ("nia_ai", '<a href="#view" onclick="doBbsFView(\'78336\',\'30270\',\'16010100\',\'30270\');return false;">AI 용역 입찰</a>', "30270"),
    ("tipa_ai", '<a href="/s040101/view/id/17934">AI 연구개발 공고</a>', "17934"),
    ("msit_ai", '<a href="/bbs/view.do?bbsSeqNo=100&nttSeqNo=3186922">AI 사업 공고</a>', "3186922"),
    ("kocca_ai", '<a href="here" onclick="fnEdit(\'1959621\'); return false;">AI 사업 공고</a>', "1959621"),
    ("egbiz_ai", '<a href="#none" onclick="fn_supportPrjDtl(\'PD000000057821\');">AI 사업 공고</a>', "PD000000057821"),
    ("seoulai", '<li onclick="goDetail(\'00000001702026000064\',\'bd_num\');"><p>AI 기업 모집</p></li>', "00000001702026000064"),
])
def test_verified_public_detail_links(source, link, expected):
    items = parse_board(source, link + link)
    assert len(items) == 1
    assert items[0].source_id == expected
    assert items[0].url.startswith(BOARD_URLS[source].split("/", 3)[0] + "//")
    assert "javascript:" not in items[0].url


def test_parse_failure_quarantines_source_with_reason(tmp_path, monkeypatch):
    crawler = NipaAiCrawler()
    state = tmp_path / "nipa_ai.json"
    monkeypatch.setattr(crawler, "_quarantine_path", lambda: state)
    monkeypatch.setattr(crawler, "_budget_path", lambda: tmp_path / "budget.json")
    monkeypatch.setattr(crawler, "_reserve_request", lambda: True)
    monkeypatch.setattr(crawler, "get", lambda url: SimpleNamespace(text="<html></html>"))
    for count in (1, 2):
        assert crawler.fetch() == []
        assert json.loads(state.read_text())["consecutive_failures"] == count
        assert crawler.is_enabled() is True
    assert crawler.fetch() == []
    assert "상세 링크 0건" in state.read_text()
    assert json.loads(state.read_text())["disabled_until"] == (date.today() + timedelta(days=7)).isoformat()
    assert crawler.is_enabled() is False

    expired = json.loads(state.read_text())
    expired["disabled_until"] = (date.today() - timedelta(days=1)).isoformat()
    state.write_text(json.dumps(expired))
    assert crawler.is_enabled() is True
    monkeypatch.setattr(crawler, "get", lambda url: SimpleNamespace(
        text='<a href="./nttDetail?nttNo=42">AI바우처 공급기업 모집</a>'))
    assert len(crawler.fetch()) == 1
    assert not state.exists()

    state.write_text(json.dumps(expired))
    monkeypatch.setattr(crawler, "get", lambda url: SimpleNamespace(text="<html></html>"))
    assert crawler.fetch() == []
    assert json.loads(state.read_text())["disabled_until"] == (date.today() + timedelta(days=7)).isoformat()


def test_daily_budget_stops_third_request(tmp_path, monkeypatch):
    crawler = NipaAiCrawler()
    monkeypatch.setattr(crawler, "_budget_path", lambda: tmp_path / "budget.json")
    assert crawler._reserve_request() is True
    assert crawler._reserve_request() is True
    assert crawler._reserve_request() is False
    assert "2회 한도" in crawler.fetch_error_summary()


def test_daily_budget_removes_records_older_than_30_days(tmp_path, monkeypatch):
    crawler = NipaAiCrawler()
    budget = tmp_path / f"nipa_ai-{date.today().isoformat()}.json"
    old = tmp_path / f"nipa_ai-{(date.today() - timedelta(days=31)).isoformat()}.json"
    recent = tmp_path / f"nipa_ai-{(date.today() - timedelta(days=2)).isoformat()}.json"
    other = tmp_path / f"tipa_ai-{(date.today() - timedelta(days=31)).isoformat()}.json"
    for path in (old, recent, other):
        path.write_text('{"attempts": 1}')
    monkeypatch.setattr(crawler, "_budget_path", lambda: budget)
    assert crawler._reserve_request()
    assert not old.exists()
    assert recent.exists() and other.exists()


@pytest.mark.parametrize("title,entity", [
    ("AI 교육 운영기관 모집", "더프로메테우스"),
    ("AI바우처 공급기업 모집", "sociai"),
    ("이끼 스마트팜 지원", "네이처커뮤니티"),
    ("조경공사 입찰", "어반정글"),
])
def test_business_suggestion(title, entity):
    assert suggested_entity(title) == entity


def test_unmapped_notice_has_no_business_suggestion():
    assert suggested_entity("일반 행사 안내") is None


def test_digest_shows_entity_only_for_mapped_domain():
    item = {"title": "일반 행사 안내", "org": "기관", "target": "",
            "verdict": "알아두세요", "deadline_short": "", "similar_count": 0}
    assert "검토 사업자" not in item_line(item)
    item["title"] = "AI 교육 운영기관 모집"
    assert "검토 사업자: 더프로메테우스" in item_line(item)


def test_api_key_is_redacted_from_request_errors(caplog, monkeypatch):
    crawler = NipaAiCrawler()

    def fail(*args, **kwargs):
        raise requests.RequestException("https://example.org/?serviceKey=secret-value&x=1")

    monkeypatch.setattr(crawler.session, "request", fail)
    assert crawler.get("https://example.org/") is None
    assert "secret-value" not in caplog.text
    assert "secret-value" not in crawler.fetch_error_summary()
