"""Web 请求的 Host、来源、welcome 与管理认证固定策略。"""
from __future__ import annotations

import hmac
import ipaddress
from types import SimpleNamespace
from urllib.parse import urlsplit

from flask import jsonify, redirect, request, url_for


def register_request_security(app, *, cfg, boot_token, admin_sessions, lan_ip):
    def _host_name(value):
        try:
            parsed = urlsplit("//" + value.strip())
            parsed.port
        except ValueError:
            return ""
        if parsed.path or parsed.query or parsed.fragment \
                or parsed.username is not None or parsed.password is not None:
            return ""
        return parsed.hostname.rstrip(".") if parsed.hostname else ""

    def is_lan_host(value):
        try:
            return not ipaddress.ip_address(value).is_loopback
        except ValueError:
            return False

    def allowed_hosts():
        hosts = {"127.0.0.1", "localhost", "::1"}
        configured = app.config.get("BOUND_HOST") or cfg("WEB_HOST", "127.0.0.1")
        if configured == "localhost":
            hosts.add("localhost")
        try:
            address = ipaddress.ip_address(configured)
            if not address.is_loopback:
                hosts.add(address.compressed)
        except ValueError:
            pass
        if is_lan_host(configured):
            address = lan_ip()
            if address:
                hosts.add(address)
        return hosts

    def origin_allowed(value):
        try:
            parsed = urlsplit(value)
            parsed.port
        except ValueError:
            return False
        return (parsed.scheme == request.scheme
                and not parsed.username and not parsed.password
                and parsed.netloc.lower().rstrip(".")
                    == request.host.lower().rstrip(".")
                and _host_name(parsed.netloc) in allowed_hosts())

    def is_local() -> bool:
        if request.headers.get("X-Forwarded-For"):
            return False
        try:
            address = ipaddress.ip_address(request.remote_addr)
        except ValueError:
            return False
        mapped = getattr(address, "ipv4_mapped", None)
        return (mapped or address).is_loopback

    def has_session():
        return request.cookies.get("boot_ack") == boot_token or has_admin_session()

    def has_admin_session():
        return admin_sessions.is_valid(request.cookies.get("admin_session"))

    def provided_token():
        payload = request.get_json(silent=True)
        if isinstance(payload, dict):
            return payload.get("admin_token")
        return request.form.get("admin_token")

    def admin_token() -> str:
        return cfg("WEB_ADMIN_TOKEN")

    def has_valid_admin_token():
        token = admin_token()
        provided = provided_token()
        return bool(token and isinstance(provided, str)
                    and hmac.compare_digest(provided, token))

    def admin_allowed() -> bool:
        return is_local() or has_admin_session() or has_valid_admin_token()

    def security_error(message):
        if request.is_json:
            return jsonify({"ok": False, "error": message,
                            "errors": [message]}), 403
        return message, 403

    def _check_host():
        if _host_name(request.host) not in allowed_hosts():
            return security_error("请求被拒绝：主机名不受信任")
        return None

    def _check_write_source():
        denied = _check_host()
        if denied is not None:
            return denied
        if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
            return None
        fetch_site = request.headers.get("Sec-Fetch-Site")
        if fetch_site == "cross-site":
            return security_error("请求被拒绝：跨站操作")
        origin = request.headers.get("Origin") or request.headers.get("Referer")
        # Origin:null 不能直接信任；仅接受浏览器明确标记的 same-origin。
        metadata_same_origin = origin == "null" and fetch_site == "same-origin"
        if origin and not metadata_same_origin and not origin_allowed(origin):
            return security_error("请求被拒绝：来源不受信任")
        if not origin and not metadata_same_origin:
            if request.endpoint == "welcome_ack":
                return security_error("请求被拒绝：缺少同源信息")
            if not has_session():
                return security_error("请求被拒绝：缺少同源信息或有效会话")
        return None

    def _check_remote_private_access():
        settings_endpoints = {"settings", "settings_save", "settings_toggle",
                              "settings_kb_import", "settings_kb_mode", "settings_kb_reset",
                              "settings_logout"}
        if not is_local() and not admin_allowed() \
                and request.endpoint not in settings_endpoints:
            if request.is_json:
                return jsonify({"ok": False, "error": "无权限：需管理口令或有效会话"}), 403
            return redirect(url_for("settings", welcome=1))
        return None

    def _check_boot_ack():
        if request.endpoint in ("welcome", "welcome_ack", "license_text", "settings_login",
                                "guide", "guide_doc", "guide_images", "kb_authoring_download",
                                "static"):
            return None
        if request.cookies.get("boot_ack") != boot_token:
            return redirect("/welcome")
        return _check_remote_private_access()

    @app.before_request
    def security_guard():
        return _check_write_source()

    @app.before_request
    def require_boot_ack():
        return _check_boot_ack()

    @app.after_request
    def security_headers(resp):
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        # Chrome 在 no-referrer 下会把局域网原生表单 POST 的 Origin 序列化为 null；
        # same-origin 保留同源表单校验信息，同时禁止跨站请求携带 Referer。
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Vary"] = "Sec-Fetch-Dest, Sec-Fetch-Mode, Sec-Fetch-Site"
        return resp

    return SimpleNamespace(
        is_local=is_local,
        has_admin_session=has_admin_session,
        has_valid_admin_token=has_valid_admin_token,
        admin_allowed=admin_allowed,
    )
