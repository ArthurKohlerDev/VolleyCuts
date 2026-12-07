import hashlib
from io import BytesIO

import pytest

from scripts import install_vision_data as installer


def test_model_installer_verifies_hash_and_preserves_existing_model(tmp_path, monkeypatch):
    data = b"exclusively-synthetic-model-fixture"
    monkeypatch.setattr(installer, "SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(installer.urllib.request, "urlopen", lambda *a, **k: BytesIO(data))
    installer.install(tmp_path)
    target = tmp_path / "eng.traineddata"
    assert target.read_bytes() == data
    installer.install(tmp_path)
    assert list(tmp_path.iterdir()) == [target]
    target.write_bytes(b"existing-user-model")
    with pytest.raises(RuntimeError, match="Existing OCR model"):
        installer.install(tmp_path)
    assert target.read_bytes() == b"existing-user-model"


def test_invalid_download_is_not_published_and_temporary_is_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(
        installer.urllib.request, "urlopen", lambda *a, **k: BytesIO(b"invalid-model")
    )
    with pytest.raises(RuntimeError, match="hash mismatch"):
        installer.install(tmp_path)
    assert list(tmp_path.iterdir()) == []
