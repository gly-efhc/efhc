"""Require same-source native full Core CI proof for explicit Pages review.

This module only reads authenticated GitHub Actions metadata. A successful
impact-selected subset or an older SHA must not authorize a full review.
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen


WORKFLOW_PATH = ".github/workflows/shop-native.yml"
WORKFLOW_NAME = "EFHC Core CI"

REQUIRED_STEPS: dict[str, tuple[str, ...]] = {
    "Select affected EFHC domains": (
        "Select affected qualification lanes",
    ),
    "Frontend CI": (
        "Run relevant frontend regression contracts",
        "Verify remaining frontend and architecture contracts",
        "Build server React from clean source",
    ),
    "Shop CI / rendered checkout": (
        "Verify export and rendered Shop without purchases",
    ),
    "TON CI / wallet transport / actual-wallet-boundary": (
        "Check actual wallet chain/network and current official runtime contracts",
        "Check React/TypeScript correctness",
        "Build real Pages React bundle for TON mainnet wallet tests",
    ),
    "Shop CI / isolated PostgreSQL": (
        "Prepare disposable regression databases",
        "Native API, PostgreSQL and watcher contracts",
    ),
    "Scheduler CI / isolated PostgreSQL": (
        "Prepare disposable regression databases",
        "Focused backend layer runtime contracts",
    ),
    "Identity CI / isolated PostgreSQL": (
        "Prepare disposable regression databases",
        "Native TON and Telegram session contract tests",
    ),
    "Financial CI / isolated PostgreSQL": (
        "Prepare disposable regression databases",
        "Core request protection and transaction contracts",
        "Exact EFHC D8 and financial transaction ownership",
    ),
    "TON CI / isolated PostgreSQL": (
        "Prepare disposable regression databases",
        "TON SDK candidate isolated PostgreSQL replay and progress",
    ),
    "Backend CI / isolated PostgreSQL": (
        "Prepare disposable regression databases",
        "Complete backend regression suite",
    ),
    "TEST adapter CI / isolated PostgreSQL": (
        "Prepare disposable regression databases",
        "Verify canonical DEMO adapter offline contracts",
        "Complete DEMO adapter regression suite",
    ),
    "EFHC Core CI gate": (
        "Require every selected lane to succeed",
    ),
}


def _repo_name(value: Any) -> str | None:
    return value.get("full_name") if isinstance(value, dict) else None


def _run_matches(run: dict[str, Any], repository: str, sha: str) -> bool:
    return (
        run.get("path") == WORKFLOW_PATH
        and run.get("name") == WORKFLOW_NAME
        and run.get("head_sha") == sha
        and run.get("status") == "completed"
        and run.get("conclusion") == "success"
        and run.get("event") in {"push", "pull_request", "workflow_dispatch"}
        and _repo_name(run.get("repository")) == repository
        and _repo_name(run.get("head_repository")) == repository
        and isinstance(run.get("id"), int)
        and isinstance(run.get("run_attempt"), int)
        and run["run_attempt"] >= 1
    )


def _job_passed(job: dict[str, Any], sha: str, steps: tuple[str, ...]) -> bool:
    if (
        job.get("head_sha") != sha
        or job.get("status") != "completed"
        or job.get("conclusion") != "success"
        or not isinstance(job.get("id"), int)
    ):
        return False
    by_name = {step.get("name"): step for step in job.get("steps", [])}
    return all(
        by_name.get(name, {}).get("status") == "completed"
        and by_name.get(name, {}).get("conclusion") == "success"
        for name in steps
    )


def select_evidence(
    runs: list[dict[str, Any]],
    get_jobs: Callable[[int], list[dict[str, Any]]],
    repository: str,
    sha: str,
) -> dict[str, Any]:
    """Return only a successful same-source run with every full-scope lane."""
    candidates = 0
    for run in runs:
        if not _run_matches(run, repository, sha):
            continue
        candidates += 1
        jobs = get_jobs(run["id"])
        by_name = {job.get("name"): job for job in jobs}
        if not all(
            _job_passed(by_name.get(name, {}), sha, steps)
            for name, steps in REQUIRED_STEPS.items()
        ):
            continue
        return {
            "status": "PASS",
            "source_sha": sha,
            "repository": repository,
            "run_id": run["id"],
            "run_attempt": run["run_attempt"],
            "event": run["event"],
            "jobs": [
                {"name": name, "id": by_name[name]["id"]}
                for name in REQUIRED_STEPS
            ],
        }
    return {
        "status": "FAIL",
        "source_sha": sha,
        "repository": repository,
        "successful_same_sha_runs_examined": candidates,
        "reason": (
            "No exact-source successful complete EFHC Core CI. "
            "Run existing Core CI with scope=full on this commit."
        ),
    }


def main() -> int:
    repository = os.environ["GITHUB_REPOSITORY"]
    sha = os.environ["GITHUB_SHA"]
    output = Path(sys.argv[1])
    output.parent.mkdir(parents=True, exist_ok=True)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Invalid repository identity")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid source SHA")
    if os.environ.get("GITHUB_API_URL") != "https://api.github.com":
        raise ValueError("Unexpected GitHub API origin")

    def get(path: str) -> dict[str, Any]:
        request = Request(
            "https://api.github.com" + path,
            headers={
                "Authorization": "Bearer " + os.environ["GH_TOKEN"],
                "Accept": "application/vnd.github+json",
            },
        )
        with urlopen(request, timeout=15) as response:
            result = json.load(response)
        return result

    try:
        params = urlencode({"head_sha": sha, "status": "success", "per_page": 100})
        run_list = get(
            f"/repos/{repository}/actions/workflows/shop-native.yml/runs?{params}"
        ).get("workflow_runs", [])
        result = select_evidence(
            run_list,
            lambda run_id: get(
                f"/repos/{repository}/actions/runs/{run_id}/jobs"
                "?filter=latest&per_page=100"
            ).get("jobs", []),
            repository,
            sha,
        )
    except (OSError, ValueError, KeyError) as exc:
        result = {
            "status": "FAIL",
            "source_sha": sha,
            "repository": repository,
            "reason": "Native Core CI evidence unavailable: " + type(exc).__name__,
        }
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
