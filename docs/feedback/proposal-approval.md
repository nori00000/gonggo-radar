# 피드백 제안 PR 승인 경로

주간 `feedback_job.sh`는 기존처럼 비공개 `docs/feedback/YYYY-WW.md`를 만든다. 운영 환경에 `GONGGO_PROPOSAL_PR_ENABLED=1`을 설정하고 HQ 봇 수신 배선을 마친 경우에만, 같은 주차의 👍/👎 집계를 `alert/rules/feedback_weights.json`의 소스·도메인·boost 키워드 배율(0.5~1.5, 주당 0.05 단위)로 변환한다. 자유 답장 원문은 제안 파일과 PR 본문에 쓰지 않는다. 변경이 없으면 PR도 만들지 않는다.

변경이 있으면 `feedback-rules-YYYY-WW` 브랜치에 **규칙 데이터 파일 하나만** 담은 Draft PR을 열고 협의회 Telegram 토픽에 승인 카드를 한 번 보낸다. HQ의 기존 단일 poller는 `grpr:` 콜백을 `scripts/feedback_proposal_ingest.py`의 stdin으로 전달한다. `--owner-id`는 Telegram 소유자 숫자 ID다. 수신기는 소유자·chat·thread·카드 message ID·무작위 토큰을 확인하고 `update_id` 중복을 막는다. `[보류]`와 `[거절]`은 기록만 남기고 병합하지 않는다.

`[승인]`이면 PR 번호·브랜치·head SHA·main 대상·변경 파일·데이터 형식·해당 PR의 test/lint CI를 검사한다. **변경 파일이 정확히 `alert/rules/feedback_weights.json` 하나가 아니면** `conductor_review`로 표시하고 자동 병합을 중단한다. CI가 아직 끝나지 않았으면 `approved_pending`으로 남긴다. `scripts/feedback_proposal_reconcile.py`를 10분 간격으로 실행하는 `launchd/com.gonggo-radar.proposal.plist`를 운영 저장소의 `scripts/install-proposal-schedule.sh`로 설치하면 CI 완료 후 다시 확인한다. 초록 CI일 때만 GitHub merge API의 head SHA 조건으로 squash 병합한다.

병합된 배율은 다음 수집 프로세스에서 읽혀 키워드 점수, 도메인 점수, 소스별 관련성 점수에 적용된다. 승인·보류·거절과 squash 커밋 SHA는 비공개 주간 보고서에 기록한다. 되돌릴 때는 보고서의 `git revert <squash SHA>`를 실행하고 검증 PR로 반영한다.

이 PR은 기능과 수신 어댑터만 제공한다. HQ poller 배선과 GitHub 인증을 확인한 뒤 `GONGGO_PROPOSAL_PR_ENABLED=1 scripts/install-feedback-schedule.sh`로 주간 잡을 다시 설치하고, `scripts/install-proposal-schedule.sh`로 재확인 잡을 설치한다. 그 전에는 자동 PR 생성·실발신·자동 병합이 켜지지 않는다. 오프라인 수신 예시는 `scripts/feedback_proposal_ingest.py --no-ack --no-reconcile`로 실행할 수 있다.
