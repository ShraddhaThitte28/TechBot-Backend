import hashlib
from flask import request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

def rate_limit_key():
    """
    Rate-limit key: a short hash of the bearer token when present (per-user buckets for authenticated
    endpoints such as chat), otherwise the client IP address (login / registration).
    The raw token is never stored or logged.
    """
    auth_header = request.headers.get("Authorization", "")
    parts = auth_header.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return "tok:" + hashlib.sha256(parts[1].encode("utf-8")).hexdigest()[:24]
    return "ip:" + (get_remote_address() or "unknown")

# Initialised in create_app() via limiter.init_app(app). Limits are read from app.config at request time.
limiter = Limiter(key_func=rate_limit_key)

from flask_socketio import SocketIO

# Initialised in create_app() via socketio.init_app(app).
socketio = SocketIO()
