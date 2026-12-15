# Verify adapter result fields

Sample result from commit `57a901cc2b0c34759f3923d79593a423dcd9d9f8`.

## Top-level keys

| field | type | meaning |
|---|---|---|
| `schema_version` | integer | Result schema version (currently `1`). |
| `commit_sha` | string | `git rev-parse HEAD` of the verified tree. |
| `dirty` | boolean | True if the working tree had any changes or untracked files. |
| `dirty_tree_sha256` | string or null | SHA-256 of porcelain status plus tracked diff when dirty; null when clean. |
| `verifiable` | boolean | True only when the tree is clean (`not dirty`); evidence is bound to a clean HEAD. |
| `pass` | boolean | True only if every step passed and exactly 4 steps ran. |
| `steps` | array of objects | Ordered per-step results; see the step table below. |
| `artifacts` | object | Output files keyed by role (`collection_db`, `weekly_digest`), each with `path` (relative to the out dir) and `sha256`. Empty object if the run stopped early. |
| `telegram_calls` | integer | Number of blocked attempts to reach `api.telegram.org`; must be 0. |

## Step names in `steps[]`

Every step has `name` (string) and `pass` (boolean); extra fields are listed below.

| name | extra fields | meaning |
|---|---|---|
| `worktree_clean` | none | Passes when the tree is not dirty. If it fails, the run stops with only this step. |
| `collect_once` | `source`, `items` | One public fetch from the `forest_press` source stored into a fresh SQLite DB; `items` is the number of collected items. |
| `weekly_digest_render` | `week`, `candidates`, `bytes` | Renders the weekly digest markdown for ISO week `week`; `candidates` counts section items plus holds, `bytes` is the file size. |
| `network_guard` | `telegram_calls`, `write_attempts`, `blocked_hosts`, `subprocess_attempts` | Passes only if all four counters are 0 (no Telegram, non-read HTTP, unlisted host, or child process attempts). Always the last step. |
| `verification` | `error_type` | Appears only on failure, with `pass: false`, when collection or rendering raised an exception; `error_type` is the exception class name. |
