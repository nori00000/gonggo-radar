# AI 수집처 검증 — 2026-12-15

공개 목록에 `AgriAlert/1.0`으로 한 번씩 읽기 전용 GET을 보냈다. 아래 수치는 저장한 해당 응답을 새 파서와 도메인 분류기에 넣은 결과다. `relevant`는 AI 도메인 점수가 있는 제목 수이며, 접수 자격이나 마감 검증 결과가 아니다. 새 크롤러는 하루 최대 두 번, 요청당 재시도 없음, 상세 페이지 요청 없음이다. 목록 요청·파싱이 연속 3회 실패하면 `data/source_quarantine/<source>.json`에 이유와 해제일을 적고 7일간 자동 제외한다. 7일 후에는 한 번 자동 재시도하며 성공하면 실패 횟수를 지운다. 요청 예산 기록은 30일 뒤 정리한다.

| 소스 | fetched | relevant | error | 공개 목록 |
| --- | ---: | ---: | ---: | --- |
| NIPA AI바우처 | 10 | 10 | 0 | https://www.nipa.kr/home/bsnsAll/3/nttList?bbsNo=4&bsnsDtlsIemNo=580&tab=2 |
| NIA 입찰공고 | 10 | 1 | 0 | https://www.nia.or.kr/site/nia_kor/ex/bbs/List.do?cbIdx=78336 |
| TIPA 공지사항 | 10 | 1 | 0 | https://www.tipa.or.kr/s040101/index |
| 과기정통부 사업공고 | 10 | 2 | 0 | https://www.msit.go.kr/bbs/list.do?bbsSeqNo=100&mId=311&mPid=121&sCode=user |
| KOCCA/WelCon 지원사업 | 10 | 2 | 0 | https://welcon.kocca.kr/ko/info/business |
| 경기기업지원사업 | 20 | 2 | 0 | https://www.egbiz.or.kr/sp/supportPrjOutsideList.do |
| 서울AI허브 공지 | 20 | 1 | 0 | https://www.seoulaihub.kr/board/board_basic/board_list.asp?scrID=0000000170&ssubNum=1&subNum=1 |

NIA는 지원사업 모집이 아닌 입찰공고 게시판이다. 적합한 AI 용역 입찰만 분류 대상으로 본다. 서울AI허브도 일반 공지와 채용이 섞이므로 제목 분류와 기존 다이제스트 필터가 필요하다. `relevant` 수치가 실제 발송 건수는 아니다.

## robots 및 이용 조건

| 호스트 | robots.txt 확인 | 이용 조건 확인 및 적용 |
| --- | --- | --- |
| nipa.kr | 전체 사용자에 대한 금지 없음. Googlebot 전용 `/sea`, `/tota` 금지 | [이용약관](https://www.nipa.kr/home/6-1)의 게시 자료 권리 조항 확인. 제목·원문 링크만 사용, 본문·첨부 복제 없음. |
| nia.or.kr | `User-agent: * Allow: /` | [저작권 정책](https://www.nia.or.kr/site/nia_kor/06/10603000000002016092303.jsp) 확인. 제목·원문 링크만 사용. |
| tipa.or.kr | `/webroot`, `/webroot2`, popup 경로 금지. `/s040101` 금지 없음 | 공개 공지 페이지에서 별도 이용약관 링크 미확인. 제목·링크만 사용. |
| msit.go.kr | `Allow: /`; 검색 경로 금지, `/bbs` 허용 | [저작권정책](https://www.msit.go.kr/contents/cont.do?mId=161&mPid=147&sCode=user)의 공공누리 유형·출처 조건 확인. 제목·원문 링크만 사용. |
| welcon.kocca.kr | `User-agent: * Allow: /` | [이용약관](https://welcon.kocca.kr/ko/support/terms-of-use) 확인. 제목·원문 링크만 사용. |
| egbiz.or.kr | `/ms`, `/pms` 일부 금지. `/sp` 금지 없음 | 공개 목록에서 별도 이용약관 링크 미확인. 제목·원문 링크만 사용. |
| seoulaihub.kr | `/mg`, `/mem`, `/login` 등 금지. 공개 `/board` 허용 | 이용약관 링크가 JavaScript로 표시되어 원문 확인 미완. 제목·원문 링크만 사용. |

## 추가 소스 보류 사유

| 소스 | 결과 | 다음 조건 |
| --- | --- | --- |
| IITP | `robots.txt`가 `User-agent: * Disallow: /` | 허용된 공개 API가 확인되기 전 크롤링 금지 |
| KDATA | `robots.txt` TLS 인증서 검증 실패 | TLS를 우회하지 않고 인증서가 정상화된 뒤 재확인 |
| HRD-Net/Work24 | 확인한 K-디지털 페이지는 **훈련생 과정 검색**으로, 훈련기관 모집 공고가 아님 | 공개 운영기관 모집 목록 URL 확인 필요 |
| Bizinfo API | 기존 어댑터가 AI·디지털·교육 공고를 함께 수집하며 새 도메인/키워드로 분류 가능 | `BIZINFO_API_KEY`가 HQ 비밀 경로에 설정되면 실측 |
| K-Startup API, data.go.kr 공고 API | 기존 K-Startup·Subsidy24·G2B 어댑터가 있음. `DATA_GO_KR_API_KEY` 부재로 PR #5가 K-Startup·Subsidy24를 비활성화했고 #6도 동일 설정이다 | 키 발급 및 HQ 설정, 각 API 응답 검증 뒤 다시 활성화 |

이 문서의 미확인 항목은 허용이나 금지로 추정하지 않는다. 명시 매핑된 도메인에만 다이제스트의 `검토 사업자`를 표시한다. 실제 접수 가능 여부는 공고 원문 자격요건 확인이 필요하다.

회원 전용 공고 후보와 이용 조건은 [로그인 수집처 조사](login-sources-2026-12-15.md)에 별도로 기록했다. 회원 영역 수집은 현재 모두 꺼져 있다.
