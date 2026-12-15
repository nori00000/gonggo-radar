# 운영 launchd 경로와 피드백 카드

`scripts/install-all-schedules.py`는 `launchd/`의 collect, digest, health, monthly, feedback 정본을 `~/projects/gonggo-radar` 경로로 렌더링해 설치한다. 기존 설치 plist는 `~/Library/LaunchAgents/gonggo-backup-<시각>/`에 보관한다. 설치 전 운영 경로의 `venv/bin/python`과 `alert/data/announcements.db`를 확인한다. `--render-only <디렉터리>`는 설치 없이 다섯 plist를 생성한다.

다이제스트의 피드백 카드 기본값은 꺼짐(`GONGGO_FEEDBACK_CARDS_ENABLED=0`)이다. HQ 단일 Telegram poller에서 `grfb:` 콜백과 카드 답장을 `scripts/feedback_ingest.py`로 전달하도록 배포하고, 소유자 `user_id`·그룹 chat·협의회 thread·카드 message ID 검증을 마친 후 `GONGGO_FEEDBACK_CARDS_ENABLED=1 python3 scripts/install-all-schedules.py`로 켠다. 카드는 다이제스트와 같은 그룹 협의회 토픽으로 간다. 실발신 테스트는 그룹에 한 번만 한다.

구 체크아웃은 삭제하지 않고 이름을 바꿔 보관한다. 기존 경로를 참조하는 다른 도구의 전환 기간에는 `~/gonggo-radar`를 새 운영 경로에 대한 심볼릭 링크로 둔다. DB, `digests/` 상태, 비밀 `.env`는 Git에 올리지 않는다. 운영 변경 기록과 복구 경로는 비공개 `ops-receipts`에 남긴다.
