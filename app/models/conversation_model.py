from datetime import datetime, timezone
from bson import ObjectId
from pymongo import ReturnDocument

VALID_CHATBOT_IDS = ["technical_assistant", "english_learning_assistant"]
VALID_CHAT_CATEGORIES = ["general", "casual", "professional", "creative"]

class ConversationModel:
    @staticmethod
    def is_valid_chatbot_id(chatbot_id: str) -> bool:
        return chatbot_id in VALID_CHATBOT_IDS

    @staticmethod
    def is_valid_category(category: str) -> bool:
        return category in VALID_CHAT_CATEGORIES

    @staticmethod
    def create_conversation(db, user_id, chatbot_id: str, title: str = None, category: str = "general"):
        if not ConversationModel.is_valid_chatbot_id(chatbot_id):
            raise ValueError(f"Invalid chatbot_id. Must be one of: {', '.join(VALID_CHATBOT_IDS)}")

        cat = (category or "general").strip().lower() if isinstance(category, str) else "general"
        if not ConversationModel.is_valid_category(cat):
            raise ValueError(f"Invalid category. Must be one of: {', '.join(VALID_CHAT_CATEGORIES)}")

        owner_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
        now = datetime.now(timezone.utc)
        
        default_title = "New Technical Discussion" if chatbot_id == "technical_assistant" else "New English Practice Session"
        conversation_title = (title.strip() if title and title.strip() else default_title)

        doc = {
            "user_id": owner_id,
            "chatbot_id": chatbot_id,
            "category": cat,
            "title": conversation_title,
            "created_at": now,
            "updated_at": now
        }
        result = db.conversations.insert_one(doc)
        doc["_id"] = result.inserted_id
        return doc

    @staticmethod
    def get_user_conversations(db, user_id, chatbot_id: str = None, category: str = None):
        owner_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
        query = {"user_id": owner_id}
        if chatbot_id:
            if not ConversationModel.is_valid_chatbot_id(chatbot_id):
                raise ValueError(f"Invalid chatbot_id filter. Must be one of: {', '.join(VALID_CHATBOT_IDS)}")
            query["chatbot_id"] = chatbot_id
        if category:
            cat = category.strip().lower()
            if not ConversationModel.is_valid_category(cat):
                raise ValueError(f"Invalid category filter. Must be one of: {', '.join(VALID_CHAT_CATEGORIES)}")
            if cat == "general":
                query["$or"] = [{"category": "general"}, {"category": {"$exists": False}}]
            else:
                query["category"] = cat

        cursor = db.conversations.find(query).sort("created_at", -1)
        return list(cursor)

    @staticmethod
    def get_conversation_by_id(db, conversation_id, user_id):
        try:
            conv_id = ObjectId(conversation_id) if isinstance(conversation_id, str) else conversation_id
            owner_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
            # Security guarantee: Query must strictly match both _id and user_id to prevent unauthorized access
            return db.conversations.find_one({"_id": conv_id, "user_id": owner_id})
        except Exception:
            return None

    @staticmethod
    def rename_conversation(db, conversation_id, user_id, new_title: str):
        if not new_title or not isinstance(new_title, str) or not new_title.strip():
            raise ValueError("Conversation title cannot be empty.")
        if len(new_title.strip()) > 100:
            raise ValueError("Conversation title cannot exceed 100 characters.")

        try:
            conv_id = ObjectId(conversation_id) if isinstance(conversation_id, str) else conversation_id
            owner_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
        except Exception:
            return None

        now = datetime.now(timezone.utc)
        return db.conversations.find_one_and_update(
            {"_id": conv_id, "user_id": owner_id},
            {"$set": {"title": new_title.strip(), "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )

    @staticmethod
    def delete_conversation(db, conversation_id, user_id) -> bool:
        try:
            conv_id = ObjectId(conversation_id) if isinstance(conversation_id, str) else conversation_id
            owner_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
        except Exception:
            return False

        conv = db.conversations.find_one({"_id": conv_id, "user_id": owner_id})
        if not conv:
            return False

        # Cascade delete all messages belonging to this conversation
        db.messages.delete_many({"conversation_id": conv_id})
        # Delete conversation document
        db.conversations.delete_one({"_id": conv_id, "user_id": owner_id})
        return True

    @staticmethod
    def update_category(db, conversation_id, user_id, category: str):
        if not category or not isinstance(category, str):
            raise ValueError(f"Invalid category. Must be one of: {', '.join(VALID_CHAT_CATEGORIES)}")
        cat = category.strip().lower()
        if not ConversationModel.is_valid_category(cat):
            raise ValueError(f"Invalid category. Must be one of: {', '.join(VALID_CHAT_CATEGORIES)}")

        try:
            conv_id = ObjectId(conversation_id) if isinstance(conversation_id, str) else conversation_id
            owner_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
        except Exception:
            return None

        now = datetime.now(timezone.utc)
        return db.conversations.find_one_and_update(
            {"_id": conv_id, "user_id": owner_id},
            {"$set": {"category": cat, "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )

    @staticmethod
    def serialize_conversation(conv_doc):
        if not conv_doc:
            return None
        return {
            "id": str(conv_doc["_id"]),
            "user_id": str(conv_doc["user_id"]),
            "chatbot_id": conv_doc["chatbot_id"],
            "category": conv_doc.get("category", "general"),
            "title": conv_doc.get("title", ""),
            "created_at": conv_doc["created_at"].isoformat() if isinstance(conv_doc.get("created_at"), datetime) else str(conv_doc.get("created_at", "")),
            "updated_at": conv_doc["updated_at"].isoformat() if isinstance(conv_doc.get("updated_at"), datetime) else str(conv_doc.get("updated_at", ""))
        }
