"""Phone link: lets the owner's paired phone reach this Ultron from off the PC.

Ultron only answers requests addressed to this PC (localhost). The Android app
reaches it through Tailscale (`tailscale serve`), so its requests name another
host. Those are refused unless they carry the pairing key from
~/.openjarvis/phone.key in the X-Ultron-Phone header. The key is made on the PC
(Settings > Phone), shown once to type into the phone, and never committed.
Unpairing deletes it, which locks every phone out at once.
"""

from __future__ import annotations

import os
import secrets

from ultron.core.paths import get_config_dir

KEY = get_config_dir() / "phone.key"
HEADER = "x-ultron-phone"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def paired() -> bool:
    return KEY.exists()


def pair() -> str:
    """Make the pairing key if missing (idempotent) and return it."""
    if not KEY.exists():
        KEY.parent.mkdir(parents=True, exist_ok=True)
        KEY.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    return KEY.read_text(encoding="utf-8").strip()


def unpair() -> None:
    KEY.unlink(missing_ok=True)


def verify(token: str | None) -> bool:
    if not token or not KEY.exists():
        return False
    return secrets.compare_digest(
        token.strip(), KEY.read_text(encoding="utf-8").strip()
    )


def host_of(header: str | None) -> str:
    """Host header without its port ("[::1]:8001" -> "[::1]")."""
    host = (header or "").lower()
    return host[: host.find("]") + 1] if host.startswith("[") else host.split(":")[0]


def is_local(headers) -> bool:  # noqa: ANN001  (any mapping with lowercase .get)
    """Addressed to this PC and not relayed. `tailscale serve` may forward with a
    local Host; its X-Forwarded-For / Tailscale-User-Login still mark it remote."""
    return (
        host_of(headers.get("host")) in LOCAL_HOSTS
        and not headers.get("x-forwarded-for")
        and not headers.get("tailscale-user-login")
    )


def _valid_cloud_api_auth(scope, headers, receive, send) -> bool:  # noqa: ANN001
    """Validate the configured server API key for remote browser clients."""
    expected = os.environ.get("OPENJARVIS_API_KEY", "").strip()
    if not expected:
        return False

    if scope["type"] == "http":
        scheme, _, token = headers.get("authorization", "").partition(" ")
        return (
            scheme.lower() == "bearer"
            and bool(token)
            and secrets.compare_digest(token.strip(), expected)
        )

    if scope["type"] == "websocket":
        try:
            from starlette.websockets import WebSocket

            from ultron.server.auth_middleware import authenticate_websocket

            websocket = WebSocket(scope, receive=receive, send=send)
            return authenticate_websocket(websocket, expected)[0]
        except Exception:
            return False
    return False


def guard_middleware(app):  # noqa: ANN001, ANN201
    """Guard remote requests with phone pairing or the configured server API key.

    Phone-management endpoints still require the paired-phone key. Other
    cloud requests require a valid API key; there is no unauthenticated bypass.
    CORS preflights are handled by the outer CORSMiddleware.
    """

    async def guarded(scope, receive, send):  # noqa: ANN001
        if scope["type"] in ("http", "websocket"):
            if scope["type"] == "http" and scope.get("path") == "/health":
                await app(scope, receive, send)
                return
            raw = scope["headers"]
            headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in raw}
            path = scope.get("path", "")
            phone_management = (
                path == "/v1/ultron/phone" or path.startswith("/v1/ultron/phone/")
            )
            paired_phone = verify(headers.get(HEADER))
            cloud_authorized = (
                not phone_management
                and _valid_cloud_api_auth(scope, headers, receive, send)
            )
            if not is_local(headers) and not paired_phone and not cloud_authorized:
                if scope["type"] == "websocket":
                    await receive()
                    await send({"type": "websocket.close", "code": 1008})
                    return
                from starlette.responses import JSONResponse

                await JSONResponse(
                    {
                        "detail": (
                            "Remote access requires a paired phone or valid API key"
                        )
                    },
                    status_code=403,
                )(scope, receive, send)
                return
        await app(scope, receive, send)

    return guarded
