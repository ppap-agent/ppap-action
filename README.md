# PPAP CI

Run tests from the source repository's **Dispatch PPAP tests** workflow. It sends a pinned PPAP revision, a commit range and the source event and ref using `PPAP_ACTION_WORKFLOW`. Only trusted source branches are supported. A pull request tests the merge revision and reports to its head commit.

Each dispatch runs independently. A later push or PR update must preserve both running and queued tests. The `group` input is metadata only. Sharing a GitHub Actions concurrency group by ref would replace pending runs even with `cancel-in-progress: false`. For repeated runs of the same head commit, the newest run owns its `CI Gate` status.

**Tests** checks out the source with `PPAP_GH_TOKEN` without persisting credentials. **Publish PPAP status** reports the result as `CI Gate` on the source commit even when a run is cancelled. Open its link to inspect all jobs and artifacts. Logs and artifacts are public. Keep credentials and customer document contents out of them.

**Corpus live model evaluation** runs on the source main branch nightly and supports manual rounds. **LLM readiness** and **Feishu readiness** run weekly or manually. Configure the repository Actions secrets referenced by the workflows. Keep the token out of test processes.

Run `actionlint` here. From the PPAP checkout, run `uv run --no-sync python -m pytest ../ppap-action/test_workflows.py` to validate the workflows against the current source.
