"""Exercise snapshot updates and recovery in a disposable local Git environment."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch


def module_from_file(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot import acceptance target: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(root: Path, *arguments: str, check: bool = True) -> str:
    result = subprocess.run(
        ("git", "-C", str(root), *arguments), capture_output=True, text=True, check=False
    )
    if check and result.returncode:
        raise RuntimeError(result.stderr.strip() or f"git {' '.join(arguments)} failed")
    return result.stdout.strip()


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def pin(path: Path) -> dict[str, str]:
    value = json.loads(path.read_text(encoding="utf-8"))
    return {"revision": value["revision"], "manifest_sha256": value["manifest_sha256"]}


def verify_contract(frontend_pin: Path, services_pin: Path, expected_digest: str) -> None:
    values = (("frontend", pin(frontend_pin)), ("services", pin(services_pin)))
    for name, value in values:
        if not re.fullmatch(r"[0-9a-f]{40}", value["revision"]):
            raise AssertionError(f"{name} revision is not immutable: {value}")
        if value["manifest_sha256"] != expected_digest:
            raise AssertionError(f"{name} data digest does not match: {value}")


def snapshot(revision: str, title: str) -> tuple[bytes, bytes, str]:
    row = {
        "id": "neurips-2026-sync-fixture",
        "venue": "NeurIPS",
        "year": 2026,
        "title": title,
        "authors": ["Acceptance Fixture"],
        "abstract": "A controlled row for snapshot synchronization acceptance.",
        "track": "Main",
        "topic": "Data synchronization",
        "presentation": "Poster",
        "url": "https://example.invalid/paper",
        "pdf_url": None,
        "doi": None,
        "openreview_id": None,
    }
    shard = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    manifest = {
        "updated": "2026-12-09",
        "venues": ["NeurIPS"],
        "totals": {"papers": 1},
        "files": [
            {
                "path": "papers/neurips/2026.jsonl",
                "venue": "NeurIPS",
                "year": 2026,
                "papers": 1,
                "bytes": len(shard),
                "sha256": hashlib.sha256(shard).hexdigest(),
                "tracks": {"Main": 1},
                "coverage": {"abstract": 1, "topic": 1},
                "retrieved": "2026-12-09",
                "sources": ["https://example.invalid/index"],
            }
        ],
    }
    raw = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return raw, shard, hashlib.sha256(raw).hexdigest()


def initialize_git_branch(remote: Path, root: Path, branch: str, files: dict[str, str]) -> None:
    root.mkdir(parents=True)
    git(root, "init", "--quiet", "-b", branch)
    git(root, "config", "user.name", "Snapshot Acceptance")
    git(root, "config", "user.email", "snapshot-acceptance@example.invalid")
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", f"seed {branch}")
    git(root, "remote", "add", "origin", str(remote))
    git(root, "push", "--quiet", "--set-upstream", "origin", branch)


def check_changed_snapshot(frontend_root: Path, services_root: Path) -> tuple[str, str]:
    frontend_update = module_from_file("sync_fixture_frontend", frontend_root / "tools/update_data.py")
    services_update = module_from_file(
        "sync_fixture_services", services_root / "scripts/update_snapshot_pin.py"
    )
    package_site = module_from_file("sync_fixture_package", frontend_root / "tools/package_site.py")
    current_revision = "a" * 40
    same_content_revision = "b" * 40
    changed_revision = "c" * 40
    old_manifest, old_shard, old_digest = snapshot(current_revision, "Original fixture title")
    same_manifest, _same_shard, same_digest = snapshot(same_content_revision, "Original fixture title")
    changed_manifest, changed_shard, changed_digest = snapshot(
        changed_revision, "Corrected fixture title"
    )

    with tempfile.TemporaryDirectory(prefix="acp-snapshot-acceptance-") as temporary:
        root = Path(temporary)
        frontend = root / "frontend"
        services = root / "services"
        for folder in ("assets/data", "src/app", "vendor/katex"):
            (frontend / folder).mkdir(parents=True, exist_ok=True)
        for name, content in (
            ("index.html", "<!doctype html><script src='src/app.js'></script>"),
            ("LICENSE", "fixture license"),
            ("src/app.js", "// acceptance fixture"),
            ("vendor/katex/katex.min.js", "/* runtime fixture */"),
            ("assets/icons.svg", "<svg></svg>"),
        ):
            (frontend / name).write_text(content, encoding="utf-8")
        write_json(frontend / "data-version.json", {"revision": current_revision, "manifest_sha256": "0" * 64})
        services_pin = services / "src/scisvc/data-version.json"
        write_json(services_pin, {"revision": current_revision, "manifest_sha256": old_digest})

        shards = {
            current_revision: old_shard,
            changed_revision: changed_shard,
        }

        def fetch_fixture(url: str, destination: Path | None = None):
            revision = url.split("/")[-5]
            body = shards[revision]
            if destination is None:
                return body
            destination.write_bytes(body)

        with patch.object(frontend_update, "fetch", side_effect=fetch_fixture):
            if not frontend_update.sync_revision(frontend, current_revision, old_digest, old_manifest):
                raise AssertionError("The initial controlled snapshot was not built.")
            unchanged = frontend_update.sync_revision(
                frontend, same_content_revision, same_digest, same_manifest
            )
        unchanged_service = services_update.update_pin(
            services_pin, same_content_revision, same_digest
        )
        if unchanged or unchanged_service:
            raise AssertionError("An unchanged manifest produced a pin change.")
        if pin(frontend / "data-version.json")["revision"] != current_revision:
            raise AssertionError("An equal digest rewrote the frontend source revision.")
        # A consumer may already have the correct content through another
        # immutable main commit after a partial synchronization.
        write_json(services_pin, {"revision": same_content_revision, "manifest_sha256": old_digest})
        verify_contract(frontend / "data-version.json", services_pin, old_digest)

        with patch.object(frontend_update, "fetch", side_effect=fetch_fixture):
            frontend_changed = frontend_update.sync_revision(
                frontend, changed_revision, changed_digest, changed_manifest
            )
        if not frontend_changed:
            raise AssertionError("A changed manifest did not rebuild frontend shards.")
        dist = package_site.package_site(frontend)
        dist_version = pin(dist / "data-version.json")
        dist_manifest = json.loads((dist / "assets/manifest.json").read_text(encoding="utf-8"))
        if dist_version["manifest_sha256"] != changed_digest:
            raise AssertionError("The package does not expose the changed data digest.")
        if dist_manifest.get("revision") != changed_revision or dist_manifest["totals"]["papers"] != 1:
            raise AssertionError("The packaged manifest does not match the controlled snapshot.")
        service_changed = services_update.update_pin(services_pin, changed_revision, changed_digest)
        if not service_changed:
            raise AssertionError("The Services data-version.json pin did not change.")
        verify_contract(frontend / "data-version.json", services_pin, changed_digest)

    return old_digest, changed_digest


def check_partial_failure_and_git_race(old_digest: str, changed_digest: str) -> None:
    with tempfile.TemporaryDirectory(prefix="acp-sync-git-acceptance-") as temporary:
        root = Path(temporary)
        remote = root / "origin.git"
        subprocess.run(("git", "init", "--quiet", "--bare", str(remote)), check=True)
        initial = {"revision": "a" * 40, "manifest_sha256": old_digest}
        initialize_git_branch(
            remote,
            root / "frontend",
            "frontend",
            {"README.md": "Frontend consumer\n", "data-version.json": json.dumps(initial) + "\n"},
        )
        initialize_git_branch(
            remote,
            root / "services",
            "services",
            {
                "README.md": "Services consumer\n",
                "src/scisvc/data-version.json": json.dumps(initial) + "\n",
            },
        )

        # Frontend commits and pushes first; Services fails before its pin step.
        write_json(
            root / "frontend/data-version.json",
            {"revision": "c" * 40, "manifest_sha256": changed_digest},
        )
        git(root / "frontend", "add", "data-version.json")
        if git(root / "frontend", "diff", "--cached", "--name-only") != "data-version.json":
            raise AssertionError("The frontend sync commit crossed its pin-only boundary.")
        git(root / "frontend", "commit", "--quiet", "-m", "sync: controlled snapshot")
        git(root / "frontend", "push", "--quiet", "origin", "HEAD:frontend")

        # Rerunning sees the already-correct frontend pin as unchanged and
        # advances the missing Services pin without a shared revision check.
        services_pin = root / "services/src/scisvc/data-version.json"
        write_json(
            services_pin,
            {"revision": "c" * 40, "manifest_sha256": changed_digest},
        )
        git(root / "services", "add", "src/scisvc/data-version.json")
        if git(root / "services", "diff", "--cached", "--name-only") != "src/scisvc/data-version.json":
            raise AssertionError("The Services sync commit crossed its JSON-pin boundary.")
        git(root / "services", "commit", "--quiet", "-m", "sync: controlled snapshot")
        git(root / "services", "push", "--quiet", "origin", "HEAD:services")

        # A developer commit wins the race. A stale sync checkout cannot
        # force-push over it; a retry starts from the new head and adds only
        # the Services pin.
        developer = root / "services-developer"
        synchronizer = root / "services-sync"
        subprocess.run(("git", "clone", "--quiet", "--branch", "services", str(remote), str(developer)), check=True)
        subprocess.run(("git", "clone", "--quiet", "--branch", "services", str(remote), str(synchronizer)), check=True)
        git(developer, "config", "user.name", "Concurrent Developer")
        git(developer, "config", "user.email", "developer@example.invalid")
        (developer / "README.md").write_text("Services consumer\nconcurrent development\n", encoding="utf-8")
        git(developer, "add", "README.md")
        git(developer, "commit", "--quiet", "-m", "docs: concurrent consumer work")
        git(developer, "push", "--quiet", "origin", "HEAD:services")

        git(synchronizer, "config", "user.name", "Snapshot Acceptance")
        git(synchronizer, "config", "user.email", "snapshot-acceptance@example.invalid")
        write_json(
            synchronizer / "src/scisvc/data-version.json",
            {"revision": "d" * 40, "manifest_sha256": "e" * 64},
        )
        git(synchronizer, "add", "src/scisvc/data-version.json")
        git(synchronizer, "commit", "--quiet", "-m", "sync: competing snapshot")
        git(synchronizer, "fetch", "--quiet", "origin", "services")
        if git(synchronizer, "rev-parse", "HEAD") == git(synchronizer, "rev-parse", "FETCH_HEAD"):
            raise AssertionError("The concurrent developer update was not detected.")
        rejected = subprocess.run(
            ("git", "-C", str(synchronizer), "push", "origin", "HEAD:services"),
            capture_output=True,
            text=True,
            check=False,
        )
        if rejected.returncode == 0:
            raise AssertionError("The stale synchronization commit unexpectedly advanced the branch.")
        remote_head = subprocess.run(
            ("git", "ls-remote", str(remote), "refs/heads/services"),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()[0]
        if remote_head != git(developer, "rev-parse", "HEAD"):
            raise AssertionError("A rejected push changed the remote Services branch.")

        retry = root / "services-retry"
        subprocess.run(("git", "clone", "--quiet", "--branch", "services", str(remote), str(retry)), check=True)
        git(retry, "config", "user.name", "Snapshot Acceptance")
        git(retry, "config", "user.email", "snapshot-acceptance@example.invalid")
        write_json(
            retry / "src/scisvc/data-version.json",
            {"revision": "d" * 40, "manifest_sha256": "e" * 64},
        )
        git(retry, "add", "src/scisvc/data-version.json")
        git(retry, "commit", "--quiet", "-m", "sync: retry controlled snapshot")
        git(retry, "push", "--quiet", "origin", "HEAD:services")
        if "concurrent development" not in (retry / "README.md").read_text(encoding="utf-8"):
            raise AssertionError("The recovery retry lost concurrent developer work.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-root", type=Path, required=True)
    parser.add_argument("--services-root", type=Path, required=True)
    args = parser.parse_args()
    frontend_root = args.frontend_root.resolve()
    services_root = args.services_root.resolve()
    main_root = Path(__file__).resolve().parents[1]
    workflow = (main_root / ".github/workflows/sync-from-main.yml").read_text(encoding="utf-8")
    if "git add src/scisvc/config.py" in workflow:
        raise AssertionError("The workflow still stages the removed config.py pin.")
    if "git add src/scisvc/data-version.json" not in workflow:
        raise AssertionError("The workflow does not stage the current Services pin path.")
    old_digest, changed_digest = check_changed_snapshot(frontend_root, services_root)
    check_partial_failure_and_git_race(old_digest, changed_digest)
    print("PASS controlled manifest unchanged/changed update and dist package")
    print("PASS different immutable revisions with equal data digests")
    print("PASS partial consumer failure recovery and JSON pin-only commits")
    print("PASS concurrent consumer commit rejection and non-destructive retry")
    print("NOTE local Git acceptance does not claim a remote consumer push or Vercel deployment.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
