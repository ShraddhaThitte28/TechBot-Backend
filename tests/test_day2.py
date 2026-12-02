import os
import sys

# Ensure backend directory is in path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import Config

class TestConfig(Config):
    # Strictly isolated test database to protect development data in techbot_db
    MONGO_DB_NAME = "techbot_test_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-32-bytes-long-super-safe"
    SECRET_KEY = "test-secret-key-32-bytes-long-super-safe"
    TESTING = True

def run_tests():
    print("=== STARTING DAY 2 BACKEND TEST SUITE (DATABASE: techbot_test_db) ===")
    app = create_app(TestConfig)
    client = app.test_client()

    from app import mongo_client
    if mongo_client is None:
        print("[FAIL] MongoDB client is not connected. Ensure MongoDB is running.")
        sys.exit(1)

    # Use exclusively the test database
    db = mongo_client["techbot_test_db"]

    # Verify we are definitely NOT operating on the production/development database
    assert db.name == "techbot_test_db", f"Unsafe database name: {db.name}"

    # Safe targeted test cleanup: removes ONLY records belonging to test users
    test_emails = ["jane@testexample.com", "bob@testexample.com"]
    test_users = list(db.users.find({"email": {"$in": test_emails}}, {"_id": 1}))
    test_user_ids = [u["_id"] for u in test_users]

    if test_user_ids:
        # Find conversations owned by test users
        test_convs = list(db.conversations.find({"user_id": {"$in": test_user_ids}}, {"_id": 1}))
        test_conv_ids = [c["_id"] for c in test_convs]

        # Delete messages associated with test conversations
        if test_conv_ids:
            db.messages.delete_many({"conversation_id": {"$in": test_conv_ids}})

        # Delete conversations owned by test users
        db.conversations.delete_many({"user_id": {"$in": test_user_ids}})

        # Delete the test users
        db.users.delete_many({"_id": {"$in": test_user_ids}})

    print("[1] Testing User Registration...")
    reg_payload = {
        "name": "Jane Doe",
        "email": "jane@testexample.com",
        "password": "Password123!"
    }
    res = client.post("/api/auth/register", json=reg_payload)
    assert res.status_code == 201, f"Expected 201, got {res.status_code}: {res.get_json()}"
    data = res.get_json()
    assert "token" in data, "Token missing in registration"
    assert data["user"]["email"] == "jane@testexample.com"
    token_user1 = data["token"]
    user1_id = data["user"]["id"]
    print(" -> PASSED: Registration succeeded with valid JWT.")

    print("[2] Verifying Password Hashing...")
    stored_user = db.users.find_one({"email": "jane@testexample.com"})
    assert stored_user is not None
    assert "password_hash" in stored_user
    assert stored_user["password_hash"] != "Password123!", "Plaintext password stored!"
    assert stored_user["password_hash"].startswith("$2b$") or stored_user["password_hash"].startswith("$2a$"), "Not a valid bcrypt hash"
    print(" -> PASSED: Password properly hashed with bcrypt.")

    print("[3] Testing Duplicate Email Registration...")
    res_dup = client.post("/api/auth/register", json=reg_payload)
    assert res_dup.status_code == 409, f"Expected 409 for duplicate, got {res_dup.status_code}"
    print(" -> PASSED: Duplicate email correctly rejected with 409.")

    print("[4] Testing User Login with Valid Credentials...")
    login_payload = {
        "email": "jane@testexample.com",
        "password": "Password123!"
    }
    res_login = client.post("/api/auth/login", json=login_payload)
    assert res_login.status_code == 200, f"Expected 200, got {res_login.status_code}"
    login_data = res_login.get_json()
    assert "token" in login_data
    assert login_data["user"]["email"] == "jane@testexample.com"
    print(" -> PASSED: Login succeeded with valid token.")

    print("[5] Testing User Login with Invalid Credentials...")
    bad_login = {
        "email": "jane@testexample.com",
        "password": "WrongPassword!"
    }
    res_bad = client.post("/api/auth/login", json=bad_login)
    assert res_bad.status_code == 401, f"Expected 401, got {res_bad.status_code}"
    print(" -> PASSED: Bad password rejected with 401.")

    print("[6] Testing GET /api/auth/me with Valid Token...")
    headers1 = {"Authorization": f"Bearer {token_user1}"}
    res_me = client.get("/api/auth/me", headers=headers1)
    assert res_me.status_code == 200, f"Expected 200, got {res_me.status_code}"
    me_data = res_me.get_json()
    assert me_data["user"]["email"] == "jane@testexample.com"
    assert "password_hash" not in me_data["user"], "password_hash leaked in response!"
    print(" -> PASSED: /api/auth/me succeeded and password_hash is not exposed.")

    print("[7] Testing Protected Endpoints without Token or Malformed Token...")
    res_no_token = client.get("/api/auth/me")
    assert res_no_token.status_code == 401, f"Expected 401 for no token, got {res_no_token.status_code}"
    res_bad_token = client.get("/api/auth/me", headers={"Authorization": "Bearer invalid.token.value"})
    assert res_bad_token.status_code == 401, f"Expected 401 for invalid token, got {res_bad_token.status_code}"
    # Verify client receives safe generic message, not raw trace
    assert "Token verification failed" in res_bad_token.get_json()["message"]
    print(" -> PASSED: Unauthorized requests safely rejected with generic 401 responses.")

    print("[8] Testing Conversation Creation for Both Chatbot IDs...")
    # Chatbot 1: technical_assistant
    conv_tech = {
        "chatbot_id": "technical_assistant",
        "title": "Python Data Structures"
    }
    res_conv1 = client.post("/api/conversations", json=conv_tech, headers=headers1)
    assert res_conv1.status_code == 201, f"Expected 201, got {res_conv1.status_code}: {res_conv1.get_json()}"
    conv1_id = res_conv1.get_json()["conversation"]["id"]
    assert res_conv1.get_json()["conversation"]["chatbot_id"] == "technical_assistant"

    # Chatbot 2: english_learning_assistant
    conv_eng = {
        "chatbot_id": "english_learning_assistant",
        "title": "Grammar Tenses Practice"
    }
    res_conv2 = client.post("/api/conversations", json=conv_eng, headers=headers1)
    assert res_conv2.status_code == 201, f"Expected 201, got {res_conv2.status_code}"
    conv2_id = res_conv2.get_json()["conversation"]["id"]
    assert res_conv2.get_json()["conversation"]["chatbot_id"] == "english_learning_assistant"
    print(" -> PASSED: Created conversations for both approved chatbot personas.")

    print("[9] Testing Conversation Creation with Invalid Chatbot ID...")
    res_invalid_bot = client.post("/api/conversations", json={"chatbot_id": "math_bot"}, headers=headers1)
    assert res_invalid_bot.status_code == 400, f"Expected 400 for invalid chatbot, got {res_invalid_bot.status_code}"
    print(" -> PASSED: Invalid chatbot ID properly rejected with 400.")

    print("[10] Testing Conversation Retrieval & Filtering by Chatbot ID...")
    res_all_convs = client.get("/api/conversations", headers=headers1)
    assert res_all_convs.status_code == 200
    assert res_all_convs.get_json()["count"] == 2

    res_tech_only = client.get("/api/conversations?chatbot_id=technical_assistant", headers=headers1)
    assert res_tech_only.status_code == 200
    assert res_tech_only.get_json()["count"] == 1
    assert res_tech_only.get_json()["conversations"][0]["chatbot_id"] == "technical_assistant"

    res_eng_only = client.get("/api/conversations?chatbot_id=english_learning_assistant", headers=headers1)
    assert res_eng_only.status_code == 200
    assert res_eng_only.get_json()["count"] == 1
    assert res_eng_only.get_json()["conversations"][0]["chatbot_id"] == "english_learning_assistant"
    print(" -> PASSED: Retrieved conversations and filtered accurately by chatbot_id.")

    print("[11] Testing User Isolation (Cross-User Security Boundary)...")
    # Register second user
    reg_user2 = {
        "name": "Bob Smith",
        "email": "bob@testexample.com",
        "password": "Password456!"
    }
    res_u2 = client.post("/api/auth/register", json=reg_user2)
    token_user2 = res_u2.get_json()["token"]
    headers2 = {"Authorization": f"Bearer {token_user2}"}

    # User 2 list conversations -> should be empty
    res_u2_convs = client.get("/api/conversations", headers=headers2)
    assert res_u2_convs.get_json()["count"] == 0, "User 2 can see User 1's conversations!"

    # User 2 attempts to fetch User 1's conversation by ID
    res_u2_steals = client.get(f"/api/conversations/{conv1_id}", headers=headers2)
    assert res_u2_steals.status_code == 404, f"Expected 404 for cross-user access, got {res_u2_steals.status_code}"
    print(" -> PASSED: Strict cross-user data isolation verified (404 returned on cross-tenant access).")

    print("[12] Testing Database Indexes on techbot_test_db...")
    user_indexes = list(db.users.list_indexes())
    user_index_names = [idx["name"] for idx in user_indexes]
    assert "idx_users_email_unique" in user_index_names, "Unique email index missing on users!"

    conv_indexes = list(db.conversations.list_indexes())
    conv_index_names = [idx["name"] for idx in conv_indexes]
    assert "idx_conversations_user_created" in conv_index_names, "User-created index missing on conversations!"
    assert "idx_conversations_chatbot_id" in conv_index_names, "Chatbot_id index missing on conversations!"

    msg_indexes = list(db.messages.list_indexes())
    msg_index_names = [idx["name"] for idx in msg_indexes]
    assert "idx_messages_conversation_created" in msg_index_names, "Index missing on messages!"
    print(" -> PASSED: All specified MongoDB indexes successfully created and verified on techbot_test_db.")

    print("=== ALL 12 TEST SUITES PASSED SUCCESSFULLY ON techbot_test_db! ===")

if __name__ == "__main__":
    run_tests()
