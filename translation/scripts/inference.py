"""Immutable test inputs for local, CPU-only public translation studies."""

import hashlib
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Download:
    name: str
    url: str
    digest: str
    size: int
    timeout: int = 7200

    def __post_init__(self):
        if not re.fullmatch("[0-9a-f]{64}", self.digest) or not self.url.startswith("https://"):
            raise ValueError("A pinned download requires an HTTPS URL and a SHA-256 digest")

    def verified(self, path: Path) -> bool:
        if not path.is_file() or path.is_symlink() or path.stat().st_size != self.size:
            return False
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == self.digest

    def fetch(self, cache: Path) -> Path:
        """Serialize writers per digest. Another model can load during a download."""
        import fcntl

        with (cache / (self.digest + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self._fetch(cache)

    def _fetch(self, cache: Path) -> Path:
        path = cache / self.digest
        if self.verified(path):
            print(f"Verified cached {self.name}", flush=True)
            return path
        # A failed transfer stays resumable. The final hash alone authorizes
        # promotion, including after an interrupted or cross-host download.
        part = path.with_suffix(".part")
        if part.is_symlink() or (
            part.exists() and (not part.is_file() or part.stat().st_size > self.size)
        ):
            part.unlink()
        restarted = False
        for attempt in range(4):
            offset = part.stat().st_size if part.exists() else 0
            if shutil.disk_usage(cache).free < self.size - offset + (512 << 20):
                raise OSError(f"Insufficient free space to cache {self.name}")
            if offset < self.size:
                print(f"Downloading {self.name} from byte {offset}", flush=True)
                # curl --retry rewinds the output to the start of the
                # *invocation* after a stream reset. Reopen the file on
                # each attempt so -C - sees all bytes already on disk.
                command = (
                    "curl --disable --globoff --silent --show-error --fail --location "
                    "--proto =https --proto-redir =https --connect-timeout 20 "
                    f"--max-time {self.timeout} --speed-limit 4096 --speed-time 120 "
                    "--continue-at - --write-out %{response_code}"
                ).split()
                result = subprocess.run(
                    [*command, "--max-filesize", str(self.size), "--output", part, self.url],
                    stdout=subprocess.PIPE,
                    text=True,
                )
                if offset and not restarted and result.returncode == 33:  # No range support.
                    part.unlink()
                    restarted = True
                    continue
                # Retry connection failures, partial files and stream
                # resets, never a local write error or denied access.
                transient = result.returncode in {5, 6, 7, 16, 18, 28, 52, 55, 56, 92} or (
                    result.returncode == 22
                    and result.stdout in {"408", "429", "500", "502", "503", "504"}
                )
                if transient and attempt < 3:
                    time.sleep(2**attempt)
                    continue
                result.check_returncode()
            if self.verified(part):
                part.replace(path)
                return path
            part.unlink(missing_ok=True)
            if not offset or restarted:
                break
            restarted = True
        raise ValueError(f"Wrong size or digest for {self.name}")


BUILD = "b13852"
SERVER = Download(
    f"llama-{BUILD}",
    f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/"
    f"llama-{BUILD}-bin-ubuntu-x64.tar.gz",
    "62927c0cfcea705df8f2186c2ccf180957b825a90ab811f158c3c24f7a341894",
    24_919_977,
)

WEIGHTS = {
    "qwen3": Download(
        "Qwen3-4B-Instruct-2507-Q4_K_M",
        "https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/"
        "a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597",
        2_497_281_120,
    ),
    "qwen35": Download(
        "Qwen3.5-4B-Q4_K_M",
        "https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/"
        "8d43d974efc48399cb58957ad49c8b26bf5a109c/Qwen3.5-4B-Q4_K_M.gguf",
        "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
        3_032_091_584,
    ),
    "qwen35-9b": Download(
        "Qwen3.5-9B-Q4_K_M",
        "https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/resolve/"
        "3885219b6810b007914f3a7950a8d1b469d598a5/Qwen3.5-9B-Q4_K_M.gguf",
        "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8",
        5_680_522_464,
    ),
    "gemma4": Download(
        "gemma-4-E4B-it-qat-q4_0",
        "https://huggingface.co/google/gemma-4-E4B-it-qat-q4_0-gguf/resolve/"
        "4b4a2c1d584be7264f87aac328a1bc739ce81b6c/gemma-4-E4B_q4_0-it.gguf",
        "676c35070db6dbe52f93e9c864ee0fba4eddea94b9c875d9cb10daff453fbaee",
        5_154_941_280,
    ),
}


def cache_root() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "ai-conference-papers" / "inference"


def cpu_threads(quota=Path("/sys/fs/cgroup/cpu.max")) -> int:
    """Account for both scheduling affinity and a container's CPU quota."""
    available = len(os.sched_getaffinity(0))
    if quota.is_file():
        cap, period = quota.read_text().split()
        if cap != "max":
            return max(1, min(available, int(cap) // int(period)))
    return available
