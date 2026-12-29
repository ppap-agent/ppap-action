# PPAP CI

Run tests from the source repository's **Dispatch PPAP tests** workflow. It sends a pinned PPAP revision, a commit range and the source event and ref using `PPAP_ACTION_WORKFLOW`. Only trusted source branches are supported. A pull request tests the merge revision and reports to its head commit.

Each dispatch runs independently. A later push or PR update must preserve both running and queued tests. The `group` input identifies a source event and ref for selection only. Sharing a GitHub Actions concurrency group by ref would replace pending runs even with `cancel-in-progress: false`. For repeated runs of the same head commit, the newest run owns its `CI Gate` status.

[Plan](plan.py) checks the exact checkout and both merge parents. A newer first parent is valid only when it descends from the event base. The protected-change checks still scan the original event range. Test selection compares the full push or the merge tree against its actual first parent. A smaller run requires a successful source `CI Gate` linked to this workflow revision on main, with the baseline commit itself checked out. A status for a PR merge on that head is insufficient.

- All scopes run protection, Python checks, repository and workflow contracts. The gate rejects unplanned skips, failures and cancellations.
- A complete image repin to the verified base also checks injected configuration names. Any other manifest change gets the full suite.
- Web changes keep the web and plugin checks, product contracts and real image E2E. Shared design tokens get the full suite.
- Isolated auditor changes require exclusion from release images. Run its TypeScript tests with the Office converter, including on full runs.
- Manual runs, unverified baselines, mixed scopes and unrecognized changes run all checks.

**Tests** checks out the source with `PPAP_GH_TOKEN` without persisting credentials. **Publish PPAP status** reports the result as `CI Gate` on the source commit even when a run is cancelled. Open its link to inspect all jobs and artifacts. Logs and artifacts are public. Keep credentials and customer document contents out of them.

**Corpus live model evaluation** runs on the source main branch nightly and supports manual rounds. **LLM readiness** and **Feishu readiness** run weekly or manually. Configure the repository Actions secrets referenced by the workflows. Keep the token out of test processes.

Run `actionlint` and `python -m pytest` here with Git, jq, PyYAML and pytest. The pull request checks use synthetic repositories and need no PPAP credentials.
