"""Google sign-in and the session cookie.

Flow:
  /auth/login     send the browser to Google
  /auth/callback  Google sends it back; we verify, find or create the user, start a session
  /auth/logout    end the session
  /auth/me        who am I (also the template for every signed-in route: Depends(current_user_id))

The session is a cookie signed with SESSION_SECRET (Starlette's SessionMiddleware).
It holds only the user id. It is signed, so it can't be altered, but not encrypted,
so nothing secret goes in it.
"""

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated
from uuid import UUID

from authlib.integrations.base_client import OAuthError
from authlib.integrations.starlette_client import OAuth, StarletteOAuth2App
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agenx.audit import record_audit
from agenx.config import get_settings
from agenx.db import get_session, user_session
from agenx.users import login_user

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

GOOGLE_ISSUERS = ["https://accounts.google.com", "accounts.google.com"]


@dataclass(frozen=True)
class GoogleIdentity:
    """What Google vouches for after a sign-in."""

    sub: str  # Google's permanent id for the account
    email: str
    email_verified: bool


@lru_cache
def _google() -> StarletteOAuth2App:
    settings = get_settings()
    if settings.google_client_id is None or settings.google_client_secret is None:
        raise HTTPException(503, "Google sign-in is not configured")
    oauth = OAuth()
    # Endpoints are written out, so /auth/login needs no network call to Google.
    oauth.register(
        name="google",
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret.get_secret_value(),
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        access_token_url="https://oauth2.googleapis.com/token",  # noqa: S106 (a URL, not a secret)
        jwks_uri="https://www.googleapis.com/oauth2/v3/certs",
        issuer=GOOGLE_ISSUERS[0],
        client_kwargs={"scope": "openid email"},
    )
    client = oauth.create_client("google")
    assert client is not None  # noqa: S101 (registered one line above)
    return client


async def get_google_identity(request: Request) -> GoogleIdentity:
    """Finish the Google round trip and return the verified identity.

    The only function that talks to Google. Authlib checks the state value, the
    ID token's signature, issuer, audience, expiry and nonce. Tests replace this
    function; see tests/test_auth.py.
    """
    try:
        token = await _google().authorize_access_token(
            request, claims_options={"iss": {"essential": True, "values": GOOGLE_ISSUERS}}
        )
    except OAuthError as exc:
        log.warning("google sign-in failed: %s", exc.error)
        raise HTTPException(400, "Google sign-in failed") from exc
    info = token.get("userinfo")
    # Authlib skips ID-token validation (no userinfo) if the nonce or token is missing.
    # Treat that as a failure, never as "fine".
    if not info or not info.get("sub") or not info.get("email"):
        raise HTTPException(400, "Google sign-in failed")
    return GoogleIdentity(
        sub=info["sub"], email=info["email"], email_verified=bool(info.get("email_verified"))
    )


@router.get("/login")
async def login(request: Request) -> RedirectResponse:
    redirect_uri = f"{get_settings().public_base_url}/auth/callback"
    response: RedirectResponse = await _google().authorize_redirect(request, redirect_uri)
    return response


@router.get("/callback")
async def callback(
    request: Request,
    identity: Annotated[GoogleIdentity, Depends(get_google_identity)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> RedirectResponse:
    if not identity.email_verified:
        raise HTTPException(403, "Your Google email is not verified")
    user_id = await login_user(session, google_sub=identity.sub, email=identity.email)
    if user_id is None:
        raise HTTPException(403, "This account is disabled")
    async with user_session(user_id) as scoped:
        await record_audit(scoped, user_id=user_id, action="login", details={"provider": "google"})
    request.session.clear()  # drop the leftover sign-in state before starting a fresh session
    request.session["user_id"] = str(user_id)
    return RedirectResponse("/auth/me", status_code=303)


@router.post("/logout")
async def logout(request: Request) -> dict[str, bool]:
    request.session.clear()
    return {"ok": True}


async def current_user_id(request: Request) -> UUID:
    """Dependency for every signed-in route: the user id from the session, or 401.

    Also re-checks that the account is still active, so disabling someone takes
    effect immediately instead of when their cookie expires.
    """
    try:
        user_id = UUID(request.session["user_id"])
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(401, "Not signed in") from exc
    async with user_session(user_id) as scoped:
        status = (await scoped.execute(text("SELECT status FROM users"))).scalar_one_or_none()
    if status != "active":
        request.session.clear()
        raise HTTPException(401, "Not signed in")
    return user_id


@router.get("/me")
async def me(user_id: Annotated[UUID, Depends(current_user_id)]) -> dict[str, str]:
    async with user_session(user_id) as scoped:
        email = (await scoped.execute(text("SELECT email FROM users"))).scalar_one()
    return {"id": str(user_id), "email": email}
