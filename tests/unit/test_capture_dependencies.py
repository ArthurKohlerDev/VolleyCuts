import subprocess

from volleycuts.capture import dependencies


def test_missing_tools_are_reported_without_paths(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(dependencies.subprocess, "run", missing)
    monkeypatch.setattr(dependencies.shutil, "which", lambda _: None)
    status = dependencies.diagnostics()
    assert set(status) == {"streamlink", "ffmpeg", "ffprobe"}
    assert all(value == {"available": False, "version": None} for value in status.values())


def test_timeout_and_bad_version_do_not_leak_details(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("private", 5)

    monkeypatch.setattr(dependencies.subprocess, "run", timeout)
    assert dependencies._inspect(["fictional"], r"version (\S+)") == {
        "available": False,
        "version": None,
    }
