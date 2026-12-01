import asyncio
import os
import time
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from volleycuts.core.config import load_settings
from volleycuts.storage.credentials import DPAPIStore, StorageError
from volleycuts.twitch.client import TwitchClient
from volleycuts.twitch.session import AuthSession, challenge
from volleycuts.web.app import create_app


class MemoryStore:
    def __init__(self, value=None):
        self.value = value
        self.fail = False

    def load(self):
        if self.fail:
            raise StorageError()
        return self.value

    def save(self, value):
        if self.fail:
            raise StorageError()
        self.value = dict(value)

    def clear(self):
        if self.fail:
            raise StorageError()
        self.value = None


class TwitchFake:
    def __init__(self):
        self.calls = []
        self.invalid_access = False
        self.invalid_refresh = False
        self.unavailable = False
        self.refresh_count = 0
        self.bad_json = False

    def __call__(self, request):
        self.calls.append(request)
        if self.unavailable:
            raise httpx.ConnectError("fake network error", request=request)
        path = request.url.path
        if self.bad_json:
            return httpx.Response(200, text="invalid json")
        if path == "/oauth2/token":
            form = parse_qs(request.content.decode())
            if form.get("grant_type") == ["refresh_token"]:
                self.refresh_count += 1
                if self.invalid_refresh:
                    return httpx.Response(400, json={})
                self.invalid_access = False
                return httpx.Response(
                    200,
                    json={
                        "access_token": "fake-rotated-access",
                        "refresh_token": "fake-rotated-refresh",
                        "expires_in": 3600,
                        "token_type": "bearer",
                    },
                )
            assert form["code_verifier"]
            return httpx.Response(
                200,
                json={
                    "access_token": "fake-access",
                    "refresh_token": "fake-refresh",
                    "expires_in": 3600,
                    "token_type": "bearer",
                },
            )
        if path == "/oauth2/validate":
            if self.invalid_access:
                return httpx.Response(401, json={})
            return httpx.Response(
                200,
                json={
                    "client_id": "client123",
                    "user_id": "42",
                    "login": "player",
                    "scopes": [],
                    "expires_in": 3600,
                },
            )
        if path == "/helix/users":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "42",
                            "display_name": "Player",
                            "profile_image_url": "https://example.invalid/avatar.png",
                        }
                    ]
                },
            )
        if path == "/oauth2/revoke":
            return httpx.Response(200)
        return httpx.Response(500)


def build(tmp_path, store=None, fake=None):
    store = store or MemoryStore()
    fake = fake or TwitchFake()
    client = TwitchClient(httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    session = AuthSession(store, client, "http://localhost:8000/api/v1/twitch/auth/callback")
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    return create_app(settings, session), session, store, fake


def authorize(client):
    r = client.post(
        "/api/v1/twitch/auth/connect",
        json={"client_id": "client123"},
        headers={"Origin": "http://127.0.0.1:8000"},
    )
    assert r.status_code == 200
    query = parse_qs(urlsplit(r.json()["authorization_url"]).query, keep_blank_values=True)
    response = client.get(
        "http://localhost:8000/api/v1/twitch/auth/callback",
        params={"code": "fake-code", "state": query["state"][0]},
        follow_redirects=False,
    )
    return query, response


def test_pkce_rfc_vector():
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_success_replay_and_no_secret_responses(tmp_path):
    app, session, store, fake = build(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        query, callback = authorize(client)
        assert query["scope"] == [""] and query["code_challenge_method"] == ["S256"]
        token_request = next(r for r in fake.calls if r.url.path == "/oauth2/token")
        form = parse_qs(token_request.content.decode())
        assert challenge(form["code_verifier"][0]) == query["code_challenge"][0]
        assert form["redirect_uri"] == ["http://localhost:8000/api/v1/twitch/auth/callback"]
        assert "client_secret" not in form
        assert (
            callback.status_code == 303 and callback.headers["location"] == "http://127.0.0.1:8000/"
        )
        assert callback.headers["referrer-policy"] == "no-referrer"
        status = client.get("/api/v1/twitch/account")
        assert status.json()["account"]["id"] == "42"
        assert "fake-access" not in status.text and "fake-refresh" not in status.text
        again = client.get(
            "/api/v1/twitch/auth/callback",
            params={"code": "fake-code", "state": query["state"][0]},
            follow_redirects=False,
        )
        assert again.status_code == 303
        assert sum(r.url.path == "/oauth2/token" for r in fake.calls) == 1
        assert client.get("/openapi.json").text.find("fake-access") == -1
    assert "fake-access" not in (tmp_path / "logs" / "volleycuts.log").read_text()
    assert store.value["refresh_token"] == "fake-refresh"


def test_wrong_and_expired_state_and_denial(tmp_path):
    app, session, _, fake = build(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        r = client.post(
            "/api/v1/twitch/auth/connect",
            json={"client_id": "client123"},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        state = parse_qs(urlsplit(r.json()["authorization_url"]).query)["state"][0]
        client.get("/api/v1/twitch/auth/callback", params={"state": "wrong", "code": "fake-code"})
        assert not fake.calls
        pending = session.pending
        session.pending = (*pending[:3], time.monotonic() - 1)
        client.get("/api/v1/twitch/auth/callback", params={"state": state, "code": "fake-code"})
        assert not fake.calls and session.state == "disconnected"
        r = client.post(
            "/api/v1/twitch/auth/connect",
            json={"client_id": "client123"},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        state = parse_qs(urlsplit(r.json()["authorization_url"]).query)["state"][0]
        client.get(
            "/api/v1/twitch/auth/callback", params={"state": state, "error": "access_denied"}
        )
        assert session.state == "authorization_denied" and not fake.calls


def test_origin_host_and_content_type_protection(tmp_path):
    app, _, _, _ = build(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        path = "/api/v1/twitch/auth/connect"
        assert client.post(path, json={"client_id": "client123"}).status_code == 403
        assert (
            client.post(
                path, json={"client_id": "client123"}, headers={"Origin": "https://evil.invalid"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                path,
                content="{}",
                headers={"Origin": "http://127.0.0.1:8000", "Content-Type": "text/plain"},
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/twitch/auth/status", headers={"Host": "evil.invalid:8000"}
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/twitch/auth/status", headers={"Origin": "https://evil.invalid"}
            ).status_code
            == 403
        )
        assert (
            client.get("/api/v1/twitch/auth/status", headers={"Host": "localhost:8000"}).status_code
            == 403
        )
        assert client.get("/").headers["content-security-policy"]


def test_restore_and_disconnect(tmp_path):
    initial = {
        "client_id": "client123",
        "access_token": "fake-access",
        "refresh_token": "fake-refresh",
        "expires_at": time.time() + 1000,
    }
    app, session, store, fake = build(tmp_path, MemoryStore(initial))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert session.state == "connected"
        r = client.post(
            "/api/v1/twitch/auth/disconnect", json={}, headers={"Origin": "http://127.0.0.1:8000"}
        )
        assert r.json() == {"revoked": True}
        assert store.value is None and session.state == "disconnected"
        assert fake.calls[-1].url.path == "/oauth2/revoke"


def test_refresh_rotation_and_concurrent_validation(tmp_path):
    initial = {
        "client_id": "client123",
        "access_token": "fake-access",
        "refresh_token": "fake-refresh",
        "expires_at": time.time() - 1,
    }
    fake = TwitchFake()
    fake.invalid_access = True
    app, session, store, fake = build(tmp_path, MemoryStore(initial), fake)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert session.state == "connected" and fake.refresh_count == 1
        assert store.value["refresh_token"] == "fake-rotated-refresh"
        fake.invalid_access = True
        session.credentials["expires_at"] = time.time() - 1
        client.portal.call(lambda: asyncio.gather(session.validate(), session.validate()))
        assert fake.refresh_count == 2


def test_invalid_refresh_and_revoked_token(tmp_path):
    initial = {
        "client_id": "client123",
        "access_token": "fake-access",
        "refresh_token": "fake-refresh",
        "expires_at": time.time() - 1,
    }
    fake = TwitchFake()
    fake.invalid_access = True
    fake.invalid_refresh = True
    app, session, store, fake = build(tmp_path, MemoryStore(initial), fake)
    with TestClient(app, base_url="http://127.0.0.1:8000"):
        assert session.state == "reauthorization_required" and store.value is None
        assert fake.refresh_count == 1


@pytest.mark.parametrize("failure", ["network", "malformed", "storage"])
def test_failure_modes_are_safe(tmp_path, failure):
    initial = {
        "client_id": "client123",
        "access_token": "fake-access",
        "refresh_token": "fake-refresh",
        "expires_at": time.time() + 1000,
    }
    store = MemoryStore(initial)
    fake = TwitchFake()
    if failure == "network":
        fake.unavailable = True
    if failure == "malformed":
        fake.bad_json = True
    if failure == "storage":
        store.fail = True
    app, session, store, fake = build(tmp_path, store, fake)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert session.state == ("storage_error" if failure == "storage" else "unavailable")
        assert "fake-access" not in client.get("/api/v1/twitch/auth/status").text


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_windows_dpapi_roundtrip_never_writes_plaintext(tmp_path):
    store = DPAPIStore(tmp_path)
    store.acquire()
    value = {"access_token": "fake-dpapi-access", "refresh_token": "fake-dpapi-refresh"}
    store.save(value)
    assert b"fake-dpapi-access" not in store.path.read_bytes()
    assert store.load() == value
    store.clear()
    assert store.load() is None
    store.release()


def test_revoked_unexpired_token_clears_session_without_refresh(tmp_path):
    initial = {
        "client_id": "client123",
        "access_token": "fake-access",
        "refresh_token": "fake-refresh",
        "expires_at": time.time() + 3600,
    }
    fake = TwitchFake()
    fake.invalid_access = True
    app, session, store, _ = build(tmp_path, MemoryStore(initial), fake)
    with TestClient(app, base_url="http://127.0.0.1:8000"):
        assert session.state == "reauthorization_required"
        assert store.value is None and fake.refresh_count == 0


def test_refresh_network_uncertainty_never_retries(tmp_path):
    initial = {
        "client_id": "client123",
        "access_token": "fake-access",
        "refresh_token": "fake-refresh",
        "expires_at": time.time() - 1,
    }
    fake = TwitchFake()
    fake.invalid_access = True

    def handler(request):
        if request.url.path == "/oauth2/token":
            fake.refresh_count += 1
            raise httpx.ReadTimeout("fake uncertain", request=request)
        return fake(request)

    store = MemoryStore(initial)
    remote = TwitchClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    session = AuthSession(store, remote, "http://localhost:8000/api/v1/twitch/auth/callback")
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    with TestClient(create_app(settings, session), base_url="http://127.0.0.1:8000") as client:
        assert session.state == "unavailable_reconnect" and store.value is None
        client.portal.call(session.validate)
        assert fake.refresh_count == 1


def test_store_failure_on_callback_does_not_fallback(tmp_path):
    app, session, store, fake = build(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        r = client.post(
            "/api/v1/twitch/auth/connect",
            json={"client_id": "client123"},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        state = parse_qs(urlsplit(r.json()["authorization_url"]).query)["state"][0]
        store.fail = True
        response = client.get(
            "/api/v1/twitch/auth/callback",
            params={"state": state, "code": "fake-code"},
            follow_redirects=False,
        )
        assert response.status_code == 303 and session.state == "storage_error"
        assert session.credentials is None and store.value is None
        assert "fake-access" not in response.text


def test_unexpected_twitch_status_is_temporary(tmp_path):
    initial = {
        "client_id": "client123",
        "access_token": "fake-access",
        "refresh_token": "fake-refresh",
        "expires_at": time.time() + 1000,
    }
    remote = TwitchClient(
        httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    )
    store = MemoryStore(initial)
    session = AuthSession(store, remote, "http://localhost:8000/api/v1/twitch/auth/callback")
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    with TestClient(create_app(settings, session), base_url="http://127.0.0.1:8000"):
        assert session.state == "unavailable" and store.value == initial


def test_malformed_token_response_does_not_create_session(tmp_path):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "access_token": "fake-access",
                "refresh_token": "fake-refresh",
                "expires_in": 100,
                "token_type": [],
            },
        )

    remote = TwitchClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    store = MemoryStore()
    session = AuthSession(store, remote, "http://localhost:8000/api/v1/twitch/auth/callback")
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    with TestClient(create_app(settings, session), base_url="http://127.0.0.1:8000") as client:
        _, response = authorize(client)
        assert response.status_code == 303 and session.state == "unavailable"
        assert store.value is None


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI lock")
def test_store_excludes_second_process_or_instance(tmp_path):
    first, second = DPAPIStore(tmp_path), DPAPIStore(tmp_path)
    first.acquire()
    try:
        with pytest.raises(StorageError):
            second.acquire()
    finally:
        first.release()
    second.acquire()
    second.release()


def test_validation_errors_never_echo_sensitive_input(tmp_path):
    app, _, _, _ = build(tmp_path)
    secret = "fake-input-secret" * 20
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.post(
            "/api/v1/twitch/auth/connect",
            json={"client_id": secret},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        assert response.status_code == 422
        assert secret not in response.text


def test_mismatched_token_identity_is_rejected(tmp_path):
    initial = {
        "client_id": "client123",
        "access_token": "fake-access",
        "refresh_token": "fake-refresh",
        "expires_at": time.time() + 1000,
    }

    def handler(request):
        return httpx.Response(
            200,
            json={
                "client_id": "different",
                "user_id": "42",
                "login": "player",
                "scopes": [],
                "expires_in": 3600,
            },
        )

    remote = TwitchClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    store = MemoryStore(initial)
    session = AuthSession(store, remote, "http://localhost:8000/api/v1/twitch/auth/callback")
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    with TestClient(create_app(settings, session), base_url="http://127.0.0.1:8000"):
        assert session.state == "reauthorization_required" and store.value is None
