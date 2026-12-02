"""H01.1: real no-scope response shape, recovery, permissions, and safe diagnostics."""

import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.integration.test_twitch_auth import MemoryStore, TwitchFake, authorize, build
from volleycuts.twitch.client import TwitchError


def credentials():
    return {
        "client_id": "client123",
        "access_token": "fake-access",
        "refresh_token": "fake-refresh",
        "expires_at": time.time() + 3600,
    }


def validation_transport(fake, transform):
    def handler(request):
        response = fake(request)
        if request.url.path == "/oauth2/validate" and response.status_code == 200:
            payload = response.json()
            transform(payload)
            return httpx.Response(200, json=payload)
        return response

    return handler


def assert_no_secrets(client, tmp_path):
    responses = "".join(
        client.get(path).text
        for path in ("/api/v1/twitch/auth/status", "/api/v1/twitch/account", "/openapi.json")
    )
    logs = (tmp_path / "logs" / "volleycuts.log").read_text()
    for secret in (
        "fake-access",
        "fake-refresh",
        "fake-rotated-access",
        "fake-rotated-refresh",
        "fake-code",
        "fake-provider-secret",
        "fake-network-secret",
        "fake-client-secret",
    ):
        assert secret not in responses + logs
    return logs


@pytest.mark.parametrize("scopes", [None, [], ["clips:edit", "channel:manage:clips"]])
@pytest.mark.parametrize("restore", [False, True], ids=["callback", "restore"])
def test_null_and_valid_scope_lists_preserve_authorized_permissions(tmp_path, scopes, restore):
    fake = TwitchFake()
    transport = validation_transport(fake, lambda body: body.update(scopes=scopes))
    store = MemoryStore(credentials() if restore else None)
    app, session, _, _ = build(tmp_path, store, transport)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        if not restore:
            query, callback = authorize(client)
            assert query["scope"] == [""] and callback.status_code == 303
        assert session.state == "connected"
        account = client.get("/api/v1/twitch/account").json()["account"]
        assert account["scopes"] == ([] if scopes is None else scopes)
        assert store.value["account"]["scopes"] == account["scopes"]
        assert store.value["refresh_token"] == "fake-refresh"
        assert sum(r.url.path == "/oauth2/token" for r in fake.calls) == (0 if restore else 1)
        assert_no_secrets(client, tmp_path)


@pytest.mark.parametrize(
    "scopes",
    [
        "clips:edit",
        "",
        False,
        0,
        {"access_token": "fake-provider-secret"},
        [1],
        [None],
        ["clips:edit", {}],
    ],
)
def test_invalid_scope_types_fail_without_overwriting_existing_credentials(tmp_path, scopes):
    original = credentials()
    transport = validation_transport(TwitchFake(), lambda body: body.update(scopes=scopes))
    app, session, store, _ = build(tmp_path, MemoryStore(original), transport)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert session.state == "unavailable" and session.account is None
        assert store.value == original
        assert "Twitch authentication response format invalid" in assert_no_secrets(
            client, tmp_path
        )


@pytest.mark.parametrize("field", ["scopes", "client_id", "user_id", "login", "expires_in"])
def test_required_validation_fields_cannot_be_missing(tmp_path, field):
    def missing(body):
        body["scopes"] = None
        body.pop(field)

    original = credentials()
    transport = validation_transport(TwitchFake(), missing)
    app, session, store, _ = build(tmp_path, MemoryStore(original), transport)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert session.state == "unavailable" and store.value == original
        assert "Twitch authentication response format invalid" in assert_no_secrets(
            client, tmp_path
        )


@pytest.mark.parametrize("field", ["client_id", "user_id"])
def test_null_scopes_do_not_bypass_identity_checks(tmp_path, field):
    transport = validation_transport(
        TwitchFake(), lambda body: body.update(scopes=None, **{field: "different"})
    )
    app, session, store, _ = build(tmp_path, MemoryStore(credentials()), transport)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert session.state == "reauthorization_required" and store.value is None
        assert "Twitch authentication identity mismatch" in assert_no_secrets(client, tmp_path)


@pytest.mark.parametrize("expires", [0, -1, True, "3600", 1.5, None])
def test_null_scopes_do_not_bypass_positive_integer_expiry(tmp_path, expires):
    original = credentials()
    transport = validation_transport(
        TwitchFake(), lambda body: body.update(scopes=None, expires_in=expires)
    )
    app, session, store, _ = build(tmp_path, MemoryStore(original), transport)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert session.state == "unavailable" and store.value == original
        assert "Twitch authentication response format invalid" in assert_no_secrets(
            client, tmp_path
        )


def test_expired_token_is_refreshed_once_and_null_scopes_grant_no_permissions(tmp_path):
    initial = credentials()
    initial["expires_at"] = time.time() - 30
    fake = TwitchFake()
    fake.invalid_access = True
    transport = validation_transport(fake, lambda body: body.update(scopes=None))
    app, session, store, _ = build(tmp_path, MemoryStore(initial), transport)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert session.state == "connected" and fake.refresh_count == 1
        assert session.account["scopes"] == []
        assert store.value["expires_at"] > time.time()
        assert store.value["refresh_token"] == "fake-rotated-refresh"
        assert_no_secrets(client, tmp_path)


@pytest.mark.parametrize(
    "scopes", [None, [], ["clips:edit"], ["channel:manage:clips"], {"clips:edit": True}, [True]]
)
def test_clip_permission_upgrade_rejects_missing_or_invalid_scopes(tmp_path, scopes):
    current = {"scopes": None}
    fake = TwitchFake()
    transport = validation_transport(fake, lambda body: body.update(scopes=current["scopes"]))
    app, session, store, _ = build(tmp_path, fake=transport)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        authorize(client)
        original = store.value.copy()
        assert session.account["scopes"] == []
        client.portal.call(session.authorize_clips)
        state = session.pending[0]
        current["scopes"] = scopes
        callback = client.get(
            "/api/v1/twitch/auth/callback",
            params={"state": state, "code": "fake-code"},
            follow_redirects=False,
        )
        assert callback.status_code == 303
        assert session.state == "connected" and store.value == original
        assert session.account["scopes"] == [] and session.permission_error
        assert not any(r.url.path == "/helix/clips" for r in fake.calls)
        assert_no_secrets(client, tmp_path)


def test_null_scopes_cannot_create_a_clip(tmp_path):
    fake = TwitchFake()
    transport = validation_transport(fake, lambda body: body.update(scopes=None))
    app, session, _, _ = build(tmp_path, MemoryStore(credentials()), transport)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        now = datetime.now(timezone.utc)
        with pytest.raises(TwitchError) as error:
            client.portal.call(
                lambda: session.create_clip(
                    broadcaster_id="42",
                    duration=30,
                    title="",
                    requested_at=now,
                    deadline=now + timedelta(seconds=30),
                )
            )
        assert error.value.kind == "forbidden"
        assert not any(r.url.path == "/helix/clips" for r in fake.calls)
        assert session.state == "connected" and session.account["scopes"] == []
        assert_no_secrets(client, tmp_path)


@pytest.mark.parametrize(
    "failure,expected",
    [
        ("network", "Twitch authentication communication failure"),
        ("format", "Twitch authentication response format invalid"),
        ("rejected", "Twitch authentication request rejected"),
    ],
)
def test_authentication_diagnostics_are_distinct_and_never_log_provider_data(
    tmp_path, failure, expected
):
    def handler(request):
        if failure == "network":
            raise httpx.ConnectError("fake-network-secret", request=request)
        if failure == "format":
            return httpx.Response(200, text="fake-provider-secret")
        return httpx.Response(403, json={"message": "fake-provider-secret"})

    app, session, _, _ = build(tmp_path, MemoryStore(credentials()), handler)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert session.state == ("forbidden" if failure == "rejected" else "unavailable")
        logs = assert_no_secrets(client, tmp_path)
        assert expected in logs
        if failure == "network":
            assert "Twitch authentication response format invalid" not in logs
        else:
            assert "Twitch authentication communication failure" not in logs


def test_unknown_diagnostic_category_never_reaches_logs_or_http(tmp_path):
    app, session, _, _ = build(tmp_path, MemoryStore(credentials()), TwitchFake())
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        client.portal.call(lambda: session._failure(TwitchError("fake-provider-secret")))
        assert session.state == "unavailable"
        assert "Twitch authentication unexpected failure" in assert_no_secrets(client, tmp_path)
