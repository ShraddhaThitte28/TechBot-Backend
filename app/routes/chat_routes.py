import logging
from datetime import datetime, timezone
from bson import ObjectId
from bson.errors import InvalidId
from flask import Blueprint, request, jsonify, current_app
from app import get_db
from app.extensions import limiter
from app.models.conversation_model import ConversationModel, VALID_CHATBOT_IDS
from app.models.message_model import MessageModel
from app.middleware.auth_middleware import token_required
from app.services.ai_service import AIService, AIServiceError

logger = logging.getLogger(__name__)

chat_bp = Blueprint("chat", __name__)

MAX_MESSAGE_LENGTH = 8000

@chat_bp.route("/message", methods=["POST"])
@limiter.limit(lambda: current_app.config.get("RATE_LIMIT_CHAT", "30 per minute"))
@token_required
def send_chat_message():
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({
            "error": "Invalid request body",
            "message": "JSON body is required."
        }), 400

    conversation_id_str = data.get("conversation_id")
    chatbot_id = data.get("chatbot_id")
    message_content = data.get("message")

    # 1. Input validations
    if not conversation_id_str:
        return jsonify({
            "error": "Missing conversation_id",
            "message": "conversation_id is required."
        }), 400

    if not chatbot_id:
        return jsonify({
            "error": "Missing chatbot_id",
            "message": f"chatbot_id is required. Allowed values: {', '.join(VALID_CHATBOT_IDS)}"
        }), 400

    if not ConversationModel.is_valid_chatbot_id(chatbot_id):
        return jsonify({
            "error": "Invalid chatbot_id",
            "message": f"chatbot_id '{chatbot_id}' is invalid. Allowed values: {', '.join(VALID_CHATBOT_IDS)}"
        }), 400

    if not message_content or not isinstance(message_content, str) or not message_content.strip():
        return jsonify({
            "error": "Empty message",
            "message": "Message content cannot be empty."
        }), 400

    user_message_clean = message_content.strip()

    # 2. Reject messages exceeding 8,000 characters
    if len(user_message_clean) > MAX_MESSAGE_LENGTH:
        return jsonify({
            "error": "Message too long",
            "message": f"Message exceeds maximum allowed length of {MAX_MESSAGE_LENGTH} characters."
        }), 400

    # 3. Validate ObjectId format
    try:
        conv_obj_id = ObjectId(conversation_id_str)
    except (InvalidId, TypeError):
        return jsonify({
            "error": "Invalid conversation_id",
            "message": "The provided conversation_id is not a valid identifier."
        }), 400

    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    user = request.current_user
    user_id = user["_id"]

    # 4. Verify conversation exists and strictly belongs to the authenticated user
    conversation = db.conversations.find_one({
        "_id": conv_obj_id,
        "user_id": user_id
    }, {"chatbot_id": 1, "category": 1})

    if not conversation:
        return jsonify({
            "error": "Conversation not found",
            "message": "Conversation does not exist or access is denied."
        }), 404

    # 5. Verify conversation's chatbot_id matches the request's chatbot_id
    if conversation.get("chatbot_id") != chatbot_id:
        return jsonify({
            "error": "Persona mismatch",
            "message": f"This conversation belongs to '{conversation.get('chatbot_id')}', but '{chatbot_id}' was requested."
        }), 400

    # 6. Retrieve latest 20 messages for this conversation and user, arranged chronologically
    # Notice: User's new message is NOT in MongoDB yet, completely preventing duplicate messages
    # Projection fetches only the fields the AI payload needs; the filter/sort/limit is served by the
    # existing (conversation_id, created_at) index.
    recent_cursor = db.messages.find({
        "conversation_id": conv_obj_id,
        "user_id": user_id
    }, {"sender": 1, "content": 1, "created_at": 1}).sort("created_at", -1).limit(20)

    past_messages = list(recent_cursor)[::-1]

    # 7. Call AI Provider
    try:
        ai_reply = AIService.generate_chat_response(
            chatbot_id=chatbot_id,
            past_messages=past_messages,
            current_user_message=user_message_clean,
            category=conversation.get("category", "general")
        )
    except AIServiceError as err:
        return jsonify({
            "error": err.error_code,
            "message": err.message
        }), err.status_code
    except Exception as err:
        logger.exception(f"Unhandled error in chat endpoint: {err}")
        return jsonify({
            "error": "ai_error",
            "message": "An unexpected error occurred while communicating with the AI service."
        }), 502

    # 8. Sequential persistence with compensating rollback
    user_msg_doc = None
    try:
        # Step A: Insert user message
        user_msg_doc = MessageModel.create_message(
            db=db,
            conversation_id=conv_obj_id,
            user_id=user_id,
            sender="user",
            content=user_message_clean
        )
    except Exception as err:
        logger.error(f"Failed to persist user message: {err}")
        return jsonify({
            "error": "database_error",
            "message": "Failed to save your message. Please try again."
        }), 500

    assistant_msg_doc = None
    try:
        # Step B: Insert assistant message
        assistant_msg_doc = MessageModel.create_message(
            db=db,
            conversation_id=conv_obj_id,
            user_id=user_id,
            sender="assistant",
            content=ai_reply
        )
    except Exception as err:
        logger.error(f"Failed to persist assistant message, executing compensating rollback: {err}")
        # COMPENSATING ROLLBACK: delete the inserted user message
        if user_msg_doc and "_id" in user_msg_doc:
            try:
                db.messages.delete_one({"_id": user_msg_doc["_id"], "user_id": user_id})
                logger.info(f"Compensating rollback succeeded for user message {user_msg_doc['_id']}")
            except Exception as rollback_err:
                logger.critical(f"Compensating rollback failed: {rollback_err}")

        return jsonify({
            "error": "database_error",
            "message": "Failed to save assistant response. Conversation state rolled back."
        }), 500

    # Step C: Update conversation's updated_at matching BOTH _id and user_id
    try:
        db.conversations.update_one(
            {"_id": conv_obj_id, "user_id": user_id},
            {"$set": {"updated_at": datetime.now(timezone.utc)}}
        )
    except Exception as err:
        logger.warning(f"Failed to update conversation timestamp: {err}")

    # 9. Return structured successful response
    return jsonify({
        "conversation_id": str(conv_obj_id),
        "chatbot_id": chatbot_id,
        "user_message": MessageModel.serialize_message(user_msg_doc),
        "assistant_message": MessageModel.serialize_message(assistant_msg_doc)
    }), 200


@chat_bp.route("/messages/<message_id>/rating", methods=["PATCH"])
@token_required
def rate_assistant_message(message_id):
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return jsonify({
            "error": "Invalid request body",
            "message": "JSON body is required."
        }), 400

    if "rating" not in data and "feedback" not in data:
        return jsonify({
            "error": "Missing rating or feedback",
            "message": "Provide 'rating' ('up', 'down', or null) and/or 'feedback'."
        }), 400

    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "Database connection is not available."
        }), 503

    user = request.current_user
    try:
        updated_msg = MessageModel.rate_message(
            db=db,
            message_id=message_id,
            user_id=user["_id"],
            rating=data.get("rating"),
            feedback=data.get("feedback"),
        )
        if not updated_msg:
            return jsonify({
                "error": "Message not found",
                "message": "Message does not exist or access is denied."
            }), 404

        return jsonify({
            "message": "Response rating saved successfully.",
            "rated_message": MessageModel.serialize_message(updated_msg)
        }), 200
    except PermissionError as perm_err:
        return jsonify({
            "error": "invalid_target",
            "message": str(perm_err)
        }), 400
    except ValueError as val_err:
        return jsonify({
            "error": "Validation error",
            "message": str(val_err)
        }), 400
    except Exception as err:
        logger.error(f"Failed to rate message: {err}")
        return jsonify({
            "error": "Failed to save rating",
            "message": "Could not save rating. Please try again."
        }), 500
