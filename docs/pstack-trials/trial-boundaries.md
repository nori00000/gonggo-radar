# Pstack trial boundaries

- Use hosted CI only; never use self-hosted `runs-on` labels.
- Never edit files touched by the feedback-loop work or PR #4.
- Keep personal information and secrets out of trial files and artifacts.
- Keep trial PRs in draft and never merge them.

## How evidence is produced

Run `python tools/verify-gonggo/verify.py --out-dir /tmp/gonggo-verification-001` with a new, empty output directory.
Run it on a clean committed tree; a dirty tree exits before collection and cannot pass.
The adapter collects one public `forest_press` board and renders a weekly digest.
It emits a JSON result with the commit SHA and writes the same result under the output directory.
It never calls Telegram or sends notifications; see [verify-gonggo](../../tools/verify-gonggo/README.md).
