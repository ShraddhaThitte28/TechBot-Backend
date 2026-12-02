import os
import sys
from unittest.mock import patch, MagicMock
from pymongo.collection import Collection

# Ensure backend directory is in path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import Config
from app.services.ai_service import AIServiceError
from openai import RateLimitError, APITimeoutError

class TestConfig(Config):
    MONGO_DB_NAME = "techbot_test_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-32-bytes-long-super-safe"
    SECRET_KEY = "test-secret-key-32-bytes-long-super-safe"
    AI_API_KEY = "test-mock-api-key"
    TESTING = True

def run_tests():
    print("=== STARTING DAY 3 BACKEND TEST SUITE (DATABASE: techbot_test_db) ===")
    app = create_app(TestConfig)
    client = app.test_client()

    from app import mongo_client
    if mongo_client is None:
        print("[FAIL] MongoDB client is not connected.")
        sys.exit(1)

    db = mongo_client["techbot_test_db"]
    assert db.name == "techbot_test_db", f"Unsafe database name: {db.name}"

    # Targeted cleanup for test users only
    test_emails = ["jane@testexample.com", "bob@testexample.com"]
    test_users = list(db.users.find({"email": {"$in": test_emails}}, {"_id": 1}))
    test_user_ids = [u["_id"] for u in test_users]
    if test_user_ids:
        test_convs = list(db.conversations.find({"user_id": {"$in": test_user_ids}}, {"_id": 1}))
        test_conv_ids = [c["_id"] for c in test_convs]
        if test_conv_ids:
            db.messages.delete_many({"conversation_id": {"$in": test_conv_ids}})
        db.conversations.delete_many({"user_id": {"$in": test_user_ids}})
        db.users.delete_many({"_id": {"$in": test_user_ids}})

    # Setup test users
    u1_res = client.post("/api/auth/register", json={
        "name": "Jane Doe",
        "email": "jane@testexample.com",
        "password": "Password123!"
    })
    token1 = u1_res.get_json()["token"]
    headers1 = {"Authorization": f"Bearer {token1}"}

    u2_res = client.post("/api/auth/register", json={
        "name": "Bob Smith",
        "email": "bob@testexample.com",
        "password": "Password456!"
    })
    token2 = u2_res.get_json()["token"]
    headers2 = {"Authorization": f"Bearer {token2}"}

    # Setup conversations
    conv_tech_res = client.post("/api/conversations", json={
        "chatbot_id": "technical_assistant",
        "title": "DSA QuickSort"
    }, headers=headers1)
    tech_conv_id = conv_tech_res.get_json()["conversation"]["id"]

    conv_eng_res = client.post("/api/conversations", json={
        "chatbot_id": "english_learning_assistant",
        "title": "Grammar Tenses"
    }, headers=headers1)
    eng_conv_id = conv_eng_res.get_json()["conversation"]["id"]

    print("[1] Testing Unauthorized Access to Chat Endpoint...")
    res_no_auth = client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "technical_assistant", "message": "Hi"})
    assert res_no_auth.status_code == 401, f"Expected 401, got {res_no_auth.status_code}"
    print(" -> PASSED: Unauthorized request properly rejected with 401.")

    print("[2] Testing Missing or Malformed Request Fields...")
    res_bad_id = client.post("/api/chat/message", json={"conversation_id": "not-an-object-id", "chatbot_id": "technical_assistant", "message": "Hi"}, headers=headers1)
    assert res_bad_id.status_code == 400
    res_no_msg = client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "technical_assistant", "message": "   "}, headers=headers1)
    assert res_no_msg.status_code == 400
    res_bad_bot = client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "cooking_bot", "message": "Hi"}, headers=headers1)
    assert res_bad_bot.status_code == 400
    print(" -> PASSED: Malformed inputs and invalid chatbot IDs rejected with 400.")

    print("[3] Testing 8,000 Character Message Length Limit...")
    long_message = "A" * 8001
    res_long = client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "technical_assistant", "message": long_message}, headers=headers1)
    assert res_long.status_code == 400
    assert "exceeds maximum allowed length" in res_long.get_json()["message"]
    print(" -> PASSED: Messages exceeding 8,000 characters rejected with 400.")

    print("[4] Testing Cross-User Isolation (User B cannot access User A's conversation)...")
    res_steal = client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "technical_assistant", "message": "Attempting cross-user chat"}, headers=headers2)
    assert res_steal.status_code == 404, f"Expected 404 for cross-user conversation, got {res_steal.status_code}"
    print(" -> PASSED: Cross-user chat access strictly rejected with 404.")

    print("[5] Testing Persona Mismatch Protection...")
    res_mismatch = client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "english_learning_assistant", "message": "Grammar question in tech room"}, headers=headers1)
    assert res_mismatch.status_code == 400
    assert res_mismatch.get_json()["error"] == "Persona mismatch"
    print(" -> PASSED: Persona mismatch rejected with 400.")

    print("[6] Testing Missing AI_API_KEY Handling (HTTP 503 without crashing Flask)...")
    with patch.dict(app.config, {"AI_API_KEY": ""}):
        res_no_key = client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "technical_assistant", "message": "Hello"}, headers=headers1)
        assert res_no_key.status_code == 503
        assert "unconfigured" in res_no_key.get_json()["error"]
    print(" -> PASSED: Missing API key returns 503 safely.")

    print("[7] Testing RateLimitError (429) and APITimeoutError (504) Handling...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = RateLimitError("Rate limit reached", response=MagicMock(status_code=429), body=None)

        res_429 = client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "technical_assistant", "message": "QuickSort complexity"}, headers=headers1)
        assert res_429.status_code == 429
        assert "rate limits" in res_429.get_json()["message"]

        mock_client.chat.completions.create.side_effect = APITimeoutError(request=MagicMock())
        res_504 = client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "technical_assistant", "message": "QuickSort complexity"}, headers=headers1)
        assert res_504.status_code == 504
        assert "took too long" in res_504.get_json()["message"]
    print(" -> PASSED: 429 and 504 error statuses translated gracefully without leaking exceptions.")

    print("[8] Testing Successful Chat Round-Trip & Message Persistence...")
    mock_reply = "QuickSort has average time complexity of O(n log n) and worst-case O(n^2)."
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_choice = MagicMock()
        mock_choice.message.content = mock_reply
        mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        res_success = client.post("/api/chat/message", json={
            "conversation_id": tech_conv_id,
            "chatbot_id": "technical_assistant",
            "message": "Explain QuickSort complexity"
        }, headers=headers1)

        assert res_success.status_code == 200, f"Expected 200, got {res_success.status_code}: {res_success.get_json()}"
        res_data = res_success.get_json()
        assert res_data["user_message"]["content"] == "Explain QuickSort complexity"
        assert res_data["assistant_message"]["content"] == mock_reply
        user_msg_id = res_data["user_message"]["id"]
        asst_msg_id = res_data["assistant_message"]["id"]

    # Verify both messages are in MongoDB
    from bson import ObjectId
    assert db.messages.find_one({"_id": ObjectId(user_msg_id)}) is not None
    assert db.messages.find_one({"_id": ObjectId(asst_msg_id)}) is not None
    print(" -> PASSED: Messages persisted in MongoDB and returned in HTTP 200 response.")

    print("[9] Testing History Retrieval with Both conversation_id and user_id (Zero Duplication)...")
    original_find = Collection.find
    captured_find_filter = []

    def spy_collection_find(self, *args, **kwargs):
        if self.name == "messages" and args and isinstance(args[0], dict):
            captured_find_filter.append(args[0])
        return original_find(self, *args, **kwargs)

    with patch.object(Collection, "find", side_effect=spy_collection_find, autospec=True), \
         patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_choice = MagicMock()
        mock_choice.message.content = "In-place partitioning saves memory."
        mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        res_msg2 = client.post("/api/chat/message", json={
            "conversation_id": tech_conv_id,
            "chatbot_id": "technical_assistant",
            "message": "Is it in-place?"
        }, headers=headers1)

        assert res_msg2.status_code == 200

        # Direct verification: The query passed to db.messages.find must include BOTH conversation_id and user_id
        matching_queries = [
            q for q in captured_find_filter
            if "conversation_id" in q and "user_id" in q
        ]
        assert len(matching_queries) > 0, "db.messages.find was not filtered by both conversation_id and user_id!"
        verified_query = matching_queries[0]
        from bson import ObjectId
        assert verified_query["conversation_id"] == ObjectId(tech_conv_id)
        assert verified_query["user_id"] == ObjectId(u1_res.get_json()["user"]["id"])

        # Inspect what was passed to create()
        call_args = mock_client.chat.completions.create.call_args[1]
        sent_messages = call_args["messages"]
        # System prompt + 1 user + 1 assistant + 1 new user prompt = 4 total
        assert len(sent_messages) == 4
        assert sent_messages[0]["role"] == "system"
        assert sent_messages[1]["role"] == "user"
        assert sent_messages[1]["content"] == "Explain QuickSort complexity"
        assert sent_messages[2]["role"] == "assistant"
        assert sent_messages[2]["content"] == mock_reply
        assert sent_messages[3]["role"] == "user"
        assert sent_messages[3]["content"] == "Is it in-place?"
    print(" -> PASSED: History query directly verified to filter by both (conversation_id, user_id) with zero duplicates.")

    print("[10] Testing Compensating Rollback on Assistant Save Failure...")
    # Simulate assistant message insertion failure to verify user message is rolled back
    from app.models.message_model import MessageModel
    original_create = MessageModel.create_message
    call_count = [0]
    def faulty_create_message(db, conversation_id, user_id, sender, content):
        call_count[0] += 1
        if sender == "assistant":
            raise RuntimeError("Simulated DB disk failure on assistant insert")
        return original_create(db, conversation_id, user_id, sender, content)

    with patch("app.routes.chat_routes.MessageModel.create_message", side_effect=faulty_create_message), \
         patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_choice = MagicMock()
        mock_choice.message.content = "Simulated answer"
        mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        res_rollback = client.post("/api/chat/message", json={
            "conversation_id": tech_conv_id,
            "chatbot_id": "technical_assistant",
            "message": "Message that should rollback"
        }, headers=headers1)

        assert res_rollback.status_code == 500
        # Verify that "Message that should rollback" is NOT in MongoDB
        assert db.messages.find_one({"content": "Message that should rollback"}) is None
    print(" -> PASSED: Compensating rollback succeeded; user message was cleanly deleted upon assistant save failure.")

    print("[11] Testing English Learning Assistant Persona Prompt...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_choice = MagicMock()
        mock_choice.message.content = "'She does not like' is correct because 'she' is third-person singular."
        mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        res_eng = client.post("/api/chat/message", json={
            "conversation_id": eng_conv_id,
            "chatbot_id": "english_learning_assistant",
            "message": "Correct: 'She do not likes soccer'"
        }, headers=headers1)

        assert res_eng.status_code == 200
        call_args = mock_client.chat.completions.create.call_args[1]
        system_prompt = call_args["messages"][0]["content"]
        assert "English Learning Assistant" in system_prompt
        assert "pronunciation guidance" in system_prompt.lower()
    print(" -> PASSED: English Learning Assistant persona prompt and guardrail verified.")

    print("[12] Testing updated_at Verification with (conv_obj_id, user_id)...")
    from bson import ObjectId
    expected_conv_oid = ObjectId(tech_conv_id)
    expected_user_oid = ObjectId(u1_res.get_json()["user"]["id"])
    conv_before = db.conversations.find_one({"_id": expected_conv_oid})

    captured_filter = None
    captured_update = None
    original_update_one = Collection.update_one

    def spy_collection_update_one(self, filter_doc, update_doc, *args, **kwargs):
        nonlocal captured_filter, captured_update
        if self.name == "conversations":
            captured_filter = filter_doc
            captured_update = update_doc
        return original_update_one(self, filter_doc, update_doc, *args, **kwargs)

    with patch.object(Collection, "update_one", side_effect=spy_collection_update_one, autospec=True), \
         patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_choice = MagicMock()
        mock_choice.message.content = "Timestamp update check"
        mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        res_update_test = client.post("/api/chat/message", json={
            "conversation_id": tech_conv_id,
            "chatbot_id": "technical_assistant",
            "message": "Update time test"
        }, headers=headers1)

        assert res_update_test.status_code == 200

        # Assert that the filter contains both "_id" and "user_id" matching expected ObjectIds
        assert captured_filter is not None, "conversations.update_one was not called!"
        assert "_id" in captured_filter, "Filter missing _id"
        assert "user_id" in captured_filter, "Filter missing user_id"
        assert captured_filter["_id"] == expected_conv_oid, f"Expected _id {expected_conv_oid}, got {captured_filter['_id']}"
        assert captured_filter["user_id"] == expected_user_oid, f"Expected user_id {expected_user_oid}, got {captured_filter['user_id']}"

        # Assert that the update document sets updated_at
        assert captured_update is not None, "Update document was not captured!"
        assert "$set" in captured_update, "Update document missing $set operator"
        assert "updated_at" in captured_update["$set"], "Update document $set missing updated_at"

        # Verify updated_at in MongoDB after the successful request
        conv_after = db.conversations.find_one({"_id": expected_conv_oid})
        assert conv_after is not None, "Conversation not found in database"
        assert "updated_at" in conv_after, "updated_at field missing in MongoDB conversation document"
        if conv_before and "updated_at" in conv_before:
            assert conv_after["updated_at"] >= conv_before["updated_at"]

    print(" -> PASSED: Conversation updated_at update directly verified to filter by both (_id, user_id).")

    print("=== ALL 12 DAY 3 TESTS PASSED SUCCESSFULLY ON techbot_test_db! ===")

if __name__ == "__main__":
    run_tests()
