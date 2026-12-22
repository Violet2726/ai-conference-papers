"""Retain engine tracking records until coverage checks have completed."""

import shutil
from pathlib import Path

from babeldoc.format.pdf.translation_config import TranslationConfig


class TrackingTranslationConfig(TranslationConfig):
    """Retain BabelDOC 0.8.1 split-part tracking until coverage is checked."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._scisvc_tracking_root = Path(self.working_dir).resolve()

    def cleanup_part_working_dir(self, part_index: int):
        part_dir = self._part_working_dirs.get(part_index)
        if part_dir and part_dir.exists():
            for name in ("translate_tracking.json",):
                for index, tracking_file in enumerate(sorted(part_dir.rglob(name))):
                    destination = (
                        self._scisvc_tracking_root
                        / "scisvc-tracking"
                        / f"part-{part_index}"
                        / str(index)
                        / name
                    )
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(tracking_file, destination)
        super().cleanup_part_working_dir(part_index)
