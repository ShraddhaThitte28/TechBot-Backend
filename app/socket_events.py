import logging
from datetime import datetime, timezone
from bson import ObjectId
from bson.errors import InvalidId
from flask import request
from flask_socketio import emit, join_room, leave_room, disconnect, ConnectionRefusedError
import jwt

from app import get_db
from app.extensions import socketio
from app.models.user_model import UserModel
from app.models.conversation_model import ConversationModel, VALID_CHATBOT_IDS
from app.middleware.auth_middleware import decode_jwt_token
from app.services.ai_service import AIService, AIServiceError

logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 8000

# Map session / connection state: socket id (sid) -> authenticated user dict
_connected_users = {}


def get_socket_user():
    """Retrieve the authenticated user associated with the current socket request."""
    return _connected_users.get(request.sid)


@socketio.on("connect")
def handle_connect(auth=None):
    """
    Authenticate Socket.IO connection exclusively via the handshake auth payload.
    Query-string tokens and URL parameters are strictly rejected to prevent
    sensitive JWT leakage in server access logs.
    """
    token = None
    if isinstance(auth, dict):
        token = auth.get("token")

    if not token or not isinstance(token, str) or not token.strip():
        logger.warning(f"Socket connection rejected from {request.sid}: missing auth token.")
        raise ConnectionRefusedError({"error": "Authentication required", "message": "Missing authentication token."})

    # Clean bearer prefix
    token_clean = token.strip()
    if token_clean.lower().startswith("bearer "):
        token_clean = token_clean[7:].strip()

    if not token_clean:
        logger.warning(f"Socket connection rejected from {request.sid}: empty token after Bearer prefix.")
        raise ConnectionRefusedError({"error": "Authentication required", "message": "Missing authentication token."})

    try:
        # Decode the cleaned token once
        payload = decode_jwt_token(token_clean)
        user_id = payload.get("sub")
        if not user_id:
            logger.warning(f"Socket connection rejected from {request.sid}: missing subject identifier.")
            raise ConnectionRefusedError({"error": "Invalid token", "message": "Token payload is missing subject identifier."})

        db = get_db()
        user = UserModel.find_by_id(db, user_id)
        if not user:
            logger.warning(f"Socket connection rejected from {request.sid}: user record not found.")
            raise ConnectionRefusedError({"error": "User not found", "message": "The account associated with this token no longer exists."})

        _connected_users[request.sid] = user
        logger.info(f"Socket client {request.sid} authenticated successfully.")
        emit("connected", {
            "status": "authenticated",
            "user": {
                "id": str(user["_id"]),
                "name": user.get("name", ""),
                "email": user.get("email", ""),
            }
        })
    except ConnectionRefusedError:
        # Preserve specific intentional authentication rejection without rewrapping
        raise
    except jwt.ExpiredSignatureError:
        logger.warning(f"Socket connection rejected from {request.sid}: token expired.")
        raise ConnectionRefusedError({"error": "Token expired", "message": "Your session has expired. Please log in again."})
    except jwt.InvalidTokenError:
        logger.warning(f"Socket connection rejected from {request.sid}: invalid token.")
        raise ConnectionRefusedError({"error": "Invalid token", "message": "Token verification failed. Please log in again."})
    except Exception as err:
        logger.exception(f"Unexpected socket auth error from {request.sid}: {err}")
        raise ConnectionRefusedError({"error": "Authentication error", "message": "An error occurred during socket authentication."})


@socketio.on("disconnect")
def handle_disconnect():
    user = _connected_users.pop(request.sid, None)
    if user:
        logger.info(f"Socket client {request.sid} disconnected.")
    else:
        logger.info(f"Unauthenticated socket client {request.sid} disconnected.")


@socketio.on("join_conversation")
def handle_join_conversation(data):
    """
    Join a conversation room after strict ownership verification.
    Returns an acknowledgement dictionary and emits 'conversation_joined' on success,
    or emits 'error' and returns an error dictionary on failure.
    """
    user = get_socket_user()
    if not user:
        err_resp = {"error": "Unauthorized", "message": "Authentication required."}
        emit("error", err_resp)
        disconnect()
        return {"status": "error", **err_resp}

    if not data or not isinstance(data, dict):
        err_resp = {"error": "Invalid request", "message": "JSON object is required."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    conv_id_str = data.get("conversation_id")
    if not conv_id_str:
        err_resp = {"error": "Missing conversation_id", "message": "conversation_id is required."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    try:
        conv_obj_id = ObjectId(conv_id_str)
    except (InvalidId, TypeError):
        err_resp = {"error": "Invalid conversation_id", "message": "Invalid conversation identifier."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    db = get_db()
    if db is None:
        err_resp = {"error": "Database unavailable", "message": "Database connection is not available."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    # Verify conversation exists and strictly belongs to the authenticated user
    conv = db.conversations.find_one({"_id": conv_obj_id, "user_id": user["_id"]}, {"_id": 1})
    if not conv:
        err_resp = {"error": "access_denied", "message": "Conversation does not exist or access is denied."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    room_name = f"conv_{conv_id_str}"
    join_room(room_name)
    logger.info(f"Socket client {request.sid} joined room {room_name}.")
    ack = {"status": "ok", "conversation_id": conv_id_str, "room": room_name}
    emit("conversation_joined", ack)
    return ack


@socketio.on("leave_conversation")
def handle_leave_conversation(data):
    """
    Leave a conversation room with strict prior ownership verification.
    An unauthorized user cannot leave another user's room and never receives a success event.
    """
    user = get_socket_user()
    if not user:
        err_resp = {"error": "Unauthorized", "message": "Authentication required."}
        emit("error", err_resp)
        disconnect()
        return {"status": "error", **err_resp}

    if not data or not isinstance(data, dict):
        err_resp = {"error": "Invalid request", "message": "JSON object is required."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    conv_id_str = data.get("conversation_id")
    if not conv_id_str:
        err_resp = {"error": "Missing conversation_id", "message": "conversation_id is required."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    try:
        conv_obj_id = ObjectId(conv_id_str)
    except (InvalidId, TypeError):
        err_resp = {"error": "Invalid conversation_id", "message": "Invalid conversation identifier."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    db = get_db()
    if db is None:
        err_resp = {"error": "Database unavailable", "message": "Database connection is not available."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    # Verify the conversation belongs to the authenticated user before calling leave_room
    conv = db.conversations.find_one({"_id": conv_obj_id, "user_id": user["_id"]}, {"_id": 1})
    if not conv:
        err_resp = {"error": "access_denied", "message": "Conversation does not exist or access is denied."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    room_name = f"conv_{conv_id_str}"
    leave_room(room_name)
    logger.info(f"Socket client {request.sid} left room {room_name}.")
    ack = {"status": "ok", "conversation_id": conv_id_str}
    emit("conversation_left", ack)
    return ack


@socketio.on("send_message")
def handle_send_message(data):
    """
    Real-time message handler with strict ownership verification,
    AI context assembly, and persistent storage with compensating rollback.
    """
    user = get_socket_user()
    if not user:
        err_resp = {"error": "Unauthorized", "message": "Authentication required."}
        emit("error", err_resp)
        disconnect()
        return {"status": "error", **err_resp}

    if not data or not isinstance(data, dict):
        err_resp = {"error": "Invalid request body", "message": "JSON body is required."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    conversation_id_str = data.get("conversation_id")
    chatbot_id = data.get("chatbot_id")
    message_content = data.get("message")

    # 1. Input validations
    if not conversation_id_str:
        err_resp = {"error": "Missing conversation_id", "message": "conversation_id is required."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    if not chatbot_id:
        err_resp = {"error": "Missing chatbot_id", "message": f"chatbot_id is required. Allowed values: {', '.join(VALID_CHATBOT_IDS)}"}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    if not ConversationModel.is_valid_chatbot_id(chatbot_id):
        err_resp = {"error": "Invalid chatbot_id", "message": f"chatbot_id '{chatbot_id}' is invalid. Allowed values: {', '.join(VALID_CHATBOT_IDS)}"}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    if not message_content or not isinstance(message_content, str) or not message_content.strip():
        err_resp = {"error": "Empty message", "message": "Message content cannot be empty."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    user_message_clean = message_content.strip()
    if len(user_message_clean) > MAX_MESSAGE_LENGTH:
        err_resp = {"error": "Message too long", "message": f"Message exceeds maximum allowed length of {MAX_MESSAGE_LENGTH} characters."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    try:
        conv_obj_id = ObjectId(conversation_id_str)
    except (InvalidId, TypeError):
        err_resp = {"error": "Invalid conversation_id", "message": "The provided conversation_id is not a valid identifier."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    db = get_db()
    if db is None:
        err_resp = {"error": "Database unavailable", "message": "Database connection is not available."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    user_id = user["_id"]

    # 2. Verify conversation exists and strictly belongs to the authenticated user
    conversation = db.conversations.find_one({"_id": conv_obj_id, "user_id": user_id}, {"chatbot_id": 1, "category": 1})
    if not conversation:
        err_resp = {"error": "Conversation not found", "message": "Conversation does not exist or access is denied."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    # 3. Verify persona match
    if conversation.get("chatbot_id") != chatbot_id:
        err_resp = {"error": "Persona mismatch", "message": f"This conversation belongs to '{conversation.get('chatbot_id')}', but '{chatbot_id}' was requested."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    # 4. Retrieve latest 20 messages for context
    recent_cursor = db.messages.find(
        {"conversation_id": conv_obj_id, "user_id": user_id},
        {"sender": 1, "content": 1, "created_at": 1}
    ).sort("created_at", -1).limit(20)
    past_messages = list(recent_cursor)[::-1]

    # 5. Call AI Provider
    try:
        ai_reply = AIService.generate_chat_response(
            chatbot_id=chatbot_id,
            past_messages=past_messages,
            current_user_message=user_message_clean,
            category=conversation.get("category", "general")
        )
    except AIServiceError as ai_err:
        err_resp = {"error": ai_err.error_code, "message": ai_err.message}
        emit("error", err_resp)
        return {"status": "error", **err_resp}
    except Exception as err:
        logger.exception(f"Unexpected AI error in socket: {err}")
        err_resp = {"error": "ai_error", "message": "Failed to generate AI response. Please try again."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    # 6. Persistent storage with compensating rollback
    now = datetime.now(timezone.utc)
    user_msg_id = None
    asst_msg_id = None

    # Step 6a: Insert user message
    try:
        user_msg_doc = {
            "conversation_id": conv_obj_id,
            "user_id": user_id,
            "sender": "user",
            "content": user_message_clean,
            "created_at": now
        }
        user_msg_id = db.messages.insert_one(user_msg_doc).inserted_id
    except Exception as user_err:
        logger.error(f"Database error saving socket user message: {user_err}")
        err_resp = {"error": "Database error", "message": "Failed to save message. Please try again."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    # Step 6b: Insert assistant message
    try:
        asst_msg_doc = {
            "conversation_id": conv_obj_id,
            "user_id": user_id,
            "sender": "assistant",
            "content": ai_reply,
            "created_at": datetime.now(timezone.utc)
        }
        asst_msg_id = db.messages.insert_one(asst_msg_doc).inserted_id
    except Exception as asst_err:
        logger.error(f"Database error saving socket assistant message, executing compensating rollback: {asst_err}")
        # Compensating rollback: delete user message so conversation is not corrupted
        if user_msg_id:
            try:
                db.messages.delete_one({"_id": user_msg_id, "user_id": user_id})
            except Exception as rollback_err:
                logger.critical(f"Compensating rollback failed for user message: {rollback_err}")
        err_resp = {"error": "Database error", "message": "Failed to save assistant response. Please try again."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    # Step 6c: Update conversation timestamp
    try:
        update_res = db.conversations.update_one(
            {"_id": conv_obj_id, "user_id": user_id},
            {"$set": {"updated_at": datetime.now(timezone.utc)}}
        )
        if update_res.matched_count == 0:
            raise RuntimeError("Conversation record not found for timestamp update")
    except Exception as update_err:
        logger.error(f"Failed to update conversation timestamp, rolling back both messages: {update_err}")
        # Rollback both messages so the conversation does not contain a partial turn
        try:
            db.messages.delete_one({"_id": user_msg_id, "user_id": user_id})
        except Exception as rb_user_err:
            logger.critical(f"Compensating rollback failed for user message {user_msg_id}: {rb_user_err}")
        try:
            db.messages.delete_one({"_id": asst_msg_id, "user_id": user_id})
        except Exception as rb_asst_err:
            logger.critical(f"Compensating rollback failed for assistant message {asst_msg_id}: {rb_asst_err}")

        err_resp = {"error": "Database error", "message": "Failed to update conversation. Please try again."}
        emit("error", err_resp)
        return {"status": "error", **err_resp}

    # Step 7: Broadcast new messages to the conversation room strictly after all database operations succeed
    room_name = f"conv_{conversation_id_str}"
    payload = {
        "conversation_id": conversation_id_str,
        "user_message": {
            "id": str(user_msg_id),
            "conversation_id": conversation_id_str,
            "sender": "user",
            "content": user_message_clean,
            "created_at": user_msg_doc["created_at"].isoformat()
        },
        "assistant_message": {
            "id": str(asst_msg_id),
            "conversation_id": conversation_id_str,
            "sender": "assistant",
            "content": ai_reply,
            "created_at": asst_msg_doc["created_at"].isoformat()
        }
    }
    emit("new_message", payload, to=room_name)
    return {
        "status": "ok",
        "conversation_id": conversation_id_str,
        "user_message_id": str(user_msg_id),
        "assistant_message_id": str(asst_msg_id),
    }
