import logging
import pymongo
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

def create_database_indexes(db):
    """
    Creates required database indexes safely without creating duplicates.
    Collections:
      - users: unique index on email
      - conversations: compound index on (user_id, created_at), index on chatbot_id
      - messages: compound index on (conversation_id, created_at)
    """
    if db is None:
        logger.warning("Database instance is None, skipping index creation.")
        return False, "Database instance not available"

    try:
        # 1. Users collection: unique index on email
        db.users.create_index([("email", pymongo.ASCENDING)], unique=True, name="idx_users_email_unique")

        # 2. Conversations collection: index on user_id & created_at, index on chatbot_id
        db.conversations.create_index(
            [("user_id", pymongo.ASCENDING), ("created_at", pymongo.DESCENDING)],
            name="idx_conversations_user_created"
        )
        db.conversations.create_index(
            [("chatbot_id", pymongo.ASCENDING)],
            name="idx_conversations_chatbot_id"
        )
        # Day 6: serves the per-assistant history list (filter user_id + chatbot_id, sort created_at desc)
        db.conversations.create_index(
            [("user_id", pymongo.ASCENDING), ("chatbot_id", pymongo.ASCENDING), ("created_at", pymongo.DESCENDING)],
            name="idx_conversations_user_chatbot_created"
        )
        # Day 10: serves category-filtered conversation list (filter user_id + category, sort created_at desc)
        db.conversations.create_index(
            [("user_id", pymongo.ASCENDING), ("category", pymongo.ASCENDING), ("created_at", pymongo.DESCENDING)],
            name="idx_conversations_user_category_created"
        )

        # 3. Messages collection: index on conversation_id & created_at
        db.messages.create_index(
            [("conversation_id", pymongo.ASCENDING), ("created_at", pymongo.ASCENDING)],
            name="idx_messages_conversation_created"
        )
        # Day 10: covers ownership-scoped conversation history & 20-message AI context window
        db.messages.create_index(
            [("conversation_id", pymongo.ASCENDING), ("user_id", pymongo.ASCENDING), ("created_at", pymongo.ASCENDING)],
            name="idx_messages_conv_user_created"
        )
        # Day 10: accelerates user rating lookups and future analytics queries
        db.messages.create_index(
            [("user_id", pymongo.ASCENDING), ("rating", pymongo.ASCENDING)],
            name="idx_messages_user_rating"
        )

        logger.info("MongoDB indexes verified and created successfully.")
        return True, "Indexes created successfully"
    except PyMongoError as err:
        logger.error(f"Error creating database indexes: {err}")
        return False, str(err)
