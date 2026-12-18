from concurrent.futures import ThreadPoolExecutor
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web"))

from admin_sessions import AdminSessionStore
import envfile
import app as web_app
from test_web_security import (
    ORIGIN, REMOTE, TOKEN, _ack, _cookie, app, client, env_path,
)


def test_session_expires_at_exact_ttl_without_sliding_renewal():
    now = [1000.0]
    store = AdminSessionStore(clock=lambda: now[0])
    token = store.issue()

    now[0] += 86399
    assert store.is_valid(token)
    assert store.is_valid(token)
    now[0] += 1
    assert not store.is_valid(token)
    assert len(store) == 0
    assert not store.is_valid(token)


def test_capacity_evicts_oldest_issued_session():
    ticks = iter(range(1000))
    store = AdminSessionStore(clock=lambda: next(ticks))
    tokens = [store.issue() for _ in range(32)]
    assert len(store) == 32

    newest = store.issue()
    assert len(store) == 32
    assert not store.is_valid(tokens[0])
    assert all(store.is_valid(token) for token in tokens[1:] + [newest])


def test_expired_sessions_are_purged_before_capacity_eviction():
    now = [0.0]
    store = AdminSessionStore(clock=lambda: now[0])
    expired = store.issue()
    now[0] = 86400.0
    active = [store.issue() for _ in range(32)]

    assert len(store) == 32
    assert not store.is_valid(expired)
    assert all(store.is_valid(token) for token in active)


def test_relogin_requires_password_and_rotates_only_current_device(app, client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _ack(client)
    response = client.post("/settings/login", data={"admin_token": TOKEN},
                           headers=ORIGIN, environ_overrides=REMOTE)
    old_token = _cookie(response, "admin_session").value

    other = app.test_client()
    _ack(other)
    response = other.post("/settings/login", data={"admin_token": TOKEN},
                          headers=ORIGIN, environ_overrides=REMOTE)
    other_token = _cookie(response, "admin_session").value

    response = client.post("/settings/login", data={"admin_token": "wrong"},
                           headers=ORIGIN, environ_overrides=REMOTE)
    assert response.status_code == 403
    assert "admin_session" not in response.headers.get("Set-Cookie", "")
    assert client.get("/", environ_overrides=REMOTE).status_code == 200

    response = client.post("/settings/login", data={"admin_token": TOKEN},
                           headers=ORIGIN, environ_overrides=REMOTE)
    new_token = _cookie(response, "admin_session").value
    assert new_token != old_token != other_token
    client.set_cookie("admin_session", old_token)
    assert client.get("/", environ_overrides=REMOTE).status_code == 302
    client.set_cookie("admin_session", new_token)
    assert client.get("/", environ_overrides=REMOTE).status_code == 200
    assert other.get("/", environ_overrides=REMOTE).status_code == 200


def test_login_cookie_lifetime_secure_flag_and_loopback_behavior(app, client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _ack(client)
    response = client.post(
        "/settings/login", data={"admin_token": TOKEN},
        headers={"Origin": "https://localhost"}, environ_overrides=REMOTE,
        base_url="https://localhost")
    cookie = _cookie(response, "admin_session")
    assert cookie["max-age"] == "86400"
    assert cookie["path"] == "/"
    assert cookie["httponly"] and cookie["samesite"] == "Strict"
    assert cookie["secure"]

    local = app.test_client()
    _ack(local)
    response = local.post("/settings/login", data={"admin_token": TOKEN},
                          headers=ORIGIN)
    assert response.status_code == 302
    assert "admin_session" not in response.headers.get("Set-Cookie", "")
    assert local.get("/settings").status_code == 200
    assert 'action="/settings/logout"' not in local.get("/settings").get_data(as_text=True)

    response = client.post(
        "/settings/logout", headers={"Origin": "https://localhost"},
        environ_overrides=REMOTE, base_url="https://localhost")
    deleted = _cookie(response, "admin_session")
    assert deleted["max-age"] == "0" and deleted["path"] == "/"
    assert deleted["httponly"] and deleted["samesite"] == "Strict"
    assert deleted["secure"]


def test_compatible_password_write_does_not_create_session(client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _ack(client)
    response = client.post("/settings", data={
        "admin_token": TOKEN, "VISION_MODEL": "synthetic-compatible-write",
    }, headers=ORIGIN, environ_overrides=REMOTE)
    assert response.status_code == 302
    assert "admin_session" not in response.headers.get("Set-Cookie", "")
    assert client.get("/", environ_overrides=REMOTE).status_code == 302


def test_logout_revokes_only_current_device_and_is_idempotent(app, client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _ack(client)
    assert 'action="/settings/logout"' not in client.get(
        "/settings", environ_overrides=REMOTE).get_data(as_text=True)
    response = client.post("/settings/login", data={"admin_token": TOKEN},
                           headers=ORIGIN, environ_overrides=REMOTE)
    current_token = _cookie(response, "admin_session").value
    assert 'action="/settings/logout"' in client.get(
        "/settings", environ_overrides=REMOTE).get_data(as_text=True)

    other = app.test_client()
    _ack(other)
    response = other.post("/settings/login", data={"admin_token": TOKEN},
                          headers=ORIGIN, environ_overrides=REMOTE)
    other_token = _cookie(response, "admin_session").value
    assert other_token != current_token

    response = client.post("/settings/logout", headers=ORIGIN,
                           environ_overrides=REMOTE)
    assert response.status_code == 302
    assert response.headers["Location"] == "/settings?logged_out=1#access-head"
    deleted = _cookie(response, "admin_session")
    assert deleted.value == ""
    assert deleted["max-age"] == "0"
    assert deleted["path"] == "/"
    assert deleted["httponly"] and deleted["samesite"] == "Strict"
    assert not deleted["secure"]
    assert client.get("/", environ_overrides=REMOTE).status_code == 302
    assert other.get("/", environ_overrides=REMOTE).status_code == 200

    response = client.post("/settings/logout", headers=ORIGIN,
                           environ_overrides=REMOTE, follow_redirects=True)
    assert response.status_code == 200
    assert "已退出当前设备管理会话" in response.get_data(as_text=True)
    assert 'action="/settings/logout"' not in response.get_data(as_text=True)
    response = client.get("/settings/logout", environ_overrides=REMOTE)
    assert response.status_code == 302
    assert response.headers["Location"] == "/settings?welcome=1"
    assert "admin_session" not in response.headers.get("Set-Cookie", "")
    assert other.get("/", environ_overrides=REMOTE).status_code == 200


def test_http_expiry_is_authoritative_and_expired_logout_is_allowed(tmp_path):
    now = [5000.0]
    env = tmp_path / "synthetic.env"
    application = web_app.create_app(
        env_file=str(env), data_root=str(tmp_path / "data"),
        admin_session_clock=lambda: now[0])
    application.config["TESTING"] = True
    client = application.test_client()
    envfile.write_env(str(env), {"WEB_ADMIN_TOKEN": TOKEN, "VISION_MODEL": "before-expiry"})
    _ack(client)
    client.post("/demo")
    photo = tmp_path / "data" / "records" / "photos" / "2026-06-25" / "舌面.jpg"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"synthetic-photo-bytes")
    response = client.post("/settings/login", data={"admin_token": TOKEN},
                           headers=ORIGIN, environ_overrides=REMOTE)
    token = _cookie(response, "admin_session").value

    now[0] += 86399
    for path in ("/", "/record/2026-06-25", "/trends",
                 "/photos/2026-06-25/舌面.jpg", "/settings"):
        assert client.get(path, environ_overrides=REMOTE).status_code == 200, path

    now[0] += 1
    for path in ("/", "/record/2026-06-25", "/trends",
                 "/photos/2026-06-25/舌面.jpg"):
        response = client.get(path, environ_overrides=REMOTE)
        assert response.status_code == 302, path
        assert "/settings" in response.headers["Location"], path
        assert b"synthetic-photo-bytes" not in response.data
    response = client.post("/settings", data={"VISION_MODEL": "after-expiry"},
                           headers=ORIGIN, environ_overrides=REMOTE)
    assert response.status_code == 403
    assert envfile.read_env(str(env))["VISION_MODEL"] == "before-expiry"
    assert len(application.extensions["admin_session_store"]) == 0

    response = client.post("/settings/logout", headers=ORIGIN,
                           environ_overrides=REMOTE, follow_redirects=True)
    assert response.status_code == 200
    assert "已退出当前设备管理会话" in response.get_data(as_text=True)
    assert 'action="/settings/logout"' not in response.get_data(as_text=True)
    assert not application.extensions["admin_session_store"].is_valid(token)

    fresh = application.test_client()
    response = fresh.post("/settings/logout", headers=ORIGIN,
                          environ_overrides=REMOTE)
    assert response.status_code == 302
    assert response.headers["Location"] == "/welcome"
    _ack(fresh)
    response = fresh.post("/settings/logout", headers=ORIGIN,
                          environ_overrides=REMOTE)
    assert response.status_code == 302
    assert response.headers["Location"] == "/settings?logged_out=1#access-head"
    assert _cookie(response, "admin_session")["max-age"] == "0"


def test_concurrent_issue_rotate_revoke_and_expiry_never_exceed_capacity(tmp_path):
    before = {path.relative_to(tmp_path) for path in tmp_path.rglob("*")}
    now = [0.0]
    store = AdminSessionStore(clock=lambda: now[0])
    initial = [store.issue() for _ in range(16)]
    barrier = threading.Barrier(16)

    def worker(index):
        barrier.wait()
        previous = initial[index]
        for iteration in range(12):
            token = store.issue(previous)
            assert len(store) <= 32
            assert store.is_valid(token)
            store.revoke(token)
            store.revoke(token)
            previous = store.issue() if iteration % 3 == 0 else token

    with ThreadPoolExecutor(max_workers=16) as executor:
        list(executor.map(worker, range(16)))
    assert len(store) <= 32

    now[0] = 86400.0
    with ThreadPoolExecutor(max_workers=16) as executor:
        counts = list(executor.map(lambda _: len(store), range(64)))
    assert counts == [0] * 64
    assert len(store) == 0
    assert {path.relative_to(tmp_path) for path in tmp_path.rglob("*")} == before
