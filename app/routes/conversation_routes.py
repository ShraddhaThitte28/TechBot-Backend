from flask import Blueprint, request, jsonify, current_app
from app import get_db
from app.models.conversation_model import ConversationModel, VALID_CHATBOT_IDS, VALID_CHAT_CATEGORIES
from app.models.message_model import MessageModel
from app.middleware.auth_middleware import token_required

conversation_bp = Blueprint("conversations", __name__)

@conversation_bp.route("", methods=["POST"])
@token_required
def create_conversation():
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({
            "error": "Invalid request body",
            "message": "JSON body is required."
        }), 400

    chatbot_id = data.get("chatbot_id")
    title = data.get("title")
    category = data.get("category", "general")

    if not chatbot_id or not isinstance(chatbot_id, str):
        return jsonify({
            "error": "Missing chatbot_id",
            "message": f"chatbot_id is required. Allowed values: {', '.join(VALID_CHATBOT_IDS)}"
        }), 400

    if not ConversationModel.is_valid_chatbot_id(chatbot_id):
        return jsonify({
            "error": "Invalid chatbot_id",
            "message": f"chatbot_id '{chatbot_id}' is invalid. Allowed values: {', '.join(VALID_CHATBOT_IDS)}"
        }), 400

    if title is not None:
        if not isinstance(title, str):
            return jsonify({
                "error": "Invalid title",
                "message": "title must be a string."
            }), 400
        if len(title.strip()) > 100:
            return jsonify({
                "error": "Title too long",
                "message": "title cannot exceed 100 characters."
            }), 400

    if category is not None:
        if not isinstance(category, str) or not ConversationModel.is_valid_category(category.strip().lower()):
            return jsonify({
                "error": "Invalid category",
                "message": f"category must be one of: {', '.join(VALID_CHAT_CATEGORIES)}"
            }), 400
        category = category.strip().lower()
    else:
        category = "general"

    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    user = request.current_user
    user_id = user["_id"]

    try:
        new_conv = ConversationModel.create_conversation(db, user_id, chatbot_id, title, category=category)
        return jsonify({
            "message": "Conversation created successfully.",
            "conversation": ConversationModel.serialize_conversation(new_conv)
        }), 201
    except Exception as err:
        current_app.logger.exception(f"Conversation creation failed: {err}")
        return jsonify({
            "error": "Conversation creation failed",
            "message": "Could not create conversation. Please try again later."
        }), 500

@conversation_bp.route("", methods=["GET"])
@token_required
def get_conversations():
    chatbot_id = request.args.get("chatbot_id")
    category = request.args.get("category")
    if chatbot_id and not ConversationModel.is_valid_chatbot_id(chatbot_id):
        return jsonify({
            "error": "Invalid chatbot_id filter",
            "message": f"Allowed values: {', '.join(VALID_CHATBOT_IDS)}"
        }), 400

    if category and not ConversationModel.is_valid_category(category.strip().lower()):
        return jsonify({
            "error": "Invalid category filter",
            "message": f"Allowed values: {', '.join(VALID_CHAT_CATEGORIES)}"
        }), 400

    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    user = request.current_user
    user_id = user["_id"]

    try:
        conversations = ConversationModel.get_user_conversations(db, user_id, chatbot_id, category=category)
        serialized = [ConversationModel.serialize_conversation(c) for c in conversations]
        return jsonify({
            "conversations": serialized,
            "count": len(serialized)
        }), 200
    except Exception as err:
        current_app.logger.exception(f"Failed to retrieve conversations: {err}")
        return jsonify({
            "error": "Failed to retrieve conversations",
            "message": "Could not retrieve conversations. Please try again later."
        }), 500

@conversation_bp.route("/<conversation_id>", methods=["GET"])
@token_required
def get_conversation_by_id(conversation_id):
    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    user = request.current_user
    user_id = user["_id"]

    conv = ConversationModel.get_conversation_by_id(db, conversation_id, user_id)
    if not conv:
        return jsonify({
            "error": "Conversation not found",
            "message": "Conversation does not exist or you do not have permission to view it."
        }), 404

    # Fetch associated messages
    messages = MessageModel.get_messages_by_conversation(db, conversation_id, user_id)
    serialized_messages = [MessageModel.serialize_message(m) for m in messages]

    return jsonify({
        "conversation": ConversationModel.serialize_conversation(conv),
        "messages": serialized_messages
    }), 200

@conversation_bp.route("/<conversation_id>/rename", methods=["PATCH"])
@token_required
def rename_conversation(conversation_id):
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({
            "error": "Invalid request body",
            "message": "JSON body is required."
        }), 400

    title = data.get("title")
    if not title or not isinstance(title, str) or not title.strip():
        return jsonify({
            "error": "Missing or empty title",
            "message": "title is required and cannot be blank."
        }), 400

    if len(title.strip()) > 100:
        return jsonify({
            "error": "Title too long",
            "message": "title cannot exceed 100 characters."
        }), 400

    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    user = request.current_user
    user_id = user["_id"]

    try:
        updated_conv = ConversationModel.rename_conversation(db, conversation_id, user_id, title)
        if not updated_conv:
            return jsonify({
                "error": "Conversation not found",
                "message": "Conversation does not exist or you do not have permission to modify it."
            }), 404

        return jsonify({
            "message": "Conversation renamed successfully.",
            "conversation": ConversationModel.serialize_conversation(updated_conv)
        }), 200
    except ValueError as val_err:
        return jsonify({
            "error": "Validation error",
            "message": str(val_err)
        }), 400
    except Exception as err:
        current_app.logger.exception(f"Failed to rename conversation: {err}")
        return jsonify({
            "error": "Failed to rename conversation",
            "message": "Could not rename conversation. Please try again later."
        }), 500

@conversation_bp.route("/<conversation_id>/category", methods=["PATCH"])
@token_required
def update_conversation_category(conversation_id):
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({
            "error": "Invalid request body",
            "message": "JSON body is required."
        }), 400

    category = data.get("category")
    if not category or not isinstance(category, str) or not ConversationModel.is_valid_category(category.strip().lower()):
        return jsonify({
            "error": "Invalid category",
            "message": f"category must be one of: {', '.join(VALID_CHAT_CATEGORIES)}"
        }), 400

    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    user = request.current_user
    user_id = user["_id"]

    try:
        updated_conv = ConversationModel.update_category(db, conversation_id, user_id, category)
        if not updated_conv:
            return jsonify({
                "error": "Conversation not found",
                "message": "Conversation does not exist or you do not have permission to modify it."
            }), 404

        return jsonify({
            "message": "Conversation category updated successfully.",
            "conversation": ConversationModel.serialize_conversation(updated_conv)
        }), 200
    except ValueError as val_err:
        return jsonify({
            "error": "Validation error",
            "message": str(val_err)
        }), 400
    except Exception as err:
        current_app.logger.exception(f"Failed to update conversation category: {err}")
        return jsonify({
            "error": "Failed to update conversation category",
            "message": "Could not update conversation category. Please try again later."
        }), 500


@conversation_bp.route("/<conversation_id>", methods=["DELETE"])
@token_required
def delete_conversation(conversation_id):
    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    user = request.current_user
    user_id = user["_id"]

    try:
        deleted = ConversationModel.delete_conversation(db, conversation_id, user_id)
        if not deleted:
            return jsonify({
                "error": "Conversation not found",
                "message": "Conversation does not exist or you do not have permission to delete it."
            }), 404

        return jsonify({
            "message": "Conversation deleted successfully.",
            "id": conversation_id
        }), 200
    except Exception as err:
        current_app.logger.exception(f"Failed to delete conversation: {err}")
        return jsonify({
            "error": "Failed to delete conversation",
            "message": "Could not delete conversation. Please try again later."
        }), 500
