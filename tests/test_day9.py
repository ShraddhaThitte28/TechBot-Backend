"""
Day 9 Backend Test Suite: Personalization Features
(User Preferences, Response Ratings & Feedback, Chat Categories)
Database: techbot_test_db
Cleanup is strictly restricted to explicit Day 9 test users (never delete_many({})).
"""

import os
import sys
from unittest.mock import MagicMock, patch
from bson import ObjectId

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import Config
from app.extensions import socketio

DAY9_TEST_EMAILS = [
    "day9_alice@testexample.com",
    "day9_bob@testexample.com",
]


class TestConfig(Config):
    MONGO_DB_NAME = "techbot_test_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-32-bytes-long-super-safe"
    SECRET_KEY = "test-secret-key-32-bytes-long-super-safe"
    AI_API_KEY = "sk-test-secret-do-not-leak-12345"
    TESTING = True
    RATELIMIT_ENABLED = True
    RATELIMIT_STORAGE_URI = "memory://"


def cleanup_day9_data(db):
    """Safely delete ONLY data belonging to explicit Day 9 test users."""
    users = list(db.users.find({"email": {"$in": DAY9_TEST_EMAILS}}, {"_id": 1}))
    uids = [u["_id"] for u in users]
    if uids:
        db.messages.delete_many({"user_id": {"$in": uids}})
        db.conversations.delete_many({"user_id": {"$in": uids}})
        db.users.delete_many({"_id": {"$in": uids}})


def run_tests():
    print("=== STARTING DAY 9 PERSONALIZATION TEST SUITE (DATABASE: techbot_test_db) ===")
    app = create_app(TestConfig)
    import app as backend_app

    if backend_app.mongo_client is None:
        raise RuntimeError("MongoDB client is not connected")
    db = backend_app.mongo_client["techbot_test_db"]

    cleanup_day9_data(db)
    client = app.test_client()
    passed = 0

    try:
        # Setup: register Alice and Bob
        reg_alice = client.post(
            "/api/auth/register",
            json={"name": "Day9 Alice", "email": "day9_alice@testexample.com", "password": "Password123!"},
        )
        assert reg_alice.status_code == 201
        alice_token = reg_alice.get_json()["token"]
        alice_headers = {"Authorization": f"Bearer {alice_token}"}

        reg_bob = client.post(
            "/api/auth/register",
            json={"name": "Day9 Bob", "email": "day9_bob@testexample.com", "password": "Password123!"},
        )
        assert reg_bob.status_code == 201
        bob_token = reg_bob.get_json()["token"]
        bob_headers = {"Authorization": f"Bearer {bob_token}"}

        # [1] Default preferences on GET /api/preferences and /api/auth/me
        print("\n[1] Testing Default User Preferences on /api/preferences and /api/auth/me...")
        res_prefs = client.get("/api/preferences", headers=alice_headers)
        assert res_prefs.status_code == 200
        prefs = res_prefs.get_json()["preferences"]
        assert prefs["theme"] == "system"
        assert prefs["default_category"] == "general"
        assert prefs["custom_bot_names"]["technical_assistant"] == ""
        assert prefs["custom_bot_names"]["english_learning_assistant"] == ""

        res_me = client.get("/api/auth/me", headers=alice_headers)
        assert res_me.status_code == 200
        assert res_me.get_json()["user"]["preferences"] == prefs
        print(" -> PASSED: Default preferences returned cleanly on /api/preferences and /api/auth/me.")
        passed += 1

        # [2] Updating user preferences & MongoDB persistence
        print("\n[2] Testing Updating User Preferences & MongoDB Persistence...")
        res_upd = client.patch(
            "/api/preferences",
            headers=alice_headers,
            json={
                "theme": "dark",
                "default_category": "professional",
                "custom_bot_names": {
                    "technical_assistant": "CodeMentor Pro",
                    "english_learning_assistant": "Fluency Coach",
                },
            },
        )
        assert res_upd.status_code == 200
        updated_prefs = res_upd.get_json()["preferences"]
        assert updated_prefs["theme"] == "dark"
        assert updated_prefs["default_category"] == "professional"
        assert updated_prefs["custom_bot_names"]["technical_assistant"] == "CodeMentor Pro"
        assert updated_prefs["custom_bot_names"]["english_learning_assistant"] == "Fluency Coach"

        # Verify persisted on subsequent GET
        res_prefs_after = client.get("/api/preferences", headers=alice_headers)
        assert res_prefs_after.status_code == 200
        assert res_prefs_after.get_json()["preferences"] == updated_prefs
        print(" -> PASSED: User preferences updated and persisted in MongoDB.")
        passed += 1

        # [3] Preference validation & auth enforcement
        print("\n[3] Testing Preference Validation & Authentication Enforcement...")
        assert client.get("/api/preferences").status_code == 401
        assert client.patch("/api/preferences", json={"theme": "dark"}).status_code == 401
        assert client.patch("/api/preferences", headers=alice_headers, json={"theme": "neon"}).status_code == 400
        assert client.patch("/api/preferences", headers=alice_headers, json={"default_category": "sarcastic"}).status_code == 400
        assert (
            client.patch(
                "/api/preferences",
                headers=alice_headers,
                json={"custom_bot_names": {"technical_assistant": "A" * 41}},
            ).status_code
            == 400
        )
        print(" -> PASSED: Invalid preferences rejected with 400; unauthenticated requests rejected with 401.")
        passed += 1

        # [4] Creating conversations with categories & invalid category rejection
        print("\n[4] Testing Conversation Creation with Chat Categories...")
        res_casual = client.post(
            "/api/conversations",
            headers=alice_headers,
            json={"chatbot_id": "technical_assistant", "title": "Casual Python Chat", "category": "casual"},
        )
        assert res_casual.status_code == 201
        casual_conv = res_casual.get_json()["conversation"]
        assert casual_conv["category"] == "casual"

        res_creative = client.post(
            "/api/conversations",
            headers=alice_headers,
            json={"chatbot_id": "english_learning_assistant", "title": "Creative Story Vocab", "category": "creative"},
        )
        assert res_creative.status_code == 201
        creative_conv = res_creative.get_json()["conversation"]
        assert creative_conv["category"] == "creative"

        res_invalid_cat = client.post(
            "/api/conversations",
            headers=alice_headers,
            json={"chatbot_id": "technical_assistant", "title": "Bad Cat", "category": "unknown_style"},
        )
        assert res_invalid_cat.status_code == 400
        print(" -> PASSED: Conversations created with valid categories; invalid categories rejected with 400.")
        passed += 1

        # [5] Filtering conversations by category
        print("\n[5] Testing Filtering Conversations by Category...")
        res_filter_casual = client.get("/api/conversations?category=casual", headers=alice_headers)
        assert res_filter_casual.status_code == 200
        casual_list = res_filter_casual.get_json()["conversations"]
        assert len(casual_list) == 1 and casual_list[0]["id"] == casual_conv["id"]

        res_filter_bad = client.get("/api/conversations?category=invalid_cat", headers=alice_headers)
        assert res_filter_bad.status_code == 400
        print(" -> PASSED: Category filtering returned exact matching conversations and rejected invalid filters.")
        passed += 1

        # [6] Updating conversation category & cross-user isolation
        print("\n[6] Testing Conversation Category Update & Cross-User Isolation...")
        res_cat_upd = client.patch(
            f"/api/conversations/{casual_conv['id']}/category",
            headers=alice_headers,
            json={"category": "professional"},
        )
        assert res_cat_upd.status_code == 200
        assert res_cat_upd.get_json()["conversation"]["category"] == "professional"

        # Bob cannot modify Alice's conversation category
        res_bob_cat = client.patch(
            f"/api/conversations/{casual_conv['id']}/category",
            headers=bob_headers,
            json={"category": "casual"},
        )
        assert res_bob_cat.status_code == 404
        print(" -> PASSED: Conversation category updated cleanly; cross-user update blocked with 404.")
        passed += 1

        # [7] Category tone applied to AI system prompt over HTTP and Socket.IO
        print("\n[7] Testing Category Tone Prompt Injection over HTTP & Socket.IO...")
        with patch("app.services.ai_service.OpenAI") as mock_openai:
            mock_choice = MagicMock()
            mock_choice.message.content = "Professional explanation of hash tables."
            mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

            res_http_chat = client.post(
                "/api/chat/message",
                headers=alice_headers,
                json={
                    "conversation_id": casual_conv["id"],
                    "chatbot_id": "technical_assistant",
                    "message": "Explain hash tables.",
                },
            )
            assert res_http_chat.status_code == 200
            http_sys_prompt = mock_openai.return_value.chat.completions.create.call_args[1]["messages"][0]["content"]
            assert "RESPONSE STYLE (Professional)" in http_sys_prompt
            assert "STRICT DOMAIN GUARDRAIL" in http_sys_prompt

            user_msg_id = res_http_chat.get_json()["user_message"]["id"]
            asst_msg_id = res_http_chat.get_json()["assistant_message"]["id"]

        # Verify over Socket.IO with creative category
        alice_sock = socketio.test_client(app, auth={"token": f"Bearer {alice_token}"})
        assert alice_sock.is_connected()
        ack_join = alice_sock.emit("join_conversation", {"conversation_id": creative_conv["id"]}, callback=True)
        assert ack_join.get("status") == "ok"

        with patch("app.services.ai_service.OpenAI") as mock_openai:
            mock_choice = MagicMock()
            mock_choice.message.content = "Creative English vocabulary lesson."
            mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

            ack_send = alice_sock.emit(
                "send_message",
                {
                    "conversation_id": creative_conv["id"],
                    "chatbot_id": "english_learning_assistant",
                    "message": "Teach me 3 vivid adjectives.",
                },
                callback=True,
            )
            assert ack_send.get("status") == "ok"
            sock_sys_prompt = mock_openai.return_value.chat.completions.create.call_args[1]["messages"][0]["content"]
            assert "RESPONSE STYLE (Creative)" in sock_sys_prompt
            assert "STRICT DOMAIN GUARDRAIL" in sock_sys_prompt
        alice_sock.disconnect()
        print(" -> PASSED: Category tone guidance injected into AI system prompt over both HTTP and Socket.IO.")
        passed += 1

        # [8] Rating assistant response (up, down + feedback, clear) & persistence
        print("\n[8] Testing Assistant Response Rating, Feedback & Clearing...")
        res_up = client.patch(
            f"/api/chat/messages/{asst_msg_id}/rating",
            headers=alice_headers,
            json={"rating": "up", "feedback": "Very clear explanation!"},
        )
        assert res_up.status_code == 200
        rated = res_up.get_json()["rated_message"]
        assert rated["rating"] == "up"
        assert rated["feedback"] == "Very clear explanation!"

        # Verify persisted in GET /api/conversations/<id>
        conv_detail = client.get(f"/api/conversations/{casual_conv['id']}", headers=alice_headers).get_json()
        asst_in_hist = [m for m in conv_detail["messages"] if m["id"] == asst_msg_id][0]
        assert asst_in_hist["rating"] == "up"
        assert asst_in_hist["feedback"] == "Very clear explanation!"

        # Clear rating with null
        res_clear = client.patch(
            f"/api/chat/messages/{asst_msg_id}/rating",
            headers=alice_headers,
            json={"rating": None},
        )
        assert res_clear.status_code == 200
        assert res_clear.get_json()["rated_message"]["rating"] is None
        print(" -> PASSED: Assistant response rating, feedback, and clearing persisted accurately.")
        passed += 1

        # [9] Rating validation (cannot rate user message, invalid rating, >500 feedback, unauth)
        print("\n[9] Testing Rating Validation & Auth Enforcement...")
        assert client.patch(f"/api/chat/messages/{asst_msg_id}/rating", json={"rating": "up"}).status_code == 401
        assert (
            client.patch(
                f"/api/chat/messages/{user_msg_id}/rating",
                headers=alice_headers,
                json={"rating": "up"},
            ).status_code
            == 400
        )
        assert (
            client.patch(
                f"/api/chat/messages/{asst_msg_id}/rating",
                headers=alice_headers,
                json={"rating": "five_stars"},
            ).status_code
            == 400
        )
        assert (
            client.patch(
                f"/api/chat/messages/{asst_msg_id}/rating",
                headers=alice_headers,
                json={"rating": "down", "feedback": "x" * 501},
            ).status_code
            == 400
        )
        print(" -> PASSED: User message ratings, invalid values, long feedback, and unauth requests rejected.")
        passed += 1

        # [10] Cross-user rating isolation & targeted cleanup verification
        print("\n[10] Testing Cross-User Rating Isolation & Targeted Cleanup...")
        res_bob_rate = client.patch(
            f"/api/chat/messages/{asst_msg_id}/rating",
            headers=bob_headers,
            json={"rating": "down", "feedback": "Unauthorized rating attempt"},
        )
        assert res_bob_rate.status_code == 404
        msg_in_db = db.messages.find_one({"_id": ObjectId(asst_msg_id)})
        assert msg_in_db.get("rating") is None
        print(" -> PASSED: Cross-user rating strictly blocked with 404; database untouched.")
        passed += 1
    finally:
        cleanup_day9_data(db)

    remaining = db.users.count_documents({"email": {"$in": DAY9_TEST_EMAILS}})
    assert remaining == 0, f"Expected 0 Day 9 test users remaining, found {remaining}"

    print("\n" + "=" * 50)
    print(f"ALL {passed}/10 DAY 9 PERSONALIZATION TESTS PASSED SUCCESSFULLY!")
    print("=" * 50)
    return passed


if __name__ == "__main__":
    run_tests()
