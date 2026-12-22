"""GitHub-hosted jobs use ephemeral workspaces and explicit capability checks."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.ci_shards import SHARDS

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


def test_ci_matrices_run_every_shard():
    jobs = yaml.load((ROOT / ".github/workflows/tests.yml").read_text(), Loader=yaml.BaseLoader)["jobs"]
    for job in ("distribution_closure", "python_modules"):
        assert jobs[job]["strategy"]["matrix"]["shard"] == [str(index) for index in range(SHARDS)], job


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
