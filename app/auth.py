"""Usuarios (contraseñas PBKDF2), sesiones firmadas y enlaces públicos con token."""
import hashlib
import hmac
import os
import re
import secrets
import threading
import time

from . import store

def _secret():
    """Clave para firmar sesiones: APP_SECRET o, si no está, una aleatoria persistida en data/.secret."""
    s = os.environ.get("APP_SECRET")
    if s:
        return s
    p = store.DATA / ".secret"
    if p.exists():
        return p.read_text().strip()
    store.DATA.mkdir(parents=True, exist_ok=True)
    s = secrets.token_hex(32)
    p.write_text(s)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return s


SECRET = _secret()
USERS = store.DATA / "users.json"
SHARES = store.DATA / "shares.json"
_lock = threading.RLock()
USER_RE = re.compile(r"^[a-zA-Z0-9._-]{3,40}$")
SESSION_DAYS = 30


# ------------------------------------------------------------------ usuarios
def _hash(pw: str, salt: str = None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()
    return f"pbkdf2${salt}${h}"


def _check(pw: str, stored: str) -> bool:
    try:
        _, salt, _h = stored.split("$")
        return hmac.compare_digest(_hash(pw, salt), stored)
    except Exception:
        return False


def users():
    return store.read_json(USERS, {}) or {}


def public_user(u, d):
    return {"username": u, "name": d.get("name") or u, "role": d.get("role", "user"), "email": d.get("email", ""),
            "created": d.get("created"), "last_login": d.get("last_login")}


def ensure_admin():
    """Si no hay usuarios, crea 'admin' con la clave APP_PASSWORD (o una aleatoria que se imprime)."""
    with _lock:
        if users():
            return
        pw = os.environ.get("APP_PASSWORD") or secrets.token_urlsafe(9)
        create_user("admin", pw, name="Administrador", role="admin")
        print(f"[auth] usuario admin creado (clave: {'APP_PASSWORD' if os.environ.get('APP_PASSWORD') else pw})")


def create_user(username, password, name="", role="user", email=""):
    if not USER_RE.match(username or ""):
        raise ValueError("Usuario inválido: 3-40 caracteres (letras, números, . _ -)")
    if len(password or "") < 6:
        raise ValueError("La contraseña debe tener al menos 6 caracteres")
    if role not in ("admin", "user"):
        raise ValueError("Rol inválido")
    with _lock:
        u = users()
        key = username.lower()
        if key in u:
            raise ValueError("Ese usuario ya existe")
        u[key] = {"name": name or username, "role": role, "email": email, "pw": _hash(password),
                  "created": time.time(), "ver": 1}
        store.write_json(USERS, u)
        return public_user(key, u[key])


def update_user(username, **kw):
    with _lock:
        u = users()
        d = u.get(username)
        if not d:
            raise KeyError("No existe")
        if kw.get("password"):
            if len(kw["password"]) < 6:
                raise ValueError("La contraseña debe tener al menos 6 caracteres")
            d["pw"] = _hash(kw["password"])
            d["ver"] = d.get("ver", 1) + 1  # invalida sesiones anteriores
        for k in ("name", "email"):
            if k in kw and kw[k] is not None:
                d[k] = str(kw[k])[:120]
        if kw.get("role") in ("admin", "user"):
            if d.get("role") == "admin" and kw["role"] != "admin" and \
                    sum(1 for x in u.values() if x.get("role") == "admin") <= 1:
                raise ValueError("Debe quedar al menos un administrador")
            d["role"] = kw["role"]
        store.write_json(USERS, u)
        return public_user(username, d)


def delete_user(username):
    with _lock:
        u = users()
        d = u.get(username)
        if not d:
            raise KeyError("No existe")
        if d.get("role") == "admin" and sum(1 for x in u.values() if x.get("role") == "admin") <= 1:
            raise ValueError("No se puede eliminar al último administrador")
        del u[username]
        store.write_json(USERS, u)


def login(username, password):
    with _lock:
        u = users()
        key = (username or "").lower().strip()
        d = u.get(key)
        if not d or not _check(password or "", d["pw"]):
            return None
        d["last_login"] = time.time()
        store.write_json(USERS, u)
        return key, make_session(key, d)


# ------------------------------------------------------------------ sesiones
def make_session(username, d):
    exp = int(time.time()) + SESSION_DAYS * 86400
    payload = f"{username}|{exp}|{d.get('ver', 1)}"
    sig = hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}|{sig}"


def read_session(token):
    try:
        username, exp, ver, sig = (token or "").split("|")
        payload = f"{username}|{exp}|{ver}"
        if not hmac.compare_digest(sig, hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()):
            return None
        if int(exp) < time.time():
            return None
        d = users().get(username)
        if not d or str(d.get("ver", 1)) != ver:
            return None
        return public_user(username, d)
    except Exception:
        return None


def can_access(user, meta):
    if not user or not meta:
        return False
    return user["role"] == "admin" or meta.get("owner") == user["username"]


# ---------------------------------------------------------- enlaces públicos
def shares():
    return store.read_json(SHARES, {}) or {}


def create_share(mid, by, include_transcript=False, include_audio=True, expires_days=30):
    with _lock:
        sh = shares()
        tok = secrets.token_urlsafe(18)
        now = time.time()
        sh[tok] = {"mid": mid, "by": by, "created": now,
                   "expires": now + expires_days * 86400 if expires_days else None,
                   "transcript": bool(include_transcript), "audio": bool(include_audio), "views": 0}
        store.write_json(SHARES, sh)
        return tok, sh[tok]


def get_share(tok, count=False):
    with _lock:
        sh = shares()
        d = sh.get(tok or "")
        if not d or (d.get("expires") and d["expires"] < time.time()) or not store.exists(d["mid"]):
            return None
        if count:
            d["views"] = d.get("views", 0) + 1
            d["last_view"] = time.time()
            store.write_json(SHARES, sh)
        return d


def shares_for(mid):
    return [{"token": t, **d} for t, d in shares().items() if d["mid"] == mid]


def revoke_share(tok):
    with _lock:
        sh = shares()
        d = sh.pop(tok, None)
        store.write_json(SHARES, sh)
        return d
