"""One sign-in for the owner across Yotei, Kintore, Tabi and the hub.

When you (the owner) log in to any of them, it also sets a signed `suite_sso` cookie. Cookies ignore the
port, so the other apps on the same server see it and sign you in without asking. Mates who log in to
Kintore or Tabi with their own accounts never get this cookie.

The signing key is a small file every app reads (they all run as you on the server):
    ~/.config/suite/sso.key
Deleting it (or "Sign out everywhere") makes every existing cookie useless at once.

Master copy: suite/suite_sso.py in the hub repo. Each app keeps an identical copy in its backend folder.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time

COOKIE = "suite_sso"
DAYS = 365  # same as the apps' own logins: stay signed in on your phone


def _key_path():
    return os.path.expanduser(os.getenv("SUITE_SSO_KEY", "~/.config/suite/sso.key"))


def _key(create=False):
    path = _key_path()
    try:
        with open(path, "rb") as f:
            key = f.read().strip()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    if not create:
        return None
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    key = secrets.token_hex(32).encode()
    try:  # O_EXCL: if two apps race, the second one reads the first one's key
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key)
        return key
    except FileExistsError:
        return _key()


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _sign(key, payload):
    return _b64(hmac.new(key, payload.encode(), hashlib.sha256).digest())


def make():
    """A fresh cookie value for the owner."""
    key = _key(create=True)
    payload = _b64(json.dumps({"u": "owner", "exp": int(time.time()) + DAYS * 86400, "n": secrets.token_hex(6)}).encode())
    return f"{payload}.{_sign(key, payload)}"


def valid(value):
    """True if the cookie was made by one of your apps and hasn't run out."""
    key = _key()
    if not key or not value or value.count(".") != 1:
        return False
    payload, sig = value.split(".")
    if not hmac.compare_digest(sig, _sign(key, payload)):
        return False
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except ValueError:
        return False
    return data.get("u") == "owner" and int(data.get("exp", 0)) > time.time()


def owner_signed_in(request):
    return valid(request.cookies.get(COOKIE, ""))


def set_cookie(resp):
    resp.set_cookie(COOKIE, make(), max_age=DAYS * 86400, path="/", httponly=True, samesite="Lax")
    return resp


def clear_cookie(resp):
    resp.delete_cookie(COOKIE, path="/", samesite="Lax")
    return resp


def sign_out_everywhere():
    """Throw the key away: every app, on every device, asks for the password again."""
    try:
        os.remove(_key_path())
    except OSError:
        pass


def _fingerprint():
    key = _key()
    return hashlib.sha256(key).hexdigest()[:16] if key else None


def stamp(session):
    """Call when the owner signs in (by password or by cookie): ties this login to the current key."""
    _key(create=True)
    session["sso"] = _fingerprint()


def revoked(session):
    """True for an owner login made before "Sign out everywhere"."""
    fp = session.get("sso")
    return bool(fp) and fp != _fingerprint()
