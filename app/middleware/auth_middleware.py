import functools
import logging
from datetime import datetime, timedelta, timezone
from flask import request, jsonify, current_app
import jwt
from app.models.user_model import UserModel
from app import get_db

logger = logging.getLogger(__name__)

def generate_jwt_token(user_id: str, email: str) -> str:
    secret = current_app.config.get("JWT_SECRET_KEY")
    if not secret:
        logger.error("Authentication failed: JWT_SECRET_KEY is not set.")
        raise ValueError("JWT_SECRET_KEY is not configured.")

    expires_hours = current_app.config.get("JWT_ACCESS_TOKEN_EXPIRES_HOURS", 24)
    algorithm = current_app.config.get("JWT_ALGORITHM", "HS256")

    payload = {
        "sub": str(user_id),
        "email": email,
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(hours=expires_hours)
    }

    return jwt.encode(payload, secret, algorithm=algorithm)

def decode_jwt_token(token: str):
    secret = current_app.config.get("JWT_SECRET_KEY")
    if not secret:
        logger.error("Authentication failed: JWT_SECRET_KEY is not set.")
        raise ValueError("JWT_SECRET_KEY is not configured.")
    algorithm = current_app.config.get("JWT_ALGORITHM", "HS256")
    
    return jwt.decode(token, secret, algorithms=[algorithm])

def token_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get("Authorization")
        if not auth_header:
            return jsonify({
                "error": "Authentication required",
                "message": "Missing Authorization header."
            }), 401

        parts = auth_header.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return jsonify({
                "error": "Invalid token format",
                "message": "Authorization header must be formatted as: Bearer <token>"
            }), 401

        token = parts[1]

        try:
            payload = decode_jwt_token(token)
            user_id = payload.get("sub")
            if not user_id:
                return jsonify({
                    "error": "Invalid token",
                    "message": "Token payload is missing subject identifier."
                }), 401

            db = get_db()
            user = UserModel.find_by_id(db, user_id)
            if not user:
                return jsonify({
                    "error": "User not found",
                    "message": "The account associated with this token no longer exists."
                }), 401

            # Attach authenticated user to request context
            request.current_user = user

        except jwt.ExpiredSignatureError:
            return jsonify({
                "error": "Token expired",
                "message": "Your session has expired. Please log in again."
            }), 401
        except jwt.InvalidTokenError:
            return jsonify({
                "error": "Invalid token",
                "message": "Token verification failed. Please log in again."
            }), 401
        except Exception as err:
            # Log full stack trace server-side without exposing internal details to the client
            logger.exception(f"Unexpected error during authentication: {err}")
            return jsonify({
                "error": "Authentication error",
                "message": "An unexpected error occurred during authentication. Please try again."
            }), 500

        return f(*args, **kwargs)

    return decorated


def admin_required(f):
    """
    Role-based authorization decorator for admin-only endpoints.
    Must be applied after @token_required (or checks request.current_user).
    Normal users are strictly denied with HTTP 403 Forbidden.
    """
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        user = getattr(request, "current_user", None)
        if not user:
            return jsonify({
                "error": "Authentication required",
                "message": "Authentication is required to access this resource."
            }), 401

        role = user.get("role", "user")
        if role != "admin":
            return jsonify({
                "error": "forbidden",
                "message": "Administrator privileges are required to access this resource."
            }), 403

        return f(*args, **kwargs)

    return decorated
