"""Use actual commits: the last commit and the PR event can each describe the wrong tree."""

import subprocess
from pathlib import Path

import pytest

import plan


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def commit(files):
    for name, text in files.items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git("add", "-A")
    git("commit", "-qm", "change")
    return git("rev-parse", "HEAD")


def manifest(sha, digest):
    return f"  PPAP_BUILD_SHA: {sha}\n" + "".join(
        f"    image: example/current-{component}@sha256:{digest * 64}\n"
        for component in ("app", "deep", "app", "web", "app", "app")
    )


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "ci@example.org")
    git("config", "user.name", "CI")
    return commit(
        {
            ".dockerignore": "packages/auditor-ts\n",
            plan.MANIFEST: manifest("0" * 40, "a"),
            "apps/web/tokens/colors.json": "{}",
        }
    )


def test_pr_uses_the_actual_merge_tree_and_requires_both_parents(base):
    git("switch", "-qc", "feature")
    head = commit({"apps/web/src/view.ts": "changed"})
    git("switch", "-q", "main")
    newer = commit({"apps/api/server.py": "base advanced"})
    git("merge", "-q", "--no-ff", "feature", "-m", "test merge")
    merge = git("rev-parse", "HEAD")
    group = "pull_request-refs/pull/42/merge"
    for event_base in (base, newer):
        assert plan.comparison_base(merge, head, event_base, group) == newer
    assert plan.candidate(newer) == "web"
    for source, tip, start in [(head, head, base), (merge, newer, base), (merge, head, head), (merge, head, "")]:
        with pytest.raises((ValueError, subprocess.CalledProcessError)):
            plan.comparison_base(source, tip, start, group)


def test_whole_push_and_manual_fallback(base):
    commit({"packages/audit/src/check.py": "production"})
    source = commit({"apps/web/src/page.ts": "web"})
    assert plan.comparison_base(source, source, base, "push-refs/heads/main") == base
    assert plan.candidate(base) == "full"
    for group in ("workflow_dispatch-refs/heads/main", "", "unexpected"):
        assert plan.candidate(plan.comparison_base(source, source, base, group)) == "full"


@pytest.mark.parametrize(
    ("files", "scope"),
    [
        (["apps/web/src/page.ts", "design.md", "tests/e2e/test_browser.py"], "web"),
        (["apps/web/tokens/colors.json"], "full"),
        (["apps/web/src/a.ts", "apps/meego-plugin/src/shared/page.ts"], "full"),
        (
            [
                "packages/auditor-ts/src/run.ts",
                "experiment/audit-harness/rows/a.json",
                ".agents/skills/audit-combinator-engine/SKILL.md",
            ],
            "auditor",
        ),
        (["packages/auditor-ts/test/rules.ts", ".agents/skills/audit-context/clause-check/scripts/check.py"], "full"),
        (["packages/auditor-ts/src/r.ts", "tests/corpus/contracts/model.py"], "full"),
        (["packages/auditor-ts/src/r.ts", "apps/web/src/a.ts"], "full"),
        (["packages/audit/src/check.py\napps/web/src/a.ts"], "full"),
        ([".github/workflows/dispatch.yml"], "full"),
        (["assets/customer/rules.md"], "full"),
        (["unknown.md"], "full"),
    ],
)
def test_changes(base, files, scope):
    commit(dict.fromkeys(files, "new"))
    assert plan.candidate(base) == scope


def test_rename_and_link_are_not_ordinary_web_changes(base):
    git("mv", "apps/web/tokens/colors.json", "apps/web/colors.json")
    moved = commit({})
    assert plan.candidate(base) == "full"
    Path("apps/web/link").symlink_to("../api")
    commit({})
    assert plan.candidate(moved) == "full"


def test_experiment_must_be_excluded_from_release_images(base):
    included = commit({".dockerignore": "packages/auditor-ts\n!packages/auditor-ts/src/*\n"})
    commit({"packages/auditor-ts/src/cli.ts": "changed"})
    assert plan.candidate(included) == "full"


def test_release_only_accepts_a_consistent_repin_of_the_tested_base(base):
    updated = manifest(base, "b")
    commit({plan.MANIFEST: updated})
    assert plan.candidate(base) == "release"
    for change in (
        manifest(base, "a"),
        updated.replace("current-web@sha256:" + "b" * 64, "current-web@sha256:" + "a" * 64),
        updated + "replicas: 2\n",
        updated.replace(base, "a" * 40),
        updated.replace("example/", "other/"),
        updated.replace("b" * 64, "c" * 64, 1),
        updated.replace("b" * 64, "tag"),
    ):
        commit({plan.MANIFEST: change})
        assert plan.candidate(base) == "full"


@pytest.mark.parametrize(
    "problem", [None, "pending", "failure", "other-run", "other-workflow", "pr-head", "api-error", "missing"]
)
def test_only_a_proven_baseline_can_reduce_work(base, monkeypatch, problem):
    source = commit({"packages/auditor-ts/test/run.ts": "test"})
    path = "repos/ppap-agent/ppap-action/actions/runs/42"
    status = {
        "context": "CI Gate",
        "state": "success",
        "target_url": "https://github.com/ppap-agent/ppap-action/actions/runs/42",
    }
    run = dict(
        path=".github/workflows/tests.yml",
        head_branch="main",
        head_sha="workflow",
        display_title=f"Tests {base}",
        status="completed",
        conclusion="success",
    )
    jobs = [{"name": f"Plan {base}", "conclusion": "success"}]
    if problem in ("pending", "failure"):
        status["state"] = problem
    if problem == "other-run":
        run["display_title"] = f"Tests {source}"
    if problem == "other-workflow":
        run["head_sha"] = "previous"
    if problem == "pr-head":
        jobs[0]["name"] = f"Plan {source}"

    def api(url, token):
        if problem == "api-error":
            raise subprocess.TimeoutExpired("gh", 15)
        responses = {
            f"repos/ppap-agent/ppap/commits/{base}/statuses": []
            if problem == "missing"
            else [status, dict(status, state="success")],
            path: run,
            path + "/jobs": {"jobs": jobs},
        }
        assert url in responses
        return responses[url]

    monkeypatch.setattr(plan, "api", api)
    for k, v in dict(
        SOURCE_SHA=source,
        HEAD_SHA=source,
        BASE_SHA=base,
        DISPATCH_GROUP="push-refs/heads/main",
        PPAP_TOKEN="",
        GITHUB_TOKEN="",
        GITHUB_SHA="workflow",
        GITHUB_OUTPUT="out",
    ).items():
        monkeypatch.setenv(k, v)
    plan.main()
    assert Path("out").read_text().splitlines()[0] == ("scope=full" if problem else "scope=auditor")
