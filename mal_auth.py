#!/usr/bin/env python3
"""MyAnimeList OAuth login (standard library only).

  python3 mal_auth.py login    approve access in the browser and save tokens
  python3 mal_auth.py status   check the saved login
  python3 mal_auth.py refresh  force a token refresh

From other code: `from mal_auth import get_access_token`. It refreshes
the token when it is close to expiring.
"""
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
TOKEN_FILE = ROOT / ".tokens.json"
AUTH_URL = "https://myanimelist.net/v1/oauth2/authorize"
TOKEN_URL = "https://myanimelist.net/v1/oauth2/token"
API_URL = "https://api.myanimelist.net/v2"
REFRESH_MARGIN = 24 * 3600  # refresh when less than a day remains


class AuthError(Exception):
    pass


def load_config():
    config = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                config[key.strip()] = value.strip().strip("'\"")
    for key in ("MAL_CLIENT_ID", "MAL_CLIENT_SECRET", "MAL_REDIRECT_URI"):
        if os.environ.get(key):
            config[key] = os.environ[key]
    if not config.get("MAL_CLIENT_ID"):
        raise AuthError(f"MAL_CLIENT_ID is missing from {ENV_FILE}")
    return config


def request_json(url, form=None, token=None):
    data = urllib.parse.urlencode(form).encode() if form else None
    request = urllib.request.Request(url, data=data, headers={"User-Agent": "mal-app/0.1"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        body = error.read().decode(errors="replace")[:500]
        raise AuthError(f"MAL returned HTTP {error.code}: {body}") from error
    except urllib.error.URLError as error:
        raise AuthError(f"Could not reach MAL: {error.reason}") from error


def request_tokens(config, **grant):
    form = {"client_id": config["MAL_CLIENT_ID"], **grant}
    if config.get("MAL_CLIENT_SECRET"):
        form["client_secret"] = config["MAL_CLIENT_SECRET"]
    tokens = request_json(TOKEN_URL, form=form)
    tokens["expires_at"] = int(time.time()) + int(tokens["expires_in"])
    save_tokens(tokens)
    return tokens


def save_tokens(tokens):
    temp = TOKEN_FILE.with_name(TOKEN_FILE.name + ".tmp")
    temp.unlink(missing_ok=True)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(tokens, file)
    os.replace(temp, TOKEN_FILE)


def load_tokens():
    if not TOKEN_FILE.exists():
        raise AuthError("Not logged in. Run: python3 mal_auth.py login")
    return json.loads(TOKEN_FILE.read_text())


def refresh():
    return request_tokens(
        load_config(),
        grant_type="refresh_token",
        refresh_token=load_tokens()["refresh_token"],
    )


def get_access_token():
    tokens = load_tokens()
    if tokens["expires_at"] - time.time() < REFRESH_MARGIN:
        tokens = refresh()
    return tokens["access_token"]


def authorization_url(config, verifier, state):
    params = {
        "response_type": "code",
        "client_id": config["MAL_CLIENT_ID"],
        "state": state,
        # MAL only supports the "plain" method, so challenge == verifier.
        "code_challenge": verifier,
        "code_challenge_method": "plain",
    }
    if config.get("MAL_REDIRECT_URI"):
        params["redirect_uri"] = config["MAL_REDIRECT_URI"]
    return f"{AUTH_URL}?{urllib.parse.urlencode(params)}"


def parse_callback(url, state):
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url.strip()).query)
    if query.get("state") != [state]:
        raise AuthError("That address isn't from this login attempt. Run login again.")
    if "error" in query:
        raise AuthError(f"MAL refused the login: {query['error'][0]}")
    if "code" not in query:
        raise AuthError("That address has no code= in it. Copy the whole address.")
    return query["code"][0]


def login():
    config = load_config()
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(24)
    print("1. Open this link and approve access:\n")
    print(authorization_url(config, verifier, state))
    print("\n2. The browser then goes to your redirect URL. The page may fail to")
    print("   load, which is fine. Copy the full address from the address bar.\n")
    code = parse_callback(input("3. Paste it here: "), state)
    grant = {"grant_type": "authorization_code", "code": code, "code_verifier": verifier}
    if config.get("MAL_REDIRECT_URI"):
        grant["redirect_uri"] = config["MAL_REDIRECT_URI"]
    request_tokens(config, **grant)
    print()
    status()


def status():
    user = request_json(f"{API_URL}/users/@me", token=get_access_token())
    days = (load_tokens()["expires_at"] - time.time()) / 86400
    print(f"Logged in as {user['name']}. Access token expires in {days:.0f} days.")


def main():
    commands = {"login": login, "status": status, "refresh": lambda: (refresh(), status())}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    try:
        commands[sys.argv[1]]()
    except AuthError as error:
        sys.exit(f"Error: {error}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelled.")


if __name__ == "__main__":
    main()
