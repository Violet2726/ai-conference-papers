"""Switch between two verified builds on one origin for Playwright."""

import json
import sys
import threading
from pathlib import Path

from serve import HOST, Handler, LocalServer, Site


class InterruptedRelease(Site):
    damaged = ""
    stale_worker: bytes | None = None

    def checked(self, name: str) -> bytes:
        if self.stale_worker and name == "offline.js":
            return self.stale_worker
        data = super().checked(name)
        if self.damaged == name:
            return bytes([data[0] ^ 1]) + data[1:]
        return data


def pin(name: str) -> str:
    return json.loads(Path(f"../.checks/{name}.json").read_bytes())["snapshot"]


def main() -> None:
    older = Site(Path(".playwright/previous"))
    current = InterruptedRelease()
    assert older.snapshot == pin("previous") and older.snapshot != current.snapshot
    hashes = {entry[0] for entry in older.files.values()}
    changed = sorted(
        name for name, (digest, _) in current.files.items()
        if name.endswith(".bin") and digest not in hashes
    )
    total = sum(name.endswith(".bin") for name in current.files)
    # The real release reuses packs. The tiny demo replaces the entire
    # catalog so we can verify personal data while a paper is absent.
    if current.snapshot == pin("example"):
        assert changed and len(changed) == total
    else:
        assert current.snapshot == pin("full") and changed and len(changed) < total
    Handler.site = older
    with LocalServer((HOST, 0), Handler) as host:
        threading.Thread(target=host.serve_forever, daemon=True).start()
        print(json.dumps({
            "url": f"http://{HOST}:{host.server_port}/",
            "older": older.version,
            "snapshot": older.snapshot,
            "current": current.version,
            "changed": changed,
        }), flush=True)
        for line in sys.stdin:
            action = line.strip()
            if action not in {"damage", "mixed", "recover", "restore"}:
                break
            current.damaged = changed[-1] if action == "damage" else ""
            current.stale_worker = older.checked("offline.js") if action == "mixed" else None
            Handler.site = older if action == "restore" else current
            print(action, flush=True)
        host.shutdown()


if __name__ == "__main__":
    main()
