"""Validate the dispatched revision before scheduling work. No PPAP code runs with API credentials."""

import json
import os
import re
import subprocess
from pathlib import Path

MANIFEST = "deploy/tke/current.yaml"
EXPERIMENT = (
    "packages/auditor-ts/",
    "experiment/audit-harness/",
    ".agents/skills/audit-combinator-engine/",
    ".agents/skills/learn-audit-agent-harness-contract/",
    ".agents/skills/learn-audit-architecture-review-sop/",
    ".agents/skills/learn-audit-rule-source-of-truth/",
)
JOBS = {
    "full": ["repository", "packages", "database", "corpus", "integration_contracts", "integration", "auditor_ts"],
    "web": ["repository", "integration_contracts", "integration"],
    "auditor": ["repository", "auditor_ts"],
    "release": ["repository"],
}


def git(*args):
    return subprocess.check_output(["git", *args])


def comparison_base(source, head, base, group):
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in [source, head, base or source]):
        raise ValueError("Invalid dispatch SHA")
    if git("rev-parse", "HEAD").decode().strip() != source:
        raise ValueError("Checkout does not match the dispatch")

    pr = re.fullmatch(r"pull_request-refs/pull/[0-9]+/merge", group)
    if group.startswith("pull_request-") and not pr:
        raise ValueError("Invalid pull request ref")
    if source != head or pr:
        parents = git("show", "-s", "--format=%P", source).decode().split()
        if len(parents) != 2 or parents[1] != head or not base:
            raise ValueError("Expected the PR merge and the dispatched head as second parent")
        # A PR event can trail the base used to create its merge. Never follow a moving ref.
        git("merge-base", "--is-ancestor", base, parents[0])
        return parents[0] if pr else None
    if group == "push-refs/heads/main" and base and base != "0" * 40:
        git("merge-base", "--is-ancestor", base, source)
        return base
    return None


def release_only(base):
    def manifest(revision):
        return git("show", f"{revision}:{MANIFEST}")

    old, new = manifest(base), manifest("HEAD")
    pin = rb"(?m)^  PPAP_BUILD_SHA: ([0-9a-f]{40})$"
    if re.findall(pin, new) != [base.encode()] or len(re.findall(pin, old)) != 1:
        return False
    expected = re.sub(pin, b"  PPAP_BUILD_SHA: " + base.encode(), old)
    if expected == old:
        return False
    for component, count in [(b"app", 4), (b"deep", 1), (b"web", 1)]:
        image = rb"(?m)^( +image: \S+/current-" + component + rb"@sha256:)([0-9a-f]{64})$"
        matches = re.findall(image, new)
        if len(matches) != count or len({digest for _, digest in matches}) != 1:
            return False
        if any(digest == matches[0][1] for _, digest in re.findall(image, old)):
            return False
        expected, replaced = re.subn(image, lambda m: m[1] + matches[0][1], expected)
        if replaced != count:
            return False
    return new == expected


def candidate(base):
    if not base:
        return "full"
    # Both sides of a rename matter. Never narrow link, submodule or mode changes.
    diff = git("diff", "--raw", "--no-renames", "-z", base, "HEAD", "--").split(b"\0")[:-1]
    paths = set()
    for meta, path in zip(diff[::2], diff[1::2], strict=True):
        before, after = meta[1:].split()[:2]
        if {before, after} - {b"100644", b"100755", b"000000"} or (
            before != after and b"000000" not in (before, after)
        ):
            return "full"
        name = os.fsdecode(path)
        if name == MANIFEST and before != after:
            return "full"
        paths.add(name)
    if not paths:
        return "full"
    if paths == {MANIFEST} and release_only(base):
        return "release"
    if all(p == "experiment/README.md" or p.startswith(EXPERIMENT) for p in paths):
        # The app Dockerfile copies packages/. Require an explicit final exclusion.
        ignore = Path(".dockerignore")
        if ignore.is_file() and ignore.read_bytes().strip().splitlines()[-1:] == [b"packages/auditor-ts"]:
            return "auditor"
        return "full"
    if all(p == "design.md" or p.startswith(("apps/web/", "tests/e2e/")) for p in paths) and not any(
        p.startswith("apps/web/tokens/") for p in paths
    ):
        return "web"
    return "full"


def api(path, token):
    return json.loads(
        subprocess.check_output(
            ["gh", "api", path], env={**os.environ, "GH_TOKEN": token}, stderr=subprocess.DEVNULL, timeout=15
        )
    )


def verified(base):
    """A PR status on its head alone does not certify the tree of that commit."""
    try:
        statuses = api(f"repos/ppap-agent/ppap/commits/{base}/statuses", os.environ["PPAP_TOKEN"])
        status = next(s for s in statuses if s["context"] == "CI Gate")
        link = re.fullmatch(r"https://github\.com/ppap-agent/ppap-action/actions/runs/([0-9]+)", status["target_url"])
        if status["state"] != "success" or not link:
            return False
        path = f"repos/ppap-agent/ppap-action/actions/runs/{link[1]}"
        run = api(path, os.environ["GITHUB_TOKEN"])
        if not (
            run["path"] == ".github/workflows/tests.yml"
            and run["head_branch"] == "main"
            and run["head_sha"] == os.environ["GITHUB_SHA"]
            and run["display_title"] == f"Tests {base}"
            and run["status"] == "completed"
            and run["conclusion"] == "success"
        ):
            return False
        jobs = api(path + "/jobs", os.environ["GITHUB_TOKEN"])["jobs"]
        return any(job["name"] == f"Plan {base}" and job["conclusion"] == "success" for job in jobs)
    except (subprocess.SubprocessError, OSError, StopIteration, KeyError, ValueError, TypeError):
        return False


def main():
    base = comparison_base(*(os.environ[k] for k in ("SOURCE_SHA", "HEAD_SHA", "BASE_SHA", "DISPATCH_GROUP")))
    scope = candidate(base)
    if scope != "full" and not verified(base):
        print("No matching successful baseline. Running all tests.")
        scope = "full"
    print(f"Scope: {scope}")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as out:
        print(f"scope={scope}", file=out)
        print(f"required={json.dumps(JOBS[scope])}", file=out)


if __name__ == "__main__":
    main()
