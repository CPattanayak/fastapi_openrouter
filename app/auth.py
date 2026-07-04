"""
Keycloak JWT validation.

Two env vars control the Keycloak URL:
  KEYCLOAK_INTERNAL_URL  - container-to-container  (default: http://keycloak:8080)
                           used to fetch JWKS (server-side validation)
  KEYCLOAK_EXTERNAL_URL  - browser-facing           (default: http://localhost:8080)
                           used in Swagger's Authorize button URLs

Why two? Swagger UI runs in the browser so it needs a URL reachable from
the browser. JWT validation runs inside the FastAPI container so it needs
a URL reachable inside Docker's network.
"""
import os
from functools import lru_cache

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2AuthorizationCodeBearer
from jose import JWTError, jwk, jwt

KEYCLOAK_INTERNAL_URL = os.environ.get("KEYCLOAK_INTERNAL_URL", "http://localhost:8080")
KEYCLOAK_EXTERNAL_URL = os.environ.get("KEYCLOAK_EXTERNAL_URL", "http://localhost:8080")
KEYCLOAK_REALM = os.environ.get("KEYCLOAK_REALM", "agentic")
KEYCLOAK_CLIENT_ID = os.environ.get("KEYCLOAK_CLIENT_ID", "agentic-swagger")

_REALM_BASE_EXT = f"{KEYCLOAK_EXTERNAL_URL}/realms/{KEYCLOAK_REALM}/protocol/openid-connect"
_REALM_BASE_INT = f"{KEYCLOAK_INTERNAL_URL}/realms/{KEYCLOAK_REALM}/protocol/openid-connect"

# OAuth2AuthorizationCodeBearer tells FastAPI/Swagger what URLs to use for the
# "Authorize" button in /docs.  Swagger exchanges the code here and gets a
# Bearer token which it then puts in the Authorization header of every request.
oauth2_scheme = OAuth2AuthorizationCodeBearer(
    authorizationUrl=f"{_REALM_BASE_EXT}/auth",
    tokenUrl=f"{_REALM_BASE_EXT}/token",
    scopes={"openid": "OpenID Connect", "profile": "Profile", "email": "Email"},
)


@lru_cache(maxsize=1)
def _fetch_jwks() -> dict:
    """Fetch Keycloak's public keys once and cache them.
    Cache is invalidated at process restart or by calling _fetch_jwks.cache_clear().
    """
    resp = httpx.get(f"{_REALM_BASE_INT}/certs", timeout=10)
    resp.raise_for_status()
    return resp.json()


def _find_key(token: str, jwks: dict):
    """Match the JWT's kid header to the right key in the JWKS."""
    headers = jwt.get_unverified_headers(token)
    kid = headers.get("kid")
    for key_data in jwks.get("keys", []):
        if key_data.get("kid") == kid:
            return jwk.construct(key_data)
    return None


async def get_current_user(token: str = Depends(oauth2_scheme)) -> dict:
    """
    FastAPI dependency -- validates the Bearer token against Keycloak's JWKS.
    Add to any route:  user = Depends(get_current_user)

    Returns the decoded JWT payload (sub, email, realm_access, etc.).
    Raises HTTP 401 on invalid / expired tokens.
    Raises HTTP 503 if Keycloak is unreachable.
    """
    credentials_exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        jwks = _fetch_jwks()
        key = _find_key(token, jwks)

        if key is None:
            # kid not found -- keys may have rotated, clear cache and retry once
            _fetch_jwks.cache_clear()
            jwks = _fetch_jwks()
            key = _find_key(token, jwks)

        if key is None:
            raise credentials_exc

        payload = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            options={"verify_aud": False},  # tighten in production: set audience=KEYCLOAK_CLIENT_ID
        )
        return payload

    except JWTError:
        raise credentials_exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Keycloak unreachable: {exc}",
        )
