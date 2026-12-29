"""GitHub-hosted jobs use ephemeral workspaces and explicit capability checks."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent


def workflows():
    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        yield path, yaml.safe_load(path.read_text())


def test_hosted_jobs_use_native_checkout_without_shared_runner_paths():
    for _, workflow in workflows():
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                uses, inputs = step.get("uses", ""), step.get("with", {})
                if uses.startswith("actions/checkout@"):
                    if inputs.get("repository") == "ppap-agent/ppap":
                        assert "path" not in inputs
                        assert inputs["ref"] == ("${{ inputs.source_sha }}" if workflow["name"] == "Tests" else "main")
                    assert inputs["persist-credentials"] is False
                if "COREPACK_HOME=" in step.get("run", ""):
                    assert "$RUNNER_TEMP/" in step["run"]


@pytest.mark.parametrize(
    ("scope", "selected"),
    [
        ("release", {"repository"}),
        ("auditor", {"repository", "auditor_ts"}),
        ("web", {"repository", "integration", "integration_contracts"}),
        (
            "full",
            {"repository", "packages", "database", "corpus", "integration", "integration_contracts", "auditor_ts"},
        ),
    ],
)
def test_gate_rejects_unexpected_skips_and_preserves_every_failure(scope, selected):
    from plan import JOBS

    jobs = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())["jobs"]
    gate = jobs["ci_gate"]
    assert set(gate["needs"]) == set(jobs) - {"ci_gate"} == {"plan", *JOBS["full"]}
    assert set(JOBS[scope]) == selected
    (step,) = gate["steps"]
    needs = {key: {"result": "success" if key in selected or key == "plan" else "skipped"} for key in gate["needs"]}

    needs["plan"]["outputs"] = {"scope": scope}

    def accepted(required, results):
        env = {**os.environ, "REQUIRED": json.dumps(required), "RESULTS": json.dumps(results)}
        return subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True).returncode == 0

    assert accepted(JOBS[scope], needs)
    assert not accepted(JOBS[scope], needs | {"plan": {"result": "success"}})
    assert not accepted([], needs)
    assert not accepted([*selected, "missing"], needs)
    for key, actual in needs.items():
        for result in {"success", "failure", "cancelled", "skipped"} - {actual["result"]}:
            assert not accepted(JOBS[scope], needs | {key: {"result": result}}), (key, result)


@pytest.mark.parametrize("status", [0, 1, 124])
def test_live_workflow_retains_execution_failure_and_separates_round_evidence(tmp_path, status):
    workflow = yaml.load((ROOT / ".github/workflows/corpus-eval.yml").read_text(), Loader=yaml.BaseLoader)
    step = next(step for step in workflow["jobs"]["evaluate"]["steps"] if step.get("name") == "Run every oracle case against the live model")
    command = tmp_path / "python3"
    command.write_text('#!/bin/sh\nprintf "%s\\n" "$PPAP_CORPUS_REPORT_DIR" >> "$OBSERVED"\nif test "$(wc -l < "$OBSERVED")" -eq 1; then exit "$TEST_EXIT"; fi\n')
    command.chmod(0o755)
    observed = tmp_path / "observed"
    env = {**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"], "ROUNDS": "2", "OBSERVED": str(observed), "TEST_EXIT": str(status)}
    result = subprocess.run(["bash", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert (result.returncode == 0) == (status == 0), result.stderr
    paths = observed.read_text().splitlines()
    assert len(paths) == len(set(paths)) == 2 and all(paths)
    report = next(step for step in workflow["jobs"]["evaluate"]["steps"] if step.get("name") == "Report differences from the human truth")
    assert report["if"] == "always()"
    command = tmp_path / "uv"
    command.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$OBSERVED"\n')
    command.chmod(0o755)
    result = subprocess.run(["bash", "-c", report["run"]], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    arguments = observed.read_text().splitlines()
    assert "--require-complete" in arguments
    assert [arguments[index + 1] for index, argument in enumerate(arguments) if argument == "--results"] == paths


@pytest.mark.parametrize(
    ("conclusion", "previous", "expected"),
    [
        (None, "", "pending"),
        (None, "pending\t/actions/runs/42", None),
        ("success", "pending\t/actions/runs/42", "success"),
        ("failure", "pending\t/actions/runs/42", "failure"),
        ("cancelled", "pending\t/actions/runs/42", "error"),
        ("success", "failure\t/actions/runs/43", None),
        ("failure", "pending\t/actions/runs/43", None),
        ("cancelled", "success\t/actions/runs/43", None),
    ],
)
def test_status_updates_follow_the_current_run(tmp_path, conclusion, previous, expected):
    workflow = yaml.safe_load((ROOT / ".github/workflows/status.yml").read_text())
    publish = workflow["jobs"]["publish"]["steps"][-1]["run"]
    sha = "a" * 40
    run = {"id": 42, "html_url": "/actions/runs/42", "display_title": f"Tests {sha}", "conclusion": conclusion}
    (tmp_path / "run.json").write_text(json.dumps(run))
    gh = tmp_path / "gh"
    gh.write_text("""#!/bin/sh
case "$*" in
  *commits/*/statuses*) printf '%s\\n' "$PREVIOUS" ;;
  *POST*) printf '%s\\n' "$@" >> sent ;;
  *) exit 1 ;;
esac
""")
    gh.chmod(0o755)
    env = {"PATH": str(tmp_path) + os.pathsep + os.environ["PATH"], "RUNNER_TEMP": str(tmp_path), "PREVIOUS": previous}
    subprocess.run(["bash", "-c", publish], cwd=tmp_path, env=env, check=True)
    sent = tmp_path / "sent"
    if expected is None:
        assert not sent.exists()
    else:
        fields = sent.read_text().splitlines()
        assert f"repos/ppap-agent/ppap/statuses/{sha}" in fields
        assert {"context=CI Gate", f"state={expected}", "target_url=/actions/runs/42"} <= set(fields)


def test_protection_keeps_the_event_range_even_when_the_merge_base_advanced(tmp_path):
    steps = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())["jobs"]["repository"]["steps"]
    step = next(s for s in steps if s.get("name") == "Restore PPAP commit range")
    base, head = "a" * 40, "b" * 40
    env = {**os.environ, "RUNNER_TEMP": str(tmp_path), "BASE_SHA": base, "HEAD_SHA": head, "SOURCE_SHA": "c" * 40}
    subprocess.run(["bash", "-e", "-c", step["run"]], env=env, check=True)
    assert json.loads((tmp_path / "range.json").read_text()) == {"before": base, "after": head}


@pytest.mark.parametrize(("exit_code", "summary", "passes"), [
    (0, "# tests 10\n# skipped 0", True),
    (0, "# tests 10\n# skipped 1", False),
    (0, "# tests 0\n# skipped 0", False),
    (1, "# tests 10\n# skipped 0", False),
    (0, "", False),
])
def test_auditor_requires_executed_tests_without_publishing_fixture_text(tmp_path, exit_code, summary, passes):
    steps = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())["jobs"]["auditor_ts"]["steps"]
    (tmp_path / "packages/auditor-ts").mkdir(parents=True)
    for name in ("uv", "soffice", "npm"):
        tool = tmp_path / name
        tool.write_text('#!/bin/sh\nif [ "$1" = test ]; then echo fixture-payload; echo "$SUMMARY"; exit "$CODE"; fi\n')
        tool.chmod(0o755)
    env = {**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"], "RUNNER_TEMP": str(tmp_path),
           "SUMMARY": summary, "CODE": str(exit_code)}
    result = subprocess.run(["bash", "-e", "-c", steps[-1]["run"]], env=env, cwd=tmp_path, capture_output=True)
    assert (result.returncode == 0) == passes
    assert b"fixture-payload" not in result.stdout + result.stderr
