# verify-gonggo

Run one public `forest_press` collection and render a weekly digest using a new,
empty output directory:

```sh
python tools/verify-gonggo/verify.py --out-dir /tmp/gonggo-verification-001
```

The command emits one JSON object on stdout and writes the same object to
`result.json`; application logs go to stderr or files under the output directory.
It returns nonzero when collection, render, or the network guard fails. Artifact
paths in JSON are relative to the output directory. The SQLite and Markdown
artifacts stay in that directory and should not be published without review.

The adapter clears inherited credentials before importing the application,
disables `.env` loading, and changes the working directory to the output
directory so crawler logs stay there. The source is a public GET board that
needs no API key. Only HTTPS GET/HEAD to `www.forest.go.kr` and `forest.go.kr`
is allowed. Other hosts, direct IP connections, HTTP write methods, and child
processes are blocked and make the result fail. In particular,
`api.telegram.org` is never called. No notification,
launchd job, or production database path is called.

The result includes `commit_sha`, `dirty`, `dirty_tree_sha256`, and `verifiable`.
A dirty tree exits before collection and cannot pass. The dirty hash covers Git
status and tracked diffs; untracked file content is not read. Use the clean
commit and step results as author-run evidence for a later pstack trial. An
independent reviewer verdict is still required by `verdict-check`.

Follow-ups: live board content and the current ISO week make artifact hashes
vary across runs. Re-run the adapter after changes to imported collector or
digest modules merge. Additional environment and `.env` patch tests can be
added if those application paths change.
