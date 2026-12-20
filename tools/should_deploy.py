"""Tell Vercel whether this commit changes the deployed frontend."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_PATHS = (
    ":(exclude)README.md",
    ":(exclude)README.en.md",
    ":(exclude).gitignore",
    ":(exclude)docs/**",
    ":(exclude)tests/**",
    ":(exclude).github/**",
    ":(exclude)requirements-dev.txt",
)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ("git", *args), cwd=root, capture_output=True, text=True, check=False
    )


PRODUCTION_BRANCH = "frontend"
PREVIEW_BRANCH = "dev/muse-frontend"


def should_deploy(
    branch: str,
    previous: str,
    current: str,
    root: Path = ROOT,
    environment: str = "",
) -> bool:
    if branch == PREVIEW_BRANCH:
        # The development branch may only ever produce Preview deployments;
        # it must never be treated as Production.
        if environment == "production":
            return False
    elif branch != PRODUCTION_BRANCH:
        return False

    # Missing commits happen on a branch's first deployment and in shallow
    # clones. Build in those cases so a missing comparison can never hide work.
    if not current or _git(root, "cat-file", "-e", f"{current}^{{commit}}").returncode:
        return True
    if not previous or _git(root, "cat-file", "-e", f"{previous}^{{commit}}").returncode:
        return True
    if _git(root, "merge-base", "--is-ancestor", previous, current).returncode:
        return True

    result = _git(root, "diff", "--quiet", previous, current, "--", ".", *EXCLUDED_PATHS)
    # A diff error is treated as a product change, preserving deployment safety.
    return result.returncode != 0


def main() -> int:
    deploy = should_deploy(
        os.environ.get("VERCEL_GIT_COMMIT_REF", ""),
        os.environ.get("VERCEL_GIT_PREVIOUS_SHA", ""),
        os.environ.get("VERCEL_GIT_COMMIT_SHA", ""),
        environment=os.environ.get("VERCEL_ENV", ""),
    )
    print("frontend files changed" if deploy else "no frontend deployment required")
    return 1 if deploy else 0


if __name__ == "__main__":
    raise SystemExit(main())
