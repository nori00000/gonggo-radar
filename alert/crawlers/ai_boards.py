"""Public, single-page AI programme boards (one request per collection)."""

import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from .base import BaseCrawler
from ..models import RawAnnouncement


BOARD_URLS = {
    "nia_ai": "https://www.nia.or.kr/site/nia_kor/ex/bbs/List.do?cbIdx=78336",
    "nipa_ai": "https://www.nipa.kr/home/bsnsAll/3/nttList?bbsNo=4&bsnsDtlsIemNo=580&tab=2",
    "tipa_ai": "https://www.tipa.or.kr/s040101/index",
    "msit_ai": "https://www.msit.go.kr/bbs/list.do?bbsSeqNo=100&mId=311&mPid=121&sCode=user",
    "kocca_ai": "https://welcon.kocca.kr/ko/info/business",
    "egbiz_ai": "https://www.egbiz.or.kr/sp/supportPrjOutsideList.do",
    "seoulai": "https://www.seoulaihub.kr/board/board_basic/board_list.asp?scrID=0000000170&ssubNum=1&subNum=1",
}


def parse_board(source: str, html: str) -> list[RawAnnouncement]:
    """Extract only verified public detail links; never follow them here."""
    soup = BeautifulSoup(html, "html.parser")
    base = BOARD_URLS[source]
    found = {}
    for anchor in soup.find_all("a"):
        title = anchor.get_text(" ", strip=True)
        if source == "msit_ai" and anchor.select_one(".title"):
            title = anchor.select_one(".title").get_text(" ", strip=True)
        if source == "nia_ai" and anchor.select_one(".subject"):
            title = anchor.select_one(".subject").get_text(" ", strip=True)
        href = anchor.get("href", "")
        onclick = anchor.get("onclick", "")
        url = ""
        source_id = ""
        if source == "nipa_ai" and "nttDetail" in href:
            url = urljoin(base, href)
            source_id = parse_qs(urlparse(url).query).get("nttNo", [""])[0]
        elif source == "nia_ai":
            match = re.search(r"doBbsFView\('78336','(\d+)'", onclick)
            if match:
                source_id = match.group(1)
                url = ("https://www.nia.or.kr/site/nia_kor/ex/bbs/View.do"
                       f"?cbIdx=78336&bcIdx={source_id}")
        elif source == "tipa_ai" and re.fullmatch(r"/s040101/view/id/\d+", href):
            url = urljoin(base, href)
            source_id = href.rsplit("/", 1)[-1]
        elif source == "msit_ai" and href.startswith("/bbs/view.do"):
            url = urljoin(base, href)
            source_id = parse_qs(urlparse(url).query).get("nttSeqNo", [""])[0]
        elif source == "kocca_ai":
            match = re.search(r"fnEdit\('(\d+)'\)", onclick)
            if match:
                source_id = match.group(1)
                url = f"https://welcon.kocca.kr/ko/info/business/{source_id}"
        elif source == "egbiz_ai":
            match = re.search(r"fn_supportPrjDtl\('(PD\d+)'\)", onclick)
            if match:
                source_id = match.group(1)
                url = ("https://www.egbiz.or.kr/sp/supportPrjOutsideDtl.do"
                       f"?listUrl=supportPrjOutsideList&bizCyclId={source_id}")
        if source_id and title and source_id not in found:
            found[source_id] = RawAnnouncement(source=source, source_id=source_id,
                                                title=title, url=url)
    if source == "seoulai":
        for row in soup.select("li[onclick*='goDetail']"):
            match = re.search(r"goDetail\('(\d+)'", row.get("onclick", ""))
            if not match:
                continue
            source_id = match.group(1)
            title = row.get_text(" ", strip=True)
            if title and source_id not in found:
                url = ("https://www.seoulaihub.kr/board/board_basic/board_detail.asp"
                       f"?act=view&bd_num={source_id}&scrID=0000000170&ssubNum=1&subNum=1")
                found[source_id] = RawAnnouncement(source=source, source_id=source_id,
                                                    title=title, url=url)
    return list(found.values())


class AiBoardCrawler(BaseCrawler):
    SOURCE = ""
    RETRY_COUNT = 1  # launchd collects twice daily; never add hidden HTTP retries.

    def __init__(self):
        super().__init__(self.SOURCE)

    def _quarantine_path(self) -> Path:
        return Path(__file__).resolve().parents[2] / "data" / "source_quarantine" / f"{self.SOURCE}.json"

    def _budget_path(self) -> Path:
        return (Path(__file__).resolve().parents[2] / "data" / "source_request_budget"
                / f"{self.SOURCE}-{date.today().isoformat()}.json")

    def _reserve_request(self) -> bool:
        path = self._budget_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            count = int(json.loads(path.read_text()).get("attempts", 0))
        except FileNotFoundError:
            count = 0
        if count >= 2:
            self.record_fetch_error("일일 목록 요청 2회 한도 도달")
            return False
        path.write_text(json.dumps({"attempts": count + 1}) + "\n")
        return True

    def is_enabled(self) -> bool:
        return super().is_enabled() and not self._quarantine_path().exists()

    def _disable(self, reason: str) -> None:
        path = self._quarantine_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"source": self.SOURCE, "reason": reason}, ensure_ascii=False) + "\n")
        self.record_fetch_error(reason)

    def fetch(self) -> list[RawAnnouncement]:
        if not self.is_enabled():
            return []
        if not self._reserve_request():
            return []
        response = self.get(BOARD_URLS[self.SOURCE])
        if response is None:
            self._disable(self.fetch_error_summary() or "목록 요청 실패")
            return []
        items = parse_board(self.SOURCE, response.text)
        if not items:
            self._disable("공개 목록 구조 변경 또는 항목 없음: 상세 링크 0건")
        return items


class NipaAiCrawler(AiBoardCrawler):
    SOURCE = "nipa_ai"


class NiaAiCrawler(AiBoardCrawler):
    SOURCE = "nia_ai"


class TipaAiCrawler(AiBoardCrawler):
    SOURCE = "tipa_ai"


class MsitAiCrawler(AiBoardCrawler):
    SOURCE = "msit_ai"


class KoccaAiCrawler(AiBoardCrawler):
    SOURCE = "kocca_ai"


class EgbizAiCrawler(AiBoardCrawler):
    SOURCE = "egbiz_ai"


class SeoulAiCrawler(AiBoardCrawler):
    SOURCE = "seoulai"
