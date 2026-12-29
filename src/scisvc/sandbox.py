"""One private mount, PID and network namespace per job. No silent in-process PDF fallback."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from scisvc.config import Settings
from scisvc.errors import SAFE_ERRORS, ServiceError

LAYOUT_FILE = "models/doclayout_yolo_docstructbench_imgsz1024.onnx"


def environment() -> dict[str, str]:
    return {
        "HOME": "/home/job",
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "OMP_NUM_THREADS": "2",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "TMPDIR": "/job/tmp",
        "XDG_CACHE_HOME": "/home/job/.cache",
        "TOKENIZERS_PARALLELISM": "false",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
    }


def asset_inventory() -> dict[str, str]:
    from babeldoc.assets.embedding_assets_metadata import (
        CMAP_METADATA,
        EMBEDDING_FONT_METADATA,
        TIKTOKEN_CACHES,
    )
    from babeldoc.assets.embedding_assets_metadata import (
        DOCLAYOUT_YOLO_DOCSTRUCTBENCH_IMGSZ1024ONNX_SHA3_256 as MODEL_SHA3,
    )

    return {
        LAYOUT_FILE: MODEL_SHA3,
        **{"fonts/" + k: v["sha3_256"] for k, v in EMBEDDING_FONT_METADATA.items()},
        **{"cmap/" + k: v["sha3_256"] for k, v in CMAP_METADATA.items()},
        **{"tiktoken/" + k: v for k, v in TIKTOKEN_CACHES.items()},
    }


def verified_assets(root: Path) -> bool:
    try:
        for name, expected in asset_inventory().items():
            p = root / name
            if not p.is_file() or p.is_symlink() or not p.resolve().is_relative_to(root.resolve()):
                return False
            with p.open("rb") as f:
                if hashlib.file_digest(f, "sha3_256").hexdigest() != expected:
                    return False
        return True
    except (OSError, ImportError, ValueError):
        return False


def failure(code: str) -> ServiceError:
    message, status = SAFE_ERRORS.get(code, SAFE_ERRORS["ENGINE_WORKER_FAILED"])
    return ServiceError(code if code in SAFE_ERRORS else "ENGINE_WORKER_FAILED", message, status)


def folder_size(path: Path, limit: int) -> int:
    count = 0
    for root, _, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                count += (Path(root) / name).lstat().st_size
            except FileNotFoundError:
                continue
            if count > limit:
                return count
    return count


async def terminate(process: asyncio.subprocess.Process):
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(process.wait(), 5)
    except TimeoutError:
        raise failure("ENGINE_WORKER_FAILED") from None


class Sandbox:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.binary = str(settings.bwrap_path or shutil.which("bwrap") or "")
        self.ready = False
        self.state = "disabled"

    def _command(self, job: Path, module: str, input_path: Path | None = None) -> list[str]:
        if not self.binary or module not in ("preflight", "worker", "probe"):
            raise failure("SERVICE_NOT_READY")
        # Mount only the runtime, package, current job and approved engine assets.
        # No bind of the project root, host home, service store, network socket or user settings.
        root = Path(__file__).resolve().parent
        job = job.resolve()
        (job / "tmp").mkdir(mode=0o700, exist_ok=True)
        cmd = [
            self.binary,
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--cap-drop",
            "ALL",
            "--ro-bind",
            "/usr",
            "/usr",
            "--symlink",
            "usr/bin",
            "/bin",
            "--symlink",
            "usr/lib",
            "/lib",
            "--symlink",
            "usr/lib64",
            "/lib64",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            "/tmp",
            "--dir",
            "/home/job/.cache/babeldoc",
            "--dir",
            "/etc",
            "--ro-bind",
            str(root),
            "/code/scisvc",
            "--bind",
            str(job),
            "/job",
            "--chdir",
            "/job",
        ]
        for conf in ("/etc/ld.so.cache", "/etc/fonts"):
            if Path(conf).exists():
                cmd += ["--ro-bind", conf, conf]
        for prefix in dict.fromkeys([sys.base_prefix, sys.prefix]):
            path = Path(prefix).resolve()
            if not path.is_relative_to("/usr"):
                if self.settings.data_dir.resolve().is_relative_to(path):
                    raise failure("SERVICE_NOT_READY")
                cmd += ["--ro-bind", str(path), str(path)]
        if input_path:
            cmd += ["--ro-bind", str(input_path.resolve()), "/input.pdf"]
        if module in ("probe", "worker"):
            if not self.settings.assets_dir:
                raise failure("SERVICE_NOT_READY")
            for relative in asset_inventory():
                cmd += [
                    "--ro-bind",
                    str((self.settings.assets_dir / relative).resolve()),
                    "/home/job/.cache/babeldoc/" + relative,
                ]
        code = (
            "import resource,sys,runpy;"
            "resource.setrlimit(resource.RLIMIT_CORE,(0,0));"
            "resource.setrlimit(resource.RLIMIT_NOFILE,(256,256));"
            f"resource.setrlimit(resource.RLIMIT_FSIZE,({self.settings.max_task_workspace_bytes},)*2);"
            "sys.path.insert(0,'/code');"
        )
        if module == "probe":
            code += (
                "import socket,pathlib,pymupdf,onnxruntime;"
                "assert all(n=='lo' for _,n in socket.if_nameindex());"
                "assert not pathlib.Path('/var/run/docker.sock').exists();"
                "assert pathlib.Path('/home/job/.cache/babeldoc/models').is_dir();"
                "print('ready')"
            )
        else:
            code += f"runpy.run_module('scisvc.{module}',run_name='__main__')"
        # Prefix mounts use physical directories. Resolve links in the
        # environment path but keep bin/python itself so Python sees pyvenv.cfg.
        binary = Path(sys.executable)
        interpreter = binary.parent.resolve() / binary.name
        return [*cmd, "--", str(interpreter), "-IB", "-c", code]

    async def process(
        self, job: Path, module: str, input_path: Path | None = None
    ) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            *self._command(job, module, input_path),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=environment(),
            limit=2 * 1024 * 1024,
        )

    async def probe(self) -> bool:
        self.ready = False
        if not self.settings.pdf_enabled:
            self.state = "disabled"
            return False
        if sys.platform != "linux" or not self.binary:
            self.state = "isolation_unavailable"
            return False
        from importlib.util import find_spec

        if any(
            find_spec(name) is None
            for name in ("babeldoc", "psutil", "pymupdf", "cv2", "onnxruntime")
        ):
            self.state = "engine_missing"
            return False
        if not self.settings.assets_dir or not await asyncio.to_thread(
            verified_assets, self.settings.assets_dir
        ):
            self.state = "assets_unavailable"
            return False
        self.state = "isolation_unavailable"
        try:
            with tempfile.TemporaryDirectory(
                dir=self.settings.intake_root, prefix="scisvc-"
            ) as tmp:
                process = await self.process(Path(tmp), "probe")
                try:
                    result = await asyncio.wait_for(process.communicate(), 15)
                    if process.returncode == 0 and result[0].strip() == b"ready":
                        self.ready = True
                        self.state = "ready"
                finally:
                    await terminate(process)
        except (OSError, TimeoutError, ServiceError):
            return False
        return self.ready

    async def monitor(self, proc: asyncio.subprocess.Process, job: Path) -> None:
        import psutil

        while proc.returncode is None:
            try:
                parent = psutil.Process(proc.pid)
                rss = 0
                children = parent.children(recursive=True)
                for child in [parent, *children]:
                    try:
                        rss += child.memory_info().rss
                    except psutil.NoSuchProcess:
                        continue
            except psutil.NoSuchProcess:
                return
            if (
                rss > self.settings.max_worker_memory_bytes
                or len(children) > 32
                or await asyncio.to_thread(folder_size, job, self.settings.max_task_workspace_bytes)
                > self.settings.max_task_workspace_bytes
            ):
                await terminate(proc)
                raise failure("WORKER_RESOURCE_LIMIT")
            await asyncio.sleep(0.25)

    async def inspect(self, file: Path, mode: str, **options) -> dict:
        if not self.ready:
            raise failure("SERVICE_NOT_READY")
        if file.is_symlink() or not file.is_file():
            raise failure("INVALID_PDF")
        with tempfile.TemporaryDirectory(dir=self.settings.intake_root, prefix="scisvc-") as tmp:
            job = Path(tmp)
            proc = await self.process(job, "preflight", file)
            monitor = asyncio.create_task(self.monitor(proc, job))
            try:
                payload = dict(mode=mode, max_pages=self.settings.max_pdf_pages, **options)
                out, _ = await asyncio.wait_for(
                    proc.communicate(json.dumps(payload).encode() + b"\n"), 30
                )
                if monitor.done():
                    await monitor
                if proc.returncode or len(out) > 4096:
                    raise failure("INVALID_PDF")
                result = json.loads(out)
                if not isinstance(result, dict):
                    raise failure("INVALID_PDF")
                if "error" in result:
                    raise failure(result["error"])
                if (
                    type(result.get("pages")) is not int
                    or not 1 <= result["pages"] <= self.settings.max_pdf_pages
                    or type(result.get("text_pages")) is not int
                    or not 1 <= result["text_pages"] <= result["pages"]
                ):
                    raise failure("INVALID_PDF")
                if mode == "extract":
                    selected = job / "selected.pdf"
                    if (
                        selected.is_symlink()
                        or not selected.is_file()
                        or selected.stat().st_nlink != 1
                        or not 8 <= selected.stat().st_size <= self.settings.max_pdf_bytes
                    ):
                        raise failure("INVALID_PDF")
                    selected.replace(file)
                return result
            except TimeoutError:
                raise failure("PDF_INSPECTION_TIMEOUT") from None
            except (ValueError, TypeError):
                raise failure("INVALID_PDF") from None
            finally:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
                await terminate(proc)
