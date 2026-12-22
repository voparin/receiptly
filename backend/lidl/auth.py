import base64
import hashlib
import os
import re
import secrets
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values, set_key

_ACCOUNTS_BASE = "https://accounts.lidl.com"
_AUTH_URL = "https://accounts.lidl.com/connect/authorize"
_CLIENT_ID = "LidlPlusNativeClient"
_REDIRECT_URI = "com.lidlplus.app://callback"
_SCOPE = "openid profile offline_access lpprofile lpapis"

# Headers that mimic the iOS app
_APP_HEADERS = {
    "App-Version": "24.14.0",
    "Operating-System": "iOS",
    "App-Identifier": "com.lidl.eci.lidl.plus",
    "Accept-Language": "en",
}


_OVERRIDES = ("LIDL_ACCOUNTS_BASE", "LIDL_TICKETS_BASE")


def fake_mode() -> bool:
    """True when the client is pointed at a local fake server (lidl.fake_lidl).

    Validates the whole configuration, so fake mode can never involve real
    credentials or real data:
      - every override must point at localhost,
      - both overrides must be set together (no half-real, half-fake setup),
      - LIDL_ENV_FILE must name a throwaway env file, never the default .env, so
        real tokens are neither sent to the fake server nor overwritten by it.
    """
    from urllib.parse import urlparse
    set_vars = [v for v in _OVERRIDES if os.getenv(v, "").strip()]
    if not set_vars:
        return False
    for var in set_vars:
        value = os.environ[var].strip()
        if urlparse(value).hostname not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError(f"{var} may only point to localhost (fake server), got {value!r}")
    if len(set_vars) != len(_OVERRIDES):
        raise RuntimeError("Fake mode needs both LIDL_ACCOUNTS_BASE and LIDL_TICKETS_BASE set "
                           "(or neither), so requests never mix real and fake endpoints.")
    env_file = os.getenv("LIDL_ENV_FILE", "").strip()
    if not env_file:
        raise RuntimeError("Fake mode needs LIDL_ENV_FILE pointing to a throwaway env file (not .env), "
                           "so real tokens are never sent to the fake server or overwritten.")
    target = _env_path()  # exactly the file tokens will be read from and written to
    for real_env in (Path(".env"), Path(__file__).resolve().parents[1] / ".env"):
        if target.exists() and real_env.exists() and os.path.samefile(target, real_env):
            raise RuntimeError(f"Fake mode refuses LIDL_ENV_FILE={env_file}: that is the real .env.")
    # Content check — catches copies, hard links and symlinks of the real file wherever they
    # live: in fake mode every stored token must be a fake one ("fake-…", as the fake server issues).
    values = dotenv_values(target) if target.exists() else {}
    for key in ("LIDL_REFRESH_TOKEN", "LIDL_ACCESS_TOKEN"):
        value = (values.get(key) or "").strip()
        if value and not value.startswith("fake-"):
            raise RuntimeError(f"Fake mode refuses LIDL_ENV_FILE={env_file}: it holds a real {key}. "
                               "Use a throwaway file, e.g. containing LIDL_REFRESH_TOKEN=fake-start.")
    return True


def local_override(var: str, default: str) -> str:
    """The fake-server URL from `var` in (validated) fake mode, else `default`."""
    return os.environ[var].strip().rstrip("/") if fake_mode() else default


def _token_url() -> str:
    return local_override("LIDL_ACCOUNTS_BASE", _ACCOUNTS_BASE) + "/connect/token"


def _pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    return verifier, challenge


def _env_path() -> Path:
    """The env file tokens are read from and written to — also the one fake_mode() checks."""
    return Path(os.getenv("LIDL_ENV_FILE", "").strip() or ".env")


def _load_env() -> dict:
    return dotenv_values(_env_path())


def _save_tokens(access_token: str, refresh_token: str, expires_in: int) -> None:
    env = _env_path()
    if not env.exists():
        env.touch()
    set_key(str(env), "LIDL_REFRESH_TOKEN", refresh_token)
    set_key(str(env), "LIDL_ACCESS_TOKEN", access_token)
    set_key(str(env), "LIDL_TOKEN_EXPIRES_AT", str(int(time.time()) + expires_in - 60))


def _exchange_code(code: str, verifier: str) -> dict:
    cred = base64.b64encode(f"{_CLIENT_ID}:secret".encode()).decode()
    resp = httpx.post(
        _token_url(),
        headers={"Authorization": f"Basic {cred}", **_APP_HEADERS},
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": _REDIRECT_URI,
            "code_verifier": verifier,
        },
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def _refresh(refresh_token: str) -> dict:
    cred = base64.b64encode(f"{_CLIENT_ID}:secret".encode()).decode()
    resp = httpx.post(
        _token_url(),
        headers={"Authorization": f"Basic {cred}", **_APP_HEADERS},
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def login_interactive() -> str:
    """Open browser for initial login. Returns access token."""
    if fake_mode():
        raise RuntimeError("lidl login is not available in fake mode: it would send a real "
                           "Lidl login code to the fake server. Unset LIDL_ACCOUNTS_BASE/LIDL_TICKETS_BASE.")
    from playwright.sync_api import sync_playwright

    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(16)
    country = os.getenv("LIDL_COUNTRY", "HU").upper()
    language = os.getenv("LIDL_LANGUAGE", "en")

    from urllib.parse import urlencode
    params = urlencode({
        "client_id": _CLIENT_ID,
        "redirect_uri": _REDIRECT_URI,
        "response_type": "code",
        "scope": _SCOPE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "Country": country,
        "language": f"{language}-{country}",
    })
    auth_url = f"{_AUTH_URL}?{params}"

    code = None

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()

        def on_request(request):
            nonlocal code
            url = request.url
            if url.startswith(_REDIRECT_URI):
                match = re.search(r"[?&]code=([^&]+)", url)
                if match:
                    code = match.group(1)

        page.on("request", on_request)

        # Playwright can't navigate to custom-scheme URLs directly —
        # intercept the redirect by catching the failed navigation instead
        try:
            page.goto(auth_url, wait_until="commit", timeout=5000)
        except Exception:
            pass

        # Poll until we capture the code (user completes login + 2FA)
        for _ in range(300):  # 5 min timeout
            if code:
                break
            page.wait_for_timeout(1000)

        browser.close()

    if not code:
        raise RuntimeError("Login timed out or was cancelled.")

    tokens = _exchange_code(code, verifier)
    _save_tokens(tokens["access_token"], tokens["refresh_token"], tokens.get("expires_in", 3600))
    return tokens["access_token"]


def get_access_token() -> str:
    """Return a valid access token, refreshing if necessary."""
    env = _load_env()
    expires_at = int(env.get("LIDL_TOKEN_EXPIRES_AT", "0") or "0")
    access_token = env.get("LIDL_ACCESS_TOKEN", "")
    refresh_token = env.get("LIDL_REFRESH_TOKEN", "")

    if access_token and time.time() < expires_at:
        return access_token

    if not refresh_token:
        raise RuntimeError("No refresh token — run 'lidl login' first.")

    tokens = _refresh(refresh_token)
    _save_tokens(tokens["access_token"], tokens["refresh_token"], tokens.get("expires_in", 3600))
    return tokens["access_token"]
