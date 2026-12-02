from datetime import datetime, timezone
from bson import ObjectId

VALID_RATINGS = ["up", "down"]
MAX_FEEDBACK_LENGTH = 500


class MessageModel:
    @staticmethod
    def rate_message(db, message_id, user_id, rating=None, feedback=None):
        if rating is not None and rating not in VALID_RATINGS:
            raise ValueError(f"Invalid rating. Allowed values: {', '.join(VALID_RATINGS)} or null.")

        cleaned_feedback = None
        if feedback is not None:
            if not isinstance(feedback, str):
                raise ValueError("Feedback must be a string.")
            cleaned_feedback = feedback.strip()
            if len(cleaned_feedback) > MAX_FEEDBACK_LENGTH:
                raise ValueError(f"Feedback cannot exceed {MAX_FEEDBACK_LENGTH} characters.")
            if not cleaned_feedback:
                cleaned_feedback = None

        try:
            msg_obj_id = ObjectId(message_id) if isinstance(message_id, str) else message_id
            owner_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
        except Exception:
            return None

        msg_doc = db.messages.find_one({"_id": msg_obj_id, "user_id": owner_id})
        if not msg_doc:
            return None

        if msg_doc.get("sender") != "assistant":
            raise PermissionError("Only assistant responses can be rated.")

        update_fields = {
            "rating": rating,
            "rated_at": datetime.now(timezone.utc) if rating is not None else None,
        }
        if feedback is not None or rating is None:
            update_fields["feedback"] = cleaned_feedback

        db.messages.update_one(
            {"_id": msg_obj_id, "user_id": owner_id},
            {"$set": update_fields},
        )
        return db.messages.find_one({"_id": msg_obj_id, "user_id": owner_id})

    @staticmethod
    def create_message(db, conversation_id, user_id, sender: str, content: str):
        if sender not in ["user", "assistant"]:
            raise ValueError("Sender must be 'user' or 'assistant'.")
        if not content or not isinstance(content, str) or not content.strip():
            raise ValueError("Message content cannot be empty.")

        now = datetime.now(timezone.utc)
        doc = {
            "conversation_id": ObjectId(conversation_id) if isinstance(conversation_id, str) else conversation_id,
            "user_id": ObjectId(user_id) if isinstance(user_id, str) else user_id,
            "sender": sender,
            "content": content.strip(),
            "created_at": now
        }
        result = db.messages.insert_one(doc)
        doc["_id"] = result.inserted_id
        return doc

    @staticmethod
    def get_messages_by_conversation(db, conversation_id, user_id):
        # Enforces ownership validation at conversation level
        try:
            conv_id = ObjectId(conversation_id) if isinstance(conversation_id, str) else conversation_id
            owner_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
            cursor = db.messages.find({
                "conversation_id": conv_id,
                "user_id": owner_id
            }).sort("created_at", 1)
            return list(cursor)
        except Exception:
            return []

    @staticmethod
    def serialize_message(msg_doc):
        if not msg_doc:
            return None
        return {
            "id": str(msg_doc["_id"]),
            "conversation_id": str(msg_doc["conversation_id"]),
            "user_id": str(msg_doc["user_id"]),
            "sender": msg_doc["sender"],
            "content": msg_doc["content"],
            "rating": msg_doc.get("rating"),
            "feedback": msg_doc.get("feedback"),
            "created_at": msg_doc["created_at"].isoformat() if isinstance(msg_doc.get("created_at"), datetime) else str(msg_doc.get("created_at", ""))
        }
