"""Private sharing must gate reads as well as writes and retain worker authentication."""

import pytest
from test_platform import login


def test_architect_admin_and_product_member_permissions(client, monkeypatch):
    monkeypatch.setenv("AI07_MANAGED_ACCOUNTS", "1")
    admin = login(client)
    assert admin["role"] == "admin"
    assert client.get("/api/projects/ai07/users").status_code == 200
    researcher = client.post(
        "/api/projects/ai07/users",
        json={
            "username": "researcher_member",
            "password": "test-password-123",
            "role": "researcher",
        },
    )
    assert researcher.status_code == 200
    assert client.post("/api/projects", json={"name": "Admin project"}).status_code == 200
    client.post("/api/logout")
    assert (
        client.post(
            "/api/login", json={"username": "researcher_member", "password": "test-password-123"}
        ).status_code
        == 200
    )
    assert client.get("/api/projects/ai07/users").status_code == 403
    assert (
        client.post(
            "/api/projects/ai07/users",
            json={
                "username": "forbidden_member",
                "password": "test-password-123",
                "role": "admin",
            },
        ).status_code
        == 403
    )
    assert client.post("/api/projects", json={"name": "Forbidden project"}).status_code == 403
    assert client.post("/api/settings/label-studio", json={}).status_code == 403


@pytest.mark.parametrize(
    "route",
    [
        "/api/projects",
        "/api/settings",
        "/api/projects/ai07/samples",
        "/api/projects/ai07/events",
        "/docs",
        "/openapi.json",
    ],
)
def test_private_mode_blocks_anonymous_data(client, monkeypatch, route):
    monkeypatch.setenv("AI07_REQUIRE_LOGIN", "1")
    assert client.get("/api/auth").json()["require_login"] is True
    assert client.get(route).status_code == 401
    assert client.get("/api/health").status_code == 200


def test_private_mode_login_logout_and_internal_worker(client, monkeypatch):
    monkeypatch.setenv("AI07_REQUIRE_LOGIN", "1")
    monkeypatch.setenv("AI07_MANAGED_ACCOUNTS", "1")
    login(client)
    assert client.get("/api/projects/ai07/samples").status_code == 200
    assert client.get("/docs").status_code == 200
    client.post("/api/logout")
    assert client.get("/api/projects/ai07/samples").status_code == 401
    assert (
        client.post(
            "/api/register",
            json={"username": "stranger", "password": "test-password-123", "role": "product"},
        ).status_code
        == 403
    )
    assert client.post("/api/internal/claim").status_code == 403
    key = (client.test_root / ".cache/platform/worker.key").read_text()
    assert client.post("/api/internal/claim", headers={"x-worker-key": key}).status_code == 200


def test_private_mode_allows_only_configured_https_origin(client, monkeypatch):
    monkeypatch.setenv("AI07_REQUIRE_LOGIN", "1")
    monkeypatch.setenv("AI07_ALLOWED_ORIGINS", "https://team-demo.trycloudflare.com")
    login(client)
    client.post("/api/logout")
    body = {"username": "manager", "password": "test-only-long-password"}
    assert (
        client.post(
            "/api/login", json=body, headers={"Origin": "https://team-demo.trycloudflare.com"}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/login", json=body, headers={"Origin": "https://stranger.example"}
        ).status_code
        == 403
    )


def test_label_studio_settings_secrets_only_for_admin(client, monkeypatch):
    monkeypatch.setenv("AI07_MANAGED_ACCOUNTS", "1")
    monkeypatch.setenv("AI07_LS_USERNAME", "ai07-service@localhost")
    monkeypatch.setenv("AI07_LS_PASSWORD", "ls-secret-pass-123")
    monkeypatch.setenv("AI07_LABEL_STUDIO_TOKEN", "ls-secret-token-456")
    monkeypatch.setenv("AI07_LABEL_STUDIO_PUBLIC_URL", "http://localhost:8082")
    login(client)
    settings_resp = client.get("/api/settings")
    assert "ls-secret-pass-123" not in settings_resp.text
    assert "ls-secret-token-456" not in settings_resp.text
    admin_settings = settings_resp.json()["label_studio"]
    assert admin_settings["public_url"] == "http://localhost:8082"
    assert admin_settings["service_username"] == "ai07-service@localhost"
    creds_resp = client.get("/api/settings/label-studio/credentials")
    assert creds_resp.status_code == 200
    assert creds_resp.json() == {
        "username": "ai07-service@localhost",
        "password": "ls-secret-pass-123",
        "token": "ls-secret-token-456",
    }
    assert (
        client.post(
            "/api/projects/ai07/users",
            json={"username": "annotator_1", "password": "test-password-123", "role": "reviewer"},
        ).status_code
        == 200
    )
    client.post("/api/logout")
    assert (
        client.post(
            "/api/login", json={"username": "annotator_1", "password": "test-password-123"}
        ).status_code
        == 200
    )
    reviewer_settings = client.get("/api/settings").json()["label_studio"]
    assert reviewer_settings["public_url"] == "http://localhost:8082"
    assert client.get("/api/settings/label-studio/credentials").status_code == 403


def test_label_studio_launch_requires_auth_and_sets_session_cookie(client, monkeypatch):
    from platform_api import app as platform_app

    monkeypatch.setenv("AI07_REQUIRE_LOGIN", "1")
    monkeypatch.setenv("AI07_LABEL_STUDIO_PUBLIC_URL", "http://localhost:8082")
    assert client.get("/api/label-studio/launch", follow_redirects=False).status_code == 401
    login(client)
    monkeypatch.setattr(
        platform_app,
        "label_login_cookies",
        lambda db: {"sessionid": "ls-session-abc", "csrftoken": "ls-csrf-xyz"},
    )
    resp = client.get(
        "/api/label-studio/launch",
        headers={"Host": "127.0.0.1:3000"},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == "http://127.0.0.1:8082/"
    assert resp.cookies.get("sessionid") == "ls-session-abc"
    assert resp.cookies.get("csrftoken") == "ls-csrf-xyz"


def test_private_mode_accepts_same_host_origin_without_allowlist(client, monkeypatch):
    monkeypatch.setenv("AI07_REQUIRE_LOGIN", "1")
    monkeypatch.setenv("AI07_ALLOWED_ORIGINS", "")
    login(client)
    client.post("/api/logout")
    body = {"username": "manager", "password": "test-only-long-password"}
    assert (
        client.post("/api/login", json=body, headers={"Origin": "http://testserver"}).status_code
        == 200
    )
    assert (
        client.post(
            "/api/login", json=body, headers={"Origin": "https://stranger.example"}
        ).status_code
        == 403
    )
