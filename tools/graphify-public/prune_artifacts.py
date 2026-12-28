"""Retain the two latest verified PUBLIC Graphify artifacts.

GitHub's existing workflow token is used only for this repository's Actions
artifact API. No source, branch, cache, or external backup is deleted.
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

REPO = "gly-efhc/efhc"
NAME = re.compile(r"graphify-public-[0-9a-f]{40}-[0-9]+-[0-9]+")
HEX = re.compile(r"[0-9a-f]{64}")


def api(path: str, method: str = "GET") -> dict | list | None:
    if os.environ.get("GITHUB_REPOSITORY") != REPO:
        raise RuntimeError("Wrong repository")
    req = urllib.request.Request(
        "https://api.github.com/repos/" + REPO + path,
        headers={
            "Authorization": "Bearer " + os.environ["GH_TOKEN"],
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "efhc-public-artifact-retention",
        },
        method=method,
    )
    with urllib.request.urlopen(req, timeout=25) as response:
        return json.load(response) if method == "GET" else None


def checked_artifact(pointer: dict) -> int | None:
    if pointer.get("repository") != REPO or pointer.get("role") != "PUBLIC":
        raise RuntimeError("Unverified PUBLIC pointer")
    artifact = pointer.get("artifact") or {}
    artifact_id, checksum = artifact.get("id"), artifact.get("sha256")
    sources = {pointer.get("source_sha"), pointer.get("graph_source_sha")}
    if not isinstance(artifact_id, int) or not isinstance(checksum, str) or not HEX.fullmatch(checksum):
        raise RuntimeError("Invalid artifact pointer")
    try:
        remote = api(f"/actions/artifacts/{artifact_id}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if not isinstance(remote, dict) or remote.get("expired"):
        return None
    name = remote.get("name")
    if (not isinstance(name, str) or not NAME.fullmatch(name)
            or not any(isinstance(source, str) and name.startswith("graphify-public-" + source + "-")
                       for source in sources)
            or remote.get("digest") != "sha256:" + checksum
            or remote.get("size_in_bytes") != artifact.get("size_bytes")):
        raise RuntimeError("Artifact metadata does not match verified pointer")
    return artifact_id


def keep_two() -> set[int]:
    query = urllib.parse.urlencode({"sha": "graphify/public-index", "per_page": 30})
    commits = api("/commits?" + query)
    if not isinstance(commits, list) or not commits:
        raise RuntimeError("Verified pointer history missing")
    keep: set[int] = set()
    for index, commit in enumerate(commits):
        ref = urllib.parse.quote(commit["sha"], safe="")
        payload = api("/contents/current.json?ref=" + ref)
        if not isinstance(payload, dict) or payload.get("encoding") != "base64":
            raise RuntimeError("Verified pointer unreadable")
        pointer = json.loads(base64.b64decode(payload["content"]))
        artifact_id = checked_artifact(pointer)
        if index == 0 and artifact_id is None:
            raise RuntimeError("Current verified graph missing; no deletion")
        if artifact_id is not None:
            keep.add(artifact_id)
        if len(keep) == 2:
            return keep
    raise RuntimeError("Two verified graph artifacts not available; no deletion")


def listed_graphs() -> dict[int, int]:
    graphs: dict[int, int] = {}
    page = 1
    while True:
        payload = api(f"/actions/artifacts?per_page=100&page={page}")
        if not isinstance(payload, dict) or not isinstance(payload.get("artifacts"), list):
            raise RuntimeError("Artifact listing incomplete")
        artifacts = payload["artifacts"]
        for item in artifacts:
            if not item.get("expired") and NAME.fullmatch(str(item.get("name") or "")):
                graphs[int(item["id"])] = int(item["size_in_bytes"])
        if len(artifacts) < 100:
            return graphs
        page += 1


def main() -> None:
    keep = keep_two()
    graphs = listed_graphs()
    if not keep.issubset(graphs) or keep != keep_two():
        raise RuntimeError("Verified pointer changed; no deletion")
    candidates = {i: n for i, n in graphs.items() if i not in keep}
    deleted = 0
    deleted_bytes = 0
    print(f"Verified graph artifacts retained: {sorted(keep)}; older candidates: {len(candidates)}", flush=True)
    for artifact_id, size in candidates.items():
        api(f"/actions/artifacts/{artifact_id}", method="DELETE")
        deleted += 1
        deleted_bytes += size
    remaining = listed_graphs()
    if set(remaining) != keep:
        raise RuntimeError(f"Post-cleanup inventory changed: retained {len(remaining)}")
    print(f"PUBLIC_GRAPH_RETENTION_OK deleted={deleted} deleted_bytes={deleted_bytes} retained={len(remaining)} retained_bytes={sum(remaining.values())}", flush=True)


if __name__ == "__main__":
    main()
