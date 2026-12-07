"""
Meta (Facebook / Instagram) Lead Ads - the parts that talk to Meta.

Two ways of connecting a company exist side by side:
  * "oauth"  (recommended): the super admin enters the platform's Meta app once; every company then clicks
             "Connect with Facebook", picks a Page, and the application subscribes that Page to lead notifications.
             All companies share ONE webhook address (/webhooks/meta); the Page id tells which company a lead is for.
  * "manual": a company uses its own Meta app and pastes App Secret + Page token (the original method).

Nothing in this module logs a token, an app secret or a URL with query parameters.
"""
import logging
import re
import time
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import httpx
import jwt

from app.core.config import settings
from app.core.crypto import decrypt_str, encrypt_str
from app.models.platform_config import PlatformConfig
from app.models.tenant import generate_verify_token

logger = logging.getLogger("app.meta")

_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
GRAPH_HOST = "https://graph.facebook.com"
DIALOG_HOST = "https://www.facebook.com"
META_KEY = "meta"

# What the company administrator is asked to allow when signing in with Facebook.
SCOPES = [
    "pages_show_list",        # list the Pages the person manages
    "pages_read_engagement",  # needed together with the Page token
    "pages_manage_metadata",  # subscribe the Page to lead notifications (webhooks)
    "leads_retrieval",        # read the lead's answers
    "pages_manage_ads",       # required by Meta for lead access
]

STATE_AUDIENCE = "leadcrm-meta-connect"
STATE_TTL_SECONDS = 600
PENDING_TTL_MINUTES = 30
NONCE_COOKIE = "lc_meta_nonce"

_VERSION_RE = re.compile(r"^v\d{2}\.\d$")


class MetaError(Exception):
    """A problem reported by Meta (or while reaching it) with wording that is safe to show to an administrator."""

    def __init__(self, message: str, *, code=None):
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------------ platform settings
async def get_platform_config(create: bool = False) -> Optional[PlatformConfig]:
    cfg = await PlatformConfig.find_one({"key": META_KEY})
    if cfg is None and create:
        cfg = PlatformConfig(
            key=META_KEY,
            meta_verify_token=encrypt_str(generate_verify_token()),
            meta_graph_version=settings.META_GRAPH_API_VERSION,
        )
        await cfg.insert()
    return cfg


def is_ready(cfg: Optional[PlatformConfig]) -> bool:
    return bool(cfg and cfg.meta_app_id and cfg.meta_app_secret)


async def graph_version() -> str:
    cfg = await get_platform_config()
    version = (cfg.meta_graph_version if cfg else None) or settings.META_GRAPH_API_VERSION
    return version if _VERSION_RE.match(version or "") else settings.META_GRAPH_API_VERSION


def valid_graph_version(value: str) -> bool:
    return bool(_VERSION_RE.match(value or ""))


def public_api_base() -> str:
    """Public address of the API (the browser, Meta and the web server all use the same site)."""
    base = (settings.FRONTEND_BASE_URL or "").strip(" /")
    prefix = "/" + (settings.API_V1_STR or "/api/v1").strip(" /")
    return base + prefix


def redirect_uri() -> str:
    return public_api_base() + "/meta/callback"


def webhook_url() -> str:
    return public_api_base() + "/webhooks/meta"


# ------------------------------------------------------------------ signed "state" for the Facebook login
def make_state(tenant_id: str, user_id: str, nonce: str) -> str:
    now = int(time.time())
    claims = {
        "typ": "meta_connect", "tid": tenant_id, "sub": user_id, "nonce": nonce,
        "iat": now, "exp": now + STATE_TTL_SECONDS, "aud": STATE_AUDIENCE, "iss": settings.JWT_ISSUER,
    }
    return jwt.encode(claims, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def read_state(state: str) -> Dict[str, Any]:
    """Raises jwt.InvalidTokenError when the value is forged, expired or meant for something else."""
    claims = jwt.decode(
        state, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM],
        audience=STATE_AUDIENCE, issuer=settings.JWT_ISSUER,
        options={"require": ["exp", "iat", "sub", "tid", "nonce"]},
    )
    if claims.get("typ") != "meta_connect":
        raise jwt.InvalidTokenError("Unexpected token type")
    return claims


def new_nonce() -> str:
    return uuid.uuid4().hex


async def authorize_url(cfg: PlatformConfig, state: str) -> str:
    version = await graph_version()
    config_id = (cfg.meta_login_config_id or "").strip()
    if config_id:
        query = urlencode({
            "client_id": cfg.meta_app_id,
            "redirect_uri": redirect_uri(),
            "state": state,
            "config_id": config_id,
            "response_type": "code",
            "override_default_response_type": "true",
        })
    else:
        query = urlencode({
            "client_id": cfg.meta_app_id,
            "redirect_uri": redirect_uri(),
            "state": state,
            "scope": ",".join(SCOPES),
            "response_type": "code",
            "auth_type": "rerequest",  # asks again for anything the person declined last time
        })
    return f"{DIALOG_HOST}/{version}/dialog/oauth?{query}"


# ------------------------------------------------------------------ Graph API
def _friendly(error: Dict[str, Any]) -> str:
    code = error.get("code")
    message = re.sub(r"\s+", " ", str(error.get("message") or "")).strip()[:200]
    if code == 190:
        return "The Facebook sign-in has expired or was revoked. Please connect again."
    if code in (10, 200, 283, 803):
        return ("Meta refused because this app is not allowed to do that yet (permission or App Review). "
                f"Meta says: {message}" if message else "Meta refused: the app is missing a permission.")
    if code == 4 or code == 17 or code == 32 or code == 613:
        return "Meta is limiting requests right now. Please wait a few minutes and try again."
    return f"Meta says: {message}" if message else f"Meta returned an error (code {code})."


async def _graph(method: str, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    url = f"{GRAPH_HOST}/{await graph_version()}/{path.lstrip('/')}"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.request(method, url, params=params or {})
    except httpx.HTTPError as exc:
        logger.warning("Meta request failed (%s)", type(exc).__name__)  # never the URL: it carries tokens
        raise MetaError("Meta could not be reached. Please try again in a moment.")
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    if resp.status_code >= 400 or body.get("error"):
        error = body.get("error") if isinstance(body.get("error"), dict) else {}
        logger.warning("Meta returned an error (http=%s code=%s subcode=%s)", resp.status_code,
                       error.get("code"), error.get("error_subcode"))
        raise MetaError(_friendly(error), code=error.get("code"))
    return body


def _secret(cfg: PlatformConfig) -> str:
    secret = decrypt_str(cfg.meta_app_secret)
    if not secret:
        raise MetaError("The Meta App Secret could not be read. The platform administrator must enter it again.")
    return secret


async def verify_app_credentials(cfg: PlatformConfig) -> None:
    """Asks Meta for an app token: succeeds only when the App ID and App Secret belong together."""
    body = await _graph("GET", "oauth/access_token", {
        "client_id": cfg.meta_app_id, "client_secret": _secret(cfg), "grant_type": "client_credentials",
    })
    if not body.get("access_token"):
        raise MetaError("Meta did not accept the App ID / App Secret.")


async def exchange_code(cfg: PlatformConfig, code: str) -> str:
    body = await _graph("GET", "oauth/access_token", {
        "client_id": cfg.meta_app_id, "client_secret": _secret(cfg), "redirect_uri": redirect_uri(), "code": code,
    })
    token = body.get("access_token")
    if not token:
        raise MetaError("Meta did not return an access token.")
    return str(token)


async def extend_user_token(cfg: PlatformConfig, user_token: str) -> str:
    """Short-lived login token -> long-lived one (Page tokens made from it do not expire)."""
    try:
        body = await _graph("GET", "oauth/access_token", {
            "grant_type": "fb_exchange_token", "client_id": cfg.meta_app_id, "client_secret": _secret(cfg),
            "fb_exchange_token": user_token,
        })
        return str(body.get("access_token") or user_token)
    except MetaError:
        if (cfg.meta_login_config_id or "").strip():
            # Business Integration System User tokens returned by config_id logins are already long-lived.
            return user_token
        raise


async def login_identity(user_token: str) -> Dict[str, str]:
    """Optional app-scoped identity for account grouping; no token is persisted."""
    try:
        body = await _graph("GET", "me", {"fields": "id,name", "access_token": user_token})
    except MetaError:
        return {}
    identity = str(body.get("id") or "")
    if not identity.isascii() or not identity.isdigit():
        return {}
    return {"account_id": identity[:64], "account_name": str(body.get("name") or "Facebook account")[:150]}


async def list_pages(user_token: str) -> List[Dict[str, str]]:
    """Pages the signed-in person manages, each with its own Page access token."""
    pages: List[Dict[str, str]] = []
    params: Dict[str, Any] = {"fields": "id,name,access_token", "limit": 100, "access_token": user_token}
    for _ in range(5):  # at most 500 pages
        body = await _graph("GET", "me/accounts", params)
        for item in body.get("data") or []:
            if isinstance(item, dict) and str(item.get("id") or "").isdigit() and item.get("access_token"):
                pages.append({"id": str(item["id"]), "name": str(item.get("name") or item["id"])[:150],
                              "token": str(item["access_token"])})
        paging = body.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        if not paging.get("next") or not after:
            break
        params = {**params, "after": after}
    return pages


async def subscribe_page(page_id: str, page_token: str) -> None:
    """Installs the app on the Page so Meta sends 'leadgen' notifications for it."""
    if not page_id.isdigit():
        raise MetaError("Invalid Page id.")
    body = await _graph("POST", f"{page_id}/subscribed_apps", {"subscribed_fields": "leadgen", "access_token": page_token})
    if not body.get("success"):
        raise MetaError("Meta did not confirm the Page subscription.")


async def unsubscribe_page(page_id: str, page_token: str) -> None:
    if not page_id.isdigit():
        return
    await _graph("DELETE", f"{page_id}/subscribed_apps", {"access_token": page_token})


async def check_page_health(page_id: str, page_token: str) -> str:
    """Check access to the connected Page; a successful check does not prove every lead permission."""
    if not page_id.isdigit() or not page_token:
        return "reconnect_required"
    try:
        result = await _graph("GET", page_id, {"fields": "id", "access_token": page_token})
        return "page_access_verified" if str(result.get("id")) == page_id else "unknown"
    except MetaError as exc:
        return "reconnect_required" if exc.code in (190, 10, 200) else "temporary_error"
