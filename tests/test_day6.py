import os
import sys
from unittest.mock import patch, MagicMock

import httpx
from bson import ObjectId
from openai import APITimeoutError, APIConnectionError, RateLimitError, APIStatusError

# Ensure backend directory is in path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import Config
from app.extensions import limiter
from app.models.db_init import create_database_indexes

SECRET_API_KEY = "sk-test-secret-do-not-leak-12345"

DAY6_TEST_EMAILS = [
    "day6_alice@testexample.com",
    "day6_bob@testexample.com",
    "day6_charlie@testexample.com",
    "day6_dave@testexample.com",
]


class TestConfig(Config):
    """Isolated test configuration: test database, test secrets, generous default limits."""
    MONGO_DB_NAME = "techbot_test_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-32-bytes-long-super-safe"
    SECRET_KEY = "test-secret-key-32-bytes-long-super-safe"
    AI_API_KEY = SECRET_API_KEY
    TESTING = True
    RATELIMIT_ENABLED = True
    RATELIMIT_STORAGE_URI = "memory://"
    RATE_LIMIT_LOGIN = "50 per minute"
    RATE_LIMIT_REGISTER = "50 per minute"
    RATE_LIMIT_CHAT = "50 per minute"


def cleanup_day6_data(db, emails):
    """Delete ONLY the exact Day 6 test users and their conversations/messages."""
    users = list(db.users.find({"email": {"$in": emails}}, {"_id": 1}))
    user_ids = [u["_id"] for u in users]
    if not user_ids:
        return
    conv_ids = [c["_id"] for c in db.conversations.find({"user_id": {"$in": user_ids}}, {"_id": 1})]
    if conv_ids:
        db.messages.delete_many({"conversation_id": {"$in": conv_ids}})
    db.messages.delete_many({"user_id": {"$in": user_ids}})
    db.conversations.delete_many({"user_id": {"$in": user_ids}})
    db.users.delete_many({"_id": {"$in": user_ids}})


def verify_day6_cleanup(db, emails, user_ids, conv_ids):
    assert db.users.count_documents({"email": {"$in": emails}}) == 0, "Day 6 test users remain"
    if user_ids:
        assert db.conversations.count_documents({"user_id": {"$in": user_ids}}) == 0, "Day 6 conversations remain"
    filters = []
    if conv_ids:
        filters.append({"conversation_id": {"$in": conv_ids}})
    if user_ids:
        filters.append({"user_id": {"$in": user_ids}})
    if filters:
        assert db.messages.count_documents({"$or": filters}) == 0, "Day 6 messages remain"


def make_provider_error(cls, status, message="provider failure"):
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(status, request=request)
    return cls(message, response=response, body=None)


def run_tests():
    print("=== STARTING DAY 6 BACKEND TEST SUITE (DATABASE: techbot_test_db) ===")
    app = create_app(TestConfig)
    client = app.test_client()

    from app import mongo_client
    if mongo_client is None:
        print("[FAIL] MongoDB client is not connected.")
        sys.exit(1)

    db = mongo_client["techbot_test_db"]
    assert db.name == "techbot_test_db", f"Unsafe database name: {db.name}"

    cleanup_day6_data(db, DAY6_TEST_EMAILS)
    passed = 0
    try:
        passed = _run_assertions(app, client, db)
    finally:
        users = list(db.users.find({"email": {"$in": DAY6_TEST_EMAILS}}, {"_id": 1}))
        user_ids = [u["_id"] for u in users]
        conv_ids = [c["_id"] for c in db.conversations.find({"user_id": {"$in": user_ids}}, {"_id": 1})] if user_ids else []
        cleanup_day6_data(db, DAY6_TEST_EMAILS)
        verify_day6_cleanup(db, DAY6_TEST_EMAILS, user_ids, conv_ids)
        print("[PASS] Verified: 0 Day 6 test users, conversations and messages remain after cleanup.")

    print("\n==================================================")
    print(f"ALL {passed}/12 DAY 6 TESTS PASSED SUCCESSFULLY!")
    print("==================================================")


def _run_assertions(app, client, db):
    passed = 0
    limiter.reset()

    # --- Setup: users + conversation -------------------------------------------------------
    reg = client.post("/api/auth/register", json={"name": "Alice Six", "email": DAY6_TEST_EMAILS[0], "password": "Password123!"})
    assert reg.status_code == 201, reg.data
    headers = {"Authorization": f"Bearer {reg.get_json()['token']}"}
    alice_id = reg.get_json()["user"]["id"]
    conv = client.post("/api/conversations", headers=headers, json={"chatbot_id": "technical_assistant", "title": "Day 6"})
    assert conv.status_code == 201
    conv_id = conv.get_json()["conversation"]["id"]

    def chat(text="What is a stack?"):
        return client.post("/api/chat/message", headers=headers, json={
            "conversation_id": conv_id, "chatbot_id": "technical_assistant", "message": text
        })

    def messages_in_conv():
        return db.messages.count_documents({"conversation_id": ObjectId(conv_id)})

    def assert_safe_body(res):
        text = res.get_data(as_text=True)
        assert SECRET_API_KEY not in text, "API key leaked in response"
        assert "Traceback" not in text and "File \"" not in text, "Stack trace leaked in response"
        body = res.get_json()
        assert body and "error" in body and "message" in body, f"Unstructured error body: {text}"

    # --- Test 1: AI timeout ------------------------------------------------------------
    print("[1] Testing AI Provider Timeout Handling...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_openai.return_value.chat.completions.create.side_effect = APITimeoutError(request=httpx.Request("POST", "https://x"))
        res = chat()
    assert res.status_code == 504, res.data
    assert res.get_json()["error"] == "ai_timeout"
    assert_safe_body(res)
    print(" -> PASSED: Timeout returns 504 ai_timeout with a user-friendly message.")
    passed += 1

    # --- Test 2: AI connection failure -----------------------------------------------------
    print("[2] Testing AI Provider Connection Failure...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_openai.return_value.chat.completions.create.side_effect = APIConnectionError(request=httpx.Request("POST", "https://x"))
        res = chat()
    assert res.status_code == 502, res.data
    assert res.get_json()["error"] == "ai_connection_error"
    assert_safe_body(res)
    print(" -> PASSED: Connection failure returns 502 ai_connection_error.")
    passed += 1

    # --- Test 3: Provider 429 ----------------------------------------------------------
    print("[3] Testing Groq HTTP 429 Rate-Limit Response Handling...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_openai.return_value.chat.completions.create.side_effect = make_provider_error(
            RateLimitError, 429, f"Rate limit reached for key {SECRET_API_KEY}")
        res = chat()
    assert res.status_code == 429, res.data
    assert res.get_json()["error"] == "rate_limit_exceeded"
    assert_safe_body(res)
    print(" -> PASSED: Provider 429 returns 429 rate_limit_exceeded without leaking the provider message or key.")
    passed += 1

    # --- Test 4: Missing API key ---------------------------------------------------------
    print("[4] Testing Missing API Key Handling...")
    with patch.dict(app.config, {"AI_API_KEY": ""}):
        res = chat()
    assert res.status_code == 503, res.data
    body = res.get_json()
    assert body["error"] == "ai_unconfigured"
    assert "AI_API_KEY" not in body["message"], "Internal env var name leaked to client"
    assert_safe_body(res)
    print(" -> PASSED: Missing key returns 503 ai_unconfigured with no internal details.")
    passed += 1

    # --- Test 5: Invalid provider responses and generic 5xx -------------------------------
    print("[5] Testing Invalid Provider Responses & Provider 5xx Errors...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_openai.return_value.chat.completions.create.side_effect = make_provider_error(
            APIStatusError, 500, f"upstream exploded {SECRET_API_KEY}")
        res = chat()
        assert res.status_code == 502 and res.get_json()["error"] == "ai_provider_error", res.data
        assert_safe_body(res)

        mock_openai.return_value.chat.completions.create.side_effect = None
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[])
        res = chat()
        assert res.status_code == 502 and res.get_json()["error"] == "empty_ai_response", res.data

        blank_choice = MagicMock()
        blank_choice.message.content = "   "
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[blank_choice])
        res = chat()
        assert res.status_code == 502 and res.get_json()["error"] == "empty_ai_response", res.data

        mock_openai.return_value.chat.completions.create.return_value = None
        mock_openai.return_value.chat.completions.create.side_effect = RuntimeError(f"boom {SECRET_API_KEY}")
        res = chat()
        assert res.status_code == 502 and res.get_json()["error"] == "ai_unexpected_error", res.data
        assert_safe_body(res)
    print(" -> PASSED: Provider 5xx, empty choices, blank content and unexpected errors map to safe 502 responses.")
    passed += 1

    # --- Test 6: Failures never create duplicate / partial messages --------------------
    print("[6] Testing Failed AI Calls Persist No Messages (Safe Manual Retry)...")
    assert messages_in_conv() == 0, f"Failed AI calls left {messages_in_conv()} message(s) in MongoDB"
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        choice = MagicMock()
        choice.message.content = "A stack is a LIFO structure."
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[choice])
        res = chat()
        assert res.status_code == 200, res.data
        calls = mock_openai.return_value.chat.completions.create.call_count
        assert calls == 1, f"Expected exactly one provider call, got {calls}"
    assert messages_in_conv() == 2, "A single successful retry must persist exactly one user + one assistant message"
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_openai.assert_not_called()
    assert app.config.get("AI_MAX_RETRIES") == 0, "SDK automatic retries must default to 0"
    print(" -> PASSED: Failed calls saved nothing; manual retry saved exactly 2 messages; SDK auto-retries default to 0.")
    passed += 1

    # --- Test 7: Rate limiting on login ----------------------------------------------------
    print("[7] Testing Rate Limiting on Login...")
    limiter.reset()
    with patch.dict(app.config, {"RATE_LIMIT_LOGIN": "3 per minute"}):
        statuses = []
        for _ in range(4):
            r = client.post("/api/auth/login", json={"email": DAY6_TEST_EMAILS[0], "password": "WrongPassword!"})
            statuses.append(r.status_code)
        assert statuses[:3] == [401, 401, 401], statuses
        assert statuses[3] == 429, statuses
        body = r.get_json()
        assert body["error"] == "rate_limit_exceeded" and "wait" in body["message"].lower()
        assert r.headers.get("Retry-After"), "Retry-After header missing on 429"
    limiter.reset()
    print(f" -> PASSED: Login statuses {statuses}; 429 JSON body and Retry-After header returned.")
    passed += 1

    # --- Test 8: Rate limiting on registration ---------------------------------------------
    print("[8] Testing Rate Limiting on Registration...")
    with patch.dict(app.config, {"RATE_LIMIT_REGISTER": "2 per minute"}):
        statuses = []
        for i, email in enumerate(DAY6_TEST_EMAILS[1:4]):
            r = client.post("/api/auth/register", json={"name": f"User {i}", "email": email, "password": "Password123!"})
            statuses.append(r.status_code)
        assert statuses == [201, 201, 429], statuses
        assert r.get_json()["error"] == "rate_limit_exceeded"
        assert db.users.count_documents({"email": DAY6_TEST_EMAILS[3]}) == 0, "Rate-limited registration must not create a user"
    limiter.reset()
    print(f" -> PASSED: Registration statuses {statuses}; blocked request created no user.")
    passed += 1

    # --- Test 9: Rate limiting on AI chat --------------------------------------------------
    print("[9] Testing Rate Limiting on AI Chat (provider is not called when limited)...")
    with patch.dict(app.config, {"RATE_LIMIT_CHAT": "2 per minute"}), \
         patch("app.services.ai_service.OpenAI") as mock_openai:
        choice = MagicMock()
        choice.message.content = "Reply."
        create = mock_openai.return_value.chat.completions.create
        create.return_value = MagicMock(choices=[choice])
        statuses = [chat(f"Message {i}").status_code for i in range(3)]
        assert statuses == [200, 200, 429], statuses
        assert create.call_count == 2, f"Provider must not be called for rate-limited request, calls={create.call_count}"
    limiter.reset()
    print(f" -> PASSED: Chat statuses {statuses}; provider called only twice.")
    passed += 1

    # --- Test 10: Normal use is not blocked / config is isolated -------------------------------
    print("[10] Testing Default Limits Do Not Block Normal Use & Disabled Flag Works...")
    limiter.reset()
    for _ in range(5):
        r = client.post("/api/auth/login", json={"email": DAY6_TEST_EMAILS[0], "password": "Password123!"})
        assert r.status_code == 200, r.data
    assert Config.RATELIMIT_ENABLED in (True, False)
    limiter.enabled = False
    try:
        with patch.dict(app.config, {"RATE_LIMIT_LOGIN": "1 per minute"}):
            codes = [client.post("/api/auth/login", json={"email": DAY6_TEST_EMAILS[0], "password": "Password123!"}).status_code for _ in range(3)]
        assert codes == [200, 200, 200], codes
    finally:
        limiter.enabled = True
        limiter.reset()
    print(" -> PASSED: 5 normal logins succeed; limiter can be disabled without code changes.")
    passed += 1

    # --- Test 11: MongoDB indexes -----------------------------------------------------------
    print("[11] Testing MongoDB Index Creation, Idempotency & Query Plans...")
    def index_map(coll):
        return {i["name"]: list(i["key"].items()) for i in coll.list_indexes()}

    before = {c: index_map(db[c]) for c in ("users", "conversations", "messages")}
    ok, _msg = create_database_indexes(db)  # second call must be a no-op
    assert ok is True
    after = {c: index_map(db[c]) for c in ("users", "conversations", "messages")}
    assert before == after, "Re-running index creation changed the indexes (duplicates created?)"
    assert "idx_users_email_unique" in after["users"]
    assert after["conversations"]["idx_conversations_user_created"] == [("user_id", 1), ("created_at", -1)]
    assert after["conversations"]["idx_conversations_chatbot_id"] == [("chatbot_id", 1)]
    assert after["conversations"]["idx_conversations_user_chatbot_created"] == [("user_id", 1), ("chatbot_id", 1), ("created_at", -1)]
    assert after["messages"]["idx_messages_conversation_created"] == [("conversation_id", 1), ("created_at", 1)]
    for coll, idxs in after.items():
        keys = [tuple(v) for v in idxs.values()]
        assert len(keys) == len(set(keys)), f"Duplicate index key patterns on {coll}"

    hist_plan = str(db.messages.find(
        {"conversation_id": ObjectId(conv_id), "user_id": ObjectId(alice_id)}, {"sender": 1, "content": 1}
    ).sort("created_at", -1).limit(20).explain()["queryPlanner"]["winningPlan"])
    assert "IXSCAN" in hist_plan and "COLLSCAN" not in hist_plan, f"History query is not index-backed: {hist_plan}"
    list_plan = str(db.conversations.find(
        {"user_id": ObjectId(alice_id), "chatbot_id": "technical_assistant"}
    ).sort("created_at", -1).explain()["queryPlanner"]["winningPlan"])
    assert "IXSCAN" in list_plan and "COLLSCAN" not in list_plan, f"Conversation list is not index-backed: {list_plan}"
    print(" -> PASSED: Indexes present, idempotent, no duplicate key patterns; history and list queries use IXSCAN.")
    passed += 1

    # --- Test 12: Regression + projections + JSON errors ----------------------------------------
    print("[12] Testing Auth/Conversation Regression, Projections & Safe JSON Errors...")
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200 and "password_hash" not in me.get_data(as_text=True)
    from app.models.user_model import UserModel
    assert "password_hash" not in UserModel.find_by_id(db, alice_id), "find_by_id must project out password_hash"
    assert "password_hash" in UserModel.find_by_email(db, DAY6_TEST_EMAILS[0]), "Login lookup must still return the hash"

    renamed = client.patch(f"/api/conversations/{conv_id}/rename", headers=headers, json={"title": "Renamed Day 6"})
    assert renamed.status_code == 200 and renamed.get_json()["conversation"]["title"] == "Renamed Day 6"
    listed = client.get("/api/conversations?chatbot_id=technical_assistant", headers=headers)
    assert listed.status_code == 200 and any(c["id"] == conv_id for c in listed.get_json()["conversations"])
    detail = client.get(f"/api/conversations/{conv_id}", headers=headers)
    assert detail.status_code == 200
    detail_messages = detail.get_json()["messages"]
    assert len(detail_messages) == 6, f"Expected 6 messages (3 turns), got {len(detail_messages)}"
    assert all("id" in m and "content" in m and "sender" in m for m in detail_messages)

    nf = client.get("/api/does-not-exist")
    assert nf.status_code == 404 and nf.get_json()["error"] == "not_found"
    na = client.delete("/api/auth/login")
    assert na.status_code == 405 and na.get_json()["error"] == "method_not_allowed"
    assert client.post("/api/chat/message", json={"conversation_id": conv_id}).status_code == 401

    # Unexpected exceptions return a generic 500 without internals
    app.config["PROPAGATE_EXCEPTIONS"] = False
    with patch("app.middleware.auth_middleware.decode_jwt_token", side_effect=RuntimeError(f"auth failure {SECRET_API_KEY}")):
        err = client.get("/api/conversations", headers=headers)
    assert err.status_code == 500
    assert SECRET_API_KEY not in err.get_data(as_text=True) and "Traceback" not in err.get_data(as_text=True)

    delete = client.delete(f"/api/conversations/{conv_id}", headers=headers)
    assert delete.status_code == 200 and messages_in_conv() == 0
    print(" -> PASSED: Auth, list, rename, detail, delete intact; hash projected out; 404/405/500 return safe JSON.")
    passed += 1

    return passed


if __name__ == "__main__":
    run_tests()
