import pytest

import app as web_app
import envfile
from test_web_security import ORIGIN, REMOTE, TOKEN, _ack, _cookie


@pytest.fixture
def app(tmp_path):
    application = web_app.create_app(
        env_file=str(tmp_path / ".env"), data_root=str(tmp_path / "data"))
    application.config["TESTING"] = True
    return application


@pytest.fixture
def env_path(tmp_path):
    return str(tmp_path / ".env")


@pytest.fixture
def client(app):
    return app.test_client()


def _login(client, token=TOKEN):
    return client.post("/settings/login", data={"admin_token": token},
                       headers=ORIGIN, environ_overrides=REMOTE)


def _snapshot(root):
    if not root.exists():
        return {}
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file() and path.name != ".write.lock"}


def test_host_rejection_precedes_token_parsing_and_configuration(client, env_path, monkeypatch):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    writes = []
    monkeypatch.setattr(envfile, "write_env", lambda *args: writes.append(args))
    monkeypatch.setattr("flask.Request.get_json",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            AssertionError("恶意 Host 不得解析 JSON 口令")))
    response = client.post("/settings/login", json={"admin_token": TOKEN},
                           headers={"Host": "evil.example", **ORIGIN},
                           environ_overrides=REMOTE)
    assert response.status_code == 403
    assert writes == []
    assert "admin_session" not in response.headers.get("Set-Cookie", "")
    with open(env_path, "rb") as handle:
        assert handle.read() == b"WEB_ADMIN_TOKEN=" + TOKEN.encode() + b"\n"


@pytest.mark.parametrize("headers,expected", [
    ({"Origin": "https://evil.example", "Referer": "http://localhost/settings"}, 403),
    ({"Origin": "http://localhost", "Referer": "https://evil.example"}, 302),
    ({"Origin": "null", "Sec-Fetch-Site": "same-origin"}, 302),
    ({"Origin": "null", "Sec-Fetch-Site": "same-site"}, 403),
    ({"Origin": "null"}, 403),
    ({"Origin": "http://localhost", "Sec-Fetch-Site": "cross-site"}, 403),
    ({"Origin": "http://user:secret@localhost"}, 403),
])
def test_origin_referer_and_fetch_metadata_matrix(client, headers, expected):
    assert client.post("/welcome", headers=headers).status_code == expected


def test_origin_and_host_must_match_scheme_host_and_port(client):
    assert client.post("/welcome", headers={"Host": "localhost:8600"}).status_code == 403
    response = client.post("/welcome", headers={
        "Host": "localhost:8600", "Origin": "http://localhost:8600"})
    assert response.status_code == 302


@pytest.mark.parametrize("path", [
    "/welcome", "/license", "/guide/", "/kb-guide/", "/kb-authoring.md",
    "/static/css/base.css",
])
def test_public_documents_only_waive_welcome_and_admin(client, path):
    response = client.get(path, environ_overrides=REMOTE)
    assert response.status_code == 200, path
    assert "admin_session" not in response.headers.get("Set-Cookie", "")


def test_public_documents_still_check_host(client):
    response = client.get("/license", headers={"Host": "evil.example"})
    assert response.status_code == 403


def test_login_is_welcome_exempt_but_logout_requires_welcome(client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    response = _login(client)
    assert response.status_code == 302
    assert _cookie(response, "admin_session")["httponly"]
    client.delete_cookie("boot_ack")
    response = client.post("/settings/logout", headers=ORIGIN,
                           environ_overrides=REMOTE)
    assert response.status_code == 302
    assert response.headers["Location"] == "/welcome"
    _ack(client)
    response = client.post("/settings/logout", headers=ORIGIN,
                           environ_overrides=REMOTE)
    assert response.status_code == 302
    assert response.headers["Location"] == "/settings?logged_out=1#access-head"


@pytest.mark.parametrize("mode", ["none", "admin", "boot", "both"])
def test_boot_admin_and_welcome_are_independent(app, mode):
    client = app.test_client()
    if mode in ("admin", "both"):
        _login(client)
    if mode in ("boot", "both"):
        _ack(client)
    if mode == "admin":
        client.delete_cookie("boot_ack")
    response = client.get("/settings", environ_overrides=REMOTE)
    if mode in ("boot", "both"):
        assert response.status_code == 200
        assert "只读" in response.get_data(as_text=True)
    else:
        assert response.status_code == 302
        assert response.headers["Location"] == "/welcome"


def test_remote_login_does_not_replace_welcome_for_private_records(client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    response = _login(client)
    assert response.status_code == 302
    assert _cookie(response, "admin_session").value
    response = client.get("/", environ_overrides=REMOTE)
    assert response.status_code == 302
    assert response.headers["Location"] == "/welcome"
    _ack(client)
    assert client.get("/", environ_overrides=REMOTE).status_code == 200


def test_missing_origin_with_only_password_is_rejected_without_mutation(client, env_path):
    original = b"WEB_ADMIN_TOKEN=" + TOKEN.encode() + b"\nVISION_MODEL=before\n"
    with open(env_path, "wb") as handle:
        handle.write(original)
    response = client.post("/settings", data={
        "admin_token": TOKEN, "VISION_MODEL": "after",
    }, environ_overrides=REMOTE)
    assert response.status_code == 403
    with open(env_path, "rb") as handle:
        assert handle.read() == original
    assert "admin_session" not in response.headers.get("Set-Cookie", "")


def test_missing_origin_with_boot_ack_is_compatible_without_session_issue(client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _ack(client)
    response = client.post("/settings", data={
        "admin_token": TOKEN, "VISION_MODEL": "after",
    }, environ_overrides=REMOTE)
    assert response.status_code == 302
    assert envfile.read_env(env_path)["VISION_MODEL"] == "after"
    assert "admin_session" not in response.headers.get("Set-Cookie", "")


def test_welcome_ack_never_accepts_missing_origin_even_with_cookies(client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _login(client)
    _ack(client)
    response = client.post("/welcome", environ_overrides=REMOTE)
    assert response.status_code == 403


def test_loopback_short_circuits_session_and_token_checks(app, monkeypatch):
    store = app.extensions["admin_session_store"]
    monkeypatch.setattr(store, "is_valid",
                        lambda token: (_ for _ in ()).throw(
                            AssertionError("回环不得查询管理会话")))
    monkeypatch.setattr("flask.Request.get_json",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            AssertionError("回环不得解析口令")))
    client = app.test_client()
    _ack(client)
    response = client.post("/settings", data={"VISION_MODEL": "local"})
    assert response.status_code == 302


def test_valid_admin_session_short_circuits_password_parsing(app, client, env_path, monkeypatch):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    store = app.extensions["admin_session_store"]
    monkeypatch.setattr(store, "is_valid", lambda token: True)
    monkeypatch.setattr("flask.Request.get_json",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            AssertionError("有效管理会话不得再解析口令")))
    _ack(client)
    response = client.post("/settings", data={"VISION_MODEL": "session"},
                           environ_overrides=REMOTE)
    assert response.status_code == 302
    assert envfile.read_env(env_path)["VISION_MODEL"] == "session"


def test_compatible_password_write_does_not_issue_admin_session(client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _ack(client)
    response = client.post("/settings", data={
        "admin_token": TOKEN, "VISION_MODEL": "compatible",
    }, headers=ORIGIN, environ_overrides=REMOTE)
    assert response.status_code == 302
    assert "admin_session" not in response.headers.get("Set-Cookie", "")
    assert client.get("/", environ_overrides=REMOTE).status_code == 302


def test_wrong_relogin_does_not_rotate_current_or_other_sessions(app, client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    old_token = _cookie(_login(client), "admin_session").value
    other = app.test_client()
    other_token = _cookie(_login(other), "admin_session").value
    response = client.post("/settings/login", data={"admin_token": "wrong"},
                           headers=ORIGIN, environ_overrides=REMOTE)
    assert response.status_code == 403
    assert "admin_session" not in response.headers.get("Set-Cookie", "")
    _ack(client)
    assert client.get("/", environ_overrides=REMOTE).status_code == 200
    _ack(other)
    assert other.get("/", environ_overrides=REMOTE).status_code == 200
    client.set_cookie("admin_session", old_token)
    assert client.get("/", environ_overrides=REMOTE).status_code == 200


def test_expired_or_missing_session_can_logout_after_welcome(app, client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _ack(client)
    response = client.post("/settings/logout", headers=ORIGIN,
                           environ_overrides=REMOTE, follow_redirects=True)
    assert response.status_code == 200
    assert "已退出当前设备管理会话" in response.get_data(as_text=True)
    assert client.get_cookie("admin_session") is None


def test_models_and_test_are_not_settings_write_exemptions(client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _ack(client)
    for path in ("/settings/models", "/settings/test"):
        response = client.post(path, json={}, environ_overrides=REMOTE)
        assert response.status_code == 403
        assert response.get_json()["ok"] is False


def test_forwarded_header_never_elevates_loopback_privilege(client, env_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    _ack(client)
    response = client.get("/settings", headers={"X-Forwarded-For": "127.0.0.1"},
                          environ_overrides=REMOTE)
    assert response.status_code == 200
    assert "只读" in response.get_data(as_text=True)


def test_rejected_requests_preserve_config_records_drafts_and_photos(client, env_path, tmp_path):
    envfile.write_env(env_path, {"WEB_ADMIN_TOKEN": TOKEN})
    root = tmp_path / "data"
    daily = root / "records" / "daily"
    daily.mkdir(parents=True)
    (daily / "2026-06-25_analysis.json").write_text(
        '{"date":"2026-06-25","observations":{}}', encoding="utf-8")
    draft = root / "records" / "daily" / ".draft-2026-06-25.json"
    draft.write_text('{"date":"2026-06-25","parts":{}}', encoding="utf-8")
    photo = root / "records" / "photos" / "2026-06-25" / "舌面.jpg"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"synthetic-photo")
    before = _snapshot(root)
    response = client.post("/wizard/submit", json={"mode": "new", "admin_token": TOKEN},
                           headers={"Host": "evil.example", **ORIGIN},
                           environ_overrides=REMOTE)
    assert response.status_code == 403
    assert _snapshot(root) == before


def test_security_headers_match_for_public_private_redirect_and_rejection(client):
    paths = ("/license", "/settings", "/does-not-exist")
    responses = [client.get(path) for path in paths]
    responses.append(client.get("/license", headers={"Host": "evil.example"}))
    expected = {
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": "frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "same-origin",
        "Vary": "Sec-Fetch-Dest, Sec-Fetch-Mode, Sec-Fetch-Site",
    }
    for response in responses:
        for name, value in expected.items():
            assert response.headers[name] == value
    assert [response.status_code for response in responses] == [200, 302, 302, 403]


def test_request_security_registration_and_late_lan_ip(app, tmp_path, monkeypatch):
    import request_security
    original = request_security.register_request_security
    seen = {}

    def capture(*args, **kwargs):
        predicates = original(*args, **kwargs)
        seen.update(kwargs, predicates=predicates)
        return predicates

    monkeypatch.setattr(request_security, "register_request_security", capture)
    application = web_app.create_app(
        env_file=str(tmp_path / ".env"), data_root=str(tmp_path / "data"))
    application.config["TESTING"] = True
    assert seen["predicates"].__class__.__name__ == "SimpleNamespace"
    assert {name for name in ("is_local", "has_admin_session", "has_valid_admin_token",
                              "admin_allowed")} == set(vars(seen["predicates"]))
    assert [func.__name__ for func in application.before_request_funcs[None]][:2] == [
        "security_guard", "require_boot_ack"]
    application.config["BOUND_HOST"] = "0.0.0.0"
    monkeypatch.setattr(web_app, "_lan_ip", lambda: "192.168.1.8")
    response = application.test_client().get(
        "/settings", headers={"Host": "192.168.1.8"}, environ_overrides=REMOTE)
    assert response.status_code == 302
    assert response.headers["Location"] == "/welcome"
