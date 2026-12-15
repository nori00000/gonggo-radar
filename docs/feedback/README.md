# 공고레이더 피드백 루프

주간 다이제스트 미리보기가 검증·게시되면 `notify_digest.py`가 공고마다 피드백 카드를 한 번 전송한다. 카드에는 👍 관련 / 👎 무관 버튼과 자유 답장 안내가 붙는다. 카드의 주차·공고 ID·메시지 ID는 `data/feedback.db`에 기록된다. 수집기는 이 DB를 읽지 않으므로 버튼만으로 운영 분류가 바뀌지 않는다.

기존 HQ Telegram 봇이 단일 poller다. 봇에서 `grfb:` 콜백과 카드 답장을 `scripts/feedback_ingest.py`로 전달해야 한다. 전달 시 JSON 업데이트 전체를 stdin에 넣고 `--owner-id`를 지정한다. 수신기는 소유자 ID, 협의회 chat/thread, 저장된 카드 ID, 주차와 공고 ID를 확인하고 `update_id`로 중복을 막는다. 별도의 Telegram poller를 띄우지 않는다.

매주 목요일 22:30 `launchd/com.gonggo-radar.feedback.plist`가 `scripts/feedback_job.sh`를 실행해 지난 주의 `docs/feedback/YYYY-WW.md`를 만든다. 설치는 운영 저장소에서 `scripts/install-feedback-schedule.sh`를 실행한다. 이 보고서는 소스·도메인·키워드별 👍/👎 수와 상향·하향 검토 방향, 자유 답장을 담는다. 현재는 제안만 작성하고 규칙·운영 DB를 바꾸지 않는다.

수요일 health 요약의 소스 오류율과 지난 호 피드백 미응답 수는 다음 주간 다이제스트 머리말에 한 줄로 실린다. health 요약이 8일보다 오래됐으면 오래됨으로 표시한다.

테스트 모드 예시 (`data/feedback.db` 대신 임시 파일 사용):

```bash
python -m pytest tests/test_feedback.py -v
python scripts/feedback_report.py --db /tmp/gonggo-feedback-demo.db --out-dir /tmp/gonggo-feedback-report --week 2026-W51
```

실제 수신 배선 및 규칙 변경 승인 동작은 HQ 봇 저장소와 함께 검토해야 한다. 그 전에는 카드 전송을 활성화하지 않는다. 수신 배선과 테스트를 마친 뒤 운영 launchd 환경에서 `GONGGO_FEEDBACK_CARDS_ENABLED=1`을 설정한다. 기본값은 꺼짐이다.

다섯 launchd 잡의 단일 운영 경로 설치와 그룹 카드 활성화 순서는 [운영 안내](operations.md)를 따른다.
