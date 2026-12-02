from flask import Blueprint, request, jsonify, current_app
from app import get_db
from app.models.user_model import UserModel
from app.middleware.auth_middleware import token_required

preferences_bp = Blueprint("preferences", __name__)


@preferences_bp.route("", methods=["GET"])
@token_required
def get_preferences():
    user = request.current_user
    prefs = UserModel.get_normalized_preferences(user)
    return jsonify({"preferences": prefs}), 200


@preferences_bp.route("", methods=["PATCH"])
@token_required
def update_preferences():
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({
            "error": "Invalid request body",
            "message": "JSON body is required.",
        }), 400

    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available.",
        }), 503

    user = request.current_user
    try:
        updated = UserModel.update_preferences(db, user["_id"], data)
        if updated is None:
            return jsonify({
                "error": "User not found",
                "message": "User account not found.",
            }), 404
        return jsonify({
            "message": "Preferences updated successfully.",
            "preferences": updated,
        }), 200
    except ValueError as val_err:
        return jsonify({
            "error": "Validation error",
            "message": str(val_err),
        }), 400
    except Exception as err:
        current_app.logger.exception(f"Failed to update preferences: {err}")
        return jsonify({
            "error": "Failed to update preferences",
            "message": "Could not update preferences. Please try again later.",
        }), 500
