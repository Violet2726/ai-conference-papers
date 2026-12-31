"""The sandbox mounts physical prefixes. A linked virtual environment must still use it."""

import sys

import pytest

from scisvc.config import Settings
from scisvc.sandbox import Sandbox


@pytest.mark.skipif(sys.platform != "linux", reason="Linux renderer only")
def test_linked_environment_runs_its_own_python(tmp_path, monkeypatch):
    physical = tmp_path / "venv"
    (physical / "bin").mkdir(parents=True)
    (physical / "bin/python").symlink_to(sys.executable)
    alias = tmp_path / "linked"
    alias.symlink_to(physical, target_is_directory=True)
    monkeypatch.setattr(sys, "prefix", str(alias))
    monkeypatch.setattr(sys, "executable", str(alias / "bin/python"))
    sandbox = Sandbox(
        Settings(_env_file=None, data_dir=tmp_path / "state", bwrap_path="/bin/bwrap")
    )
    job = tmp_path / "job"
    job.mkdir()
    cmd = sandbox._command(job, "preflight")
    assert cmd[cmd.index("--") + 1] == str(physical / "bin/python")
    assert str(physical) in cmd
    assert str(alias) not in cmd
