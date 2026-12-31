"""Switch between two verified builds on one origin for Playwright."""

import json
from pathlib import Path
import sys
import threading

from serve import Handler, HOST, LocalServer, Site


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


def main() -> None:
    older = Site(Path(".playwright/previous"))
    current = InterruptedRelease()
    assert older.snapshot != current.snapshot
    hashes = {entry[0] for entry in older.files.values()}
    changed = sorted(
        name for name, (digest, _) in current.files.items()
        if name.endswith(".bin") and digest not in hashes
    )
    assert changed and len(changed) < sum(name.endswith(".bin") for name in current.files)
    Handler.site = older
    with LocalServer((HOST, 0), Handler) as host:
        threading.Thread(target=host.serve_forever, daemon=True).start()
        print(json.dumps({
            "url": f"http://{HOST}:{host.server_port}/",
            "older": older.version,
            "current": current.version,
            "changed": changed,
        }), flush=True)
        for line in sys.stdin:
            action = line.strip()
            if action not in {"damage", "mixed", "recover"}:
                break
            current.damaged = changed[-1] if action == "damage" else ""
            current.stale_worker = older.checked("offline.js") if action == "mixed" else None
            Handler.site = current
            print(action, flush=True)
        host.shutdown()


if __name__ == "__main__":
    main()
