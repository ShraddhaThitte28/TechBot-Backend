import os
import sys
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock
from bson import ObjectId
import httpx
import jwt
from openai import APITimeoutError, RateLimitError

# Ensure backend directory is in path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import Config

SECRET_API_KEY = "sk-test-secret-do-not-leak-12345"

DAY7_TEST_EMAILS = [
    "day7_alice@testexample.com",
    "day7_bob@testexample.com",
    "day7_charlie@testexample.com",
]


class TestConfig(Config):
    """Isolated test configuration for Day 7 integration tests."""
    MONGO_DB_NAME = "techbot_test_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-32-bytes-long-super-safe"
    SECRET_KEY = "test-secret-key-32-bytes-long-super-safe"
    AI_API_KEY = SECRET_API_KEY
    TESTING = True
    RATELIMIT_ENABLED = True
    RATELIMIT_STORAGE_URI = "memory://"
    RATE_LIMIT_LOGIN = "100 per minute"
    RATE_LIMIT_REGISTER = "100 per minute"
    RATE_LIMIT_CHAT = "100 per minute"


def cleanup_day7_data(db, emails):
    """Delete ONLY the exact Day 7 test users and their conversations/messages."""
    users = list(db.users.find({"email": {"$in": emails}}, {"_id": 1}))
    user_ids = [u["_id"] for u in users]
    if not user_ids:
        return
    convs = list(db.conversations.find({"user_id": {"$in": user_ids}}, {"_id": 1}))
    conv_ids = [c["_id"] for c in convs]
    if conv_ids:
        db.messages.delete_many({"conversation_id": {"$in": conv_ids}})
    db.messages.delete_many({"user_id": {"$in": user_ids}})
    db.conversations.delete_many({"user_id": {"$in": user_ids}})
    db.users.delete_many({"_id": {"$in": user_ids}})


def verify_day7_cleanup(db, emails, user_ids, conv_ids):
    remaining_users = db.users.count_documents({"email": {"$in": emails}})
    remaining_convs = db.conversations.count_documents({"user_id": {"$in": user_ids}}) if user_ids else 0
    msg_filters = []
    if conv_ids:
        msg_filters.append({"conversation_id": {"$in": conv_ids}})
    if user_ids:
        msg_filters.append({"user_id": {"$in": user_ids}})
    remaining_msgs = db.messages.count_documents({"$or": msg_filters}) if msg_filters else 0
    assert remaining_users == 0, f"Expected 0 Day 7 test users remaining, found {remaining_users}"
    assert remaining_convs == 0, f"Expected 0 Day 7 test conversations remaining, found {remaining_convs}"
    assert remaining_msgs == 0, f"Expected 0 Day 7 test messages remaining, found {remaining_msgs}"


def run_tests():
    print("=== STARTING DAY 7 INTEGRATION TEST SUITE (DATABASE: techbot_test_db) ===")
    app = create_app(TestConfig)
    client = app.test_client()

    from app import mongo_client
    if mongo_client is None:
        print("[FAIL] MongoDB client is not connected.")
        sys.exit(1)

    db = mongo_client["techbot_test_db"]
    assert db.name == "techbot_test_db", f"Unsafe database name: {db.name}"

    test_emails = DAY7_TEST_EMAILS
    cleanup_day7_data(db, test_emails)

    passed_tests = 0
    try:
        passed_tests = _run_assertions(client, db, test_emails, app)
    finally:
        final_users = list(db.users.find({"email": {"$in": test_emails}}, {"_id": 1}))
        final_user_ids = [u["_id"] for u in final_users]
        final_conv_ids = [
            c["_id"] for c in db.conversations.find({"user_id": {"$in": final_user_ids}}, {"_id": 1})
        ] if final_user_ids else []
        cleanup_day7_data(db, test_emails)
        verify_day7_cleanup(db, test_emails, final_user_ids, final_conv_ids)
        print("[PASS] Verified: 0 Day 7 test users, conversations and messages remain after cleanup.")

    print("\n==================================================")
    print(f"ALL {passed_tests}/10 DAY 7 INTEGRATION TESTS PASSED SUCCESSFULLY!")
    print("==================================================")


def _run_assertions(client, db, test_emails, app):
    passed = 0
    alice_email = test_emails[0]
    bob_email = test_emails[1]
    alice_password = "AliceSecurePass123!"
    bob_password = "BobSecurePass456!"

    # -------------------------------------------------------------------------------------------------
    # Test 1: User Registration, JWT Issuance & Safe Profile Format
    # -------------------------------------------------------------------------------------------------
    print("\n[1] Testing User Registration, JWT Issuance & Safe Profile...")
    reg_res = client.post("/api/auth/register", json={
        "name": "Alice Integration",
        "email": alice_email,
        "password": alice_password,
    })
    assert reg_res.status_code == 201, f"Expected 201, got {reg_res.status_code}: {reg_res.data}"
    reg_json = reg_res.get_json()
    assert "token" in reg_json and reg_json["token"], "JWT token must be present"
    assert "user" in reg_json, "User object must be present"
    alice_user = reg_json["user"]
    alice_id = alice_user["id"]
    alice_token = reg_json["token"]
    alice_headers = {"Authorization": f"Bearer {alice_token}"}

    assert alice_user["email"] == alice_email
    assert alice_user["name"] == "Alice Integration"
    assert "password" not in alice_user and "password_hash" not in alice_user
    assert "password_hash" not in reg_res.get_data(as_text=True)

    # Verify duplicate registration is rejected with 409
    dup_res = client.post("/api/auth/register", json={
        "name": "Alice Duplicate",
        "email": alice_email,
        "password": alice_password,
    })
    assert dup_res.status_code == 409
    assert dup_res.get_json()["error"] == "Email already exists"
    print(" -> PASSED: Registration returns 201 with JWT, sanitized user profile; duplicate rejected with 409.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 2: User Login & Session Restoration (/api/auth/me)
    # -------------------------------------------------------------------------------------------------
    print("\n[2] Testing User Login & Session Restoration (/api/auth/me)...")
    login_res = client.post("/api/auth/login", json={
        "email": alice_email,
        "password": alice_password,
    })
    assert login_res.status_code == 200, f"Expected 200, got {login_res.status_code}: {login_res.data}"
    login_json = login_res.get_json()
    assert "token" in login_json and login_json["token"]
    assert login_json["user"]["id"] == alice_id

    # Test Session Restoration via GET /api/auth/me
    me_res = client.get("/api/auth/me", headers=alice_headers)
    assert me_res.status_code == 200
    me_json = me_res.get_json()
    assert me_json["user"]["id"] == alice_id
    assert me_json["user"]["email"] == alice_email
    assert "password_hash" not in me_res.get_data(as_text=True)

    # Invalid password login check
    bad_login = client.post("/api/auth/login", json={
        "email": alice_email,
        "password": "WrongPassword!",
    })
    assert bad_login.status_code == 401
    assert bad_login.get_json()["error"] == "Invalid credentials"
    print(" -> PASSED: Login returns 200 with JWT; /api/auth/me restores session; bad password returns 401.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 3: Technical Assistant - End-to-End Chat Journey & Persistence
    # -------------------------------------------------------------------------------------------------
    print("\n[3] Testing Technical Assistant End-to-End Chat Journey & Persistence...")
    # Create conversation for technical assistant
    conv_tech_res = client.post("/api/conversations", headers=alice_headers, json={
        "chatbot_id": "technical_assistant",
        "title": "DSA Binary Search & Complexity",
    })
    assert conv_tech_res.status_code == 201
    tech_conv = conv_tech_res.get_json()["conversation"]
    tech_conv_id = tech_conv["id"]
    assert tech_conv["chatbot_id"] == "technical_assistant"
    assert tech_conv["title"] == "DSA Binary Search & Complexity"

    # Send Technical query with mocked AI response
    tech_prompt_question = "Explain time complexity of binary search in Python."
    mock_tech_answer = (
        "Binary search operates on a sorted array by repeatedly dividing the search interval in half.\n"
        "Time Complexity: Best Case O(1), Average/Worst Case O(log n).\n"
        "Space Complexity: O(1) iterative, O(log n) recursive call stack."
    )

    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = mock_tech_answer
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        msg_res = client.post("/api/chat/message", headers=alice_headers, json={
            "conversation_id": tech_conv_id,
            "chatbot_id": "technical_assistant",
            "message": tech_prompt_question,
        })
        assert msg_res.status_code == 200, f"Expected 200, got {msg_res.status_code}: {msg_res.data}"
        msg_json = msg_res.get_json()

        # Verify call to OpenAI received technical persona system prompt
        call_args = mock_openai.return_value.chat.completions.create.call_args[1]
        sent_messages = call_args["messages"]
        assert sent_messages[0]["role"] == "system"
        assert "Technical Assistant" in sent_messages[0]["content"]
        assert "STRICT DOMAIN GUARDRAIL" in sent_messages[0]["content"]
        assert sent_messages[-1]["role"] == "user"
        assert sent_messages[-1]["content"] == tech_prompt_question

    # Verify response schema matches frontend expectations
    assert "user_message" in msg_json and "assistant_message" in msg_json
    user_msg = msg_json["user_message"]
    asst_msg = msg_json["assistant_message"]

    assert user_msg["sender"] == "user" and user_msg["content"] == tech_prompt_question
    assert asst_msg["sender"] == "assistant" and asst_msg["content"] == mock_tech_answer
    assert "id" in user_msg and "created_at" in user_msg
    assert "id" in asst_msg and "created_at" in asst_msg

    # Verify MongoDB persistence directly
    db_msgs = list(db.messages.find({"conversation_id": ObjectId(tech_conv_id)}).sort("created_at", 1))
    assert len(db_msgs) == 2, f"Expected 2 messages in DB, got {len(db_msgs)}"
    assert db_msgs[0]["sender"] == "user" and db_msgs[0]["content"] == tech_prompt_question
    assert db_msgs[1]["sender"] == "assistant" and db_msgs[1]["content"] == mock_tech_answer
    assert db_msgs[0]["user_id"] == ObjectId(alice_id)
    assert db_msgs[1]["user_id"] == ObjectId(alice_id)

    print(" -> PASSED: Technical Assistant chat round-trip succeeded; correct system prompt verified; messages persisted in DB.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 4: English Learning Assistant - Persona & Multi-Turn Context Window
    # -------------------------------------------------------------------------------------------------
    print("\n[4] Testing English Learning Assistant Persona & Multi-Turn Context...")
    conv_eng_res = client.post("/api/conversations", headers=alice_headers, json={
        "chatbot_id": "english_learning_assistant",
        "title": "Grammar: Affect vs Effect",
    })
    assert conv_eng_res.status_code == 201
    eng_conv_id = conv_eng_res.get_json()["conversation"]["id"]

    # Turn 1: English question
    turn1_question = "What is the difference between affect and effect?"
    turn1_answer = "'Affect' is usually a verb meaning to influence. 'Effect' is usually a noun meaning a result."

    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = turn1_answer
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        t1_res = client.post("/api/chat/message", headers=alice_headers, json={
            "conversation_id": eng_conv_id,
            "chatbot_id": "english_learning_assistant",
            "message": turn1_question,
        })
        assert t1_res.status_code == 200

        # Check English system prompt
        call_args = mock_openai.return_value.chat.completions.create.call_args[1]
        sent_messages = call_args["messages"]
        assert sent_messages[0]["role"] == "system"
        assert "English Learning Assistant" in sent_messages[0]["content"]
        assert "pronunciation" in sent_messages[0]["content"].lower() or "grammar" in sent_messages[0]["content"].lower()

    # Turn 2: Follow-up question in the same conversation (verifying context window retrieval)
    turn2_question = "Can you give me an example sentence for both in one sentence?"
    turn2_answer = "The cold weather can affect your health, and the effect is often a sore throat."

    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = turn2_answer
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        t2_res = client.post("/api/chat/message", headers=alice_headers, json={
            "conversation_id": eng_conv_id,
            "chatbot_id": "english_learning_assistant",
            "message": turn2_question,
        })
        assert t2_res.status_code == 200

        # Verify multi-turn history was supplied to OpenAI
        call_args = mock_openai.return_value.chat.completions.create.call_args[1]
        sent_messages = call_args["messages"]
        # System prompt + turn1 user + turn1 assistant + turn2 user = 4 messages
        assert len(sent_messages) == 4
        assert sent_messages[1]["role"] == "user" and sent_messages[1]["content"] == turn1_question
        assert sent_messages[2]["role"] == "assistant" and sent_messages[2]["content"] == turn1_answer
        assert sent_messages[3]["role"] == "user" and sent_messages[3]["content"] == turn2_question

    # Verify total 4 messages in DB
    eng_msgs_count = db.messages.count_documents({"conversation_id": ObjectId(eng_conv_id)})
    assert eng_msgs_count == 4, f"Expected 4 messages for 2 turns, got {eng_msgs_count}"

    print(" -> PASSED: English Learning Assistant verified with multi-turn conversation context correctly passed to AI.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 5: Conversation Filtering, History Detail, Renaming & Cascading Deletion
    # -------------------------------------------------------------------------------------------------
    print("\n[5] Testing Persona Filtering, History Detail, Renaming & Cascade Delete...")
    # List filtered by technical_assistant
    tech_list = client.get("/api/conversations?chatbot_id=technical_assistant", headers=alice_headers)
    assert tech_list.status_code == 200
    tech_convs = tech_list.get_json()["conversations"]
    assert any(c["id"] == tech_conv_id for c in tech_convs)
    assert not any(c["id"] == eng_conv_id for c in tech_convs), "English conv must not appear in technical list"

    # List filtered by english_learning_assistant
    eng_list = client.get("/api/conversations?chatbot_id=english_learning_assistant", headers=alice_headers)
    assert eng_list.status_code == 200
    eng_convs = eng_list.get_json()["conversations"]
    assert any(c["id"] == eng_conv_id for c in eng_convs)
    assert not any(c["id"] == tech_conv_id for c in eng_convs), "Technical conv must not appear in english list"

    # Conversation Detail History: GET /api/conversations/<id>
    detail_res = client.get(f"/api/conversations/{eng_conv_id}", headers=alice_headers)
    assert detail_res.status_code == 200
    detail_json = detail_res.get_json()
    assert "conversation" in detail_json and "messages" in detail_json
    assert len(detail_json["messages"]) == 4
    assert detail_json["messages"][0]["content"] == turn1_question
    assert detail_json["messages"][3]["content"] == turn2_answer

    # Rename Conversation: PATCH /api/conversations/<id>/rename
    new_title = "Mastering Affect vs Effect (Advanced)"
    rename_res = client.patch(f"/api/conversations/{eng_conv_id}/rename", headers=alice_headers, json={
        "title": new_title
    })
    assert rename_res.status_code == 200
    assert rename_res.get_json()["conversation"]["title"] == new_title
    assert db.conversations.find_one({"_id": ObjectId(eng_conv_id)})["title"] == new_title

    # Delete Conversation & Cascade Delete: DELETE /api/conversations/<id>
    del_res = client.delete(f"/api/conversations/{eng_conv_id}", headers=alice_headers)
    assert del_res.status_code == 200
    assert db.conversations.find_one({"_id": ObjectId(eng_conv_id)}) is None
    assert db.messages.count_documents({"conversation_id": ObjectId(eng_conv_id)}) == 0

    print(" -> PASSED: Filtering by persona, full history detail, title rename, and message cascade deletion verified.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 6: Cross-User Security Boundary & Data Isolation (User A vs User B)
    # -------------------------------------------------------------------------------------------------
    print("\n[6] Testing Cross-User Security Boundary & Data Isolation...")
    # Register User B
    bob_reg = client.post("/api/auth/register", json={
        "name": "Bob Integration",
        "email": bob_email,
        "password": bob_password,
    })
    assert bob_reg.status_code == 201
    bob_token = bob_reg.get_json()["token"]
    bob_headers = {"Authorization": f"Bearer {bob_token}"}

    # User B attempts to access User A's technical conversation
    bob_get = client.get(f"/api/conversations/{tech_conv_id}", headers=bob_headers)
    assert bob_get.status_code == 404, f"Cross-user GET detail must return 404, got {bob_get.status_code}"

    # User B attempts to send message into User A's conversation
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        bob_send = client.post("/api/chat/message", headers=bob_headers, json={
            "conversation_id": tech_conv_id,
            "chatbot_id": "technical_assistant",
            "message": "Attempting cross-user breach message",
        })
        assert bob_send.status_code == 404, f"Cross-user message send must return 404, got {bob_send.status_code}"
        assert mock_openai.return_value.chat.completions.create.call_count == 0

    # User B attempts to rename User A's conversation
    bob_rename = client.patch(f"/api/conversations/{tech_conv_id}/rename", headers=bob_headers, json={
        "title": "Hacked Title"
    })
    assert bob_rename.status_code == 404
    assert db.conversations.find_one({"_id": ObjectId(tech_conv_id)})["title"] == "DSA Binary Search & Complexity"

    # User B attempts to delete User A's conversation
    bob_delete = client.delete(f"/api/conversations/{tech_conv_id}", headers=bob_headers)
    assert bob_delete.status_code == 404
    assert db.conversations.find_one({"_id": ObjectId(tech_conv_id)}) is not None

    # User B's conversation list is empty
    bob_list = client.get("/api/conversations", headers=bob_headers)
    assert bob_list.status_code == 200
    assert len(bob_list.get_json()["conversations"]) == 0

    print(" -> PASSED: Strict cross-user isolation confirmed across GET, POST message, PATCH rename, and DELETE.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 7: Authentication Protection, Genuine Expired Token & Tampered Token Rejection
    # -------------------------------------------------------------------------------------------------
    print("\n[7] Testing Authentication Enforcement, Genuine Expired JWT & Tampered Token Rejection...")
    # Missing Authorization header
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/conversations").status_code == 401
    assert client.post("/api/conversations", json={"chatbot_id": "technical_assistant"}).status_code == 401
    assert client.post("/api/chat/message", json={"conversation_id": tech_conv_id, "chatbot_id": "technical_assistant", "message": "Hi"}).status_code == 401

    # Malformed token format
    malformed_headers = {"Authorization": "Bearer not-a-valid-jwt-token"}
    assert client.get("/api/auth/me", headers=malformed_headers).status_code == 401
    assert client.get("/api/conversations", headers=malformed_headers).status_code == 401

    # Genuine expired token test (signed with valid key but exp in the past)
    expired_payload = {
        "sub": str(alice_id),
        "email": alice_email,
        "iat": datetime.now(timezone.utc) - timedelta(hours=2),
        "exp": datetime.now(timezone.utc) - timedelta(hours=1),
    }
    expired_token = jwt.encode(expired_payload, app.config["JWT_SECRET_KEY"], algorithm="HS256")
    expired_headers = {"Authorization": f"Bearer {expired_token}"}
    exp_res = client.get("/api/auth/me", headers=expired_headers)
    assert exp_res.status_code == 401
    assert exp_res.get_json()["error"] == "Token expired"
    assert "expired" in exp_res.get_json()["message"].lower()

    # Tampered / invalid signature token test
    bad_signature_headers = {"Authorization": f"Bearer {alice_token}invalid"}
    invalid_res = client.get("/api/auth/me", headers=bad_signature_headers)
    assert invalid_res.status_code == 401
    assert invalid_res.get_json()["error"] == "Invalid token"

    print(" -> PASSED: Protected endpoints strictly reject missing, malformed, expired, and tampered tokens with 401 JSON.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 8: Input Validation Contracts (Frontend-Backend Alignment)
    # -------------------------------------------------------------------------------------------------
    print("\n[8] Testing Input Validation & Constraints...")
    # Empty message rejection
    empty_msg = client.post("/api/chat/message", headers=alice_headers, json={
        "conversation_id": tech_conv_id,
        "chatbot_id": "technical_assistant",
        "message": "    ",
    })
    assert empty_msg.status_code == 400
    assert empty_msg.get_json()["error"] == "Empty message"

    # Message length > 8000 characters rejection
    too_long = "x" * 8001
    long_msg = client.post("/api/chat/message", headers=alice_headers, json={
        "conversation_id": tech_conv_id,
        "chatbot_id": "technical_assistant",
        "message": too_long,
    })
    assert long_msg.status_code == 400
    assert long_msg.get_json()["error"] == "Message too long"

    # Invalid chatbot persona rejection
    bad_bot = client.post("/api/conversations", headers=alice_headers, json={
        "chatbot_id": "cooking_assistant",
        "title": "Recipes",
    })
    assert bad_bot.status_code == 400
    assert bad_bot.get_json()["error"] == "Invalid chatbot_id"

    # Persona mismatch rejection (sending technical_assistant message to english conversation)
    eng_conv2 = client.post("/api/conversations", headers=alice_headers, json={
        "chatbot_id": "english_learning_assistant",
        "title": "Temp English",
    }).get_json()["conversation"]["id"]

    mismatch = client.post("/api/chat/message", headers=alice_headers, json={
        "conversation_id": eng_conv2,
        "chatbot_id": "technical_assistant",
        "message": "Write a quicksort in C++",
    })
    assert mismatch.status_code == 400
    assert mismatch.get_json()["error"] == "Persona mismatch"

    # Invalid title rename validation (empty / > 100 characters)
    assert client.patch(f"/api/conversations/{eng_conv2}/rename", headers=alice_headers, json={"title": " "}).status_code == 400
    assert client.patch(f"/api/conversations/{eng_conv2}/rename", headers=alice_headers, json={"title": "x" * 101}).status_code == 400

    # Cleanup temp conversation
    client.delete(f"/api/conversations/{eng_conv2}", headers=alice_headers)

    print(" -> PASSED: Empty messages, >8000 char limits, invalid bots, persona mismatches, and title lengths rejected with 400.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 9: Graceful AI Error Handling & User-Friendly Error Formatting
    # -------------------------------------------------------------------------------------------------
    print("\n[9] Testing AI Service Error Translation (Timeout, 429, Unhandled)...")
    # AI Timeout -> 504 with ai_timeout error code
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_openai.return_value.chat.completions.create.side_effect = APITimeoutError(
            request=httpx.Request("POST", "https://api.groq.com")
        )
        t_res = client.post("/api/chat/message", headers=alice_headers, json={
            "conversation_id": tech_conv_id,
            "chatbot_id": "technical_assistant",
            "message": "Generate complex graph algorithm",
        })
        assert t_res.status_code == 504
        t_json = t_res.get_json()
        assert t_json["error"] == "ai_timeout"
        assert "took too long" in t_json["message"].lower() or "timed out" in t_json["message"].lower()

    # AI Provider Rate Limit (429) -> 429 without exposing API keys
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        req = httpx.Request("POST", "https://api.groq.com")
        resp = httpx.Response(429, request=req)
        mock_openai.return_value.chat.completions.create.side_effect = RateLimitError(
            f"Rate limit exceeded for key {SECRET_API_KEY}", response=resp, body=None
        )
        rl_res = client.post("/api/chat/message", headers=alice_headers, json={
            "conversation_id": tech_conv_id,
            "chatbot_id": "technical_assistant",
            "message": "Another quick question",
        })
        assert rl_res.status_code == 429
        rl_json = rl_res.get_json()
        assert rl_json["error"] == "rate_limit_exceeded"
        assert SECRET_API_KEY not in rl_res.get_data(as_text=True)

    # Failed AI calls persist no unbacked user messages
    msgs_after_failures = db.messages.count_documents({"conversation_id": ObjectId(tech_conv_id)})
    # From Test 3, exactly 2 messages exist
    assert msgs_after_failures == 2, f"Failed AI calls must not persist stranded messages, got {msgs_after_failures}"

    print(" -> PASSED: 504 and 429 errors handled gracefully; secrets never exposed; no stranded user messages created.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 10: Complete Tear-Down & Final Cascade Cleanup in Journey
    # -------------------------------------------------------------------------------------------------
    print("\n[10] Testing Final Conversation Deletion & End-to-End User Cleanup...")
    # Delete Alice's remaining technical conversation
    del_tech = client.delete(f"/api/conversations/{tech_conv_id}", headers=alice_headers)
    assert del_tech.status_code == 200
    assert db.conversations.count_documents({"user_id": ObjectId(alice_id)}) == 0
    assert db.messages.count_documents({"user_id": ObjectId(alice_id)}) == 0

    print(" -> PASSED: Full lifecycle complete: registration, authentication, chat, rename, and cleanup verified end-to-end.")
    passed += 1

    return passed


if __name__ == "__main__":
    run_tests()
