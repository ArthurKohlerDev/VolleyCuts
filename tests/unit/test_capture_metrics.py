from pathlib import Path
import os
from types import SimpleNamespace

import pytest

from tests.fixtures.capture_metrics import physical_segment_bytes


def test_disk_sample_tolerates_retention_between_enumeration_and_stat(tmp_path, monkeypatch):
    epoch = tmp_path / "originals" / ("a" * 32)
    epoch.mkdir(parents=True)
    retained = epoch / "segment-000002.ts"
    retained.write_bytes(b"retained")
    removed = epoch / "segment-000001.ts"
    removed.write_bytes(b"expired")
    glob = Path.glob

    def rotating_glob(root, pattern):
        for path in glob(root, pattern):
            if path == removed:
                path.unlink()
            yield path

    monkeypatch.setattr(Path, "glob", rotating_glob)
    assert physical_segment_bytes(tmp_path) == len(b"retained")
    assert retained.read_bytes() == b"retained"


def test_disk_sample_does_not_hide_permission_errors(tmp_path, monkeypatch):
    segment = tmp_path / "originals" / ("a" * 32) / "segment-000001.ts"
    segment.parent.mkdir(parents=True)
    segment.write_bytes(b"segment")
    lstat = Path.lstat

    def denied(path):
        if path == segment:
            raise PermissionError("denied")
        return lstat(path)

    monkeypatch.setattr(Path, "lstat", denied)
    with pytest.raises(PermissionError):
        physical_segment_bytes(tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="Windows process counters")
def test_process_sample_allows_runner_without_tree_and_still_measures_live_process():
    from tests.integration.test_capture_rendering import _sample_render_processes

    metrics = {"last_cpu": {}, "cpu_seconds": 0.0, "peak_working_set_bytes": 0}
    process = SimpleNamespace(processes=[SimpleNamespace(pid=os.getpid())])
    _sample_render_processes([None, process, None], metrics)
    assert os.getpid() in metrics["last_cpu"]
    assert metrics["peak_working_set_bytes"] > 0
