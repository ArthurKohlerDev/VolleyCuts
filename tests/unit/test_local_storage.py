import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from volleycuts.capture.rendering import LocalClipService
from volleycuts.clips import local_storage
from volleycuts.clips.local_storage import local_directory, inspect_destination
from volleycuts.core.config import load_settings
from volleycuts.storage.clips import ClipRepository
from volleycuts.storage.database import initialize_database
from volleycuts.storage.local_clips import LocalStorageRepository, LocalStorageError
from volleycuts.web.app import create_app
from volleycuts.web.local_storage import storage_router
from fastapi import FastAPI


def window():
    return dict(
        broadcaster_id="b",
        stream_id="s",
        epoch="a" * 32,
        timeline_group="g",
        start_pts=10.0,
        end_pts=15.0,
        event_pts=None,
        segments=[{"id": 1}],
    )


def service(tmp_path):
    return LocalClipService(None, ClipRepository(initialize_database(tmp_path)), tmp_path)


def save(local, directory):
    return asyncio.run(
        local.configure_storage(directory=str(directory), storage_limit=1024**3, min_free_bytes=0)
    )


@pytest.mark.parametrize(
    "raw",
    [
        "relative",
        "C:relative",
        "C:\\",
        "C:\\a\\..\\b",
        "\\\\server\\share\\clips",
        "\\\\?\\C:\\clips",
        "C:\\clips:stream",
        "C:\\NUL",
        "C:\\bad.\\clips",
        "C:\\bad*\\clips",
    ],
)
def test_reject_unsafe_or_nonlocal_directories(raw):
    with pytest.raises(LocalStorageError):
        local_directory(raw)


def test_save_is_independent_persistent_and_write_probe_leaves_no_files(tmp_path):
    local = service(tmp_path)
    old_official = local.clips.config()
    root = tmp_path / "HD" / "Clipes"
    saved = save(local, root)
    assert saved["directory"] == str(root) and saved["free_bytes"] > 0
    assert list((root / "temp").iterdir()) == list((root / "originals").iterdir()) == []
    other = LocalClipService(None, ClipRepository(local.clips.path), tmp_path)
    assert other.storage_status()["directory"] == str(root)
    assert other.clips.config() == old_official
    assert LocalStorageRepository(local.clips.path).config()["volume_serial"]


def test_status_is_read_only_and_buffer_overlap_is_refused(tmp_path):
    local = service(tmp_path)
    local.storage_status()
    assert not local.root.exists()
    for target in (tmp_path, tmp_path / "capture_buffer", tmp_path / "capture_buffer" / "clipes"):
        with pytest.raises(LocalStorageError, match="buffer_overlap"):
            save(local, target)


@pytest.mark.parametrize(
    "category",
    [
        "local_storage_unavailable",
        "local_storage_volume_changed",
        "local_storage_permission_denied",
    ],
)
def test_unavailable_hd_or_permissions_preserve_preference_and_existing_files(
    tmp_path, monkeypatch, category
):
    local = service(tmp_path)
    original = tmp_path / "old"
    save(local, original)
    sentinel = original / "originals" / "keep.mp4"
    sentinel.write_bytes(b"existing clip")
    config = local.storage.config()

    def fail(*args, **kwargs):
        raise LocalStorageError(category)

    monkeypatch.setattr("volleycuts.capture.rendering.inspect_destination", fail)
    with pytest.raises(LocalStorageError, match=category):
        save(local, tmp_path / "new")
    assert local.storage.config() == config and sentinel.read_bytes() == b"existing clip"
    assert not (tmp_path / "new").exists()


def test_disk_full_and_storage_limit_are_visible_without_cleaning(tmp_path, monkeypatch):
    local = service(tmp_path)
    root = tmp_path / "clips-out"
    save(local, root)
    sentinel = root / "originals" / "keep.mp4"
    sentinel.write_bytes(b"keep")
    monkeypatch.setattr(local_storage.shutil, "disk_usage", lambda _: SimpleNamespace(free=100))
    status = local.storage_status()
    assert status["error"] == "local_storage_low_space" and status["free_bytes"] == 100
    assert sentinel.read_bytes() == b"keep"
    monkeypatch.setattr(local_storage.shutil, "disk_usage", lambda _: SimpleNamespace(free=1024**3))
    monkeypatch.setattr(local_storage, "managed_usage", lambda _: 1024**3)
    assert local.storage_status()["error"] == "local_storage_limit_reached"
    assert sentinel.exists()


def test_jobs_snapshot_old_and_new_destinations_and_block_queued_changes(tmp_path):
    local = service(tmp_path)
    old, new = tmp_path / "old", tmp_path / "new"
    save(local, old)
    first = local.jobs.enqueue(
        request_key="old",
        mode="EVENT",
        window=window(),
        reservation_token="lease",
        state="RESERVED",
    )
    with pytest.raises(LocalStorageError, match="local_storage_busy"):
        save(local, new)
    assert not new.exists() and Path(local.jobs.get(first["id"])["storage_root"]) == old
    local.jobs.fail(first["id"], "test_interruption")
    save(local, new)
    second = local.jobs.enqueue(
        request_key="new",
        mode="EVENT",
        window=window(),
        reservation_token="lease2",
        state="RESERVED",
    )
    assert Path(second["storage_root"]) == new
    assert Path(local.clips.get(first["id"])["storage_root"]) == old
    # Idempotent replay keeps its original target even after changing preference.
    repeated = local.jobs.enqueue(
        request_key="old",
        mode="EVENT",
        window=window(),
        reservation_token="ignored",
        state="RESERVED",
    )
    assert repeated["id"] == first["id"] and Path(repeated["storage_root"]) == old


def test_recovery_uses_each_jobs_destination_and_preserves_published_mp4(tmp_path, monkeypatch):
    local = service(tmp_path)
    root = tmp_path / "chosen"
    save(local, root)
    job = local.jobs.enqueue(
        request_key="recover",
        mode="EVENT",
        window=window(),
        reservation_token="lease",
        state="RENDERING",
    )

    def box(name, content):
        return (len(content) + 8).to_bytes(4, "big") + name + content

    data = box(b"ftyp", b"f" * 16) + box(b"moov", b"m" * 8) + box(b"mdat", b"d" * 24)
    local.jobs.begin_validation(
        job["id"], duration=5, size=len(data), width=640, height=360, render_seconds=1
    )
    target = root / "originals" / (job["id"] + ".mp4")
    target.write_bytes(data)
    # Simulate an unavailable volume after publication: retain VALIDATING for adoption.
    real_serial = local_storage.volume_serial(root)

    def unavailable(_):
        raise LocalStorageError("local_storage_unavailable")

    monkeypatch.setattr("volleycuts.capture.rendering.volume_serial", unavailable)
    local._recover_validation(local.jobs.get(job["id"]))
    assert local.jobs.get(job["id"])["state"] == "VALIDATING" and target.read_bytes() == data
    monkeypatch.setattr("volleycuts.capture.rendering.volume_serial", lambda _: real_serial)
    other = LocalClipService(None, local.clips, tmp_path)
    assert other._recover_validating_output(other.jobs.get(job["id"]))
    assert local.clips.get(job["id"])["state"] == "READY"
    assert not (local.root / "originals" / (job["id"] + ".mp4")).exists()
    from volleycuts.web.clips import router_for_clips

    app = FastAPI()
    app.include_router(router_for_clips(SimpleNamespace(repo=local.clips)))
    monkeypatch.setattr("volleycuts.web.clips.volume_serial", lambda _: "different-volume")
    with TestClient(app) as client:
        response = client.get("/api/v1/clips/" + job["id"] + "/media")
        assert response.status_code == 503 and "Reconecte" in response.json()["detail"]
    assert target.read_bytes() == data


def test_changed_volume_is_refused_even_when_same_path_exists(tmp_path, monkeypatch):
    local = service(tmp_path)
    root = tmp_path / "chosen"
    save(local, root)
    monkeypatch.setattr(local_storage, "volume_serial", lambda _: "different-volume")
    assert local.storage_status()["error"] == "local_storage_volume_changed"
    assert not list((root / "originals").iterdir())


def test_storage_api_origin_validation_and_native_picker_cancellation(tmp_path):
    app = create_app(
        replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    )
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/static/storage.js").status_code == 200
        body = {
            "directory": str(tmp_path / "picked"),
            "storage_limit": 1024**3,
            "min_free_bytes": 0,
        }
        assert client.put("/api/v1/bot/storage", json=body).status_code == 403
        assert (
            client.put(
                "/api/v1/bot/storage", json=body, headers={"Origin": "http://127.0.0.1:8000"}
            ).status_code
            == 200
        )
        assert app.state.capture.state == "DISABLED"
        assert (
            client.put(
                "/api/v1/bot/storage",
                json={**body, "storage_limit": 1},
                headers={"Origin": "http://127.0.0.1:8000"},
            ).status_code
            == 422
        )
    restarted = create_app(
        replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    )
    with TestClient(restarted, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/api/v1/bot/storage").json()["directory"] == str(tmp_path / "picked")
        assert client.get("/api/v1/bot/status").json()["state"] == "STOPPED"
    local = service(tmp_path / "picker-data")

    class Picker:
        async def pick(self):
            return None

    isolated = FastAPI()
    isolated.include_router(storage_router(local, Picker()))
    with TestClient(isolated) as client:
        assert client.post("/api/v1/bot/storage/browse").json() == {
            "directory": None,
            "cancelled": True,
        }
    assert local.storage.config()["directory"] == ""


def test_permission_check_maps_os_error_and_does_not_select_fallback(tmp_path, monkeypatch):
    root = tmp_path / "readonly"
    root.mkdir()

    def denied(*args, **kwargs):
        raise PermissionError()

    monkeypatch.setattr(local_storage, "ManagedTemporary", denied)
    with pytest.raises(LocalStorageError, match="permission_denied"):
        inspect_destination(
            root, expected_serial=None, limit=1024**3, minimum_free=0, write_probe=True
        )
    assert not list((root / "originals").iterdir())


def test_storage_panel_controls_use_only_storage_api():
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for storage DOM tests")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            node,
            str(root / "tests/unit/ui_storage.cjs"),
            str(root / "src/volleycuts/web/static/storage.js"),
            str(root / "src/volleycuts/web/static/bot.html"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr


def test_enqueue_and_reconfiguration_cannot_race_to_redirect_a_job(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from volleycuts.storage.render_jobs import RenderJobError

    local = service(tmp_path)
    old, new = tmp_path / "old", tmp_path / "new"
    save(local, old)
    snapshot = {
        **local.storage.config(),
        "verified_serial": local.storage.config()["volume_serial"],
    }
    barrier = Barrier(2)

    def submit():
        barrier.wait()
        try:
            return local.jobs.enqueue(
                request_key="race",
                mode="EVENT",
                window=window(),
                reservation_token="lease",
                state="RESERVED",
                destination=snapshot,
            )
        except RenderJobError as error:
            return str(error)

    def configure():
        barrier.wait()
        try:
            local.storage.save(str(new), 1024**3, 0, snapshot["volume_serial"])
            return "saved"
        except LocalStorageError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(submit), pool.submit(configure)
        job, change = a.result(), b.result()
    if isinstance(job, dict):
        assert Path(job["storage_root"]) == old and change == "local_storage_busy"
    else:
        assert job == "local_storage_changed" and change == "saved" and not local.jobs.list()


def test_folder_picker_timeout_is_bounded_and_closes_its_process_tree(monkeypatch):
    from volleycuts.web import folder_picker

    closed = []

    class Tree:
        async def close(self):
            closed.append(True)

    async def timeout(tree, args, **kwargs):
        assert args[-1] == "volleycuts.web.folder_picker"
        assert kwargs == {"maximum": 8192, "timeout": 120}
        raise TimeoutError()

    monkeypatch.setattr(folder_picker, "ProcessTree", Tree)
    monkeypatch.setattr(folder_picker, "command", timeout)
    with pytest.raises(LocalStorageError, match="folder_picker_unavailable"):
        asyncio.run(folder_picker.FolderPicker().pick())
    assert closed == [True]


@pytest.mark.parametrize("cancelled", [True, False])
def test_native_picker_unicode_protocol_and_com_cleanup(monkeypatch, capsys, tmp_path, cancelled):
    import ctypes
    from volleycuts.web.folder_picker import main

    freed = []
    uninitialized = []

    class Function:
        def __init__(self, call):
            self.call = call

        def __call__(self, *args):
            return self.call(*args)

    def choose(pointer):
        info = pointer._obj
        assert info.pszDisplayName is not None and info.ulFlags & 1
        info.lpfn(0, 1, 0, 0)
        return None if cancelled else 1

    def selected(pidl, buffer):
        buffer.value = str(tmp_path / "Clipes-ação")
        return True

    calls = {
        "CoInitializeEx": Function(lambda *args: 0),
        "CoTaskMemFree": Function(lambda value: freed.append(value)),
        "CoUninitialize": Function(lambda: uninitialized.append(True)),
        "SHBrowseForFolderW": Function(choose),
        "SHGetPathFromIDListW": Function(selected),
        "SetWindowTextW": Function(lambda *args: 1),
        "SendMessageW": Function(lambda *args: 0),
    }
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: SimpleNamespace(**calls))
    main()
    import json

    assert json.loads(capsys.readouterr().out)["directory"] == (
        None if cancelled else str(tmp_path / "Clipes-ação")
    )
    assert uninitialized == [True] and freed == ([] if cancelled else [1])


def test_unavailable_destination_fails_before_reserving_media_and_never_falls_back(
    tmp_path, monkeypatch
):
    local = service(tmp_path)
    save(local, tmp_path / "chosen")
    reserved = []
    local.capture = SimpleNamespace(
        store=SimpleNamespace(
            config=lambda: {}, reserve_window=lambda **kwargs: reserved.append(True)
        )
    )

    def unavailable(*args, **kwargs):
        raise LocalStorageError("local_storage_unavailable")

    monkeypatch.setattr("volleycuts.capture.rendering.inspect_destination", unavailable)
    from volleycuts.capture.rendering import RenderError

    with pytest.raises(RenderError, match="local_storage_unavailable"):
        asyncio.run(local._enqueue("unavailable", "EVENT", window(), partial=True))
    assert not local.jobs.list() and not reserved and not local.root.exists()
