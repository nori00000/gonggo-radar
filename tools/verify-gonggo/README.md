# verify-gonggo

Run one public `forest_press` collection and render a weekly digest using a new,
empty output directory:

```sh
python tools/verify-gonggo/verify.py --out-dir /tmp/gonggo-verification-001
```

The command emits one JSON object and writes the same object to `result.json`.
It returns nonzero when collection, render, or the network guard fails. Artifact
paths in JSON are relative to the output directory. The SQLite and Markdown
artifacts stay in that directory and should not be published without review.

The adapter clears inherited credentials before importing the application,
disables `.env` loading, and changes the working directory to the output
directory so crawler logs stay there. The source is a public GET board that
needs no API key. Requests using a write method or targeting
`api.telegram.org` are blocked and make the result fail. No notification,
launchd job, or production database path is called.

Use the `commit_sha` and step results as author-run evidence for a later pstack
trial. An independent reviewer verdict is still required by `verdict-check`.
