"""The launchd job definition (installing it is left to the CLI)."""

from pathlib import Path

from deadlock_helper.config import Paths
from deadlock_helper.schedule import LABEL, _job


def test_job_runs_refresh_then_peers(tmp_path):
    project = tmp_path / "proj"
    job = _job(Paths(project / "data"), project, 6, 30)
    assert job["Label"] == LABEL
    assert job["StartCalendarInterval"] == {"Hour": 6, "Minute": 30}
    script = job["ProgramArguments"][-1]
    assert script.index("refresh") < script.index("peers")
    assert f"cd {project}" in script and "--data-dir" not in script  # default data dir


def test_job_passes_custom_data_dir(tmp_path):
    job = _job(Paths(tmp_path / "elsewhere"), tmp_path / "proj", 6, 0)
    assert f"--data-dir {tmp_path / 'elsewhere'}" in job["ProgramArguments"][-1]
    assert Path(job["StandardOutPath"]).name == "refresh.log"
