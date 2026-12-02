import os
import sys
from datetime import datetime, timezone
from bson import ObjectId

# Ensure backend directory is in path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import Config

class TestConfig(Config):
    MONGO_DB_NAME = "techbot_test_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-32-bytes-long-super-safe"
    SECRET_KEY = "test-secret-key-32-bytes-long-super-safe"
    AI_API_KEY = "test-mock-api-key"
    TESTING = True

DAY5_TEST_EMAILS = [
    "day5_alice@testexample.com",
    "day5_bob@testexample.com",
    "day5_charlie@testexample.com",
]


def cleanup_day5_data(db, emails):
    """Delete ONLY the exact Day 5 test users, plus their conversations and messages (in that dependency order)."""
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


def verify_day5_cleanup(db, emails, user_ids, conv_ids):
    remaining_users = db.users.count_documents({"email": {"$in": emails}})
    remaining_convs = db.conversations.count_documents({"user_id": {"$in": user_ids}}) if user_ids else 0
    msg_filters = []
    if conv_ids:
        msg_filters.append({"conversation_id": {"$in": conv_ids}})
    if user_ids:
        msg_filters.append({"user_id": {"$in": user_ids}})
    remaining_msgs = db.messages.count_documents({"$or": msg_filters}) if msg_filters else 0
    assert remaining_users == 0, f"Expected 0 Day 5 test users remaining, found {remaining_users}"
    assert remaining_convs == 0, f"Expected 0 Day 5 test conversations remaining, found {remaining_convs}"
    assert remaining_msgs == 0, f"Expected 0 Day 5 test messages remaining, found {remaining_msgs}"


def run_tests():
    print("=== STARTING DAY 5 BACKEND TEST SUITE (DATABASE: techbot_test_db) ===")
    app = create_app(TestConfig)
    client = app.test_client()

    from app import mongo_client
    if mongo_client is None:
        print("[FAIL] MongoDB client is not connected.")
        sys.exit(1)

    db = mongo_client["techbot_test_db"]
    assert db.name == "techbot_test_db", f"Unsafe database name: {db.name}"

    test_emails = DAY5_TEST_EMAILS
    cleanup_day5_data(db, test_emails)  # start from a clean slate (exact Day 5 emails only)

    passed_tests = 0
    try:
        passed_tests = _run_assertions(client, db, test_emails)
    finally:
        # Always runs, even if an assertion above failed: re-query exact emails, then clean up
        final_users = list(db.users.find({"email": {"$in": test_emails}}, {"_id": 1}))
        final_user_ids = [u["_id"] for u in final_users]
        final_conv_ids = [
            c["_id"] for c in db.conversations.find({"user_id": {"$in": final_user_ids}}, {"_id": 1})
        ] if final_user_ids else []
        cleanup_day5_data(db, test_emails)
        verify_day5_cleanup(db, test_emails, final_user_ids, final_conv_ids)
        print("[PASS] Verified: 0 Day 5 test users, conversations and messages remain after cleanup.")

    print("\n==================================================")
    print(f"ALL {passed_tests}/10 DAY 5 TESTS PASSED SUCCESSFULLY!")
    print("==================================================")


def _run_assertions(client, db, test_emails):
    passed_tests = 0

    # -------------------------------------------------------------
    # Test 1: User Registration via API (POST /api/auth/register)
    # -------------------------------------------------------------
    print("\n--- Test 1: User Registration via API ---")
    reg_res = client.post("/api/auth/register", json={
        "name": "Alice Tester",
        "email": "day5_alice@testexample.com",
        "password": "Password123!"
    })
    assert reg_res.status_code == 201, f"Expected 201, got {reg_res.status_code}: {reg_res.data}"
    reg_data = reg_res.get_json()
    assert "token" in reg_data, "Token must be returned upon registration"
    assert "user" in reg_data, "User info must be returned upon registration"
    assert reg_data["user"]["email"] == "day5_alice@testexample.com"
    assert "password" not in reg_data["user"], "Password must never be exposed"
    alice_token = reg_data["token"]
    alice_headers = {"Authorization": f"Bearer {alice_token}"}
    alice_id = reg_data["user"]["id"]
    print("[PASS] Test 1: User registered successfully with JWT token returned.")
    passed_tests += 1

    # -------------------------------------------------------------
    # Test 2: User Login and Profile Fetch (POST /api/auth/login & GET /api/auth/me)
    # -------------------------------------------------------------
    print("\n--- Test 2: User Login and Profile Fetch ---")
    login_res = client.post("/api/auth/login", json={
        "email": "day5_alice@testexample.com",
        "password": "Password123!"
    })
    assert login_res.status_code == 200, f"Expected 200, got {login_res.status_code}: {login_res.data}"
    login_data = login_res.get_json()
    assert "token" in login_data, "Token must be returned on login"

    me_res = client.get("/api/auth/me", headers=alice_headers)
    assert me_res.status_code == 200, f"Expected 200, got {me_res.status_code}: {me_res.data}"
    me_data = me_res.get_json()
    assert me_data["user"]["id"] == alice_id
    assert me_data["user"]["email"] == "day5_alice@testexample.com"

    me_unauth = client.get("/api/auth/me")
    assert me_unauth.status_code == 401, f"Expected 401 without token, got {me_unauth.status_code}"
    print("[PASS] Test 2: Login and authenticated /api/auth/me session check verified.")
    passed_tests += 1

    # Register second user (Bob) for cross-user tests
    bob_res = client.post("/api/auth/register", json={
        "name": "Bob Tester",
        "email": "day5_bob@testexample.com",
        "password": "Password456!"
    })
    bob_token = bob_res.get_json()["token"]
    bob_headers = {"Authorization": f"Bearer {bob_token}"}
    bob_id = bob_res.get_json()["user"]["id"]

    # -------------------------------------------------------------
    # Test 3: Unauthorized Access to Rename and Delete without Token
    # -------------------------------------------------------------
    print("\n--- Test 3: Unauthorized Access to Rename & Delete ---")
    fake_conv_id = str(ObjectId())
    rename_unauth = client.patch(f"/api/conversations/{fake_conv_id}/rename", json={"title": "Test Title"})
    assert rename_unauth.status_code == 401, f"Expected 401 for rename without token, got {rename_unauth.status_code}"

    delete_unauth = client.delete(f"/api/conversations/{fake_conv_id}")
    assert delete_unauth.status_code == 401, f"Expected 401 for delete without token, got {delete_unauth.status_code}"
    print("[PASS] Test 3: Unauthenticated rename and delete rejected with 401.")
    passed_tests += 1

    # -------------------------------------------------------------
    # Test 4: Conversation Creation for Both Personas
    # -------------------------------------------------------------
    print("\n--- Test 4: Conversation Creation for Both Personas ---")
    c1_res = client.post("/api/conversations", headers=alice_headers, json={
        "chatbot_id": "technical_assistant",
        "title": "Python Data Structures"
    })
    assert c1_res.status_code == 201, f"Expected 201, got {c1_res.status_code}"
    c1_id = c1_res.get_json()["conversation"]["id"]

    c2_res = client.post("/api/conversations", headers=alice_headers, json={
        "chatbot_id": "english_learning_assistant",
        "title": "Grammar Tenses Practice"
    })
    assert c2_res.status_code == 201, f"Expected 201, got {c2_res.status_code}"
    c2_id = c2_res.get_json()["conversation"]["id"]

    invalid_bot = client.post("/api/conversations", headers=alice_headers, json={
        "chatbot_id": "random_bot",
        "title": "Invalid Bot Test"
    })
    assert invalid_bot.status_code == 400, f"Expected 400 for invalid chatbot_id, got {invalid_bot.status_code}"
    print("[PASS] Test 4: Both assistant conversations created; invalid assistant rejected.")
    passed_tests += 1

    # -------------------------------------------------------------
    # Test 5: Conversation Renaming with Valid Title
    # -------------------------------------------------------------
    print("\n--- Test 5: Conversation Renaming with Valid Title ---")
    new_title = "Advanced Python Algorithms & Trees"
    rename_res = client.patch(f"/api/conversations/{c1_id}/rename", headers=alice_headers, json={
        "title": new_title
    })
    assert rename_res.status_code == 200, f"Expected 200, got {rename_res.status_code}: {rename_res.data}"
    rename_data = rename_res.get_json()
    assert rename_data["conversation"]["title"] == new_title, "Title was not updated in response"

    # Verify directly in MongoDB
    db_conv = db.conversations.find_one({"_id": ObjectId(c1_id)})
    assert db_conv["title"] == new_title, "Title was not updated in MongoDB"
    print(f"[PASS] Test 5: Conversation renamed successfully to '{new_title}'.")
    passed_tests += 1

    # -------------------------------------------------------------
    # Test 6: Conversation Renaming Validation (Empty / Too Long)
    # -------------------------------------------------------------
    print("\n--- Test 6: Conversation Renaming Validation ---")
    empty_title_res = client.patch(f"/api/conversations/{c1_id}/rename", headers=alice_headers, json={
        "title": "   "
    })
    assert empty_title_res.status_code == 400, f"Expected 400 for empty title, got {empty_title_res.status_code}"

    long_title = "x" * 101
    long_title_res = client.patch(f"/api/conversations/{c1_id}/rename", headers=alice_headers, json={
        "title": long_title
    })
    assert long_title_res.status_code == 400, f"Expected 400 for >100 char title, got {long_title_res.status_code}"

    missing_body = client.patch(f"/api/conversations/{c1_id}/rename", headers=alice_headers, json={})
    assert missing_body.status_code == 400, f"Expected 400 for missing title, got {missing_body.status_code}"
    print("[PASS] Test 6: Empty, overly long, and missing titles properly rejected with 400.")
    passed_tests += 1

    # -------------------------------------------------------------
    # Test 7: Cross-User Isolation on Rename
    # -------------------------------------------------------------
    print("\n--- Test 7: Cross-User Isolation on Rename ---")
    # Bob attempts to rename Alice's conversation
    bob_rename_res = client.patch(f"/api/conversations/{c1_id}/rename", headers=bob_headers, json={
        "title": "Hacked Title By Bob"
    })
    assert bob_rename_res.status_code == 404, f"Expected 404 for cross-user rename, got {bob_rename_res.status_code}"

    # Confirm Alice's title was NOT changed
    db_conv = db.conversations.find_one({"_id": ObjectId(c1_id)})
    assert db_conv["title"] == new_title, "Cross-user rename must not modify original conversation"
    print("[PASS] Test 7: Cross-user rename blocked. User B cannot rename User A's conversation.")
    passed_tests += 1

    # -------------------------------------------------------------
    # Test 8: Conversation Deletion and Message Cascade
    # -------------------------------------------------------------
    print("\n--- Test 8: Conversation Deletion and Message Cascade ---")
    # Create a conversation with messages
    del_conv = db.conversations.insert_one({
        "user_id": ObjectId(alice_id),
        "chatbot_id": "technical_assistant",
        "title": "Conversation to be Deleted",
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc)
    })
    del_conv_id = del_conv.inserted_id

    # Insert 3 messages for this conversation
    msg1 = db.messages.insert_one({
        "conversation_id": del_conv_id,
        "user_id": ObjectId(alice_id),
        "sender": "user",
        "content": "Message 1 to delete",
        "created_at": datetime.now(timezone.utc)
    })
    msg2 = db.messages.insert_one({
        "conversation_id": del_conv_id,
        "user_id": ObjectId(alice_id),
        "sender": "assistant",
        "content": "Message 2 to delete",
        "created_at": datetime.now(timezone.utc)
    })
    msg3 = db.messages.insert_one({
        "conversation_id": del_conv_id,
        "user_id": ObjectId(alice_id),
        "sender": "user",
        "content": "Message 3 to delete",
        "created_at": datetime.now(timezone.utc)
    })

    assert db.messages.count_documents({"conversation_id": del_conv_id}) == 3

    # Now delete via API
    delete_res = client.delete(f"/api/conversations/{str(del_conv_id)}", headers=alice_headers)
    assert delete_res.status_code == 200, f"Expected 200, got {delete_res.status_code}: {delete_res.data}"

    # Verify conversation is gone
    assert db.conversations.find_one({"_id": del_conv_id}) is None, "Conversation was not deleted from DB"
    # Verify messages are cascaded and gone
    assert db.messages.count_documents({"conversation_id": del_conv_id}) == 0, "Messages were not cascade deleted"
    print("[PASS] Test 8: Conversation deleted and associated messages cascaded.")
    passed_tests += 1

    # -------------------------------------------------------------
    # Test 9: Cross-User Isolation on Delete
    # -------------------------------------------------------------
    print("\n--- Test 9: Cross-User Isolation on Delete ---")
    # Bob attempts to delete Alice's conversation c2
    bob_del_res = client.delete(f"/api/conversations/{c2_id}", headers=bob_headers)
    assert bob_del_res.status_code == 404, f"Expected 404 for cross-user delete, got {bob_del_res.status_code}"

    # Verify Alice's conversation still exists
    assert db.conversations.find_one({"_id": ObjectId(c2_id)}) is not None, "User A's conversation must not be deleted by User B"
    print("[PASS] Test 9: Cross-user delete blocked. User B cannot delete User A's conversation.")
    passed_tests += 1

    # -------------------------------------------------------------
    # Test 10: Filtering Conversations by Chatbot Persona & User Ownership
    # -------------------------------------------------------------
    print("\n--- Test 10: Filtering Conversations by Chatbot Persona & Isolation ---")
    # Alice has c1 (technical) and c2 (english)
    tech_res = client.get("/api/conversations?chatbot_id=technical_assistant", headers=alice_headers)
    assert tech_res.status_code == 200
    tech_data = tech_res.get_json()["conversations"]
    assert all(c["chatbot_id"] == "technical_assistant" for c in tech_data)
    assert any(c["id"] == c1_id for c in tech_data)

    eng_res = client.get("/api/conversations?chatbot_id=english_learning_assistant", headers=alice_headers)
    assert eng_res.status_code == 200
    eng_data = eng_res.get_json()["conversations"]
    assert all(c["chatbot_id"] == "english_learning_assistant" for c in eng_data)
    assert any(c["id"] == c2_id for c in eng_data)

    # Bob's conversation list must be empty (he hasn't created any yet)
    bob_convs_res = client.get("/api/conversations", headers=bob_headers)
    assert bob_convs_res.status_code == 200
    assert len(bob_convs_res.get_json()["conversations"]) == 0, "Bob must not see any of Alice's conversations"

    print("[PASS] Test 10: Chatbot persona filtering and cross-user list isolation verified.")
    passed_tests += 1

    return passed_tests


if __name__ == "__main__":
    run_tests()
