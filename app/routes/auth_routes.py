from flask import Blueprint, request, jsonify, current_app
from pymongo.errors import DuplicateKeyError
from app import get_db
from app.extensions import limiter
from app.models.user_model import UserModel
from app.middleware.auth_middleware import generate_jwt_token, token_required

auth_bp = Blueprint("auth", __name__)

@auth_bp.route("/register", methods=["POST"])
@limiter.limit(lambda: current_app.config.get("RATE_LIMIT_REGISTER", "10 per minute"))
def register():
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({
            "error": "Invalid request body",
            "message": "JSON body is required."
        }), 400

    name = data.get("name")
    email = data.get("email")
    password = data.get("password")

    validation_errors = UserModel.validate_registration_input(name, email, password)
    if validation_errors:
        return jsonify({
            "error": "Validation failed",
            "messages": validation_errors
        }), 400

    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    # Check for existing email before insertion
    existing_user = UserModel.find_by_email(db, email)
    if existing_user:
        return jsonify({
            "error": "Email already exists",
            "message": "An account with this email address is already registered."
        }), 409

    try:
        new_user = UserModel.create_user(db, name, email, password)
        token = generate_jwt_token(str(new_user["_id"]), new_user["email"])
        
        return jsonify({
            "message": "User registered successfully.",
            "token": token,
            "user": UserModel.serialize_user(new_user)
        }), 201

    except DuplicateKeyError:
        return jsonify({
            "error": "Email already exists",
            "message": "An account with this email address is already registered."
        }), 409
    except Exception as err:
        current_app.logger.exception(f"Registration failed: {err}")
        return jsonify({
            "error": "Registration failed",
            "message": "Registration could not be completed. Please try again later."
        }), 500

@auth_bp.route("/login", methods=["POST"])
@limiter.limit(lambda: current_app.config.get("RATE_LIMIT_LOGIN", "20 per minute"))
def login():
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({
            "error": "Invalid request body",
            "message": "JSON body is required."
        }), 400

    email = data.get("email")
    password = data.get("password")

    if not email or not password or not isinstance(email, str) or not isinstance(password, str):
        return jsonify({
            "error": "Missing credentials",
            "message": "Both email and password must be non-empty strings."
        }), 400

    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    user = UserModel.find_by_email(db, email)
    if not user or not UserModel.verify_password(password, user.get("password_hash", "")):
        return jsonify({
            "error": "Invalid credentials",
            "message": "The email or password you entered is incorrect."
        }), 401

    try:
        token = generate_jwt_token(str(user["_id"]), user["email"])
        return jsonify({
            "message": "Login successful.",
            "token": token,
            "user": UserModel.serialize_user(user)
        }), 200
    except Exception as err:
        current_app.logger.exception(f"Login failed: {err}")
        return jsonify({
            "error": "Login failed",
            "message": "Login could not be completed. Please try again later."
        }), 500

@auth_bp.route("/me", methods=["GET"])
@token_required
def get_current_user():
    user = getattr(request, "current_user", None)
    if not user:
        return jsonify({"error": "User not found"}), 404

    return jsonify({
        "user": UserModel.serialize_user(user)
    }), 200
