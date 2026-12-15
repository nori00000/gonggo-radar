"""협의회 주간 정책브리핑 다이제스트 생성기 (계약 v2.1).

v2.1의 뼈대 (2026-09-13 확정안, 판정 1~9):
- 섹션은 소스가 아니라 **독자의 행동**으로 나눈다: 신청하세요 / 알아두세요 / 협의회에서 / 회원사 소식.
- 협의회 소스 풀(COUNCIL_SOURCES) 밖의 소스는 **제목에 사회적경제 정체성 키워드가 있을 때만** 들어온다.
- 분류는 순수 함수다: classify_item(title, summary, source) -> Classification(판정·사유·근거·대상 태그).
- 기관은 게시자(author)가 아니라 **소스 표시명**이다 (author 필드는 표시하지 않는다).
- 마감·자격·금액은 DB(summary/raw_data)에서 **문자 그대로 인용**할 수 있을 때만 값을 갖는다.
  인용이 없으면 "원문 확인" — 어떤 레인도 이 필드를 창작하지 않는다.
- 보류 항목은 발송본에 싣지 않는다. 마크다운 맨 아래 HTML 주석으로만 남는다.
"""

import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

# 이 파일을 만든 레인 (계약 v1.1: 생성 파일 머리에 항상 표기)
LANE = "Claude opus executor"

# 협의회 의견/"이번 주 한 줄" 확정 마커. 발송 게이트(send_digest)가 이 문자열로 막는다.
MARKER = "<!-- 상민 확정 필요 -->"

# ─── 판정값 ──────────────────────────────────────────────────────────────
VERDICT_APPLY = "신청하세요"
VERDICT_NOTICE = "알아두세요"
VERDICT_HOLD = "보류"
VERDICT_EXCLUDE = "배제"

# P1' 계약 §2: 월간 종합호의 유일한 항목 섹션.
VERDICT_MONTHLY = "월간 종합"

SECTION_COUNCIL = "협의회에서"
SECTION_MEMBER = "회원사 소식"
# 라운드 2: 월간호 맨 아래 인용 안내. 헤딩을 두는 이유는 구조다 — 헤딩 없는 줄은
# 직전 섹션(항목 섹션)에 속해 `prose_lines_in_item_sections` 가 fail-closed 로 잡는다.
SECTION_NOTICE = "인용 안내"

# 발송본 형식 v2.1의 섹션 머리글 (마크다운 `## ` 뒤에 오는 문자열 = 정본)
SECTION_HEADINGS = {
    VERDICT_APPLY: "✅ 신청하세요 (마감순)",
    VERDICT_NOTICE: "👀 알아두세요",
    SECTION_COUNCIL: "🤝 협의회에서",
    SECTION_MEMBER: "🏢 회원사 소식",
    VERDICT_MONTHLY: "📚 월간 종합",
    SECTION_NOTICE: "ℹ️ 인용 안내",
}
HEADING_TO_SECTION = {heading: name for name, heading in SECTION_HEADINGS.items()}

# 항목이 실리는 섹션과 그 상한 (판정 ⑩)
ITEM_SECTIONS = (VERDICT_APPLY, VERDICT_NOTICE)
# P1' 계약 §2: 월간호는 항목 섹션이 하나뿐이고 상한은 5건이다.
MONTHLY_ITEM_SECTIONS = (VERDICT_MONTHLY,)
SECTION_LIMITS = {VERDICT_APPLY: 5, VERDICT_NOTICE: 3, VERDICT_MONTHLY: 5}

# ─── 호(issue) 종류 ──────────────────────────────────────────────────────
# 키 형식·판정은 alert.digest.state 가 정본이다 (import 순환을 피하려고 지연 로드).
KIND_WEEKLY = "weekly"
KIND_MONTHLY = "monthly"


def issue_kind(issue: Optional[str]) -> str:
    """호 키 → 종류. 월간호 키가 아니면 주간호로 본다 (기존 경로 무변경).

    weekly 경로는 예전처럼 `2026-W37` 만 다루고, compose 호출자가 키를 주지
    않으면(기본값 = 현재 주) 언제나 weekly 다.
    """
    from alert.digest import state as state_mod

    return (state_mod.KIND_MONTHLY
            if state_mod.issue_kind(issue) == state_mod.KIND_MONTHLY
            else KIND_WEEKLY)


def item_sections_for(kind: str) -> Tuple[str, ...]:
    """그 종류의 호가 렌더하는 항목 섹션 (순서 = 본문 순서)."""
    return (MONTHLY_ITEM_SECTIONS if kind == KIND_MONTHLY else ITEM_SECTIONS)


def data_kind(data: Dict) -> str:
    """구조 데이터의 호 종류. `kind` 가 없는 옛/손수 만든 데이터는 키에서 유도한다."""
    recorded = (data or {}).get("kind")
    if recorded in (KIND_WEEKLY, KIND_MONTHLY):
        return recorded
    return issue_kind((data or {}).get("week"))

# ─── 협의회 소스 풀 (판정 ②) ─────────────────────────────────────────────
# 회사용 소스(smartfarm·ipet·nongup_gg·rda·goyang·mafra 등 농업·지자체 계열)는
# 협의회 브리핑에서 제외한다. 예외는 아래 SSE_IDENTITY_KEYWORDS가 **제목에** 있을 때뿐.
COUNCIL_SOURCES = (
    "kofpi",
    "forest_service",
    "forest_press",
    "fowi",
    "lawmaking",
    "coop",
    "socialenterprise",
    "seis",
    "mois_sse",
    "bizinfo",
)

# 기관 = 소스 표시명 고정 매핑 (판정 ⑤). author(게시자 이름) 폐기.
SOURCE_DISPLAY_NAMES = {
    "kofpi": "한국임업진흥원",
    "forest_service": "산림청",
    "forest_press": "산림청",
    "fowi": "한국산림복지진흥원",
    "lawmaking": "국민참여입법센터(산림청 소관)",
    "coop": "협동조합포털(기재부)",
    "socialenterprise": "사회적기업진흥원",
    "seis": "사회적기업진흥원 통합정보",
    "mois_sse": "행정안전부 마을기업",
    "bizinfo": "기업마당",
    # 라운드 2 — 2차 미디어(kind='media', 월간호 전용). 매체명은 **이 표가 정본**이다:
    # checker 가 `source_display_name(DB.source)` 로 재계산해 정본과 대조하므로
    # (`_classification_problems`), raw_data 의 publisher 를 읽으면 대조가 깨진다.
    # 값의 출처는 P1-R 레인 보고서 §1 (등록한 소스 표).
    "lifein": "라이프인",
    "eroun": "이로운넷",
    "senews": "사회적경제뉴스",
    "kfnews": "주간 한국임업신문",
    # 라운드 2 (b) — 월간호 기관 보도·정책 소스. mafra 는 협의회 소스 풀 밖이라
    # 주간 분류가 배제하지만 월간호는 되살린다.
    "mafra": "농림축산식품부",
}

# ─── 룰 v2.1 키워드 사전 (판정 ③) ────────────────────────────────────────
# 기회 키워드 = 신청하세요 후보
OPPORTUNITY_KEYWORDS = (
    "공고",
    "공모",
    "모집",
    "신청",
    "지원사업",
    "컨설팅",
    "입주",
    "입점",
    "조달",
    "설명회",
)

# 제도 키워드 = 알아두세요 후보
INSTITUTION_KEYWORDS = (
    "입법예고",
    "행정예고",
    "개정",
    "시행",
    "고시",
    "제도",
    "정책",
    "기본계획",
    "계획",
    "발표",
)

# 개정 v2.5 (#10): 이 키워드가 제목에 있으면 `공고`가 같이 있어도 알아두세요가 우선이다
# (`산지관리법 시행령 개정 입법예고 공고`가 신청 섹션으로 갔고, 의견 마감이 지나면
# 제도 변경 자체가 배제됐다).
INSTITUTION_PRIORITY_KEYWORDS = ("입법예고", "행정예고", "고시")

# 단독으로는 너무 넓은 제도 키워드 — 산림 업종 키워드를 동반할 때만 인정한다.
BARE_INSTITUTION_KEYWORDS = ("계획", "발표")

# 산림 업종 키워드.
# 판정 ③ 단서: "치유"는 `산림치유`로만 인정(치유농업 배제), "조경"은 회사 축이므로 제외.
FOREST_INDUSTRY_KEYWORDS = (
    "산림",
    "임업",
    "임산물",
    "산촌",
    "목재",
    "숲",
    "산지",
    "임도",
    "산양삼",
    "산림복지",
    "산림치유",
)

# 사회적경제 정체성 키워드 (소스 풀 예외 + 관련성 축)
SSE_IDENTITY_KEYWORDS = (
    "사회적기업",
    "예비사회적기업",
    "사회적협동조합",
    "협동조합",
    "마을기업",
    "사회적경제",
    "사회연대경제",
    "소셜벤처",
    "자활기업",
)

# 노이즈 사전 (판정 ③).
# 계약에 적힌 항목 + 같은 부류의 한국어 표면형만 덧붙였다(추석=명절, 합격=합격자,
# 공모결과/선정 결과=행사 후기·수상 부류). 새 부류는 추가하지 않았다.
NOISE_KEYWORDS = (
    "채용",
    "합격",
    "인사발령",
    "시스템",
    "서버",
    "점검",
    "진로",
    "체험 부스",
    "행사 후기",
    "수상",
    "선물",
    "기획전",
    "카달로그",
    "카탈로그",
    "명절",
    "추석",
    "청탁금지",
    "공모결과",
    "선정 결과",
    "재난 대비 점검",
)

# ─── 사업자 모집 vs 참가자 모집 (개정 v2.2 F1) ───────────────────────────
# 제목에 B2C 신호가 있고 사업자 신호가 없으면 **보류**다(배제 아님 — `핀 n` 복구 가능).
# W37 실측: "숲동행 건강출산 지원사업 수시모집", "나눔의 숲 캠프 모집 공고"가
# 신청하세요 5칸 중 2칸을 먹었다. 둘 다 회원사가 신청할 사업이 아니라 개인·가족 모집이다.
# 개정 v2.3 G1: `참여자`는 중립어라 목록에서 뺐다 — 임업 사업자 공고가 "참여자 모집"으로
# 쓰이는 사례가 실재한다(배출권거래제 외부사업, 시제품 개발 지원).
B2C_SIGNAL_KEYWORDS = (
    "참가자",
    "참가",
    "체험단",
    "캠프",
    "교실",
    "프로그램 참여",
    "건강",
    "출산",
    "가족",
    "어린이",
    "청소년",
)
B2B_SIGNAL_KEYWORDS = (
    "기업",
    "사업자",
    "단체",
    "법인",
    "협동조합",
    "사회적기업",
    "마을기업",
    "업체",
    "공급자",
    "입점",
    "조달",
    "위탁",
    # 개정 v2.3 G1: 사업자만 신청하는 사업의 표지
    "시제품",
    "배출권",
    "외부사업",
    "개발 지원",
    "인증 지원",
    "등록",
)

# 항목 섹션(신청하세요·알아두세요)의 소스 다양성 상한 (개정 v2.2 F2).
# 초과분은 보류로 내려간다.
#
# P0-B (2026-09-13): 알아두세요에도 같은 상한을 적용한다. 종전에는 신청하세요에만
# 걸려 있어, 입법예고·고시가 많은 한 부처 소스가 알아두세요 3칸을 독식할 수 있었다
# (레인 A 실측 `results/A-inventory.md` §5-5 단서 3). 부처 소스를 늘리기 전에 닫는다.
SOURCE_DIVERSITY_LIMIT = 2

# 보류 사유 (개정 v2.3 G2: 다양성 때문에 밀린 것과 상한 때문에 밀린 것을 구분한다)
HOLD_REASON_DIVERSITY = f"소스 다양성 상한(같은 소스 {SOURCE_DIVERSITY_LIMIT}건)"
HOLD_REASON_SECTION_CAP = "상한 초과"
HOLD_REASON_URL_TOO_LONG = "URL 길이 초과"
# V4 판정 ③: `핀 n` 이 자리를 먹어 밀려난 항목과, 핀 자체가 상한을 넘은 경우.
# 두 사유를 구분해야 편집자가 "내가 민 것" 과 "원래 못 실린 것" 을 구별한다.
# homelab bin/hq_digest_gate.PIN_BUMPED_REASON 과 **같은 문자열**이어야 한다
# (봇이 이 사유로 "밀려난 항목" 알림을 만든다).
HOLD_REASON_PIN_BUMPED = "핀 승격으로 밀림"
HOLD_REASON_PIN_CAP = "상한 초과(핀)"

# ─── 대상 태그 (판정 ①) ──────────────────────────────────────────────────
TAG_SOCIAL_COOP = "사협"          # 사회적협동조합
TAG_COOP = "협동조합"
TAG_SOCIAL_ENTERPRISE = "사회적기업"
TAG_VILLAGE = "마을기업"
TAG_FOREST_BIZ = "산림사업자"
TAG_ALL = "전체"

# 표시 순서 (좁은 태그부터)
TAG_ORDER = (
    TAG_SOCIAL_COOP,
    TAG_SOCIAL_ENTERPRISE,
    TAG_COOP,
    TAG_VILLAGE,
    TAG_FOREST_BIZ,
    TAG_ALL,
)

# 권역·광역 표기 (개정 v2.4 (b)). 센터명이 여러 시·도를 나열하면 권역명이 정답이다
# (예: `[세종대전충청센터]` → 충청).
REGION_BROAD_PATTERNS = (
    ("수도권", "수도권"),
    ("충청", "충청"),
    ("영남", "영남"),
    ("호남", "호남"),
)

# 지역 한정 시 붙일 도명. 긴 표기를 먼저 본다.
REGION_PATTERNS = (
    ("서울특별시", "서울"),
    ("부산광역시", "부산"),
    ("대구광역시", "대구"),
    ("인천광역시", "인천"),
    ("광주광역시", "광주"),
    ("대전광역시", "대전"),
    ("울산광역시", "울산"),
    ("세종특별자치시", "세종"),
    ("경기도", "경기"),
    ("강원특별자치도", "강원"),
    ("충청북도", "충북"),
    ("충청남도", "충남"),
    ("전라북도", "전북"),
    ("전북특별자치도", "전북"),
    ("전라남도", "전남"),
    ("경상북도", "경북"),
    ("경상남도", "경남"),
    ("제주특별자치도", "제주"),
    ("서울", "서울"),
    ("부산", "부산"),
    ("대구", "대구"),
    ("인천", "인천"),
    ("광주", "광주"),
    ("대전", "대전"),
    ("울산", "울산"),
    ("세종", "세종"),
    ("경기", "경기"),
    ("강원", "강원"),
    ("충북", "충북"),
    ("충남", "충남"),
    ("전북", "전북"),
    ("전남", "전남"),
    ("경북", "경북"),
    ("경남", "경남"),
    ("제주", "제주"),
)

# ─── 마감 라벨 (판정 ④) ──────────────────────────────────────────────────
LABEL_NEW = "새 소식"
LABEL_STANDING = "상시"
NEW_WINDOW_DAYS = 7
QUOTE_FALLBACK = "원문 확인"

# ─── 항목 줄 형식 (형식 v2.1) — 블록 파서의 정본 (사이클 6 #1) ───────────
#   신청하세요: `[라벨] 제목 — 기관 · 대상: … · 마감 …`
#   알아두세요: `제목 — 기관 · 대상: … · 의견 …까지`
# 라벨은 _deadline_fields 가 만드는 것만 인정한다 — 제목에 원래 있던 임의의
# 대괄호(`[모집]`·`[공고]`)는 제목의 일부이며 항목 판정 근거가 아니다.
# 이 정규식을 쓰는 곳은 alert.digest.blocks 하나이며, 항목 판정은 여기에
# **다음 줄이 `  [원문](URL)`** 이라는 조건을 더해서만 성립한다.
ITEM_LABELS = (LABEL_NEW, LABEL_STANDING, "마감 미정")
ITEM_LABEL_PATTERN = "(?:D-\\d+|{})".format(
    "|".join(re.escape(label) for label in ITEM_LABELS)
)
ITEM_LINE_RE = re.compile(
    r"^(?:\[(?P<label>" + ITEM_LABEL_PATTERN + r")\]\s+)?"
    r"(?P<title>\S.*?)\s+—\s+(?P<rest>\S.*)$"
)

# 항목 블록의 **구조 마커** (Codex 3차 HIGH #2). 항목 줄 바로 앞에 놓인다.
# 정규식만으로 항목을 판정하면 양방향 오류가 난다 — 산문이 항목으로 세어지고
# (`자료를 참고해 주세요 — 자세한 내용은 …` + 원문 줄 → 공고 0건인데 pass),
# `*산림 제도 개정 — 산림청` 같은 위조 항목이 상한을 우회한다.
# 이 마커는 composer 만 쓴다 — 발송 HTML·카톡 렌더는 주석 줄을 버리므로 실리지 않는다.
ITEM_MARKER_TEMPLATE = "<!-- item id={} -->"
ITEM_MARKER_RE = re.compile(r"^<!--\s*item\s+id=(\S+)\s*-->$")

# 항목이 하나도 없는 항목 섹션에 남기는 표시 (블록 파서·prune 이 같은 문자열을 쓴다)
EMPTY_SECTION_LINE = "*(항목 없음)*"
# 카톡 평문에서의 같은 표시
KAKAO_EMPTY_SECTION_LINE = "  (항목 없음)"
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")

# "유사 항목 n" **표시** 임계값 (판정 ⑥③). 병합에는 쓰지 않는다 — 사이클 10 #1에서
# 유사도 병합을 폐기했다. 유사도는 편집자에게 알리는 신호일 뿐이고, 무엇을 지울지는
# 사람이 `제외` 로 판단한다.
SIMILAR_JACCARD = 0.6
NGRAM_SIZE = 3

# 개정 v2.6 (8): created_at에 오프셋이 있으면 KST로 환산해 주간 창을 판정한다.
KST = timezone(timedelta(hours=9))
# SQL 문자열 범위는 인덱스용 1차 필터라 앞뒤로 하루 넓힌다(오프셋 최대 ±14h 흡수).
WINDOW_PREFILTER_SLACK_DAYS = 1

# 연장·재공고 표지 (개정 v2.6 (1)). 마감이 비어 있는데 이 말이 붙어 있으면
# 앞 회차의 만료된 마감을 상속시키지 않는다.
RENEWAL_KEYWORDS = ("연장", "재공고", "추가모집", "재모집", "2차")

# 카톡 평문 분할 (개정 v2.5 #12). 카카오톡 한 메시지 한도와 같은 4096자.
KAKAO_CHUNK_LIMIT = 4096
KAKAO_CHUNK_SEPARATOR = "---8<---"
KAKAO_HEADLINE_PREFIX = "이번 주 한 줄: "
# P1' 계약 §2: 월간호의 같은 자리 ("이번 달 한 줄"). 마커는 주간과 **동일**하다.
KAKAO_MONTHLY_HEADLINE_PREFIX = "이번 달 한 줄: "
KAKAO_HEADLINE_PLACEHOLDER = "(확정 필요)"

# 두 호가 쓰는 한 줄 자리의 이름 (apply_commentary·glm_enrich·preview 가 공유).
HEADLINE_LABELS = {KIND_WEEKLY: "이번 주 한 줄", KIND_MONTHLY: "이번 달 한 줄"}
# 본문에서 한 줄 자리를 알아보는 정본 정규식 — 두 표기를 모두 받는다.
HEADLINE_LINE_RE = re.compile(r"^이번 (?:주|달) 한 줄:\s*(.*)$")


def headline_label(kind: str) -> str:
    """그 종류의 호가 본문에 쓰는 한 줄 자리 이름."""
    return HEADLINE_LABELS.get(kind, HEADLINE_LABELS[KIND_WEEKLY])


def kakao_headline_prefix(kind: str) -> str:
    return (KAKAO_MONTHLY_HEADLINE_PREFIX if kind == KIND_MONTHLY
            else KAKAO_HEADLINE_PREFIX)

# 인용 span을 찾을 수 없는 raw_data 키 (링크는 사람이 읽는 문구가 아니다)
_RAW_SKIP_KEYS = ("link", "url", "href")

# 메타데이터 괄호: 센터명 접두사·날짜·연장 표기가 들어간다 → **내용까지** 지운다.
# 「」『』는 한국 공문에서 사업·법령 **이름을 인용**하는 부호이므로 내용은 남기고
# 부호만 지운다(_SYMBOL_RE가 처리). 내용까지 지우면 제목의 알맹이가 사라져서
# "…참여자 추가모집 공고"끼리 엉뚱하게 병합된다.
# 한 단계 중첩까지 소비한다 — "('26.09.30.(수) 14:00, 대전)" 처럼 괄호 안에 괄호가
# 들어간 공공기관 제목이 흔하고, 바깥 괄호만 지우면 " 14:00, 대전)"이 본문에 남아
# 지역 태그가 엉뚱하게 붙는다.
_BRACKET_RE = re.compile(
    r"[(\[{（【［<]"
    r"(?:[^()\[\]{}（）【】［］<>]|\([^()]*\)|\[[^\[\]]*\]|［[^［］]*］)*"
    r"[)\]}）】］>]"
)
# 접두 괄호 — 자격 지역은 여기서 확정한다 (개정 v2.6 (2)). 전각 대괄호도 인식.
_PREFIX_BRACKET_RE = re.compile(
    r"^\s*[(\[（【［]([^()\[\]（）【】［］]*)[)\]）】］]"
)
# 행사 장소 문맥 — 자격 지역이 아니다 (개정 v2.6 (2)).
# 사이클 13 #4: `에서` 는 **장소 동사가 따를 때만** 장소 신호다.
# `[경기에서 사업하는 기업]` 은 자격 조건이지 행사 장소가 아니다 —
# 토큰 존재만으로 괄호를 버리면 자격 지역이 사라진다(대상이 넓어져 오배포).
_VENUE_VERBS = r"개최|진행|열린|열립|열리|실시"
_VENUE_CONTEXT_RE = re.compile(
    r"(?:개최\s*)?장소\s*[:：][^)\]]*"
    r"|[가-힣]{2,5}에서\s*[^)\]]{0,10}?(?:" + _VENUE_VERBS + r")"
    r"|개최지\s*[:：][^)\]]*"
)
# 콜론 없는 장소 문맥 (사이클 11 #5). `[설명회 장소 서울]`·`[서울 개최]` 처럼
# 구분 기호가 없어도 행사 장소는 자격 지역이 아니다. **괄호 그룹 안에서만** 본다.
#
# 사이클 12 #6: 단독 `장` 을 뺐다. `[경기 사업장 보유 기업]` 처럼 **자격 조건**에
# 들어간 `장` 을 장소 신호로 읽어 지역 제한이 사라졌다 — 자격 지역을 잃는 것은
# 행사 장소를 지역으로 오인하는 것보다 나쁘다(대상이 넓어져 오배포가 된다).
_VENUE_TOKEN_RE = re.compile(
    r"장소|개최|회장|행사장|에서\s*[^)\]]{0,10}?(?:" + _VENUE_VERBS + r")"
)
# 괄호 내용을 지우고 남은 알맹이가 이보다 짧으면 부호만 지우는 쪽으로 되돌린다.
_MIN_DEDUP_KEY_CHARS = 8
_DATE_TOKEN_RE = re.compile(
    r"\d{1,4}\s*[.\-/]\s*\d{1,2}(?:\s*[.\-/]\s*\d{1,2})?\.?"
    r"|\d{1,4}\s*년|\d{1,2}\s*월|\d{1,2}\s*일|\d{1,2}\s*차|\d{1,2}\s*분기"
)
_SYMBOL_RE = re.compile(r"[^0-9A-Za-z가-힣ㄱ-ㅎㅏ-ㅣ\s]")


_QUOTE_ELIGIBILITY_PATTERNS = (
    r"(?:참여|신청|지원|모집)\s*(?:자격|대상)\s*[:：]\s*[^\n]{2,60}",
    r"(?:참여|신청|지원|모집)\s*(?:자격|대상)\s*은?\s+[^\n]{2,60}",
    r"대상\s*[:：]\s*[^\n]{2,60}",
)

_QUOTE_AMOUNT_PATTERNS = (
    r"최대\s*\d[\d,]*\s*(?:억|천만|백만|만)?\s*원",
    r"\d[\d,]*\s*(?:억|천만|백만|만)\s*원",
    r"\d[\d,]*\s*원\s*(?:이내|한도|지원)",
)


class Classification(NamedTuple):
    """분류 결과 (순수 함수 classify_item의 반환값).

    verdict: VERDICT_APPLY | VERDICT_NOTICE | VERDICT_HOLD | VERDICT_EXCLUDE
    reason: 판정 사유 (배제·보류 목록에 그대로 쓴다)
    matched: 매칭 근거 키워드
    tags: 대상 태그 (없으면 빈 튜플 → 보류)
    region: 지역 한정 도명 (없으면 None)
    """

    verdict: str
    reason: str
    matched: Tuple[str, ...]
    tags: Tuple[str, ...]
    region: Optional[str]
    # V4 판정 ③: 이 항목을 `핀 n` 으로 승격하면 **어느 섹션**으로 가는가.
    # 보류 판정에만 채운다 — 편집자가 섹션을 고르지 않아도 되도록 분류가 미리 정한다.
    # 기본값이 있으므로 기존 위치 인자 생성(테스트 포함)은 그대로 성립한다.
    pin_section: Optional[str] = None


def get_week_date_range(week_str: str) -> Tuple[str, str]:
    """ISO 주 표기(YYYY-Www)에서 시작/종료 날짜를 반환.

    Args:
        week_str: ISO 주 표기 (예: "2026-W13")

    Returns:
        (시작일, 종료일) 튜플 (YYYY-MM-DD 형식)
    """
    parts = week_str.split("-W")
    year = int(parts[0])
    week = int(parts[1])

    # ISO 8601: 주는 월요일부터 시작
    jan4 = datetime(year, 1, 4)
    week_one_monday = jan4 - timedelta(days=jan4.weekday())
    week_start = week_one_monday + timedelta(weeks=week - 1)
    week_end = week_start + timedelta(days=6)

    return week_start.strftime("%Y-%m-%d"), week_end.strftime("%Y-%m-%d")


def get_month_date_range(month_str: str) -> Tuple[str, str]:
    """월간호 키(`YYYY-Mmm`)에서 그 달의 1일과 말일 (P1' 계약 §2).

    `2026-M09` → ("2026-09-01", "2026-09-30"). 대상은 **그 달에 posted 된 것**이며,
    창 판정 규칙은 주간호와 같다(compose 가 같은 코드로 자른다).
    """
    year_text, _, month_text = month_str.partition("-M")
    year = int(year_text)
    month = int(month_text)
    first = date(year, month, 1)
    last = (date(year + (month == 12), (month % 12) + 1, 1) - timedelta(days=1))
    return first.strftime("%Y-%m-%d"), last.strftime("%Y-%m-%d")


def get_issue_date_range(issue_str: str) -> Tuple[str, str]:
    """호 키 → (창 시작, 창 끝) 날짜 문자열. 종류에 따라 주/달을 자른다."""
    if issue_kind(issue_str) == KIND_MONTHLY:
        return get_month_date_range(issue_str)
    return get_week_date_range(issue_str)


def strip_controls(text: str) -> str:
    """허용되지 않은 제어 문자를 제거 (계약 W10 사이클6 #2).

    DB·폼에서 들어온 제목·요약·의견에 `\v`·`\r` 같은 문자가 섞이면 파서마다
    줄 수가 달라져 "같은 본문, 다른 항목 수" 가 된다. 저장 시점에 없앤다.
    (검증 단계에도 fail-closed 게이트가 있다 — 여기는 애초에 만들지 않는 쪽.)
    """
    from alert.digest.prune import strip_control_chars

    return strip_control_chars(text)


def normalize_title(title: str) -> str:
    """제목 정규화: 공백 정규화(개행·탭 제거) + 제어 문자 제거.

    제어 문자 제거는 계약 W10 사이클6 #2 다 — DB·폼에서 들어온 제목에 `\v` 같은
    문자가 섞이면 파서마다 줄 수가 달라져 "같은 본문, 다른 항목 수" 가 된다.
    여기는 애초에 만들지 않는 쪽이고, checker 에 fail-closed 게이트가 또 있다.
    """
    return " ".join(strip_controls(title or "").split())


# 개정 v2.5 (#2): 제목은 링크·HTML을 렌더하지 않는다. 링크는 "원문" 필드로만 나간다.
# 개정 v2.6 (3): 괄호 내용이 **URL일 때만** 링크로 본다. `[모집](~9.30)`,
# `[모집](산림사업자)` 같은 정상 표기는 원문 그대로 보존한다.
_MD_LINK_IN_TITLE_RE = re.compile(
    r"\[([^\]]*)\]\(\s*(?:https?://|www\.)(?:[^()\s]|\([^()]*\))*\)"
)
_AUTOLINK_RE = re.compile(r"<(\s*(?:https?://|www\.)[^>]*)>")


# 제목 선두에서 **문서 구조를 바꿀 수 있는** 마크다운 구문 → 전각 치환 (사이클 8 #2).
# DB 제목이 `## 산림 제도 개정` 이면 발송본에서 섹션 헤딩이 되어 뒤 항목이 전부 산문
# 섹션으로 밀려났고, `*산림 제도 개정` 이면 정상 항목이 산문으로 판정돼 0건·fail 이었다.
# 제목은 사람이 읽는 문자열이고, 구조는 composer 만 만든다 — 그 경계를 문자로 못박는다.
_LEADING_FULLWIDTH = {
    "#": "＃", "*": "＊", "-": "－", "+": "＋", ">": "＞", "|": "｜",
    "~": "～", "=": "＝", "·": "・", "•": "・",
}
_LEADING_ORDERED_RE = re.compile(r"^(\d+)\.")
# 제목의 모든 괄호 그룹 (선두·중간·후미) — 병합 서명과 지역 탐색이 함께 쓴다.
_ANY_BRACKET_GROUP_RE = re.compile(
    r"[(\[（【［]([^()\[\]（）【】［］]*)[)\]）】］]"
)
# 항목 줄의 구분자와 겹치는 em dash — 제목 안에 있으면 제목/꼬리 경계가 흔들린다.
_EM_DASH = "—"
_EN_DASH = "–"


def neutralize_title_structure(text: str) -> str:
    """제목 선두의 마크다운 구문을 중화한다 (사이클 8 #2).

    ①선두 기호 런(`#`·`*`·`-`·`>` …) → 전각
    ②선두 번호 목록 `1.` → `1．`
    ③제목 안의 em dash → en dash (항목 줄 구분자 ` — ` 와 겹치지 않게)

    선두 대괄호(`[모집]`)는 **중화하지 않는다** (사이클 9 #6). 링크 판정은 괄호 내용이
    URL 일 때만이고, 항목 줄 판정은 라벨 목록과 정확히 일치할 때만이므로 무해하다 —
    `[D-9]` 흉내는 items.json 제목 대조가 잡는다(사이클 8 #1).
    """
    if not text:
        return text
    index = 0
    while index < len(text) and text[index] in _LEADING_FULLWIDTH:
        index += 1
    if index:
        text = "".join(_LEADING_FULLWIDTH[c] for c in text[:index]) + text[index:]
    matched = _LEADING_ORDERED_RE.match(text)
    if matched:
        text = matched.group(1) + "．" + text[matched.end():]
    return text.replace(_EM_DASH, _EN_DASH)


def sanitize_title(title: str) -> str:
    """제목에서 링크 문법·HTML 태그·**문서 구조 구문**을 제거한다.

    - `[텍스트](http…)` → `텍스트` (URL은 버린다 — 링크는 "원문" 필드의 몫)
    - `<https://…>` → `https://…` (꺾쇠 제거)
    - 남은 `<`·`>`는 전각으로 바꿔 태그가 만들어지지 못하게 한다
    - 괄호 내용이 URL이 아니면 표기를 그대로 둔다 (`[모집]`·`(~9.30)` 보존)
    - **선두 마크다운 구문은 전각으로 중화한다** (사이클 8 #2 — 구조 변형 차단)
    """
    text = normalize_title(title)
    text = _MD_LINK_IN_TITLE_RE.sub(lambda m: m.group(1), text)
    text = _AUTOLINK_RE.sub(lambda m: m.group(1).strip(), text)
    text = text.replace("<", "＜").replace(">", "＞")
    text = neutralize_title_structure(" ".join(text.split()))
    return " ".join(text.split())


def _strip_tokens(text: str) -> str:
    text = _DATE_TOKEN_RE.sub(" ", text)
    text = _SYMBOL_RE.sub(" ", text)
    return " ".join(text.split())


def merge_title_key(title: str) -> str:
    """병합 판정용 **보수** 정규화 — 공백(Z*)과 구두점(P*)만 지운다 (사이클 11 #1).

    지우는 것은 **공백(Z*)뿐**이다. 구두점·숫자·기호·문자는 전부 남는다 —
    구두점 하나가 금액·회차를 가르기 때문이다(사이클 12 #1):
      `최대 1.5억원 지원사업` / `최대 15억원 지원사업`  → 구두점을 지우면 같은 키
      `(1·3차)` / `(13차)`                              → 같음
    구두점만 다른 제목은 병합하지 않고 "유사 항목" 으로 표시한다. 판단은 편집자 몫이다.

    공백은 지운다 — `사업개발비 지원사업` 과 `사업개발비지원사업` 은 같은 공고이고,
    갈라놓으면 중복이 슬롯을 두 개 차지한다(Codex 7차 LOW #6).
    병합은 이 키가 **완전히 같을 때만** 일어난다.
    """
    return "".join(
        char for char in normalize_title(title)
        if not (char.isspace() or unicodedata.category(char)[0] == "Z")
    )


def dedup_key(title: str) -> str:
    """중복 판정용 정규화 — **괄호 내용은 남긴다** (사이클 9 #2).

    예전에는 괄호 그룹의 내용까지 지웠다(`_BRACKET_RE`). 그 결과
    `… 지원사업 모집 [경기]` 와 `… 지원사업 모집 [강원]` 의 정규화 결과가 같아져,
    지역이 다른 유효 공고가 하나로 병합되며 한 건이 sections·holds 양쪽에서
    사라졌다(Codex 5차 HIGH #3). 지역·회차·센터명은 괄호 안에 들어오는 일이 많으므로
    괄호 내용은 판정의 **근거**다. 지우는 것은 부호·날짜 토큰·공백뿐이다.
    """
    return _strip_tokens(normalize_title(title))


def title_ngrams(title: str, n: int = NGRAM_SIZE) -> frozenset:
    """정규화된 제목의 문자 n-gram 집합."""
    compact = dedup_key(title).replace(" ", "")
    if not compact:
        return frozenset()
    if len(compact) <= n:
        return frozenset([compact])
    return frozenset(compact[i:i + n] for i in range(len(compact) - n + 1))


def jaccard(left: frozenset, right: frozenset) -> float:
    """두 n-gram 집합의 Jaccard 유사도."""
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _hits(text: str, keywords: Sequence[str]) -> Tuple[str, ...]:
    """text에 포함된 키워드를 등장 순서가 아니라 사전 순서대로 반환."""
    return tuple(kw for kw in keywords if kw in text)


def strip_brackets(text: str) -> str:
    """대괄호·괄호 안 내용 제거 (센터명 접두사가 지역으로 오인되는 것을 막는다)."""
    return " ".join(_BRACKET_RE.sub(" ", normalize_title(text)).split())


_REGION_SUFFIXES = ("센터", "권역", "광역", "특별", "지역", "도", "시", "권")
# 처소격 조사 — `경기에서 사업하는 기업`의 `경기`는 지역이다 (사이클 13 #4).
# `에`는 뒤가 음절로 이어지면(`에너지`) 낱말의 일부이므로 경계로 치지 않는다.
_REGION_PARTICLES = ("에서", "에는", "에도", "에만")


def _is_hangul_syllable(char: str) -> bool:
    return bool(char) and "가" <= char <= "힣"


def _region_boundary_ok(text: str, pattern: str, pos: int) -> bool:
    """지역 토큰 경계 규칙 (개정 v2.6 (4) + 사이클 13 #4).

    `경기침체`·`대구목재`처럼 다른 낱말에 묻힌 토큰은 지역으로 인정하지 않는다.
    허용: 문자열 끝 / 공백 / 구두점 / {센터·도·시·권·권역·지역·광역·특별} /
    처소격 조사(`에서`·`에`) / 바로 다음에 또 다른 지역·권역 토큰
    (센터명 연쇄: `세종대전충청센터`).
    """
    rest = text[pos + len(pattern):]
    if not rest:
        return True
    head = rest[0]
    if head.isspace():
        return True
    if not (head.isalnum() or "가" <= head <= "힣"):
        return True
    if any(rest.startswith(suffix) for suffix in _REGION_SUFFIXES):
        return True
    if any(rest.startswith(particle) for particle in _REGION_PARTICLES):
        return True
    if rest.startswith("에") and not _is_hangul_syllable(rest[1:2]):
        return True
    if any(rest.startswith(other) for other, _ in REGION_PATTERNS):
        return True
    if any(rest.startswith(other) for other, _ in REGION_BROAD_PATTERNS):
        return True
    return False


def _scan_regions(text: str) -> List[str]:
    """텍스트에 등장하는 시·도명 (표시명 기준 중복 제거, 경계 규칙 적용)."""
    found: List[str] = []
    for pattern, display in REGION_PATTERNS:
        if display in found:
            continue
        start = 0
        while True:
            pos = text.find(pattern, start)
            if pos < 0:
                break
            if _region_boundary_ok(text, pattern, pos):
                found.append(display)
                break
            start = pos + 1
    return found


def _scan_broad_region(text: str) -> Optional[str]:
    for pattern, display in REGION_BROAD_PATTERNS:
        pos = text.find(pattern)
        if pos >= 0 and _region_boundary_ok(text, pattern, pos):
            return display
    return None


def _region_from(text: str) -> Optional[str]:
    """시·도가 하나면 그것, 여럿이거나 없으면 권역명, 그래도 없으면 None."""
    singles = _scan_regions(text)
    if len(singles) == 1:
        return singles[0]
    broad = _scan_broad_region(text)
    if broad:
        return broad
    return None


def prefix_brackets(title: str) -> List[str]:
    """제목 맨 앞에 연달아 붙은 괄호 그룹의 내용 (등장 순서)."""
    groups: List[str] = []
    rest = normalize_title(title)
    while True:
        matched = _PREFIX_BRACKET_RE.match(rest)
        if not matched:
            break
        groups.append(matched.group(1).strip())
        rest = rest[matched.end():]
    return groups


def prefix_bracket(title: str) -> str:
    """제목 맨 앞 괄호의 내용 (없으면 빈 문자열)."""
    groups = prefix_brackets(title)
    return groups[0] if groups else ""


def prefix_signature(title: str) -> str:
    """제목 **선두** 괄호 그룹의 전체 문자열 (지역 탐색 진단용)."""
    return "".join(f"[{group}]" for group in prefix_brackets(title))


def bracket_regions(title: str) -> Tuple[str, ...]:
    """제목의 **모든** 괄호 그룹에서 찾은 지역 (선두·중간·후미, 등장 순서).

    선두만 보면 후미 괄호(`… 모집 [경기]`)를, 선두·후미만 보면 중간 괄호
    (`… 지원사업 [경기 소재 기업] 모집`)를 놓친다 — 지역이 양쪽 None 이 되어 병합
    키가 같아졌다(Codex 5차 HIGH #3 · 10차 MEDIUM). 사이클 14 #2 부터 infer_region
    이 **이 함수의 첫 값**을 쓴다 — 스캔 규칙이 한 곳에만 있어야 갈라지지 않는다.
    """
    found = []
    for group in _ANY_BRACKET_GROUP_RE.findall(normalize_title(title)):
        if is_venue_group(group):
            continue
        region = _region_from(_drop_venue_context(group))
        if region and region not in found:
            found.append(region)
    return tuple(found)


def _drop_venue_context(text: str) -> str:
    """행사 장소 문맥을 지운다 — 자격 지역이 아니다."""
    return " ".join(_VENUE_CONTEXT_RE.sub(" ", text).split())


def is_venue_group(group: str) -> bool:
    """괄호 그룹이 **행사 장소** 문맥인가 (사이클 11 #5).

    콜론이 있든 없든(`장소: 서울`·`장소 서울`·`서울 개최`) 장소 토큰이 보이면
    그 괄호의 지역은 신청 자격이 아니다.
    """
    return bool(_VENUE_TOKEN_RE.search(group or ""))


def infer_region(title: str) -> Optional[str]:
    """제목에서 **신청 자격 지역**을 추론 (개정 v2.4 (b) + v2.6 (2)(4)).

    ① 괄호 그룹을 **등장 순서대로 전부** 훑는다 — 선두·중간·후미
       (`[모집][경기]` · `사회적기업 지원사업 [경기 소재 기업] 모집` · `… 모집 [경기]`).
       행사 장소 문맥인 그룹은 건너뛰고, 지역을 만나면 거기서 확정하고 끝낸다.
    ② 괄호에 지역이 없으면 괄호 밖 본문을 본다(장소 문맥 제거 후).
    여러 시·도가 섞여 있으면 권역명을 쓰고, 권역명도 없으면 붙이지 않는다.

    주의: announcements 스키마에는 소스별 지역 필드가 없다(스키마 변경 금지). 그래서
    판정 근거는 제목뿐이다 — 소스 지역 필드가 생기면 여기에 합친다.
    """
    # 사이클 9 #2 → 14 #2: 괄호 그룹을 **전부** 훑는다(선두·중간·후미 = 등장 순서).
    # 선두만 보면 후미(`… 모집 [경기]`)를, 선두·후미만 보면 중간
    # (`… 지원사업 [경기 소재 기업] 모집`)을 놓친다 — 지역이 None 이 되어 경기/강원
    # 공고가 하나로 병합됐다(Codex 5차 HIGH #3 · 10차 MEDIUM).
    # 첫 지역에서 확정하고 끝낸다 — 뒤 그룹을 더 보면 행사 장소
    # (`(설명회 장소: 서울)`)가 섞여 자격 지역이 사라진다. 장소 문맥 필터는
    # bracket_regions 안에서 위치와 무관하게 같은 규칙으로 걸린다.
    regions = bracket_regions(title)
    if regions:
        return regions[0]

    body = _drop_venue_context(strip_brackets(title))
    return _region_from(body)


def infer_target_tags(text: str) -> Tuple[str, ...]:
    """대상 태그 추론 (판정 ①). 못 붙이면 빈 튜플 → 호출자가 보류로 내린다."""
    tags: Set[str] = set()

    if "사회적협동조합" in text:
        tags.add(TAG_SOCIAL_COOP)
    # `사회적협동조합`을 지운 뒤에도 `협동조합`이 남으면 일반 협동조합도 대상이다.
    if "협동조합" in text.replace("사회적협동조합", ""):
        tags.add(TAG_COOP)
    if "사회적기업" in text or "소셜벤처" in text:
        tags.add(TAG_SOCIAL_ENTERPRISE)
    if "마을기업" in text:
        tags.add(TAG_VILLAGE)
    if _hits(text, FOREST_INDUSTRY_KEYWORDS):
        tags.add(TAG_FOREST_BIZ)

    if not tags and ("사회적경제" in text or "사회연대경제" in text):
        tags.add(TAG_ALL)

    return tuple(tag for tag in TAG_ORDER if tag in tags)


def _institution_hits(
    title: str, relevance: Tuple[str, ...]
) -> Tuple[str, ...]:
    """제목의 제도 키워드.

    개정 v2.6 (6): 단독 `계획`·`발표`는 **산림 업종 또는 사회적경제 정체성** 키워드를
    동반할 때 인정한다(`사회적기업 성장 추진계획` → 알아두세요). 계약에 없던 산림
    한정 조건을 걷어냈다.
    """
    hits = _hits(title, INSTITUTION_KEYWORDS)
    if not hits:
        return ()
    if relevance:
        return hits
    return tuple(kw for kw in hits if kw not in BARE_INSTITUTION_KEYWORDS)


def classify_item(title: str, summary: str, source: str) -> Classification:
    """제목·요약·소스만 보고 섹션/보류/배제를 결정하는 순수 함수 (룰 v2.1 + 개정 v2.5).

    Args:
        title: 공고 제목
        summary: DB summary (없으면 빈 문자열)
        source: 크롤러 소스 키

    Returns:
        Classification. 마감 경과 판정은 날짜가 필요하므로 여기서 하지 않는다
        (compose 단계에서 중복 병합 **뒤에** VERDICT_EXCLUDE "마감 경과"로 강등된다).
    """
    title = normalize_title(title)
    summary = normalize_title(summary or "")
    text = f"{title} {summary}".strip()

    # ② 소스 풀. 협의회 소스가 아니면 제목의 사회적경제 정체성 키워드만이 통행권이다.
    if source not in COUNCIL_SOURCES:
        if not _hits(title, SSE_IDENTITY_KEYWORDS):
            return Classification(
                VERDICT_EXCLUDE, "협의회 소스 풀 외", (), (), None
            )

    # ③ 관련성 = 산림 업종 ∨ 사회적경제 정체성
    forest = _hits(text, FOREST_INDUSTRY_KEYWORDS)
    identity = _hits(text, SSE_IDENTITY_KEYWORDS)
    relevance = forest + identity
    tags = infer_target_tags(text)
    region = infer_region(title)

    # 기회·제도 신호는 **제목에서만** 인정한다 (룰 v2.1의 "제목/본문"을 제목으로 좁힘).
    # 근거(W37 실측): forest_press 보도자료 요약에는 "모집"·"정책"·"시행" 같은 상용구가
    # 늘 들어 있어서 본문까지 보면 관리소 활동 기사가 신청/제도 섹션으로 올라온다.
    opportunity = _hits(title, OPPORTUNITY_KEYWORDS)
    institution = _institution_hits(title, relevance)

    # V4 판정 ③: 보류 항목의 **승격 목적지**. 입법·행정예고·고시가 있으면 제도이고,
    # 기회 신호가 있으면 신청, 둘 다 없으면(섹션 판정 불명) 중립인 알아두세요다.
    pin_target = (
        VERDICT_NOTICE
        if _hits(title, INSTITUTION_PRIORITY_KEYWORDS)
        else VERDICT_APPLY if opportunity else VERDICT_NOTICE
    )

    # ③ 노이즈 사전 — 개정 v2.5 (#6): **제목에만** 적용한다. 요약의 "통합정보시스템에서
    # 접수" 같은 접수 안내 상용구로 유효 공고를 영구 배제하던 결함을 막는다.
    # 제목에 기회·제도 신호가 같이 있으면 배제가 아니라 **보류**(편집자 복구 가능).
    noise = _hits(title, NOISE_KEYWORDS)
    if noise:
        if relevance and (opportunity or institution):
            return Classification(
                VERDICT_HOLD,
                f"노이즈 의심: {noise[0]}",
                relevance + noise,
                tags,
                region,
                pin_target,
            )
        return Classification(
            VERDICT_EXCLUDE, f"노이즈: {noise[0]}", noise, (), None
        )

    if not relevance:
        return Classification(VERDICT_EXCLUDE, "관련성 없음", (), (), None)

    # ① 대상 태그를 못 붙이면 발송본에 싣지 않는다
    if not tags:
        return Classification(
            VERDICT_HOLD, "대상 태그 없음", relevance, (), None, pin_target
        )

    # 개정 v2.5 (#10): 입법예고·행정예고·고시는 `공고`보다 우선한다.
    priority = _hits(title, INSTITUTION_PRIORITY_KEYWORDS)
    if priority:
        return Classification(
            VERDICT_NOTICE,
            f"제도: {priority[0]}",
            relevance + institution,
            tags,
            region,
        )

    if opportunity:
        # 개정 v2.2 F1: 참가자 모집(B2C)은 보류. 사업자 신호가 하나라도 있으면 통과.
        b2c = _hits(title, B2C_SIGNAL_KEYWORDS)
        b2b = _hits(title, B2B_SIGNAL_KEYWORDS)
        if b2c and not b2b:
            return Classification(
                VERDICT_HOLD,
                f"참가자 모집(B2C): {b2c[0]}",
                relevance + opportunity + b2c,
                tags,
                region,
                VERDICT_APPLY,
            )
        return Classification(
            VERDICT_APPLY,
            f"기회: {opportunity[0]}",
            relevance + opportunity,
            tags,
            region,
        )

    if institution:
        return Classification(
            VERDICT_NOTICE,
            f"제도: {institution[0]}",
            relevance + institution,
            tags,
            region,
        )

    return Classification(
        VERDICT_HOLD, "섹션 판정 불명", relevance, tags, region, pin_target
    )


# ─── 월간 종합호 선별 (P1' 계약 §2) ──────────────────────────────────────
# 월간호가 싣는 것은 **행동 대상이 아닌 것**이다: 정책 방향·계획·통계·보도자료·
# (마감 없는) 행사·2차 미디어 기사. 판정은 새 분류기를 만들지 않고 **주간호 판정의
# 부정**으로 한다 — 두 호가 같은 근거를 쓰지 않으면 같은 공고가 양쪽에 실린다.
#   · 주간호 섹션 판정이 `신청하세요` 인 항목 → 주간호 몫
#   · 마감이 있는 항목(알아두세요의 의견 마감·마감 있는 행사 포함) → 주간호 몫
MONTHLY_HOLD_ACTIONABLE = "행동 대상 — 주간호 몫"
MONTHLY_HOLD_DEADLINE = "마감 있음 — 주간호 몫"
# 라운드 3 (Codex MEDIUM): **추출 실패**와 **진짜 마감 없음**은 다른 사실이다.
# DB period_end 가 비어 있는 것은 "마감이 없다" 가 아니라 "우리가 못 읽었다" 일 수
# 있다 — 소스 32개 중 기간 추출기가 있는 것은 둘뿐이기 때문이다(분석서 §1).
# 제목·요약에 마감 단서가 보이는데 DB 가 비어 있으면 **모른다** 고 말하고 내린다.
MONTHLY_HOLD_DEADLINE_UNKNOWN = "마감 미확인"
# 라운드 3 (Codex MEDIUM): 월간 지면은 **허용 목록**이다. (a)/(b)/(c) 가 아니면
# 들어오지 않는다 — "배제되지 않은 나머지" 를 싣는 규칙은 `섹션 판정 불명` 을
# 전부 통과시켰다.
MONTHLY_HOLD_NOT_ELIGIBLE = "월간 대상 아님"
# 라운드 2: 주간호가 이미 "회원이 신청할 사업이 아니다" 라고 판정한 부류는 월간호
# 지면에도 올리지 않는다. 1R 실측에서 월간 후보 24건 중 6건이 이 둘이었다.
MONTHLY_HOLD_NOT_MONTHLY = "월간호 대상 아님 (노이즈·참가자 모집)"
MONTHLY_EXCLUDED_HOLD_PREFIXES = ("노이즈 의심", "참가자 모집(B2C)")
# 라운드 2 (c): 협의회 어휘가 맞지 않은 2차 미디어 기사는 싣지 않는다.
MONTHLY_HOLD_NO_COUNCIL_MATCH = "협의회 어휘 없음 — 2차 미디어 제외"

# 라운드 2 (b): 월간호가 기관 보도·정책 행을 되살리는 소스.
# `mafra` 는 `COUNCIL_SOURCES` 밖이라 주간 분류가 "협의회 소스 풀 외"로 배제한다 —
# 월간호는 그 배제를 뒤집는다(마감 없는 정책·보도자료가 이 레인의 본체이기 때문).
MONTHLY_PRESS_SOURCES = ("forest_press", "mafra", "socialenterprise", "coop")
# 허용 목록의 규칙 이름 (라운드 3). 항목에 `monthly_rule` 로 실려 판정 근거가 된다.
MONTHLY_RULE_NOTICE = "a"       # 주간 판정이 `알아두세요`
MONTHLY_RULE_PRESS = "b"        # 기관 보도·정책
MONTHLY_RULE_MEDIA = "c"        # 2차 미디어
# 되살리지 않는 배제 사유 — 노이즈는 어느 호에서도 노이즈다.
MONTHLY_RESCUE_BLOCKED_PREFIXES = ("노이즈",)
MONTHLY_RESCUE_PRESS_REASON = "월간 편입: 기관 보도·정책"
MONTHLY_RESCUE_MEDIA_REASON = "월간 편입: 2차 미디어"

# 2차 미디어 행의 종류 값 (P1-R 레인: `announcements.kind`). 컬럼이 없는 DB에서는
# 어떤 행도 media 가 아니므로 이 경로는 그대로 잠들어 있다.
MEDIA_KIND = "media"
# 미디어 항목 블록 앞에 놓는 표식. 항목 마커와 **다른 줄**이다 —
# `ITEM_MARKER_RE` 를 건드리면 blocks.parse_blocks 가 항목을 못 알아본다.
MEDIA_MARKER = "<!-- media -->"
# 저작권 규율: 기사에서 본문으로 옮기는 것은 제목·링크·(V3 보강의) 원문 1문장뿐이다.
MONTHLY_FOOTER_LINE = "기사 항목은 제목·링크·원문 1문장만 인용합니다."

# ─── 2차 미디어의 월간호 2차 관문 (라운드 5) ─────────────────────────────
# 근거: `results/G-sample-review.md` — 적재 프로파일은 "산림 관련성" 만 보므로
# 임업 전문지 헤드라인이 거의 전부 통과한다(표본 40건 중 kfnews 23건 전량 통과,
# 점수 0.5~0.6 고착). 그중 다수는 사설·기관 행보·태세 보도라 회원이 움직일 일이
# 없다. 적재 기준을 조이면 회사·주간 경로가 함께 흔들리므로, **월간 지면에서만**
# 두 번째 관문을 세운다.
MONTHLY_HOLD_MEDIA_NOISE = "미디어 노이즈"
MONTHLY_HOLD_MEDIA_CAP = "미디어 상한"
# 라운드 6: 기관 보도·정책도 같은 두 갈래 관문을 지난다 — 어휘만 다르다.
MONTHLY_HOLD_PRESS_NOISE = "보도 노이즈"
# 5칸 중 기사에 내줄 수 있는 최대 칸 수. 나머지는 공고·제도 몫이다.
MONTHLY_MEDIA_LIMIT = 2


def _council_profile():
    """협의회 적재 프로파일 설정 (없거나 깨지면 None) — 지연 로딩.

    composer 는 표준 라이브러리만 import 하는 모듈이었다. 어휘 정본이
    `alert/config.yaml` 이므로 여기서만 설정을 읽되, import 실패가 조립 전체를
    죽이지 않도록 지연·방어 로딩한다(sections._composer 와 같은 규율).
    """
    try:
        from alert.config import get_config

        return get_config().council_profile
    except Exception:       # noqa: BLE001 — 설정을 못 읽으면 관문이 닫힌다
        return None


def _gate_vocab(cue_field: str, exclude_field: str
                ) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """설정에서 (단서, 제외어). 못 읽으면 **빈 단서**(= 전면 차단)."""
    profile = _council_profile()
    if not profile:
        return (), ()
    return (
        tuple(getattr(profile, cue_field, None) or ()),
        tuple(getattr(profile, exclude_field, None) or ()),
    )


def _gate_reason(
    title: str,
    cues: Sequence[str],
    excludes: Sequence[str],
    noise_reason: str,
) -> Optional[str]:
    """2차 관문의 공통 판정 — 미디어와 기관 보도가 같은 기계를 쓴다.

    ① 제외어가 제목에 있으면 내린다 ② 단서가 **하나도** 없으면 내린다.
    판정은 제목만 본다 — 요약은 저작권상 렌더하지 않으므로 판정 근거로도 쓰지
    않는다(본문에 실리지 않는 것으로 실을지 말지를 정하면 근거가 보이지 않는다).
    """
    text = normalize_title(title or "")
    for term in excludes:
        if term and term in text:
            return noise_reason
    if not any(cue and cue in text for cue in cues):
        return noise_reason
    return None


def press_gate_vocab() -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """규칙 (b) 기관 보도·정책의 2차 관문 어휘 (라운드 6)."""
    return _gate_vocab("press_action_cues", "press_exclude")


def press_gate_reason(
    title: str,
    cues: Sequence[str] = (),
    excludes: Sequence[str] = (),
) -> Optional[str]:
    """기관 보도·정책을 월간 지면에서 내릴 이유. 실을 수 있으면 None."""
    return _gate_reason(title, cues, excludes, MONTHLY_HOLD_PRESS_NOISE)


def media_gate_vocab() -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """(행동·제도 단서, 제외어). 설정을 못 읽으면 **빈 단서**(= 전면 차단).

    비어 있을 때 통과시키면 관문이 없는 것과 같다 — 2차 관문의 기본값은
    fail-closed 다. 설정 한 줄을 비우는 것이 미디어 킬 스위치가 된다.
    """
    return _gate_vocab("media_action_cues", "media_exclude")


def media_gate_reason(
    title: str,
    cues: Sequence[str] = (),
    excludes: Sequence[str] = (),
) -> Optional[str]:
    """2차 미디어를 월간 지면에서 내릴 이유. 실을 수 있으면 None (결정론).

    ① 제외어가 제목에 있으면 내린다 (사설·행보·의전·태세)
    ② 행동·제도 단서가 **하나도** 없으면 내린다
    판정은 제목만 본다 — 요약은 저작권상 렌더하지 않으므로 판정 근거로도 쓰지
    않는다(본문에 실리지 않는 것으로 실을지 말지를 정하면 근거가 보이지 않는다).
    """
    return _gate_reason(title, cues, excludes, MONTHLY_HOLD_MEDIA_NOISE)


# 마감 단서 — DB 가 비어 있어도 **사람 눈에는 보이는** 마감 표기 (라운드 3).
# 목적은 날짜를 얻는 것이 아니라 "모른다" 를 알아내는 것이다. 그래서 값은 쓰지
# 않고 존재만 본다 — composer 의 철칙(마감 근거는 DB period_end 뿐, 사이클 12 #3)은
# 그대로다. 여기서 뽑은 날짜는 어디에도 렌더되지 않는다.
DEADLINE_CUE_WORDS = (
    "까지",
    "마감",
    "접수기간",
    "접수 기간",
    "신청기간",
    "신청 기간",
    "제출기한",
    "기한",
)
_DEADLINE_CUE_RE = re.compile(
    r"~\s*\d{1,4}\s*[.\-/]\s*\d{1,2}"                       # ~9.16 · ~ 9. 30.
    r"|\d{4}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}"         # 2026-09-16
    r"|\d{1,2}\s*\.\s*\d{1,2}\s*\."                         # 9.10. (연도 생략)
    r"|\d{1,2}\s*월\s*\d{1,2}\s*일"                          # 9월 16일
    # `9/16(수)` · `9/16 수요일` — 빗금 날짜는 **괄호 요일이나 "요일" 이 따라올
    # 때만** 인정한다. 요일 한 글자만 요구하면 `1/2 수준`·`1/2 토대` 가 날짜가
    # 된다(실측: 라운드 3 테스트에서 걸렸다).
    r"|\d{1,2}\s*/\s*\d{1,2}\s*(?:\(\s*[월화수목금토일]\s*\)"
    r"|[월화수목금토일]요일)"
)


def deadline_cue(title: str, summary: str = "") -> Optional[str]:
    """제목·요약에 보이는 마감 단서. 없으면 None (결정론, 값은 쓰지 않는다).

    이 함수는 마감**일**을 만들지 않는다 — 있는지 없는지만 답한다. 마감의 근거는
    언제나 DB `period_end` 하나이고(사이클 12 #3), 여기서 찾은 문자열은 "DB 가
    비었지만 원문에는 마감이 있다" 는 **불일치의 증거**로만 쓰인다.
    """
    for field in (title or "", summary or ""):
        matched = _DEADLINE_CUE_RE.search(field)
        if matched:
            return matched.group(0).strip()
        for word in DEADLINE_CUE_WORDS:
            if word in field:
                return word
    return None


def monthly_hold_reason(item: Dict) -> Optional[str]:
    """월간호에 싣지 않을 이유 (결정론). 실을 수 있으면 None.

    `item` 은 `_build_item` 이 만든 딕셔너리이며, 마감은 중복 병합 뒤의
    **유효 마감**(`item["deadline"]`)을 본다 — 병합 전 값으로 판정하면 복제본이
    마감 없는 항목처럼 보여 월간호로 새어 들어온다.

    판정 순서 (라운드 3 — 마지막 줄이 **허용 목록**이라는 것이 요점이다):
      ① 주간 보류 사유가 노이즈 의심·참가자 모집(B2C) → 어느 호에도 싣지 않는다
      ② 마감이 있음 → 주간호 몫
      ③ DB 마감은 비었는데 원문에 마감 단서가 보임 → **마감 미확인** (추출 실패)
      ④ 2차 미디어 — 협의회 어휘가 맞은 것만
      ⑤ 주간 섹션 판정이 `신청하세요` → 주간호 몫
      ⑥ (a)/(b) 규칙에 해당하지 않으면 → **월간 대상 아님**
    """
    # 노이즈·B2C 판정이 **먼저**다 — 미디어라고 이 관문을 건너뛰면
    # `채용`·`참가자 모집` 기사가 월간 지면으로 들어온다.
    if str(item.get("reason") or "").startswith(MONTHLY_EXCLUDED_HOLD_PREFIXES):
        return MONTHLY_HOLD_NOT_MONTHLY
    if item.get("deadline"):
        return MONTHLY_HOLD_DEADLINE
    if item.get("deadline_cue"):
        return MONTHLY_HOLD_DEADLINE_UNKNOWN
    if item.get("media"):
        if not item.get("council_match"):
            return MONTHLY_HOLD_NO_COUNCIL_MATCH
        # 라운드 5: 적재 통과만으로는 부족하다 — 월간 지면의 2차 관문.
        return item.get("media_gate")
    if item["verdict"] == VERDICT_APPLY:
        return MONTHLY_HOLD_ACTIONABLE
    if item.get("monthly_rule") == MONTHLY_RULE_PRESS:
        # 라운드 6: 기관 보도자료도 적재 통과만으로는 부족하다 — 산림 어휘를
        # 언제나 갖고 있어 홍보성 보도(기술 개발·이달의 임산물·업무협약)가
        # 그대로 올라온다. 미디어와 같은 두 갈래 관문을 지난다.
        return item.get("press_gate")
    if item.get("monthly_rule") == MONTHLY_RULE_NOTICE:
        return None
    return MONTHLY_HOLD_NOT_ELIGIBLE


def monthly_rule(
    source: str, classification: "Classification", meta: Dict
) -> Optional[str]:
    """이 행이 월간 지면에 들어올 **규칙**. 해당 없으면 None (라운드 3 허용 목록).

      (a) `MONTHLY_RULE_NOTICE` — 주간 섹션 판정이 `알아두세요`
      (b) `MONTHLY_RULE_PRESS`  — `MONTHLY_PRESS_SOURCES` 의 기관 보도·정책 행으로
          협의회 어휘가 맞았거나(`council_match=1`) 회사 선택분(`council_only=0`)
      (c) `MONTHLY_RULE_MEDIA`  — `kind='media'` 이고 협의회 어휘가 맞은 것

    마감·노이즈·B2C 판정은 여기서 하지 않는다(`monthly_hold_reason` 몫) —
    이 함수는 "어느 규칙으로 들어오는가" 하나만 답한다.
    """
    council_match = bool(meta.get("council_match"))
    if meta.get("kind") == MEDIA_KIND:
        return MONTHLY_RULE_MEDIA if council_match else None
    if source in MONTHLY_PRESS_SOURCES and (
            council_match or not meta.get("council_only")):
        return MONTHLY_RULE_PRESS
    if classification.verdict == VERDICT_NOTICE:
        return MONTHLY_RULE_NOTICE
    return None


def monthly_rescue_reason(
    source: str, title: str, classification: "Classification", meta: Dict
) -> Optional[str]:
    """주간 분류가 **배제**한 행을 월간호 후보로 되살릴 이유. 없으면 None.

    되살림 자격은 `monthly_rule` 이 정하고(허용 목록), 여기서는 "배제된 행을
    되살려도 되는가" 만 더 본다:

    · 노이즈는 되살리지 않는다 — 어느 호에서도 노이즈다. 배제 사유만 보면
      충분하지 않다: 협의회 소스 풀 밖(`mafra`)은 노이즈 판정에 **닿기 전에**
      "협의회 소스 풀 외"로 끝나므로(`classify_item` 의 ② 관문), 여기서 노이즈
      사전을 제목에 한 번 더 적용한다.
    · 마감이 있으면 주간호 몫이므로 되살리지 않는다.
    """
    if str(classification.reason or "").startswith(
            MONTHLY_RESCUE_BLOCKED_PREFIXES):
        return None
    if _hits(normalize_title(title or ""), NOISE_KEYWORDS):
        return None
    if meta.get("period_end"):
        return None
    rule = monthly_rule(source, classification, meta)
    if rule == MONTHLY_RULE_MEDIA:
        return MONTHLY_RESCUE_MEDIA_REASON
    if rule == MONTHLY_RULE_PRESS:
        return MONTHLY_RESCUE_PRESS_REASON
    return None


def media_fields(raw_data: Optional[str], fallback_posted: str = "") -> Dict:
    """미디어 항목이 렌더에 쓰는 값 (P1-R 보고서 §7 의 raw_data 모양).

    **요약(summary)은 읽지 않는다.** 저작권 규율상 본문으로 옮기는 것은 제목·
    링크·발행일과 V3 보강이 만든 원문 1문장뿐이다 — 피드 요약을 렌더할 길을
    아예 만들지 않는다.
    """
    posted = ""
    if raw_data:
        try:
            loaded = json.loads(raw_data)
        except (TypeError, ValueError):
            loaded = None
        if isinstance(loaded, dict):
            posted = str(loaded.get("posted") or "")[:10]
    return {"media_date": posted or (fallback_posted or "")[:10]}


# ─── 마감 처리 (판정 ④) ──────────────────────────────────────────────────
# 개정 v2.5 (#8): `2026. 9. 12.`, `2026-9-12 18:00`, `2026년 9월 7일`, `26.09.30.(수)`,
# `2026/09/30` 를 모두 받는다. 고정폭 슬라이싱(text[:10])이 이들을 조용히 None으로
# 떨어뜨려 마감 지난 공고가 살아남고, 게시일이 [상시]로 오판됐다.
_DATE_RE = re.compile(
    r"^\s*(\d{2,4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})"
)


def parse_deadline(value: Optional[str]) -> Optional[date]:
    """날짜 문자열을 date로. 파싱 불가는 None (문자열 앞쪽의 날짜만 본다)."""
    if not value or not isinstance(value, str):
        return None
    matched = _DATE_RE.match(value)
    if not matched:
        return None
    year, month, day = (int(g) for g in matched.groups())
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def date_parse_failed(value: Optional[str]) -> bool:
    """값이 있는데 날짜로 못 읽었는가 (파싱 실패 카운트용)."""
    if value is None:
        return False
    text = str(value).strip()
    if not text:
        return False
    return parse_deadline(text) is None


def effective_deadline(
    period_start: Optional[str], period_end: Optional[str]
) -> Optional[date]:
    """마감일로 인정할 수 있는 date.

    크롤러 다수가 **게시일을 period_start/period_end에 같은 값으로** 넣는다
    (forest_service·fowi·socialenterprise·ipet 실측). 그것을 마감으로 믿으면
    당일 게시된 유효 공고가 '마감 경과'로 조용히 사라진다 — 같으면 마감 없음으로 본다.
    (구조화된 마감 추출 강화는 V2 크롤러 레인의 몫이다.)
    """
    end = parse_deadline(period_end)
    if end is None:
        return None
    start = parse_deadline(period_start)
    if start is not None and start == end:
        return None
    return end


def format_month_day(value: date) -> str:
    """9/22 형태."""
    return f"{value.month}/{value.day}"


def _quote_source_text(summary: Optional[str], raw_data: Optional[str]) -> str:
    """인용 span을 찾을 대상 텍스트 (사람이 읽는 필드만)."""
    parts: List[str] = []
    if summary:
        parts.append(summary)
    if raw_data:
        try:
            parsed = json.loads(raw_data)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            for key, value in parsed.items():
                if not isinstance(value, str):
                    continue
                if str(key).lower() in _RAW_SKIP_KEYS:
                    continue
                parts.append(value)
        elif isinstance(parsed, str):
            parts.append(parsed)
    return "\n".join(parts)


def _find_quote(text: str, patterns: Sequence[str]) -> Optional[str]:
    """패턴 순서대로 처음 맞는 구간을 **문자 그대로** 잘라낸다."""
    if not text:
        return None
    for pattern in patterns:
        matched = re.search(pattern, text)
        if matched:
            return " ".join(matched.group(0).split())
    return None


def extract_quotes(
    summary: Optional[str], raw_data: Optional[str]
) -> Dict[str, str]:
    """자격·금액의 인용 span (판정 ⑦).

    DB에서 문자 그대로 찾을 수 있을 때만 값이 들어간다. 없으면 "원문 확인".
    필드 이름은 GLM 야간 레인(V3)이 나중에 채울 자리로 예약돼 있다.

    **마감은 여기서 뽑지 않는다** (사이클 12 #3). 마감의 근거는 DB `period_end` 뿐이고,
    텍스트에서 유도한 날짜는 정본 대조가 검증할 수 없다(DB 가 바뀌어도 못 잡는다).
    """
    text = _quote_source_text(summary, raw_data)
    return {
        "quote_eligibility": _find_quote(text, _QUOTE_ELIGIBILITY_PATTERNS)
        or QUOTE_FALLBACK,
        "quote_amount": _find_quote(text, _QUOTE_AMOUNT_PATTERNS)
        or QUOTE_FALLBACK,
    }


def source_display_name(source: str) -> str:
    """기관 표시명 (판정 ⑤). 미등록 소스는 소스 키를 그대로 보여준다(조용히 비우지 않는다)."""
    return SOURCE_DISPLAY_NAMES.get(source, source or "기관 미상")


def target_display(tags: Sequence[str], region: Optional[str]) -> str:
    """`사협·사회적기업` / `사회적기업(경기)` 형태."""
    if not tags:
        return ""
    joined = "·".join(tags)
    return f"{joined}({region})" if region else joined


def load_form_responses(
    forms_csv_path: Optional[Path] = None,
) -> Tuple[Dict[str, List[str]], List[str], List[str]]:
    """forms/responses.csv에서 회원사 소식과 의견 정보 로드.

    Returns:
        ({"회원사명": ["동정내용", ...]}, ["의견1", ...], ["경고문", ...]) 튜플.
        세 번째 원소는 로드 실패 경고 목록(stderr에도 출력됨).
    """
    if forms_csv_path is None:
        forms_csv_path = Path("forms/responses.csv")

    responses: Dict[str, List[str]] = {}
    opinions: List[str] = []
    warnings: List[str] = []

    if not forms_csv_path.exists():
        return responses, opinions, warnings

    try:
        with open(forms_csv_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                if not row:
                    continue

                item_type = row.get("유형", "").strip()
                content = row.get("내용", "").strip()
                company = row.get("회원사", "").strip()

                if not content:
                    continue

                if item_type == "동정" and company:
                    responses.setdefault(company, []).append(content)
                elif item_type == "의견":
                    opinions.append(content)
    except Exception as e:
        warning = f"폼 로드 실패: {e}"
        warnings.append(warning)
        print(f"Warning: {warning}", file=sys.stderr)

    return responses, opinions, warnings


def _parse_created_date(created_at: Optional[str]) -> Optional[date]:
    """날짜 문자열 → date. 고정폭 슬라이싱 없이 parse_deadline에 맡긴다 (#8)."""
    if not created_at:
        return None
    return parse_deadline(str(created_at))


def _deadline_fields(
    deadline: Optional[date],
    posted_known: Optional[date],
    today: date,
) -> Dict:
    """마감 표기 (사이클 12 #3: 근거는 **DB period_end 뿐**).

    summary·raw_data·제목 텍스트에서 날짜를 유도하지 않는다. 인용 마감을 렌더하면
    ①DB 가 바뀌어도 정본 대조가 잡지 못하고(근거가 정본 밖에 있다)
    ②크롤러가 못 읽은 날짜를 다이제스트가 창작한 셈이 된다.
    마감을 모르면 "미정" 이라고 쓰고, 사람이 원문을 본다.
    """
    if deadline is not None:
        short = format_month_day(deadline)
        return {
            "days_left": (deadline - today).days,
            "label": f"D-{(deadline - today).days}",
            "deadline_short": short,
            "deadline_display": f"마감 {short}",
            "sort_bucket": 0,
        }

    # 판정 ④: "새 소식"은 게시 7일 이내임을 **알 때만** 붙인다. 모르면 "상시"(보수).
    fresh = (
        posted_known is not None
        and (today - posted_known).days <= NEW_WINDOW_DAYS
    )
    if posted_known is not None:
        display = "접수 {}부터, 마감 미정".format(format_month_day(posted_known))
    else:
        display = "마감 미정"
    return {
        "days_left": None,
        "label": LABEL_NEW if fresh else LABEL_STANDING,
        "deadline_short": "",
        "deadline_display": display,
        "sort_bucket": 1 if fresh else 2,
    }


def _build_item(row: Sequence, classification: Classification, today: date) -> Dict:
    """DB 행 + 분류 결과 → 렌더에 필요한 항목 딕셔너리."""
    (
        item_id,
        source,
        title,
        summary,
        url,
        period_start,
        period_end,
        created_at,
        raw_data,
    ) = row

    deadline = effective_deadline(period_start, period_end)
    # 게시일 정본은 period_start다. created_at은 **크롤 시각**이므로 정렬 보조로만 쓰고
    # "새 소식" 판정에는 쓰지 않는다 — 크롤 날짜를 게시일로 믿으면 게시일이 없는 소스
    # (seis·coop 실측: period_start NULL)가 전부 "새 소식"이 되어 최신 슬롯을 독식한다.
    posted_known = _parse_created_date(period_start)
    posted = posted_known or kst_date(created_at)
    quotes = extract_quotes(summary, raw_data)
    clean_title = normalize_title(title)

    item = {
        "id": item_id,
        "source": source,
        "org": source_display_name(source),
        "title": clean_title,
        "summary": normalize_title(summary or ""),
        "url": url,
        "verdict": classification.verdict,
        "reason": classification.reason,
        "matched": list(classification.matched),
        "tags": list(classification.tags),
        "region": classification.region,
        "prefix_signature": prefix_signature(title),
        "target": target_display(classification.tags, classification.region),
        "period_start": period_start or "",
        "period_end": period_end or "",
        "deadline": deadline.isoformat() if deadline else "",
        "posted": posted.isoformat() if posted else "",
        "posted_known": posted_known.isoformat() if posted_known else "",
        # 개정 v2.2 F2: 마감 없음 버킷에서 사회적경제 정체성 공고를 앞세우는 키
        "identity_priority": 0 if _hits(
            clean_title, SSE_IDENTITY_KEYWORDS
        ) else 1,
        # 개정 v2.5 (#5): 병합 대표는 사업자 신호가 있는 쪽이 먼저다
        "has_b2b": bool(_hits(clean_title, B2B_SIGNAL_KEYWORDS)),
        # 개정 v2.6 (1): 마감이 비어 있는데 연장·재공고 표지나 새 마감 인용이 있으면
        # 앞 회차와 병합하지 않는다 — 만료된 마감을 상속받아 함께 배제됐다.
        "is_renewal": bool(
            deadline is None
            and _hits(clean_title, RENEWAL_KEYWORDS)
        ),
        "merged_ids": [],
        "similar_count": 0,
        # V4 판정 ③: 승격 목적지(보류일 때만 채워진다)와 승격 표시.
        "pin_section": classification.pin_section,
        "pinned": False,
    }
    item.update(_deadline_fields(deadline, posted_known, today))
    item.update(quotes)
    return item


def _refresh_deadline(item: Dict, deadline: Optional[date], today: date) -> None:
    """병합 그룹의 유효 마감으로 마감 필드를 다시 계산 (#3)."""
    item["deadline"] = deadline.isoformat() if deadline else ""
    item.update(
        _deadline_fields(
            deadline,
            parse_deadline(item.get("posted_known") or ""),
            today,
        )
    )


def _is_new_round(item: Dict) -> bool:
    """마감 없는 연장·재공고 — 새 회차로 취급해 병합하지 않는다 (개정 v2.6 (1))."""
    return bool(item.get("is_renewal"))


def _mergeable(left: Dict, right: Dict) -> bool:
    """병합해도 되는 짝인가 (개정 v2.5 #5·#11).

    판정(신청/보류/알아두세요)이 다르거나 대상 태그·지역이 다르면 다른 공고다.
    W37 실측 결함: 같은 소스·같은 마감의 `…참가자 모집`(보류)과 `…참가기업 모집`(신청)이
    Jaccard 0.67로 병합돼, 회원사가 신청할 수 있는 공고가 사라졌다.
    """
    if left["verdict"] != right["verdict"]:
        return False
    if tuple(left["tags"]) != tuple(right["tags"]):
        return False
    if (left["region"] or "") != (right["region"] or ""):
        return False
    # 사이클 8 #3: 지역 미확정(None)끼리도 접두 괄호가 다르면 별개 공고다.
    # 후미 지역 괄호(`… 모집 [경기]`)는 사이클 9 #2 에서 infer_region 이 잡으므로
    # 위 region 검사로 이미 갈라진다 — 모든 괄호 내용을 키에 넣으면
    # `…안내` / `…안내(참여기업)` 같은 **정상 중복**이 병합되지 않는다.
    if left.get("prefix_signature", "") != right.get("prefix_signature", ""):
        return False
    if _is_new_round(left) or _is_new_round(right):
        return False
    return True


def _merge_key(item: Dict) -> tuple:
    """병합 키 (사이클 10 #1): 같은 소스 · 같은 기관 · 같은 유효 마감 · 같은 제목.

    제목은 보수 정규화(공백·구두점만 제거)로 비교하며, **완전히 같아야** 한다.
    """
    return (
        item["source"],
        item["org"],
        item["deadline"],
        merge_title_key(item["title"]),
    )


def _dedup_same_source(items: List[Dict], today: date) -> List[Dict]:
    """**같은 공고가 두 번 들어온 것만** 합친다 (사이클 10 #1 — 유사도 병합 폐기).

    조건: `_merge_key` 가 완전히 같고 `_mergeable`(판정·대상·지역·접두)도 통과할 때.
    근사 중복은 합치지 않는다 — 유사도(3-gram Jaccard) 병합은 서로 다른 공고를
    지웠다(`[경기]`/`[강원]` 0.6 · `(3차)`/`(4차)` 1.0). 대신 "유사 항목 n" 으로
    표시해 편집자가 `제외` 로 판단한다.

    대표는 ①사업자 신호가 있는 쪽 ②마감이 늦은 쪽 순으로 고른다. 마감이 같아야
    병합되므로 그룹 마감 재계산(개정 v2.5 #3)은 필요 없다.
    """
    kept: List[Dict] = []
    index_by_key: Dict[tuple, int] = {}
    for item in items:
        key = _merge_key(item)
        index = index_by_key.get(key)
        if index is None or not _mergeable(kept[index], item):
            index_by_key.setdefault(key, len(kept))
            kept.append(item)
            continue
        other = kept[index]
        # 대표: 사업자 신호 → 마감 늦은 쪽
        if (item["has_b2b"], item["deadline"]) > (
            other["has_b2b"], other["deadline"]
        ):
            item["merged_ids"] = list(other["merged_ids"]) + [other["id"]]
            kept[index] = item
        else:
            other["merged_ids"].append(item["id"])
    return kept


def _mark_similar(items: List[Dict]) -> None:
    """자동 병합하지 않은 근사 중복을 "유사 항목 n" 으로만 표기 (판정 ⑥③ + 사이클 10 #1).

    같은 소스든 다른 소스든 가리지 않는다 — 유사도 병합을 폐기했으므로 같은 소스의
    근사 중복도 발송본에 나란히 실리고, 편집자는 이 표시를 보고 판단한다.
    """
    grams = [title_ngrams(item["title"]) for item in items]
    for i, item in enumerate(items):
        item["similar_count"] = sum(
            1 for j in range(len(items))
            if j != i and jaccard(grams[i], grams[j]) >= SIMILAR_JACCARD
        )


def _posted_ordinal(item: Dict) -> int:
    """게시일의 서수 (없으면 0 = 가장 오래된 것으로 취급)."""
    posted = parse_deadline(item.get("posted") or "")
    return posted.toordinal() if posted else 0


def _sort_apply(items: List[Dict]) -> List[Dict]:
    """신청하세요 정렬 (판정 ④ + 개정 v2.2 F2).

    ① 마감 있음 → D-day 오름차순 ② 새 소식 ③ 상시.
    마감 없음 버킷 안에서는 **제목에 사회적경제 정체성 키워드가 있는 항목이 먼저**,
    그다음 게시일 내림차순 — 협의회 정체성 공고(예비사회적기업 지정 계획 등)가
    게시일 며칠 차이로 상한에서 밀려나던 것을 막는다.
    """
    return sorted(
        items,
        key=lambda item: (
            item["sort_bucket"],
            item["deadline"] or "9999-12-31",
            item["identity_priority"],
            -_posted_ordinal(item),
        ),
    )


def _sort_notice(items: List[Dict]) -> List[Dict]:
    """알아두세요: 게시일 내림차순."""
    return sorted(items, key=lambda item: -_posted_ordinal(item))


# 월간 허용 목록 규칙의 지면 순위 (P2-X H2). 값이 작을수록 앞이다.
MONTHLY_RULE_RANK = {
    MONTHLY_RULE_NOTICE: 0,     # (a) 주간 판정이 `알아두세요` — 공고·제도
    MONTHLY_RULE_PRESS: 1,      # (b) 기관 보도·정책
    MONTHLY_RULE_MEDIA: 2,      # (c) 2차 미디어 — 언제나 맨 뒤
}
MONTHLY_RULE_RANK_UNKNOWN = 3   # 규칙을 모르는 항목은 맨 뒤 (fail-closed)


def _monthly_rule_rank(item: Dict) -> int:
    """지면 순위 a<b<c. 규칙이 없으면 맨 뒤."""
    return MONTHLY_RULE_RANK.get(item.get("monthly_rule"), MONTHLY_RULE_RANK_UNKNOWN)


def _sort_monthly(items: List[Dict]) -> List[Dict]:
    """월간 종합 (P2-X H2): 규칙 순위(a<b<c) → 게시일 내림차순 → 협의회 점수.

    라운드 2 의 1순위 키는 `council_score` 였다. 감사 V(H-2 iii)가 실측으로
    뒤집었다: 9월 창의 gonggo 149행 중 **109행이 council_score NULL** 이고
    `float(... or 0.0)` 이 그것을 0.0 으로 만든다. 반면 media 99행은 전원
    점수를 갖는다 — 점수 보유 자체가 편향된 값이었고, 그 결과 채점된 기사가
    채점되지 않은 공고 전부를 앞질렀다.

    그래서 1순위를 **허용 목록 규칙**으로 바꾼다. 규칙은 항목이 왜 이 지면에
    들어왔는지를 말하는 편집 판단이고(공고·제도 → 기관 보도 → 2차 기사),
    NULL 이 없다. 그 다음이 게시일 내림차순이다.

    `council_score` 는 **동률 시에만** 본다 — 같은 규칙·같은 게시일 안에서
    협의회에 더 가까운 것을 앞으로. 이 자리에서는 NULL 편향이 지면을 뒤집지
    못한다(이미 같은 규칙·같은 날짜다).

    라운드 2 (Codex LOW): 마지막 키는 `id` 다. 세 키가 모두 같으면 `sorted` 는
    입력 순서를 유지하는데, 입력 순서는 SQL 결과 순서라서 **같은 데이터로도
    지면이 달라질 수 있었다.** id 는 결정적이고 지면 의미가 없다(동률 안에서만
    쓰이므로 편집 판단을 바꾸지 않는다).
    """
    return sorted(
        items,
        key=lambda item: (
            _monthly_rule_rank(item),
            -_posted_ordinal(item),
            -float(item.get("council_score") or 0.0),
            int(item.get("id") or 0),
        ),
    )


def kst_date(value: Optional[str]) -> Optional[date]:
    """타임스탬프 문자열을 **KST 날짜**로 (개정 v2.6 (8)).

    오프셋이 붙어 있으면 KST로 환산한다(`2026-09-06T15:30:00+00:00` → 9/7).
    naive 값은 KST로 저장된 것으로 본다(실측: `2026-09-12T09:46:29.074620`).
    ISO로 못 읽으면 앞쪽 날짜만이라도 건진다.
    """
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return parse_deadline(text)
    if parsed.tzinfo is None:
        return parsed.date()
    return parsed.astimezone(KST).date()


def window_prefilter_bounds(week_str: str) -> Tuple[str, str]:
    """SQL 1차 필터용 문자열 범위 — 인덱스를 쓰되 오프셋 경계를 놓치지 않게 넓힌다."""
    week_start, end_exclusive = week_bounds(week_str)
    slack = timedelta(days=WINDOW_PREFILTER_SLACK_DAYS)
    start = (datetime.strptime(week_start, "%Y-%m-%d") - slack).strftime(
        "%Y-%m-%d"
    )
    end = (datetime.strptime(end_exclusive, "%Y-%m-%d") + slack).strftime(
        "%Y-%m-%d"
    )
    return start, end


def week_bounds(week_str: str) -> Tuple[str, str]:
    """주간 창을 KST 날짜 문자열 범위로 (개정 v2.5 #9).

    created_at은 **KST 기준 naive ISO 문자열**로 저장된다(실측: `2026-09-12T09:46:29.074620`).
    `DATE(created_at)`는 오프셋이 붙은 값(`2026-09-07T00:30:00+09:00`)을 UTC로 해석해
    하루를 밀어버리므로, 문자열 범위 비교로 바꾼다. 인덱스(idx_ann_created)도 함께 산다.

    Returns:
        (창 시작 문자열, 창 끝 배타 문자열) — `created_at >= a AND created_at < b`
    """
    week_start, week_end = get_issue_date_range(week_str)
    end_exclusive = (
        datetime.strptime(week_end, "%Y-%m-%d") + timedelta(days=1)
    ).strftime("%Y-%m-%d")
    return week_start, end_exclusive


def _sort_within_rule(items: List[Dict]) -> List[Dict]:
    """한 규칙 안의 순서: 게시일 내림차순 → id (라운드 6).

    `council_score` 를 쓰지 않는 이유는 P2-X H2 와 같다 — gonggo 행의 다수가
    NULL 이라 `or 0.0` 이 그것을 0점으로 만들고, 점수 보유 자체가 편향이다.
    `id` 는 결정적이고 지면 의미가 없다(동률 안에서만 쓰인다).
    """
    return sorted(
        items,
        key=lambda item: (-_posted_ordinal(item), int(item.get("id") or 0)),
    )


def _select_monthly_round_robin(
    candidates: List[Dict],
    limit: int,
    diversity_limit: Optional[int] = None,
    honor_pins: bool = True,
) -> Tuple[List[Dict], List[Dict], List[Dict], List[Dict], int]:
    """월간 지면 선정 — **규칙 라운드로빈** (라운드 6).

    `_select_with_pins` 는 정렬 상위부터 상한을 채운다. 1순위 키가 규칙 순위
    (a<b<c)인 지금, 그 방식은 앞선 규칙이 지면을 **다 먹는다**: 2026-M09 실연에서
    (b) 기관 보도가 5칸을 전부 차지하고 기사는 0칸이었다. 규칙 순위는 "무엇이 더
    중요한가" 를 말할 뿐 "지면을 독식하라" 는 뜻이 아니다.

    그래서 자리를 a → b → c → a → b … 순으로 **돌아가며** 채운다. 소진된 규칙은
    건너뛴다. 규칙 안의 순서는 `_sort_within_rule`(게시일 내림차순 → id)이고,
    규칙을 모르는 항목은 맨 뒤 바구니에서 마지막에 차례를 받는다(fail-closed).

    반환·의미는 `_select_with_pins` 와 같다 — 호출부(다양성·상한·핀 밀림 기록)가
    그대로 쓴다. 다른 점 하나: **선정 결과를 다시 정렬하지 않는다.** 라운드로빈
    순서가 곧 지면 순서다(다시 정렬하면 a 가 전부 앞으로 몰려 교차가 사라진다).
    """
    pinned = [item for item in candidates
              if honor_pins and item.get("pinned")]
    regular = [item for item in candidates
               if not (honor_pins and item.get("pinned"))]

    selected: List[Dict] = []
    pin_overflow: List[Dict] = []
    per_source: Counter = Counter()
    # 핀은 **먼저** 자리를 잡고 다양성 상한을 타지 않는다 (주간호와 같은 규율).
    for item in _sort_monthly(pinned):
        if len(selected) >= limit:
            pin_overflow.append(item)
            continue
        per_source[item["source"]] += 1
        selected.append(item)
    pinned_taken = len(selected)

    buckets: Dict[int, List[Dict]] = {}
    for item in regular:
        buckets.setdefault(_monthly_rule_rank(item), []).append(item)
    queues = [_sort_within_rule(buckets[rank]) for rank in sorted(buckets)]
    cursors = [0] * len(queues)

    diversity_skipped: List[Dict] = []
    while len(selected) < limit:
        progressed = False
        for index, queue in enumerate(queues):
            if len(selected) >= limit:
                break
            # 이 규칙에서 자리 하나를 채운다 — 다양성에 걸리면 다음 후보로.
            while cursors[index] < len(queue):
                item = queue[cursors[index]]
                cursors[index] += 1
                if (diversity_limit is not None
                        and per_source[item["source"]] >= diversity_limit):
                    diversity_skipped.append(item)
                    continue
                per_source[item["source"]] += 1
                selected.append(item)
                progressed = True
                break
        if not progressed:
            break

    cap_overflow: List[Dict] = []
    for index, queue in enumerate(queues):
        cap_overflow.extend(queue[cursors[index]:])

    return selected, diversity_skipped, cap_overflow, pin_overflow, pinned_taken


def _select_with_pins(
    candidates: List[Dict],
    limit: int,
    sorter,
    diversity_limit: Optional[int] = None,
    honor_pins: bool = True,
) -> Tuple[List[Dict], List[Dict], List[Dict], List[Dict], int]:
    """섹션 선정 (V4 판정 ③).

    `핀 n` 으로 승격된 항목이 **먼저** 자리를 잡고(소스 다양성 상한을 타지 않는다 —
    편집자의 명시적 선택이다), 남은 자리를 정렬 상위부터 채운다. 마지막에 다시 정렬해
    섹션 안의 순서(마감순·게시일순)는 핀 여부와 무관하게 유지된다.

    Returns:
        (선정, 다양성 밀림, 상한 초과, 핀 상한 초과, 핀이 먹은 자리 수)
        "핀이 먹은 자리 수" 는 진단용이다 — **밀린 항목의 판정에는 쓰지 않는다.**
        핀이 원래부터 선정권에 있던 항목이면 자리를 줄이지 않으므로, 그 수로
        상한 초과 목록을 잘라 사유를 붙이면 원래부터 보류였던 항목에 `핀 승격으로
        밀림` 이 붙는다(Codex 재현). 실제 밀림은 기준선과의 **집합 차이**다.
    """
    ordered = sorter(candidates)
    # honor_pins=False 는 **기준선**(핀이 없었다면 무엇이 실렸을까)을 구하는 호출이다.
    # 밀림 사유는 그 기준선과의 차이로만 붙는다 (라운드 2, Codex MEDIUM).
    pinned = [item for item in ordered
              if honor_pins and item.get("pinned")]
    regular = [item for item in ordered
               if not (honor_pins and item.get("pinned"))]

    selected: List[Dict] = []
    pin_overflow: List[Dict] = []
    per_source: Counter = Counter()
    for item in pinned:
        if len(selected) >= limit:
            pin_overflow.append(item)
            continue
        per_source[item["source"]] += 1
        selected.append(item)
    pinned_taken = len(selected)

    diversity_skipped: List[Dict] = []
    cap_overflow: List[Dict] = []
    for item in regular:
        if len(selected) >= limit:
            cap_overflow.append(item)
            continue
        if (diversity_limit is not None
                and per_source[item["source"]] >= diversity_limit):
            diversity_skipped.append(item)
            continue
        per_source[item["source"]] += 1
        selected.append(item)

    return (sorter(selected), diversity_skipped, cap_overflow, pin_overflow,
            pinned_taken)


def _has_column(cursor, table: str, column: str) -> bool:
    """``table`` 에 ``column`` 이 있는가 (SQLite 전용, 읽기만)."""
    try:
        return any(
            row[1] == column
            for row in cursor.execute(f"PRAGMA table_info({table})").fetchall()
        )
    except Exception:                       # noqa: BLE001 - 스키마 조회 실패는 "없음"
        return False


def compose_digest_data(
    db_path: str,
    week_str: Optional[str] = None,
    forms_csv_path: Optional[Path] = None,
    warnings_out: Optional[List[str]] = None,
    exclude_urls: Optional[Set[str]] = None,
    today: Optional[date] = None,
    stats_out: Optional[Dict] = None,
    pin_ids: Optional[Set[int]] = None,
) -> Dict:
    """다이제스트 구조 데이터 생성 (렌더 전 단계).

    pin_ids: 편집자가 `핀 n` 으로 승격한 공고 id 집합 (상태 파일의 `pinned_ids`).
        보류 항목은 분류가 정한 목적지(pin_section)로, 상한·다양성 때문에 밀렸던
        항목은 제 섹션으로 되돌아간다. **마감 경과·URL 길이 초과는 핀이 이기지
        못한다** — 죽은 정보를 보내지 않는 규율이 편집자 선택보다 위다.

    Returns:
        {"week", "kind", "week_start", "week_end", "period_label", "sections",
         "council_notes", "member_news", "holds", "excluded", "opinions",
         "merged_ids", "date_parse_failures", "candidate_ids"}

        `week` 는 호 키다 — 주간호 `YYYY-Www`, 월간호 `YYYY-Mmm` (P1' 계약 §1).
        `kind` 는 그 키에서 나온 종류이며 렌더·정본이 섹션 목록을 고르는 근거다.
    """
    if week_str is None:
        iso = datetime.now().isocalendar()
        week_str = f"{iso[0]}-W{iso[1]:02d}"
    if today is None:
        today = date.today()

    kind = issue_kind(week_str)
    week_start, week_end = get_issue_date_range(week_str)
    range_start, range_end = window_prefilter_bounds(week_str)
    window_first = parse_deadline(week_start)
    window_last = parse_deadline(week_end)

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    exclude_list = sorted(exclude_urls) if exclude_urls else []
    exclude_sql = ""
    if exclude_list:
        exclude_sql = " AND url NOT IN (%s)" % ", ".join("?" * len(exclude_list))

    # 관찰 모드 가드 (P0 계약 §A 불변 조건 2): 협의회 프로파일 **단독**으로
    # 적재된 행은 후보에 넣지 않는다 - P0 에서 브리핑 동작은 바뀌지 않는다.
    # 컬럼이 없는 DB(마이그레이션 전·테스트 픽스처)는 거를 것이 없다.
    #
    # P1' 계약 §2: **월간호는 이 가드의 예외**다 — 월간호는 아직 발송 전이고
    # 사람이 텔레그램 미리보기 게이트로 한 번 더 보므로, council_only 행을
    # 후보에 넣어도 주간 발송 경로의 동작은 바뀌지 않는다.
    council_sql = ""
    if kind != KIND_MONTHLY and _has_column(
            cursor, "announcements", "council_only"):
        council_sql = " AND COALESCE(council_only, 0) = 0"

    # 라운드 2: 월간호만 적재 근거 컬럼을 함께 읽는다 (정렬·편입 판정에 쓴다).
    # 없는 컬럼은 요구하지 않는다 — media 레인 이전 DB·테스트 픽스처에서도 돈다.
    # 주간호에서는 이 목록이 비므로 SELECT 문자열이 종전과 **글자 그대로 같다**.
    meta_columns: List[str] = []
    if kind == KIND_MONTHLY:
        meta_columns = [
            name for name in ("council_score", "council_match", "council_only",
                              "kind")
            if _has_column(cursor, "announcements", name)
        ]
    meta_sql = "".join(f", {name}" for name in meta_columns)

    # 라운드 5·6: 2차 관문 어휘는 조립 한 번에 **한 번만** 읽는다.
    media_cues, media_excludes = (
        media_gate_vocab() if kind == KIND_MONTHLY else ((), ()))
    press_cues, press_excludes = (
        press_gate_vocab() if kind == KIND_MONTHLY else ((), ()))

    # 판정 ④의 정렬 정본. 빈 문자열도 "마감 없음"으로 취급하려고 NULLIF를 쓴다.
    cursor.execute(
        f"""
        SELECT id, source, title, summary, url, period_start, period_end,
               created_at, raw_data{meta_sql}
        FROM announcements
        WHERE created_at >= ? AND created_at < ?{exclude_sql}{council_sql}
        ORDER BY (NULLIF(period_end, '') IS NULL),
                 NULLIF(period_end, ''),
                 created_at DESC
        """,
        (range_start, range_end, *exclude_list),
    )
    rows = cursor.fetchall()
    conn.close()

    survivors: List[Dict] = []
    excluded: List[Dict] = []
    date_parse_failures = 0
    candidate_ids: List[int] = []

    for row in rows:
        source, title, summary, url = row[1], row[2], row[3], row[4]
        if exclude_urls and url in exclude_urls:
            continue
        # 개정 v2.6 (8): 정확한 창 판정은 KST 날짜로 한다 (SQL 범위는 1차 필터).
        created_kst = kst_date(row[7])
        if created_kst is None:
            continue
        if window_first and created_kst < window_first:
            continue
        if window_last and created_kst > window_last:
            continue
        candidate_ids.append(row[0])
        # 개정 v2.5 (#8): 값이 있는데 못 읽은 날짜를 센다(조용한 실패 가시화)
        for value in (row[5], row[6]):
            if date_parse_failed(value):
                date_parse_failures += 1

        classification = classify_item(title, summary, source)
        # `_build_item` 은 기본 9열만 받는다 — 라운드 2의 적재 근거 열은
        # 뒤에 붙어 오므로 잘라서 넘기고, 근거는 `meta` 로 따로 다룬다.
        item = _build_item(row[:9], classification, today)
        meta = dict(zip(meta_columns, row[9:]))
        meta["period_end"] = row[6]
        if kind == KIND_MONTHLY:
            # 라운드 2: 적재 근거를 항목에 싣는다 — 정렬(council_score)과
            # 미디어 판정(kind·council_match)이 이 값만 본다.
            item["council_score"] = meta.get("council_score")
            item["council_match"] = bool(meta.get("council_match"))
            item["media"] = meta.get("kind") == MEDIA_KIND
            # 라운드 3: 허용 목록 규칙과 마감 단서를 여기서 한 번만 계산한다.
            item["monthly_rule"] = monthly_rule(source, classification, meta)
            item["deadline_cue"] = (
                None if row[6] else deadline_cue(title, summary))
            if item["media"]:
                item["media_gate"] = media_gate_reason(
                    title, media_cues, media_excludes)
                item.update(media_fields(row[8], item.get("posted") or ""))
            elif item["monthly_rule"] == MONTHLY_RULE_PRESS:
                item["press_gate"] = press_gate_reason(
                    title, press_cues, press_excludes)

        if classification.verdict == VERDICT_EXCLUDE:
            rescue = (monthly_rescue_reason(source, title, classification, meta)
                      if kind == KIND_MONTHLY else None)
            if rescue is None:
                excluded.append(item)
                continue
            # 되살린 행은 `알아두세요` 자리에서 출발한다 — 마감이 없으므로
            # 아래 월간 선별(monthly_hold_reason)이 그대로 통과시킨다.
            item["verdict"] = VERDICT_NOTICE
            item["reason"] = rescue

        # V4 판정 ③: 승격은 **보류 목록에 있는 항목만** 대상이다. 배제는 위에서
        # 이미 걸러졌으므로 여기 남은 것은 보류이거나 섹션 후보다.
        #   · 보류(분류) → 분류가 정한 목적지(pin_section)로 올린다
        #   · 섹션 후보 → 상한·다양성 때문에 뒤에서 보류로 내려갈 항목이다.
        #     pinned 표시만 해 두면 선정 단계가 자리를 먼저 준다.
        if pin_ids and item["id"] in pin_ids:
            if kind == KIND_MONTHLY:
                # 월간호의 섹션은 하나뿐이다 — 승격은 "월간호 선별에서 빠질
                # 항목을 편집자가 되살린다" 는 뜻이고, 목적지는 언제나 월간 종합이다.
                item["pinned"] = True
            elif item["verdict"] == VERDICT_HOLD and item.get("pin_section"):
                item["verdict"] = item["pin_section"]
                item["pinned"] = True
            elif item["verdict"] in ITEM_SECTIONS:
                item["pinned"] = True

        survivors.append(item)

    # 개정 v2.5 (#3): **중복 병합을 먼저** 하고, 병합 그룹의 유효 마감으로 경과를 판정한다.
    # 병합 전에 경과 행을 버리면 마감 없는 복제본이 [새 소식]으로 되살아난다.
    survivors = _dedup_same_source(survivors, today)

    kept: List[Dict] = []
    for item in survivors:
        if (
            item["verdict"] == VERDICT_APPLY
            and item["days_left"] is not None
            and item["days_left"] < 0
        ):
            item["verdict"] = VERDICT_EXCLUDE
            item["reason"] = "마감 경과"
            excluded.append(item)
            continue
        kept.append(item)

    # 사이클 7 (#9): 카톡 한 조각에 들어갈 수 없는 URL 은 발송본에서 내린다.
    # 오버사이즈 조각을 만드는 대신 보류로 남겨 사람이 판단하게 한다.
    fitting: List[Dict] = []
    url_too_long: List[Dict] = []
    for item in kept:
        (fitting if kakao_item_fits(item) else url_too_long).append(item)
    kept = fitting

    sections: Dict[str, List[Dict]] = {
        name: [] for name in item_sections_for(kind)
    }
    holds: List[Dict] = []
    for item in url_too_long:
        item["verdict"] = VERDICT_HOLD
        item["reason"] = HOLD_REASON_URL_TOO_LONG
        holds.append(item)

    if kind == KIND_MONTHLY:
        # P1' 계약 §2: 섹션 하나·상한 5·같은 소스 최대 2건. 선별에서 빠진 것은
        # 버리지 않고 보류 주석으로 남긴다(주간호와 같은 정본 구조 — `핀 n` 복구).
        monthly_candidates: List[Dict] = []
        for item in kept:
            reason = monthly_hold_reason(item)
            if reason and not item.get("pinned"):
                item["verdict"] = VERDICT_HOLD
                item["reason"] = reason
                holds.append(item)
                continue
            item["verdict"] = VERDICT_MONTHLY
            if item.get("media"):
                # 미디어는 주간 섹션 판정과 무관한 별도 레인이다 — 편입 근거를
                # 그 사실로 덮어쓴다(보류 주석·진단에 "섹션 판정 불명"이 남지 않게).
                item["reason"] = MONTHLY_RESCUE_MEDIA_REASON
            monthly_candidates.append(item)

        # 라운드 5: 기사에 내주는 칸은 5칸 중 최대 2칸이다. 선정 **전에** 자른다 —
        # 총량 상한에 맡기면 기사가 상위 정렬을 먹어 공고·제도가 밀린다.
        # 편집자가 `핀 n` 으로 올린 기사는 이 상한을 타지 않는다(소스 다양성
        # 상한과 같은 규율 — 명시적 선택이 자동 규칙보다 위다).
        media_ranked = _sort_monthly(
            [item for item in monthly_candidates
             if item.get("media") and not item.get("pinned")])
        for item in media_ranked[MONTHLY_MEDIA_LIMIT:]:
            item["verdict"] = VERDICT_HOLD
            item["reason"] = MONTHLY_HOLD_MEDIA_CAP
            holds.append(item)
        media_overflow = {id(item) for item in media_ranked[MONTHLY_MEDIA_LIMIT:]}
        monthly_candidates = [item for item in monthly_candidates
                              if id(item) not in media_overflow]
        (monthly_selected, monthly_diversity, monthly_cap, monthly_pin_cap,
         _monthly_pinned_taken) = _select_monthly_round_robin(
            monthly_candidates, SECTION_LIMITS[VERDICT_MONTHLY],
            SOURCE_DIVERSITY_LIMIT,
        )
        sections[VERDICT_MONTHLY] = monthly_selected
        demoted_ids: Set = set()
        if pin_ids:
            baseline = _select_monthly_round_robin(
                monthly_candidates, SECTION_LIMITS[VERDICT_MONTHLY],
                SOURCE_DIVERSITY_LIMIT, honor_pins=False)[0]
            demoted_ids = (
                {item["id"] for item in baseline}
                - {item["id"] for item in monthly_selected}
            )
        for item, reason in (
            [(item, HOLD_REASON_DIVERSITY) for item in monthly_diversity]
            + [(item, HOLD_REASON_SECTION_CAP) for item in monthly_cap]
            + [(item, HOLD_REASON_PIN_CAP) for item in monthly_pin_cap]
        ):
            item["verdict"] = VERDICT_HOLD
            item["reason"] = (
                HOLD_REASON_PIN_BUMPED
                if not item.get("pinned") and item["id"] in demoted_ids
                else reason
            )
            holds.append(item)
        return _finish_digest_data(
            week_str, kind, week_start, week_end, sections, holds, excluded,
            survivors, candidate_ids, date_parse_failures, forms_csv_path,
            warnings_out, stats_out,
        )

    apply_candidates: List[Dict] = []
    notice_candidates: List[Dict] = []
    for item in kept:
        if item["verdict"] == VERDICT_APPLY:
            apply_candidates.append(item)
        elif item["verdict"] == VERDICT_NOTICE:
            notice_candidates.append(item)
        else:
            holds.append(item)

    # 개정 v2.2 F2 + v2.3 G2: 정렬 상위부터 상한(5)을 채우며 같은 소스 3번째부터 건너뛴다.
    # 다양성 사유는 **실제로 다양성 때문에 밀린 항목에만** 붙고, 상한이 이미 찬 뒤에 남은
    # 항목은 `상한 초과`로만 기록한다(편집자에게 사유가 과장돼 보이지 않게).
    # V4 판정 ③: 핀은 자리를 **먼저** 가져가고, 그만큼 뒤가 밀린다.
    (apply_selected, apply_diversity, apply_cap, apply_pin_cap,
     _apply_pinned_taken) = _select_with_pins(
        apply_candidates, SECTION_LIMITS[VERDICT_APPLY], _sort_apply,
        SOURCE_DIVERSITY_LIMIT,
    )
    sections[VERDICT_APPLY] = apply_selected

    # 개정 v2.5 (#4): 알아두세요 상한 초과분도 무기록 삭제하지 않는다.
    # P0-B: 알아두세요도 신청하세요와 같은 다양성 상한을 탄다 — 같은 소스 최대
    # `SOURCE_DIVERSITY_LIMIT` 건, 초과분의 보류 사유는 `HOLD_REASON_DIVERSITY`.
    (notice_selected, notice_diversity, notice_cap, notice_pin_cap,
     _notice_pinned_taken) = _select_with_pins(
        notice_candidates, SECTION_LIMITS[VERDICT_NOTICE], _sort_notice,
        SOURCE_DIVERSITY_LIMIT,
    )
    sections[VERDICT_NOTICE] = notice_selected

    # 라운드 2 (Codex MEDIUM): **핀이 없었다면 실렸을 집합**을 따로 구해, 거기서
    # 사라진 항목만 `핀 승격으로 밀림` 이다. 핀이 원래부터 선정권에 있었다면
    # 차이가 없으므로 아무에게도 이 사유가 붙지 않는다.
    demoted_ids: Set = set()
    if pin_ids:
        for candidates_, limit_, sorter_, diversity_, selected_ in (
            (apply_candidates, SECTION_LIMITS[VERDICT_APPLY], _sort_apply,
             SOURCE_DIVERSITY_LIMIT, apply_selected),
            (notice_candidates, SECTION_LIMITS[VERDICT_NOTICE], _sort_notice,
             SOURCE_DIVERSITY_LIMIT, notice_selected),
        ):
            baseline = _select_with_pins(
                candidates_, limit_, sorter_, diversity_, honor_pins=False)[0]
            demoted_ids |= (
                {item["id"] for item in baseline}
                - {item["id"] for item in selected_}
            )

    for item, reason in (
        [(item, HOLD_REASON_DIVERSITY)
         for item in apply_diversity + notice_diversity]
        + [(item, HOLD_REASON_SECTION_CAP)
           for item in apply_cap + notice_cap]
        + [(item, HOLD_REASON_PIN_CAP)
           for item in apply_pin_cap + notice_pin_cap]
    ):
        item["verdict"] = VERDICT_HOLD
        # 승격된 항목 자신은 `상한 초과(핀)` 를 유지한다 — 그쪽이 더 정확하다.
        item["reason"] = (
            HOLD_REASON_PIN_BUMPED
            if not item.get("pinned") and item["id"] in demoted_ids
            else reason
        )
        holds.append(item)

    return _finish_digest_data(
        week_str, kind, week_start, week_end, sections, holds, excluded,
        survivors, candidate_ids, date_parse_failures, forms_csv_path,
        warnings_out, stats_out,
    )


def _finish_digest_data(
    week_str: str,
    kind: str,
    week_start: str,
    week_end: str,
    sections: Dict[str, List[Dict]],
    holds: List[Dict],
    excluded: List[Dict],
    survivors: List[Dict],
    candidate_ids: List[int],
    date_parse_failures: int,
    forms_csv_path,
    warnings_out,
    stats_out,
) -> Dict:
    """선정이 끝난 뒤의 공통 마무리 (유사 표기·보류 번호·기간 라벨·폼).

    주간호와 월간호가 **같은 정본 구조**를 갖는 이유가 여기 있다 — 보류 번호
    (`핀 n` 좌표)·유사 항목 표기·폼 수집을 한 곳에서만 만든다.
    """
    published = [
        item
        for name in item_sections_for(kind)
        for item in (sections.get(name) or [])
    ]
    _mark_similar(published)

    for number, item in enumerate(holds, start=1):
        item["number"] = number

    form_responses, opinions, form_warnings = load_form_responses(forms_csv_path)
    if warnings_out is not None:
        warnings_out.extend(form_warnings)

    start = parse_deadline(week_start)
    end = parse_deadline(week_end)
    period_label = (
        f"{format_month_day(start)}~{format_month_day(end)}"
        if start and end
        else f"{week_start} ~ {week_end}"
    )

    merged_ids = [
        merged_id
        for item in survivors
        for merged_id in item["merged_ids"]
    ]

    if stats_out is not None:
        stats_out["date_parse_failures"] = date_parse_failures
        stats_out["candidates"] = len(candidate_ids)

    return {
        "week": week_str,
        "kind": kind,
        "week_start": week_start,
        "week_end": week_end,
        "period_label": period_label,
        "sections": sections,
        "council_notes": [],
        "member_news": form_responses,
        "holds": holds,
        "excluded": excluded,
        "opinions": opinions,
        "merged_ids": merged_ids,
        "candidate_ids": candidate_ids,
        "date_parse_failures": date_parse_failures,
    }


def item_line(item: Dict) -> str:
    """발송본 형식 v2.1의 항목 1행 (링크는 다음 줄).

    라운드 2 — 2차 미디어 항목은 `제목 — 매체명 · YYYY-MM-DD` 하나뿐이다.
    대상 태그·마감·유사 표기를 붙이지 않고, **피드 요약은 어느 경로로도 실리지
    않는다**(원문 인용은 V3 보강 줄 한 문장이 전부다 — 저작권 규율).
    """
    if item.get("media"):
        head = sanitize_title(item["title"])
        parts = [f"{item['org']}"]
        if item.get("media_date"):
            parts.append(item["media_date"])
        return f"{head} — " + " · ".join(parts)

    parts = [f"{item['org']}"]
    if item["target"]:
        parts.append(f"대상: {item['target']}")

    if item["verdict"] == VERDICT_MONTHLY:
        # P1' 계약 §2: 월간호는 마감 없는 소식만 싣는다 — "마감 미정" 을 쓰면
        # 없는 마감을 있는 것처럼 읽히게 한다(항목은 제목 줄 + 보강 줄 + 링크).
        pass
    elif item["verdict"] == VERDICT_NOTICE:
        if item["deadline_short"]:
            parts.append(f"의견 {item['deadline_short']}까지")
    else:
        parts.append(item["deadline_display"])

    if item["similar_count"]:
        parts.append(f"유사 항목 {item['similar_count']}")

    # 개정 v2.5 (#2): 제목은 링크·HTML을 렌더하지 않는다 (링크는 "원문" 필드로만).
    head = sanitize_title(item["title"])
    if item["verdict"] == VERDICT_APPLY:
        head = f"[{item['label']}] {head}"

    from ..business_match import suggested_entity
    entity = suggested_entity(item["title"])
    if entity:
        parts.append(f"검토 사업자: {entity} (자격 확인 필요)")
    return f"{head} — " + " · ".join(parts)


ITEMS_JSON_SUFFIX = ".items.json"

# 항목 정본의 **렌더 규칙 버전** (사이클 13 #1).
#
# 규칙: 항목 줄·원문 줄의 렌더 방식이나 정본이 담는 근거가 바뀌면 **반드시 +1** 한다.
# checker 는 이 상수와 다른 정본을 `정본 구버전 — 재조립 필요` 로 막는다.
# 필드가 다 있어도 **옛 규칙으로 렌더된** 본문은 통과시키면 안 되기 때문이다 —
# 사이클 12 이전 정본은 summary·raw_data 에서 유도한 마감을 담고 있었고, 그 근거는
# 정본 밖에 있어 DB 대조로 잡을 수 없다(Codex 9차 HIGH #1).
#
#   1 = 사이클 13 현재 규칙
#       · 마감 표기는 DB period_end 에서만 (사이클 12 #3)
#       · 항목 줄·원문 줄을 정본에 그대로 담고 문자열 동일성 검사 (사이클 10 #2)
#       · 대상·지역·기관을 DB 에서 재계산해 대조 (사이클 13 #2)
ITEMS_SCHEMA_VERSION = 1


def items_json_path(markdown_path) -> Path:
    """발송본 마크다운 경로 → 항목 정본 파일 경로."""
    markdown_path = Path(markdown_path)
    name = markdown_path.name
    stem = name[:-3] if name.endswith(".md") else name
    return markdown_path.with_name(stem + ITEMS_JSON_SUFFIX)


def items_manifest(data: Dict, markdown_bytes: bytes = b"") -> Dict:
    """항목 **정본**(사이클 8 #1). 검증은 이 데이터에 결속된다.

    md 는 사람이 고칠 수 있는 텍스트다 — 마커 id 만으로는 "누가 이 항목을 만들었나"를
    증명하지 못했다(`<!-- item id=999 -->` 를 손으로 붙이면 빈 DB에서도 통과했다).
    그래서 compose 가 만든 항목 목록을 파일로 남기고, checker 가 md 의 블록을
    ①이 목록 ②DB 의 해당 id 와 1:1로 대조한다.
    """
    return {
        "week": data["week"],
        "schema_version": ITEMS_SCHEMA_VERSION,
        "markdown_sha256": hashlib.sha256(markdown_bytes).hexdigest(),
        "items": [
            {
                "id": item["id"],
                "url": item["url"],
                "title": sanitize_title(item["title"]),
                "section": section,
                "deadline_label": item["label"],
                # 사이클 10 #2: 렌더된 **줄 그대로**를 담는다. checker 가 md 의 해당
                # 줄과 문자열 동일성을 검사하므로, 마감·대상·기관·라벨을 손으로
                # 고치면 즉시 "재조립 필요" 가 된다(항목 줄은 편집 불가 영역).
                "line": item_line(item),
                "origin_line": f"  [원문]({item['url']})",
                # DB 기간 원문 — DB 쪽이 바뀌면 정본이 낡았다는 뜻이다.
                # period_start 도 담는다: 게시일이 바뀌면 유효 마감(마감 경과 판정)이
                # 달라지는데, period_end 만 보면 그것을 놓친다 (사이클 11 #2).
                "period_start": item.get("period_start") or "",
                "period_end": item.get("period_end") or "",
                # 사이클 13 #2: 표시 근거도 담는다. checker 가 DB 행(제목·summary·
                # source)에서 **재계산한 값**과 대조하므로, DB 가 바뀌면 정본이 낡았음이
                # 드러난다 — summary 만 고쳐 대상 태그를 바꾸던 경로가 닫힌다.
                "org": item.get("org") or "",
                "target": item.get("target") or "",
                "region": item.get("region") or "",
                # V3(GLM 야간 보강 레인) 선택 필드 — compose 시점엔 항상 비어 있다.
                # glm_enrich.py 가 사후에 채우고(`set_manifest_enrich_lines`),
                # checker 는 채워졌을 때만 md 의 보강 줄과 문자열 대조한다.
                # 이 필드의 존재 여부는 REQUIRED_ENTRY_FIELDS 가 아니다 — 채워도
                # 항목 줄·원문 줄의 렌더 방식은 그대로이므로 schema_version 은
                # 올리지 않는다(옛 정본도 여전히 유효 — checker._schema_problems).
                "enrich_line": item.get("enrich_line") or "",
            }
            for section in item_sections_for(data_kind(data))
            for item in (data["sections"].get(section) or [])
        ],
    }


def load_items_manifest(markdown_path) -> Optional[Dict]:
    """항목 정본 파일을 읽는다. 없거나 깨졌으면 None (호출자가 fail-closed)."""
    path = items_json_path(markdown_path)
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(loaded, dict) or not isinstance(loaded.get("items"), list):
        return None
    return loaded


def write_items_manifest(markdown_path, manifest: Dict) -> None:
    """항목 정본 파일을 **원자적으로** 쓴다 (임시 파일 → os.replace).

    같은 디렉토리에 쓰고 갈아끼운다 — 쓰는 도중 죽어도 반쯤 쓰인 정본이 남지
    않는다(반쯤 쓰인 정본은 `load_items_manifest` 가 None 으로 읽고, 그러면
    게이트가 "항목 정본 없음"으로 멈춘다).
    """
    path = items_json_path(markdown_path)
    payload = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(payload, encoding="utf-8")
    os.replace(temp, path)


def refresh_manifest_binding(markdown_path) -> Optional[Dict]:
    """md 를 고친 뒤 정본 파일의 `markdown_sha256` 만 갱신한다.

    항목 목록(id·url·제목)은 **손대지 않는다** — 그것을 md 에서 다시 뽑으면
    손으로 고친 제목이 스스로 정당화되어 게이트가 비어버린다.
    """
    manifest = load_items_manifest(markdown_path)
    if manifest is None:
        return None
    try:
        manifest["markdown_sha256"] = hashlib.sha256(
            Path(markdown_path).read_bytes()
        ).hexdigest()
    except OSError:
        return manifest
    write_items_manifest(markdown_path, manifest)
    return manifest


def set_manifest_enrich_lines(
    markdown_path, enrich_by_id: Dict[str, str], clear_all: bool = False
) -> Optional[Dict]:
    """정본의 `enrich_line` 과 `markdown_sha256` 을 **한 번의 쓰기**로 맞춘다 (V3).

    호출 순서가 요점이다 — glm_enrich.py 는 **먼저** md 에 보강 줄을 써넣은
    뒤 이 함수를 부른다. 여기서 그 id 들의 값만 바꾸고(다른 항목 필드는 손대지
    않는다) 지금 md 바이트로 해시를 맞춘 뒤 **한 번** 저장한다.

    V3.1 r2 (Codex MEDIUM — 비원자적 디스크 커밋): 예전에는 `필드 저장` 과
    `해시 저장`이 두 번의 쓰기였고, 그 사이에 죽으면 md 는 비었는데 정본에는
    옛 보강이 남아 이후 재실행이 복구하지 못했다(문자열 불일치로 nightly 중단).
    이제 쓰기는 한 번이고, `clear_all=True` 는 **조건 없이** 모든 항목의
    `enrich_line` 을 비운다 — md 쪽이 이미 깨끗해도 정본을 치유한다.
    """
    manifest = load_items_manifest(markdown_path)
    if manifest is None:
        return None
    for entry in manifest.get("items") or []:
        key = str(entry.get("id"))
        if clear_all:
            entry["enrich_line"] = ""
        elif key in enrich_by_id:
            entry["enrich_line"] = enrich_by_id[key] or ""
    try:
        manifest["markdown_sha256"] = hashlib.sha256(
            Path(markdown_path).read_bytes()
        ).hexdigest()
    except OSError:
        pass
    write_items_manifest(markdown_path, manifest)
    return manifest


def monthly_title(issue: str) -> str:
    """월간호 헤더 (P1' 계약 §2) — `📚 협의회 월간 종합 2026년 9월`."""
    year_text, _, month_text = issue.partition("-M")
    return f"📚 협의회 월간 종합 {int(year_text)}년 {int(month_text)}월"


def document_title(data: Dict) -> str:
    """본문 `# ` 제목 (카톡 머리글과 **같은 문자열**)."""
    if data_kind(data) == KIND_MONTHLY:
        return monthly_title(data["week"])
    return "📋 협의회 주간 정책브리핑 {} ({})".format(
        data["week"], data["period_label"])


def item_marker(item: Dict) -> str:
    """항목 블록의 구조 마커 (`<!-- item id=123 -->`)."""
    return ITEM_MARKER_TEMPLATE.format(item["id"])


def hold_comment(item: Dict) -> str:
    """보류 한 줄 (개정 v2.5 #13).

    제목의 `|`는 전각 `｜`로 바꿔 사유 칸이 밀리지 않게 하고, `--`는 주석을 닫아버리므로
    `—`로 바꾼다. 다른 도구가 원항목을 정확히 복원하도록 `id=<announcement id>`를 붙인다.
    """
    title = (
        sanitize_title(item["title"])
        .replace("|", "｜")
        .replace("--", "—")
    )
    return "<!-- 보류: {}. {} | {} | id={} -->".format(
        item["number"], title, item["reason"], item["id"]
    )


def _member_news_lines(member_news: Dict[str, List[str]]) -> List[str]:
    lines: List[str] = []
    for company, contents in sorted(member_news.items()):
        lines.append(f"**{company}**")
        for content in contents:
            lines.append(f"- {content}")
        lines.append("")
    return lines


def render_markdown(data: Dict) -> str:
    """발송본 마크다운 (형식 v2.1).

    보류 목록은 맨 아래 HTML 주석으로만 남는다 — send_digest의 마크다운→HTML
    변환이 `<!--` 로 시작하는 줄을 건너뛰므로 발송 HTML에는 실리지 않는다.
    """
    kind = data_kind(data)
    lines = [
        f"<!-- lane: {LANE} -->",
        "",
        f"# {document_title(data)}",
        "",
        f"{headline_label(kind)}: {MARKER}",
        "",
    ]

    for section in item_sections_for(kind):
        lines.append(f"## {SECTION_HEADINGS[section]}")
        lines.append("")
        items = data["sections"].get(section) or []
        if not items:
            lines.append(EMPTY_SECTION_LINE)
            lines.append("")
            continue
        for item in items:
            # 라운드 2: 미디어 표식은 항목 마커 **앞**의 독립 주석 줄이다.
            # 항목 마커(`<!-- item id=… -->`)에 끼워 넣으면 blocks.parse_blocks 가
            # 항목을 못 알아보고, 항목 블록 안에 넣으면 정본 대조가 줄을 밀어낸다.
            if item.get("media"):
                lines.append(MEDIA_MARKER)
            lines.append(item_marker(item))
            lines.append(item_line(item))
            lines.append(f"  [원문]({item['url']})")
            lines.append("")

    # 개정 v2.4 (c): 협의회에서·회원사 소식은 내용이 없으면 섹션 자체를 생략한다
    # (빈 자리 표시 금지 — 발송본에 남은 플레이스홀더는 브리핑의 신뢰를 깎는다).
    if data.get("council_notes"):
        lines.append(f"## {SECTION_HEADINGS[SECTION_COUNCIL]}")
        lines.append("")
        for note in data["council_notes"]:
            lines.append(f"· {note}")
        lines.append("")

    # 판정 ⑩: 회원사 소식은 없으면 섹션을 생략한다.
    if data.get("member_news"):
        lines.append(f"## {SECTION_HEADINGS[SECTION_MEMBER]}")
        lines.append("")
        lines.extend(_member_news_lines(data["member_news"]))

    # 라운드 2: 월간호 인용 안내. 헤딩을 두는 이유는 §구조다 — 헤딩 없는 줄은
    # 직전 섹션(항목 섹션)에 속해 게이트가 "항목 섹션에 산문" 으로 막는다.
    if kind == KIND_MONTHLY:
        lines.append(f"## {SECTION_HEADINGS[SECTION_NOTICE]}")
        lines.append("")
        lines.append(MONTHLY_FOOTER_LINE)
        lines.append("")

    if data.get("holds"):
        for item in data["holds"]:
            lines.append(hold_comment(item))
        lines.append("")

    return "\n".join(lines)


def chunk_plaintext(text: str, limit: int = KAKAO_CHUNK_LIMIT) -> List[str]:
    """평문을 한도 이하 조각으로 분할. 줄 경계를 지키고, URL 줄은 쪼개지 않는다."""
    chunks: List[str] = []
    current: List[str] = []
    size = 0
    for line in text.split("\n"):
        pieces = _split_line(line, limit)
        for piece in pieces:
            extra = len(piece) + (1 if current else 0)
            if size + extra > limit and current:
                chunks.append("\n".join(current))
                current = [piece]
                size = len(piece)
            else:
                current.append(piece)
                size += extra
    if current:
        chunks.append("\n".join(current))
    return chunks or [""]


def _split_line(line: str, limit: int) -> List[str]:
    """한 줄을 한도로 자른다. **URL 줄은 자르지 않는다** (개정 v2.6 (5))."""
    if len(line) <= limit:
        return [line]
    if _is_url_line(line):
        # 쪼개면 링크가 죽는다. 한도를 넘겨도 통째로 보낸다.
        return [line]
    return [line[i:i + limit] for i in range(0, len(line), limit)]


def _is_url_line(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("http://") or stripped.startswith("https://")


def kakao_item_block(item: Dict) -> str:
    """카톡 항목 덩어리 (제목 줄 + URL 줄) — 적합성 판정과 렌더가 같은 문자열을 본다."""
    return f"{item_line(item)}\n  {item['url']}"


def kakao_item_fits(item: Dict, limit: int = KAKAO_CHUNK_LIMIT) -> bool:
    """제목을 줄인 뒤의 **렌더된 조각 전체**가 한도 안에 들어가는가 (사이클 8 #4).

    예전에는 URL 길이만 봤다 — `len(url_line) + 2 <= limit` 는 경계에서
    `_shrink_item_block` 의 판정(`room <= 1`)과 어긋나, URL 4,092자 항목이
    "게시 가능"으로 통과한 뒤 카톡에서는 안내 문구로 대체됐다(원문 유실).
    판정과 렌더가 같은 함수를 보게 만들어 경계가 갈라질 수 없게 한다.
    """
    block = kakao_item_block(item)
    return len(_shrink_item_block(block, limit)) <= limit


def _removed_urls(segment: str) -> List[str]:
    """치환으로 사라지는 구간에 들어 있던 URL 출현 목록 (사이클 14 #3).

    본문 URL 추출기와 **같은 함수**를 쓴다 — 기록과 원본 대조가 같은 규칙이어야
    출현 수가 맞는다(`[U](U)` 는 2, 끝 구두점이 붙은 베어 URL 은 정규형 1).
    """
    from alert.digest import blocks as blocks_mod

    return blocks_mod.body_urls(segment, unique=False)


def fit_prose_urls(text: str, limit: int = KAKAO_CHUNK_LIMIT) -> Tuple[str, List[str]]:
    """한도를 넘기는 URL 을 안내 문구로 치환 (사이클 9 #5 — 모든 렌더러가 이 함수만 쓴다).

    판정 기준은 URL 길이가 아니라 **그 줄이 한도를 넘는가**다. 예전에는
    `len(url) + 4 > limit` 로만 봐서 `[자료이름](4,092자 URL)` 처럼 링크 문구가 붙은
    줄이 한도를 넘겨도 치환되지 않았고, 조각 분할이 URL 을 잘라 링크가 죽었다
    (Codex 5차 MEDIUM #4·#6).

    **URL 은 절대 분절하지 않는다** — 줄이 한도를 넘으면 긴 링크부터 안내 문구로
    바꾸고, 그래도 남으면 그 줄은 순수 텍스트이므로 조각 분할에 맡긴다.
    (치환한 URL 목록은 check.json 경고로 남는다.)
    """
    from alert.digest import blocks as blocks_mod

    replaced: List[str] = []
    lines = []
    for line in (text or "").split("\n"):
        # 사이클 10 #5: **항목의 원문 줄은 건드리지 않는다.** 항목 URL 이 한도에 맞지
        # 않으면 compose 가 보류로 내리므로(kakao_item_fits), 여기서 치환하면 채널마다
        # 다른 URL 이 나가고(md·미리보기엔 원문, HTML·재생성 카톡엔 안내 문구) 정본
        # 대조도 깨진다.
        if blocks_mod.origin_url(line) is not None:
            lines.append(line)
            continue

        # ① 마크다운 링크부터 (긴 것 먼저). **매번 다시 스캔**한다 — 한 번 치환하면
        # 나머지 링크의 좌표가 밀려서, 옛 좌표로 자른 두 번째 링크는 실제로 남는데
        # "치환 완료" 로 기록됐다(사이클 10 #4).
        # 기록은 **출현마다** 남긴다 (사이클 13 #3: 같은 URL 이 여러 번 나오면
        # 그중 몇 번을 치환했는지가 판정에 필요하다). 사이클 14 #3: 기록 단위는
        # "링크의 목적지" 가 아니라 **지워지는 구간에 있던 모든 URL 출현** 이다 —
        # `[U](U)` 처럼 표시문에도 URL 이 있으면 원본 출현은 2, 기록은 1 이 되어
        # 정상 치환이 출현 불일치로 잡혔다.
        while len(line) > limit:
            links = blocks_mod.find_links(line)
            if not links:
                break
            link = max(links, key=lambda found: len(found.url))
            replaced.extend(_removed_urls(line[link.start:link.end]))
            line = line[:link.start] + URL_TOO_LONG_NOTICE + line[link.end:]

        # ② 맨몸 URL 토큰 (`· https://…`) — 글머리·들여쓰기는 보존한다
        while len(line) > limit:
            tokens = line.split(" ")
            candidates = [
                index for index, token in enumerate(tokens)
                if _is_url_line(token)
            ]
            if not candidates:
                break
            index = max(candidates, key=lambda i: len(tokens[i]))
            # 사이클 13 #3: 기록은 **본문 URL 추출기와 같은 형태**로 남긴다.
            # 토큰에는 끝 구두점(`…/x.`)이 붙어 있을 수 있는데, 그대로 기록하면
            # 출현 대조에서 원본 URL 과 다른 문자열이 되어 정상 치환이 유실로 잡힌다.
            replaced.extend(_removed_urls(tokens[index]) or [tokens[index]])
            tokens[index] = URL_TOO_LONG_NOTICE
            line = " ".join(tokens)
        lines.append(line)
    return "\n".join(lines), replaced


def markdown_kakao_problems(markdown_text: str) -> List[str]:
    """카톡 렌더의 **생성 후 확인** (사이클 9 #5). 비어 있어야 정상이다.

    두 가지를 본다:
      ① 한도를 넘긴 조각 — 분할이 링크를 자르게 되는 상태
      ② **URL 분절/유실** — 본문의 링크가 어느 조각에도 온전히 실리지 않았고
         안내 문구로 치환된 것도 아닌 상태

    ②가 핵심이다. 조각 길이만 보면 "URL 을 잘라서 한도를 맞춘" 출력이 통과한다 —
    Codex 5차가 측정한 것이 정확히 그 상태였다(4,092자 산문 URL 분절 · pass).
    치환 규칙이 완전하다면 둘 다 비어 있다. 비어 있지 않으면 게이트가 막는다:
    조용히 잘린 링크를 보내는 것보다 발송을 멈추는 편이 낫다.
    """
    from alert.digest import blocks as blocks_mod

    chunks = _pack_blocks(
        kakao_blocks_from_markdown(markdown_text), KAKAO_CHUNK_LIMIT
    )
    problems = [
        f"조각 #{index} {len(chunk)}자 (한도 {KAKAO_CHUNK_LIMIT})"
        for index, chunk in enumerate(chunks)
        if len(chunk) > KAKAO_CHUNK_LIMIT
    ]
    joined = "\n".join(chunks)
    # 사이클 12 #5 + 13 #3: 판정은 **토큰 경계 + 출현 수**다 (부분 문자열 비교 금지).
    #   ① 결과물의 URL 토큰이 원본에 없으면 그것이 **분절 조각**이다
    #   ② 각 URL 의 `결과물 출현 수 + 치환 수` 가 원본 출현 수와 같아야 한다
    # 집합 비교만 하면 같은 URL 의 **일부 출현**이 잘려도 다른 출현이 그것을 가린다
    # (Codex 9차 MEDIUM #2). 치환 기록은 출현마다 남으므로 수를 맞출 수 있다.
    _, replaced = fit_prose_urls(markdown_text)
    replaced_counts = Counter(replaced)
    source_counts = Counter(blocks_mod.body_urls(markdown_text, unique=False))
    rendered_counts = Counter(blocks_mod.body_urls(joined, unique=False))

    for token in sorted(set(rendered_counts) - set(source_counts)):
        problems.append(f"URL 분절: {token[:48]}…")
    for url in sorted(source_counts):
        accounted = rendered_counts[url] + replaced_counts[url]
        if accounted == source_counts[url]:
            continue
        problems.append(
            f"URL 출현 불일치({source_counts[url]}→{accounted}): {url[:40]}…"
        )

    # V3.1 ③ **보강 줄 유실**. md 에 있는 GLM 보강 줄이 카톡 결과물에 없으면
    # 채널마다 다른 본문이 나간다 — 승인 게이트가 본 것과 받는 사람이 읽는 것이
    # 갈라진다. 사람이 md 에서 읽은 문장이 카톡에서 조용히 사라지는 쪽이,
    # 발송을 멈추는 쪽보다 나쁘다.
    #
    # r4 (Codex LOW): 판정은 **항목별 자리 맞춤**이다. 전역 다중집합은 부족분만
    # 보므로 두 항목의 보강 줄이 서로 **바뀌어도** 통과했다. 결과물에서 항목
    # 자리(제목 줄 + URL 줄)를 찾아 그 뒤의 `→` 줄을 md 의 항목 순서와 1:1로
    # 맞춘다.
    expected_enrich = [
        (block.get("enrich_line") or "").strip()
        for block in blocks_mod.item_blocks(markdown_text)
    ]
    rendered_enrich = _rendered_item_enrichments(chunks)
    if len(rendered_enrich) != len(expected_enrich):
        problems.append(
            f"카톡 항목 수 불일치: 본문 {len(expected_enrich)}건 "
            f"≠ 렌더 {len(rendered_enrich)}건"
        )
    else:
        for index, (expected, rendered) in enumerate(
                zip(expected_enrich, rendered_enrich), start=1):
            if expected == rendered:
                continue
            problems.append(
                f"{index}번 보강 줄 불일치: 본문 {expected[:30]!r} "
                f"≠ 렌더 {rendered[:30]!r}"
            )
    return problems


def _rendered_item_enrichments(chunks: Sequence[str]) -> List[str]:
    """렌더된 조각에서 **항목 자리마다** 보강 줄을 뽑는다 (없으면 빈 문자열).

    항목 자리는 `  <URL>` 줄(또는 URL 대체 표기 줄)이고, 그 바로 다음 줄이
    `→` 로 시작하면 그 항목의 보강 줄이다.
    """
    from alert.digest import blocks as blocks_mod

    marker = blocks_mod.ENRICH_LINE_PREFIX.strip()
    found: List[str] = []
    for chunk in chunks:
        lines = chunk.split("\n")
        for index, line in enumerate(lines):
            if index == 0 or not line.startswith("  "):
                continue
            stripped = line.strip()
            if not (_is_url_line(stripped) or stripped == URL_TOO_LONG_NOTICE):
                continue
            following = lines[index + 1].strip() if index + 1 < len(lines) else ""
            found.append(following if following.startswith(marker) else "")
    return found


def _is_item_block(block: str) -> bool:
    """카톡 항목 블록인가 (제목 줄 + URL 줄 [+ V3.1 보강 줄], 두세 줄)."""
    lines = block.split("\n")
    return 2 <= len(lines) <= 3 and _is_url_line(lines[1])


def _shrink_item_block(block: str, limit: int) -> str:
    """항목 블록이 한도를 넘으면 **제목만** 줄이고 URL·보강 줄은 보존한다 (개정 v2.6 (5))."""
    if not _is_item_block(block):
        return block
    head, *tail_lines = block.split("\n")
    tail = "\n".join(tail_lines)
    room = limit - len(tail) - 1
    if room <= 1:
        # URL 자체가 한도를 넘는다 — 자르지 않고 그대로 둔다(링크 보존이 우선).
        return block
    if len(head) > room:
        head = head[: max(1, room - 1)] + "…"
    return f"{head}\n{tail}"


URL_TOO_LONG_NOTICE = "(URL 길이 초과 — 원문 확인)"


def _drop_enrich_line(block: str) -> str:
    """항목 덩어리에서 보강 줄만 뗀다 (제목·URL 은 그대로)."""
    lines = block.split("\n")
    if len(lines) == 3 and _is_url_line(lines[1]):
        return "\n".join(lines[:2])
    return block


def _url_too_long_block(block: str, limit: int) -> str:
    """한도를 넘는 URL 줄을 표기로 대체 (오버사이즈 조각 금지 — 사이클 7 #9)."""
    lines = block.split("\n")
    head = lines[0]
    tail = lines[2:]  # V3.1 r2: 보강 줄은 살린다 (버리면 체커가 발송을 막는다)
    tail_len = sum(len(line) + 1 for line in tail)
    room = limit - len(URL_TOO_LONG_NOTICE) - 3 - tail_len
    if len(head) > room:
        head = head[: max(1, room - 1)] + "…"
    return "\n".join([head, f"  {URL_TOO_LONG_NOTICE}"] + tail)


def _pack_blocks(blocks: Sequence[str], limit: int) -> List[str]:
    """블록(항목·머리글·메모)을 쪼개지 않고 한도 이하로 묶는다 (개정 v2.6 (5))."""
    chunks: List[str] = []
    current: List[str] = []

    def flush() -> None:
        if current:
            text = "\n".join(current).strip("\n")
            if text:
                chunks.append(text)
            current.clear()

    for block in blocks:
        block = _shrink_item_block(block, limit)
        if len(block) > limit and _is_item_block(block):
            # V3.1 r2: 보강 줄 때문에 넘친 것이면 **보강 줄만** 뗀다 — 예전에는
            # 항목 URL 을 통째로 안내 문구로 바꿔버려 원문 링크가 사라졌다.
            trimmed = _shrink_item_block(_drop_enrich_line(block), limit)
            if len(trimmed) <= limit:
                block = trimmed
        if len(block) > limit:
            flush()
            if _is_item_block(block):
                # 사이클 7 (#9): 오버사이즈 조각은 **절대 만들지 않는다.**
                # 정상 경로에서는 compose 가 이런 항목을 보류로 내리므로 여기에
                # 오지 않는다. 손으로 고친 본문에서 오면 URL 을 표기로 대체한다.
                chunks.append(_url_too_long_block(block, limit))
            else:
                chunks.extend(chunk_plaintext(block, limit))
            continue
        candidate = len("\n".join(current + [block]))
        if current and candidate > limit:
            flush()
            if not block.strip():
                continue
        current.append(block)
    flush()
    return chunks or [""]


def kakao_blocks(data: Dict, headline: Optional[str] = None) -> List[str]:
    """카톡 평문을 블록 단위로 (항목은 `제목 줄 + URL 줄` 한 덩어리)."""
    kind = data_kind(data)
    blocks: List[str] = [
        "{}\n{}{}".format(
            document_title(data),
            kakao_headline_prefix(kind),
            headline.strip() if headline else KAKAO_HEADLINE_PLACEHOLDER,
        ),
        "",
    ]

    for section in item_sections_for(kind):
        blocks.append(SECTION_HEADINGS[section])
        items = data["sections"].get(section) or []
        if not items:
            blocks.append("  (항목 없음)")
        for item in items:
            blocks.append(kakao_item_block(item))
        blocks.append("")

    if data.get("council_notes"):
        blocks.append(SECTION_HEADINGS[SECTION_COUNCIL])
        for note in data["council_notes"]:
            # 사이클 8 #4: 해설의 한도 초과 URL 은 안내 문구로 (조각 초과 금지)
            blocks.append(fit_prose_urls(f"· {note}")[0])
        blocks.append("")

    if data.get("member_news"):
        blocks.append(SECTION_HEADINGS[SECTION_MEMBER])
        for company, contents in sorted(data["member_news"].items()):
            for content in contents:
                # 사이클 9 #5: 회원사 소식의 긴 URL 도 같은 치환을 지난다
                blocks.append(fit_prose_urls(f"· {company}: {content}")[0])
        blocks.append("")

    # 라운드 2: 카톡 평문도 같은 인용 안내를 싣는다 (md → kakao 렌더러와 같은 문구).
    if kind == KIND_MONTHLY:
        blocks.append(SECTION_HEADINGS[SECTION_NOTICE])
        blocks.append(MONTHLY_FOOTER_LINE)
        blocks.append("")

    return blocks


def render_kakao_chunks(
    data: Dict, headline: Optional[str] = None
) -> List[str]:
    """카톡 평문을 메시지 한도(4096자) 조각 리스트로 (개정 v2.5 #12 + v2.6 (5))."""
    return _pack_blocks(kakao_blocks(data, headline), KAKAO_CHUNK_LIMIT)


def kakao_file_text(data: Dict, headline: Optional[str] = None) -> str:
    """`.kakao.txt` 파일 내용 — 조각 사이를 `---8<---`로 끊는다."""
    separator = f"\n{KAKAO_CHUNK_SEPARATOR}\n"
    return separator.join(render_kakao_chunks(data, headline)) + "\n"


def _kakao_prose_line(text: str) -> str:
    """마크다운 산문 줄을 카톡 평문으로 (강조·글머리 기호만 평탄화)."""
    line = text.strip()
    if line == EMPTY_SECTION_LINE:
        return KAKAO_EMPTY_SECTION_LINE
    line = line.replace(MARKER, KAKAO_HEADLINE_PLACEHOLDER)
    line = _BOLD_RE.sub(r"\1", line)
    if line.startswith("- "):
        line = "· " + line[2:]
    return line


def kakao_blocks_from_markdown(markdown_text: str) -> List[str]:
    """**발송본 마크다운에서** 카톡 평문 블록을 만든다 (사이클 6 #5).

    `.kakao.txt` 를 md 와 따로 손보면 둘이 갈라진다 — 재검토가 md 에서 죽은 링크를
    지워도 카톡에는 그대로 남았다(Codex 신규 #8). 그래서 갱신 경로는 하나다:
    **md → 이 렌더러 → .kakao.txt**. 항목 판정은 alert.digest.blocks 가 정본이므로
    카톡의 항목 덩어리와 게이트의 항목 계수가 갈라질 수 없다.
    """
    from alert.digest import blocks as blocks_mod

    head: List[str] = []
    body: List[str] = []
    seen_section = False

    markdown_text, _ = fit_prose_urls(markdown_text)
    for block in blocks_mod.parse_blocks(markdown_text):
        kind = block["kind"]
        if kind == "comment":
            # 레인 표기·보류 목록은 발송 대상이 아니다
            continue
        if kind == "section":
            if body:
                body.append("")
            body.append(block["name"])
            seen_section = True
            continue
        if kind == "item":
            # 항목은 제목 줄 + URL 줄이 **한 덩어리**다 (쪼개지 않는다).
            # V3.1: GLM 보강 줄(`  → …`)이 있으면 같은 덩어리의 셋째 줄로 싣는다 —
            # 예전에는 카톡 렌더가 앞 두 줄만 보고 보강을 조용히 떨어뜨렸다
            # (md·메일에는 있고 카톡에는 없는 채널 분기, Codex v3 MEDIUM).
            chunk = f"{block['title']}\n  {block['url']}"
            enrich = block.get("enrich_line")
            if enrich and enrich.strip():
                chunk += f"\n{enrich.rstrip()}"
            body.append(chunk)
            continue
        for raw in block["lines"]:
            text = raw.strip()
            if not text:
                continue
            if text.startswith("# "):
                text = text[2:]
            (body if seen_section else head).append(_kakao_prose_line(text))

    blocks: List[str] = []
    if head:
        blocks.append("\n".join(head))
        blocks.append("")
    blocks.extend(body)
    blocks.append("")
    return blocks


def kakao_file_text_from_markdown(markdown_text: str) -> str:
    """`.kakao.txt` 내용을 발송본 마크다운에서 재생성 (사이클 6 #5)."""
    separator = f"\n{KAKAO_CHUNK_SEPARATOR}\n"
    chunks = _pack_blocks(
        kakao_blocks_from_markdown(markdown_text), KAKAO_CHUNK_LIMIT
    )
    return separator.join(chunks) + "\n"


def render_kakao(data: Dict, headline: Optional[str] = None) -> str:
    """카톡 평문 렌더 (같은 틀, 마크다운 장식·보류 주석 없음)."""
    return "\n".join(kakao_blocks(data, headline)).rstrip() + "\n"


def operations_summary(markdown_path: Path, week: str) -> str:
    """Wednesday health result and unanswered cards from the previous issue."""
    observe = markdown_path.parent / "observe"
    health_files = sorted(observe.glob("health-*.summary.txt"))
    health = "소스 점검 정보 없음"
    if health_files:
        latest = health_files[-1]
        if (datetime.now().timestamp() - latest.stat().st_mtime) <= 8 * 86400:
            health = latest.read_text(encoding="utf-8").strip() or health
        else:
            health = "소스 점검 8일 초과"
    feedback_db = Path(os.environ.get("GONGGO_FEEDBACK_DB", "data/feedback.db"))
    unanswered = "피드백 정보 없음"
    if feedback_db.exists():
        conn = sqlite3.connect(f"file:{feedback_db.resolve()}?mode=ro", uri=True)
        try:
            issue_day = datetime.strptime(week + "-1", "%G-W%V-%u").date()
            previous = issue_day - timedelta(days=7)
            prev_week = f"{previous.isocalendar().year}-W{previous.isocalendar().week:02d}"
            cards = conn.execute("SELECT COUNT(*) FROM cards WHERE week=?", (prev_week,)).fetchone()[0]
            responded = conn.execute("""SELECT COUNT(DISTINCT item_id) FROM feedback
                WHERE week=? AND kind IN ('y','n','text')""", (prev_week,)).fetchone()[0]
            unanswered = f"이전 호 피드백 미응답 {max(0, cards - responded)}/{cards}"
        except sqlite3.Error:
            unanswered = "피드백 집계 실패"
        finally:
            conn.close()
    return f"{health} · {unanswered}"


def compose_digest(
    db_path: str,
    week_str: Optional[str] = None,
    output_path: Optional[Path] = None,
    forms_csv_path: Optional[Path] = None,
    warnings_out: Optional[List[str]] = None,
    exclude_urls: Optional[Set[str]] = None,
    today: Optional[date] = None,
    stats_out: Optional[Dict] = None,
    pin_ids: Optional[Set[int]] = None,
) -> str:
    """주간 정책브리핑 다이제스트 마크다운 생성 (계약 v2.1).

    섹션 상한은 고정값(SECTION_LIMITS)이며 호출자가 조정할 수 없다.

    Args:
        db_path: announcements.db 경로
        week_str: ISO 주 표기 (기본: 현재 주, 예: "2026-W37")
        output_path: 출력 파일 경로. 주어지면 같은 이름의 `.kakao.txt`도 함께 쓴다
        forms_csv_path: 폼 CSV 경로
        warnings_out: 경고 수집용 리스트 (폼 로드 실패 등)
        exclude_urls: 제외할 원문 URL 집합 (계약 v1.2: url_alive=false 자동 제외)
        today: 기준 날짜 (기본: 오늘). D-day·새 소식/상시 판정에 쓰인다
        pin_ids: `핀 n` 으로 승격한 공고 id 집합 (상태 파일의 pinned_ids)

    Returns:
        생성된 마크다운 텍스트
    """
    data = compose_digest_data(
        db_path=db_path,
        week_str=week_str,
        forms_csv_path=forms_csv_path,
        warnings_out=warnings_out,
        exclude_urls=exclude_urls,
        today=today,
        stats_out=stats_out,
        pin_ids=pin_ids,
    )

    markdown = render_markdown(data)
    if data_kind(data) == "weekly" and output_path:
        marker = f"{headline_label(KIND_WEEKLY)}: {MARKER}\n"
        markdown = markdown.replace(
            marker,
            marker + f"\n운영 상태: {operations_summary(Path(output_path), data['week'])}\n",
            1,
        )

    if output_path:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(markdown, encoding="utf-8")
        # 사이클 8 #1: 항목 정본 파일. 해시는 **방금 쓴 파일 바이트**에서 뽑는다
        # (텍스트를 다시 인코딩하면 개행 변환으로 어긋날 수 있다).
        write_items_manifest(
            output_path, items_manifest(data, output_path.read_bytes())
        )
        # 사이클 12 #4: 카톡 파일은 **md 를 읽는 렌더러 하나만** 쓴다.
        # data 경로와 md 경로가 따로 있으면 회원사명 접두처럼 줄 모양이 다른 곳에서
        # 길이 판정이 갈라져, 최초 카톡본과 재생성본·검사 대상이 달라졌다.
        output_path.with_name(
            output_path.name.replace(".md", "") + ".kakao.txt"
        ).write_text(
            kakao_file_text_from_markdown(output_path.read_text(encoding="utf-8")),
            encoding="utf-8",
        )

    if data["opinions"] and output_path:
        opinions_path = output_path.with_name(
            output_path.name.replace(".md", ".opinions.md")
        )
        opinions_lines = [
            f"<!-- lane: {LANE} -->",
            "",
            f"# 협의회 의견 {data['week']}",
            "",
        ]
        for opinion in (strip_controls(text) for text in data["opinions"]):
            opinions_lines.append(f"- {opinion}")
            opinions_lines.append("")

        opinions_path.write_text("\n".join(opinions_lines), encoding="utf-8")

    return markdown
