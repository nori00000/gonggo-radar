# 수집 소스 점검 2026-12-15

운영 `collect.log`의 직전 실행(15:00)에서 `status=error`는 `gbsa`, `ggeea`, `kosmes` 3개였다. 로그 전체에는 과거 실행을 포함해 `status=error` 375줄이 있었다. 이 숫자는 고유 공고 수가 아니라 소스 실행 오류 누적이다.

| 소스 | 원인 | 처리 |
| --- | --- | --- |
| `ggeea` | 옛 `/bbs/board.php?bo_table=notice`, `/news`가 404. [공식 사업공고](https://www.ggeea.or.kr/Home/H60000/H60200/boardList)로 이전 | 새 목록 경로와 `board_key` ID, 모집기간 셀을 파싱. 라이브 목록 10건 확인 |
| `gbsa` | `/board/notice.do`가 반복 403. [공식 홈페이지](https://www.gbsa.or.kr/)와 [경기기업비서 지원사업](https://www.egbiz.or.kr/sp/supportPrjOutsideList.do)는 다른 구조 | 검증된 전용 파서가 생길 때까지 비활성 |
| `kosmes` | Playwright 및 requests가 모두 접속 시간 초과 | 접근 가능한 공식 경로를 확인할 때까지 비활성 |
| `kstartup`, `subsidy24` | 운영 환경에 `DATA_GO_KR_API_KEY`가 없어 실제 요청 없이 성공 0건으로 기록 | 키와 실제 API 응답 확인 전 비활성 |
| `smes`, `mois_sse` | 기존 설정에서 비활성. 각각 SPA 셸 및 대상 게시판 부재가 기록돼 있음 | 기존 비활성 유지 |
| `lawmaking` | 현재 산림청 필터 목록이 “해당 목록이 없습니다”를 반환. 접속과 파싱 오류는 아님 | 활성 유지, 다음 점검에서 재확인 |

수정 후 `_crawl_single`을 모든 소스에 1회 실행한 읽기 전용 수집 검증에서 오류 소스는 **3 → 0개**였다. `ggeea`는 10건을 읽었다. 이 검증은 공고 DB 저장·알림 발송을 수행하지 않았다.
