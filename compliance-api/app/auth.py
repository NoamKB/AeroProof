"""Authentication (decisions R14, docs/api.md).

- Reviewer: POST /auth/login checks the username and password from config and returns a JWT.
  Public endpoints depend on require_reviewer.
- Worker: sends the shared service token. /internal/* endpoints depend on require_service.

Both send `Authorization: Bearer <token>`; each kind is accepted only on its own routes.

Create a password hash for REVIEWER_PASSWORD_HASH:  uv run python -m app.auth hash-password
"""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.config import get_settings
from app.errors import ApiError

JWT_ALGORITHM = "HS256"

# scrypt: a deliberately slow, memory-hard hash, so a stolen hash is expensive to brute-force.
# Parameters from the OWASP password storage guidance (16 MiB, 5 rounds).
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 5


def hash_password(password: str) -> str:
    """Return 'scrypt:<salt hex>:<hash hex>'. No '$' in it, so .env files keep it intact."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return f"scrypt:{salt.hex()}:{digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split(":")
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return hmac.compare_digest(digest, expected)  # constant time: timing reveals nothing


def create_access_token(username: str) -> tuple[str, int]:
    """A signed JWT for the reviewer, and its lifetime in seconds."""
    settings = get_settings()
    lifetime = timedelta(hours=settings.jwt_expire_hours)
    now = datetime.now(UTC)
    claims = {"sub": username, "iat": now, "exp": now + lifetime}
    token = jwt.encode(claims, settings.jwt_secret, algorithm=JWT_ALGORITHM)
    return token, int(lifetime.total_seconds())


# ---------------------------------------------------------------------------------------------
# Dependencies that protect endpoints
# ---------------------------------------------------------------------------------------------

# Reads "Authorization: Bearer <token>". auto_error=False: we answer with our own envelope.
bearer = HTTPBearer(auto_error=False)
BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def not_authenticated() -> ApiError:
    return ApiError(401, "not_authenticated", "Missing or invalid credentials")


def require_reviewer(credentials: BearerCredentials) -> str:
    """Accept only a valid reviewer JWT. Returns the username (for created_by, review actor)."""
    if credentials is None:
        raise not_authenticated()
    try:
        # algorithms is explicit: a token may not choose its own (e.g. "none")
        claims = jwt.decode(
            credentials.credentials,
            get_settings().jwt_secret,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
    except jwt.InvalidTokenError:  # bad signature, expired, malformed, or a service token
        raise not_authenticated() from None
    return claims["sub"]


def require_service(credentials: BearerCredentials) -> None:
    """Accept only the worker's service token."""
    expected = get_settings().service_token
    if credentials is None or not hmac.compare_digest(
        credentials.credentials.encode(), expected.encode()
    ):
        raise not_authenticated()


# ---------------------------------------------------------------------------------------------
# POST /auth/login
# ---------------------------------------------------------------------------------------------

router = APIRouter()


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds


@router.post("/auth/login", response_model=TokenResponse)
def login(body: LoginRequest) -> TokenResponse:
    settings = get_settings()
    # Both checks always run, and the answer is the same for either mistake:
    # the response never reveals whether the username exists.
    username_ok = hmac.compare_digest(body.username.encode(), settings.reviewer_username.encode())
    password_ok = verify_password(body.password, settings.reviewer_password_hash)
    if not (username_ok and password_ok):
        raise ApiError(401, "invalid_credentials", "Invalid username or password")
    token, expires_in = create_access_token(settings.reviewer_username)
    return TokenResponse(access_token=token, expires_in=expires_in)


if __name__ == "__main__":
    import getpass
    import sys

    if sys.argv[1:] != ["hash-password"]:
        sys.exit("usage: python -m app.auth hash-password")
    password = getpass.getpass("Reviewer password: ")
    if password != getpass.getpass("Again: "):
        sys.exit("Passwords do not match")
    print(hash_password(password))
