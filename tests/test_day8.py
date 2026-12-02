"""
Day 8 Backend Test Suite: Real-Time Communication via Flask-SocketIO & MongoDB Persistence
Database: techbot_test_db
All tests run against genuine Flask test client and SocketIOTestClient.
Database cleanups are strictly restricted to the Day 8 test user accounts.
Blanket delete_many({}) is strictly prohibited.
"""

import os
import sys
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from bson import ObjectId
import jwt

# Add backend directory to Python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import Config
from app.extensions import socketio
from openai import APITimeoutError
import flask_socketio

DAY8_TEST_EMAILS = [
    "day8_alice@testexample.com",
    "day8_bob@testexample.com",
    "day8_charlie@testexample.com",
]


class TestConfig(Config):
    """Isolated test configuration for Day 8 real-time Socket.IO tests."""
    MONGO_DB_NAME = "techbot_test_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-32-bytes-long-super-safe"
    SECRET_KEY = "test-secret-key-32-bytes-long-super-safe"
    AI_API_KEY = "sk-test-secret-do-not-leak-12345"
    TESTING = True
    RATELIMIT_ENABLED = True
    RATELIMIT_STORAGE_URI = "memory://"


def cleanup_day8_data(db):
    """
    Safely delete ONLY data belonging to explicit Day 8 test users.
    Never calls blanket delete_many({}).
    """
    users = list(db.users.find({"email": {"$in": DAY8_TEST_EMAILS}}, {"_id": 1}))
    uids = [u["_id"] for u in users]
    if uids:
        db.messages.delete_many({"user_id": {"$in": uids}})
        db.conversations.delete_many({"user_id": {"$in": uids}})
        db.users.delete_many({"_id": {"$in": uids}})


def run_tests():
    print("=== STARTING DAY 8 REAL-TIME SOCKET.IO TEST SUITE (DATABASE: techbot_test_db) ===")
    app = create_app(TestConfig)
    import app as backend_app
    if backend_app.mongo_client is None:
        raise RuntimeError("MongoDB client is not connected")
    db = backend_app.mongo_client["techbot_test_db"]

    # Initial cleanup of Day 8 test users only
    cleanup_day8_data(db)

    http_client = app.test_client()
    passed = 0

    # -------------------------------------------------------------------------------------------------
    # Setup: Register Alice and Bob for Day 8 Testing
    # -------------------------------------------------------------------------------------------------
    res_reg_alice = http_client.post(
        "/api/auth/register",
        json={
            "name": "Day8 Alice",
            "email": "day8_alice@testexample.com",
            "password": "Password123!",
        },
    )
    assert res_reg_alice.status_code == 201, f"Alice registration failed: {res_reg_alice.get_data(as_text=True)}"
    alice_token = res_reg_alice.get_json()["token"]
    alice_headers = {"Authorization": f"Bearer {alice_token}"}

    res_reg_bob = http_client.post(
        "/api/auth/register",
        json={
            "name": "Day8 Bob",
            "email": "day8_bob@testexample.com",
            "password": "Password123!",
        },
    )
    assert res_reg_bob.status_code == 201
    bob_token = res_reg_bob.get_json()["token"]
    bob_headers = {"Authorization": f"Bearer {bob_token}"}

    # Create technical assistant conversation for Alice
    res_conv_alice = http_client.post(
        "/api/conversations",
        headers=alice_headers,
        json={"chatbot_id": "technical_assistant", "title": "Alice Day 8 Tech Chat"},
    )
    assert res_conv_alice.status_code == 201
    conv_id = res_conv_alice.get_json()["conversation"]["id"]

    # Create English assistant conversation for Alice
    res_eng_conv = http_client.post(
        "/api/conversations",
        headers=alice_headers,
        json={"chatbot_id": "english_learning_assistant", "title": "Alice Day 8 English Chat"},
    )
    assert res_eng_conv.status_code == 201
    eng_conv_id = res_eng_conv.get_json()["conversation"]["id"]

    # -------------------------------------------------------------------------------------------------
    # Test 1: Authenticated Socket Connection with Valid JWT
    # -------------------------------------------------------------------------------------------------
    print("\n[1] Testing Authenticated Socket Connection with Valid JWT...")
    alice_sock = socketio.test_client(app, auth={"token": f"Bearer {alice_token}"})
    assert alice_sock.is_connected(), "Alice's socket should successfully connect with valid JWT"
    from app.socket_events import _connected_users
    assert len(_connected_users) > 0, "Connected user must be registered in the session map"
    print(" -> PASSED: Socket connection established and authenticated with valid JWT.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 2: Unauthenticated, Malformed, Expired & Query-String Rejection
    # -------------------------------------------------------------------------------------------------
    print("\n[2] Testing Unauthenticated, Malformed, Expired & Query-String Rejection...")
    # Missing token
    sock_no_auth = socketio.test_client(app)
    assert not sock_no_auth.is_connected(), "Socket connection without token must be rejected"

    # Malformed token
    sock_bad_token = socketio.test_client(app, auth={"token": "Bearer invalid_garbage_token"})
    assert not sock_bad_token.is_connected(), "Socket connection with malformed token must be rejected"

    # Expired token
    expired_payload = {
        "user_id": str(ObjectId()),
        "email": "expired@testexample.com",
        "exp": datetime.now(timezone.utc).timestamp() - 3600,
    }
    expired_token = jwt.encode(expired_payload, TestConfig.JWT_SECRET_KEY, algorithm="HS256")
    sock_expired = socketio.test_client(app, auth={"token": f"Bearer {expired_token}"})
    assert not sock_expired.is_connected(), "Socket connection with expired token must be rejected"

    # Query string token rejection
    sock_query_token = socketio.test_client(app, query_string=f"?token=Bearer {alice_token}")
    assert not sock_query_token.is_connected(), "Tokens in query string must be rejected"

    print(" -> PASSED: Missing, malformed, expired, and query-string tokens strictly rejected.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 3: Room Joining with Ack & Unauthorized Join/Leave Protection
    # -------------------------------------------------------------------------------------------------
    print("\n[3] Testing Room Joining with Ack & Unauthorized Join/Leave Protection...")
    # Alice joins her own room
    ack_alice_join = alice_sock.emit("join_conversation", {"conversation_id": conv_id}, callback=True)
    assert ack_alice_join is not None, "Server must return acknowledgement for join_conversation"
    assert ack_alice_join.get("status") == "ok", f"Expected ok ack, got: {ack_alice_join}"
    assert ack_alice_join.get("conversation_id") == conv_id

    received_alice = alice_sock.get_received()
    assert any(e["name"] == "conversation_joined" for e in received_alice), "conversation_joined event emitted"

    # Bob connects and attempts to join Alice's room
    bob_sock = socketio.test_client(app, auth={"token": f"Bearer {bob_token}"})
    assert bob_sock.is_connected()
    ack_bob_join = bob_sock.emit("join_conversation", {"conversation_id": conv_id}, callback=True)
    assert ack_bob_join is not None
    assert ack_bob_join.get("status") == "error", "Bob must not be allowed to join Alice's conversation room"
    assert ack_bob_join.get("error") == "access_denied"

    # Bob attempts to leave Alice's room
    ack_bob_leave = bob_sock.emit("leave_conversation", {"conversation_id": conv_id}, callback=True)
    assert ack_bob_leave is not None
    assert ack_bob_leave.get("status") == "error"

    bob_sock.disconnect()
    print(" -> PASSED: Room join/leave authorization verified; unauthorized users strictly blocked from rooms and success events.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 4: Real-Time Messaging Round-Trip, Ack & MongoDB Persistence
    # -------------------------------------------------------------------------------------------------
    print("\n[4] Testing Real-Time Messaging Round-Trip, Ack & MongoDB Persistence...")
    test_message_content = "Explain binary search trees in detail."
    mocked_ai_reply = "A Binary Search Tree (BST) is a node-based binary tree data structure with key ordering."

    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = mocked_ai_reply
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        ack_send = alice_sock.emit(
            "send_message",
            {
                "conversation_id": conv_id,
                "chatbot_id": "technical_assistant",
                "message": test_message_content,
            },
            callback=True,
        )

    assert ack_send is not None, "Server must return acknowledgement for send_message"
    assert ack_send.get("status") == "ok", f"Expected ok ack, got: {ack_send}"
    assert "user_message_id" in ack_send
    assert "assistant_message_id" in ack_send

    received_events = alice_sock.get_received()
    new_msg_events = [e for e in received_events if e["name"] == "new_message"]
    assert len(new_msg_events) == 1, "Exactly one new_message event should be broadcast"

    payload = new_msg_events[0]["args"][0]
    assert payload["conversation_id"] == conv_id
    assert payload["user_message"]["content"] == test_message_content
    assert payload["assistant_message"]["content"] == mocked_ai_reply

    # Verify MongoDB persistence
    db_messages = list(db.messages.find({"conversation_id": ObjectId(conv_id)}))
    assert len(db_messages) == 2, f"Expected 2 messages in DB, found: {len(db_messages)}"
    assert db_messages[0]["content"] == test_message_content
    assert db_messages[1]["content"] == mocked_ai_reply

    print(" -> PASSED: Real-time message round-trip succeeded with server acknowledgement; exactly 2 records persisted in MongoDB.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 5: Cross-User Socket Message Isolation
    # -------------------------------------------------------------------------------------------------
    print("\n[5] Testing Cross-User Socket Message Isolation...")
    bob_sock = socketio.test_client(app, auth={"token": f"Bearer {bob_token}"})
    assert bob_sock.is_connected()

    with patch("app.services.ai_service.OpenAI") as mock_openai:
        ack_bob_send = bob_sock.emit(
            "send_message",
            {
                "conversation_id": conv_id,
                "chatbot_id": "technical_assistant",
                "message": "Bob malicious attempt on Alice room",
            },
            callback=True,
        )
        mock_openai.assert_not_called()

    assert ack_bob_send.get("status") == "error"
    assert ack_bob_send.get("error") in ["access_denied", "Conversation not found"] or "access is denied" in ack_bob_send.get("message", "").lower()

    # Verify DB has not been polluted
    db_messages_count = db.messages.count_documents({"conversation_id": ObjectId(conv_id)})
    assert db_messages_count == 2, "Cross-user attempt must not write to MongoDB"

    bob_sock.disconnect()
    print(" -> PASSED: Cross-user socket message blocked; AI provider not called; database untouched.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 6: English Learning Assistant via Socket.IO
    # -------------------------------------------------------------------------------------------------
    print("\n[6] Testing English Learning Assistant via Socket.IO...")
    ack_join_eng = alice_sock.emit("join_conversation", {"conversation_id": eng_conv_id}, callback=True)
    assert ack_join_eng.get("status") == "ok"

    eng_user_msg = "Please check my grammar: 'He go to school yesterday.'"
    eng_ai_reply = "Correction: 'He went to school yesterday.' We use the past tense 'went' for completed past actions."

    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = eng_ai_reply
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        ack_eng_send = alice_sock.emit(
            "send_message",
            {
                "conversation_id": eng_conv_id,
                "chatbot_id": "english_learning_assistant",
                "message": eng_user_msg,
            },
            callback=True,
        )

        # Verify English persona prompt was used
        call_args = mock_openai.return_value.chat.completions.create.call_args[1]
        system_prompt = call_args["messages"][0]["content"]
        assert "English Language Learning" in system_prompt or "grammar" in system_prompt.lower()

    assert ack_eng_send.get("status") == "ok"
    eng_db_messages = list(db.messages.find({"conversation_id": ObjectId(eng_conv_id)}))
    assert len(eng_db_messages) == 2
    assert eng_db_messages[1]["content"] == eng_ai_reply

    print(" -> PASSED: English Learning Assistant real-time communication verified with correct persona.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 7: Socket Input Validation (Empty, >8000, Persona Mismatch)
    # -------------------------------------------------------------------------------------------------
    print("\n[7] Testing Socket Input Validation (Empty, >8000, Persona Mismatch)...")
    alice_sock.get_received()

    # Empty message
    ack_empty = alice_sock.emit(
        "send_message",
        {"conversation_id": conv_id, "chatbot_id": "technical_assistant", "message": "   "},
        callback=True,
    )
    assert ack_empty.get("status") == "error"
    assert ack_empty.get("error") == "Empty message"

    # >8000 characters
    ack_long = alice_sock.emit(
        "send_message",
        {"conversation_id": conv_id, "chatbot_id": "technical_assistant", "message": "x" * 8001},
        callback=True,
    )
    assert ack_long.get("status") == "error"
    assert ack_long.get("error") == "Message too long"

    # Persona mismatch
    ack_mismatch = alice_sock.emit(
        "send_message",
        {"conversation_id": conv_id, "chatbot_id": "english_learning_assistant", "message": "Valid text"},
        callback=True,
    )
    assert ack_mismatch.get("status") == "error"
    assert ack_mismatch.get("error") in ["persona_mismatch", "Persona mismatch"]

    print(" -> PASSED: Empty messages, >8000 character limit, and persona mismatches rejected via socket error events.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 8: AI Service Error Translation over Socket.IO
    # -------------------------------------------------------------------------------------------------
    print("\n[8] Testing AI Service Error Translation over Socket.IO...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_openai.return_value.chat.completions.create.side_effect = APITimeoutError(
            request=MagicMock()
        )

        ack_timeout = alice_sock.emit(
            "send_message",
            {
                "conversation_id": conv_id,
                "chatbot_id": "technical_assistant",
                "message": "Message triggering AI timeout",
            },
            callback=True,
        )

    assert ack_timeout.get("status") == "error"
    assert "timeout" in ack_timeout.get("error", "").lower() or "504" in ack_timeout.get("message", "")

    recv_events = alice_sock.get_received()
    assert any(e["name"] == "error" for e in recv_events), "Server must emit error event on AI timeout"

    # Verify no stranded message was saved
    assert db.messages.count_documents({"conversation_id": ObjectId(conv_id)}) == 2

    print(" -> PASSED: AI timeout translated to socket error event; no stranded messages saved.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 9: Compensating Rollback on Database Assistant Save Failure
    # -------------------------------------------------------------------------------------------------
    print("\n[9] Testing Compensating Rollback on Database Assistant Save Failure...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = "Simulated valid assistant response"
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        from pymongo.collection import Collection
        real_insert_one = Collection.insert_one
        call_counter = 0

        def faulty_insert_one(self, *args, **kwargs):
            nonlocal call_counter
            if getattr(self, "name", "") == "messages":
                call_counter += 1
                if call_counter == 2:
                    raise Exception("Simulated DB failure on assistant insert")
            return real_insert_one(self, *args, **kwargs)

        with patch.object(Collection, "insert_one", side_effect=faulty_insert_one, autospec=True):
            ack_rb = alice_sock.emit(
                "send_message",
                {
                    "conversation_id": conv_id,
                    "chatbot_id": "technical_assistant",
                    "message": "Message triggering assistant DB failure",
                },
                callback=True,
            )

    assert ack_rb.get("status") == "error"
    assert "Database error" in ack_rb.get("message", "") or "error" in ack_rb

    # Confirm compensating rollback removed the orphaned user message
    assert db.messages.count_documents({"conversation_id": ObjectId(conv_id)}) == 2
    print(" -> PASSED: Assistant DB failure triggered compensating rollback; orphaned user message cleanly deleted.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 10: Timestamp Update Failure & Compensating Rollback of Both Messages
    # -------------------------------------------------------------------------------------------------
    print("\n[10] Testing Timestamp Update Failure & Compensating Rollback of Both Messages...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = "Simulated valid response before timestamp update failure"
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        from pymongo.collection import Collection
        real_update_one = Collection.update_one

        def faulty_update_one(self, *args, **kwargs):
            if getattr(self, "name", "") == "conversations":
                raise Exception("Simulated DB failure on conversation timestamp update")
            return real_update_one(self, *args, **kwargs)

        with patch.object(
            Collection,
            "update_one",
            side_effect=faulty_update_one,
            autospec=True,
        ):
            ack_ts = alice_sock.emit(
                "send_message",
                {
                    "conversation_id": conv_id,
                    "chatbot_id": "technical_assistant",
                    "message": "Message triggering timestamp failure",
                },
                callback=True,
            )

    assert ack_ts.get("status") == "error"
    # Both messages must have been rolled back cleanly
    assert db.messages.count_documents({"conversation_id": ObjectId(conv_id)}) == 2
    print(" -> PASSED: Conversation timestamp failure triggered rollback of both messages; zero partial turn.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 11: Backend Socket Reconnection & Room Authorization (Live Broadcast Receipt)
    # -------------------------------------------------------------------------------------------------
    print("\n[11] Testing Backend Socket Reconnection & Room Authorization (Live Broadcast Receipt)...")
    alice_sock.disconnect()
    assert not alice_sock.is_connected()

    # Reconnect with fresh test client
    alice_sock_reconnected = socketio.test_client(app, auth={"token": f"Bearer {alice_token}"})
    assert alice_sock_reconnected.is_connected()

    ack_rejoin = alice_sock_reconnected.emit("join_conversation", {"conversation_id": conv_id}, callback=True)
    assert ack_rejoin.get("status") == "ok"

    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = "Reconnected socket response"
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        alice_sock_reconnected.emit(
            "send_message",
            {
                "conversation_id": conv_id,
                "chatbot_id": "technical_assistant",
                "message": "Testing reconnected live broadcast",
            },
            callback=True,
        )

    recv_reconn = alice_sock_reconnected.get_received()
    assert any(e["name"] == "new_message" for e in recv_reconn), "Reconnected client must receive live room broadcasts"
    alice_sock_reconnected.disconnect()
    print(" -> PASSED: Backend socket reconnection and room authorization verified; reconnected client receives live room broadcasts.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 12: HTTP Fallback Coexistence & Zero Duplicate Database Persistence
    # -------------------------------------------------------------------------------------------------
    print("\n[12] Testing HTTP Fallback Coexistence & Zero Duplicate Database Persistence...")
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = "HTTP Fallback AI Reply"
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        res_http = http_client.post(
            "/api/chat/message",
            headers=alice_headers,
            json={
                "conversation_id": conv_id,
                "chatbot_id": "technical_assistant",
                "message": "Message sent via HTTP fallback endpoint",
            },
        )

    assert res_http.status_code == 200
    res_data = res_http.get_json()
    assert res_data["assistant_message"]["content"] == "HTTP Fallback AI Reply"

    # Total messages in conversation must equal 6 (2 from Test 4 + 2 from Test 11 + 2 from HTTP turn)
    conv_history = http_client.get(f"/api/conversations/{conv_id}", headers=alice_headers).get_json()
    msgs = conv_history["messages"]
    assert len(msgs) == 6, f"Expected exactly 6 messages, got: {len(msgs)}"

    msg_ids = [m["id"] for m in msgs]
    assert len(msg_ids) == len(set(msg_ids)), "Duplicate message IDs found in history!"

    print(" -> PASSED: HTTP fallback channel verified to coexist cleanly with Socket.IO; exactly 6 unique messages persisted; zero duplication.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 13: Disconnect Inside join_room Hook & Session Eviction (No Broadcast Delivery)
    # -------------------------------------------------------------------------------------------------
    print("\n[13] Testing Disconnect Inside join_room Hook & Session Eviction...")
    from app.socket_events import _connected_users

    sock13 = socketio.test_client(app, auth={"token": f"Bearer {alice_token}"})
    assert sock13.is_connected()
    initial_user_count13 = len(_connected_users)
    assert initial_user_count13 > 0

    join_hook_called = False
    disconnect_executed = False

    def disconnect_during_join_hook(room):
        nonlocal join_hook_called, disconnect_executed
        join_hook_called = True
        # Trigger client disconnect inside the patched join_room hook:
        sock13.disconnect()
        disconnect_executed = True
        assert not sock13.is_connected(), "Socket must be disconnected inside join_room hook"

    with patch("app.socket_events.join_room", side_effect=disconnect_during_join_hook):
        sock13.emit("join_conversation", {"conversation_id": conv_id})

    assert join_hook_called, "Patched join_room hook was invoked"
    assert disconnect_executed, "Disconnect was executed inside join_room hook"
    assert not sock13.is_connected(), "Socket is disconnected"
    assert len(_connected_users) == initial_user_count13 - 1, "Session evicted from map upon disconnect"

    # Verify that a socket disconnected during join_room cannot receive broadcasts to that room
    broadcast_test_payload = {
        "conversation_id": conv_id,
        "user_message": {
            "id": str(ObjectId()),
            "sender": "user",
            "content": "disconnect test",
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
        "assistant_message": {
            "id": str(ObjectId()),
            "sender": "assistant",
            "content": "disconnect reply",
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    }
    socketio.emit("new_message", broadcast_test_payload, to=f"conv_{conv_id}")
    try:
        recv13 = sock13.get_received()
        assert not any(e["name"] == "new_message" for e in recv13), "Disconnected socket must not receive room broadcasts"
    except RuntimeError as err:
        assert "not connected" in str(err).lower(), "Disconnected client safely rejected with not connected error"

    print(" -> PASSED: Disconnect inside join_room hook evicted session and prevented room broadcast delivery.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 14: Duplicate Broadcast Prevention (Single Broadcast & Exactly 2 Persisted Records)
    # -------------------------------------------------------------------------------------------------
    print("\n[14] Testing Duplicate Broadcast Prevention...")
    sock14 = socketio.test_client(app, auth={"token": f"Bearer {alice_token}"})
    sock14.emit("join_conversation", {"conversation_id": conv_id}, callback=True)
    sock14.get_received()

    count_before14 = db.messages.count_documents({"conversation_id": ObjectId(conv_id)})

    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice = MagicMock()
        mock_choice.message.content = "Strict single broadcast reply"
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

        ack14 = sock14.emit(
            "send_message",
            {
                "conversation_id": conv_id,
                "chatbot_id": "technical_assistant",
                "message": "Testing single broadcast enforcement",
            },
            callback=True,
        )

    assert ack14.get("status") == "ok"
    recv14 = sock14.get_received()
    broadcast_events = [e for e in recv14 if e["name"] == "new_message"]
    assert len(broadcast_events) == 1, f"Expected exactly 1 broadcast event, got: {len(broadcast_events)}"

    count_after14 = db.messages.count_documents({"conversation_id": ObjectId(conv_id)})
    assert count_after14 == count_before14 + 2, f"Expected exactly 2 new messages, got {count_after14 - count_before14}"

    sock14.disconnect()
    print(" -> PASSED: Single send produced exactly 1 room broadcast and exactly 2 persisted records (zero duplication).")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 15: Successful Acknowledgement with Suppressed Broadcast Delivery (Data Integrity)
    # -------------------------------------------------------------------------------------------------
    print("\n[15] Testing Successful Acknowledgement with Missing Broadcast (Data Integrity)...")
    alice_sock15 = socketio.test_client(app, auth={"token": f"Bearer {alice_token}"})
    alice_sock15.emit("join_conversation", {"conversation_id": conv_id}, callback=True)
    alice_sock15.get_received()

    user_msg_id = None
    asst_msg_id = None

    # Patch flask_socketio.emit to genuinely suppress 'new_message' broadcast delivery to room
    real_emit = flask_socketio.emit

    def suppressed_broadcast_emit(event, *args, **kwargs):
        if event == "new_message":
            # Genuinely suppress live broadcast delivery
            return None
        return real_emit(event, *args, **kwargs)

    with patch("app.socket_events.emit", side_effect=suppressed_broadcast_emit):
        with patch("app.services.ai_service.OpenAI") as mock_openai:
            mock_choice = MagicMock()
            mock_choice.message.content = "Persisted reply even if broadcast dropped"
            mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

            ack15 = alice_sock15.emit(
                "send_message",
                {
                    "conversation_id": conv_id,
                    "chatbot_id": "technical_assistant",
                    "message": "Message where broadcast will be suppressed",
                },
                callback=True,
            )

    assert ack15.get("status") == "ok"
    user_msg_id = ack15.get("user_message_id")
    asst_msg_id = ack15.get("assistant_message_id")
    assert user_msg_id and asst_msg_id

    # Confirm broadcast was genuinely NOT delivered to socket client
    recv15 = alice_sock15.get_received()
    assert not any(e["name"] == "new_message" for e in recv15), "Broadcast was genuinely suppressed"

    # Verify data integrity: both messages were persisted in MongoDB and are fetchable via HTTP API
    verify_get = http_client.get(f"/api/conversations/{conv_id}", headers=alice_headers)
    assert verify_get.status_code == 200
    all_msgs = verify_get.get_json()["messages"]
    assert any(m["id"] == user_msg_id for m in all_msgs), "User message must be safely persisted in DB"
    assert any(m["id"] == asst_msg_id for m in all_msgs), "Assistant message must be safely persisted in DB"

    alice_sock15.disconnect()
    print(" -> PASSED: Successful ack guarantees full MongoDB persistence even when broadcast delivery is suppressed.")
    passed += 1

    # -------------------------------------------------------------------------------------------------
    # Test 16: Rapid Consecutive Socket Messages & Sequence Ordering in MongoDB
    # -------------------------------------------------------------------------------------------------
    print("\n[16] Testing Rapid Consecutive Socket Messages & Sequence Ordering in MongoDB...")
    alice_sock16 = socketio.test_client(app, auth={"token": f"Bearer {alice_token}"})
    alice_sock16.emit("join_conversation", {"conversation_id": conv_id}, callback=True)
    alice_sock16.get_received()

    count_before16 = db.messages.count_documents({"conversation_id": ObjectId(conv_id)})

    # Send first consecutive message
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice1 = MagicMock()
        mock_choice1.message.content = "Consecutive turn 1 answer"
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice1])

        ack16_1 = alice_sock16.emit(
            "send_message",
            {
                "conversation_id": conv_id,
                "chatbot_id": "technical_assistant",
                "message": "Consecutive question 1",
            },
            callback=True,
        )

    # Send second consecutive message immediately
    with patch("app.services.ai_service.OpenAI") as mock_openai:
        mock_choice2 = MagicMock()
        mock_choice2.message.content = "Consecutive turn 2 answer"
        mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice2])

        ack16_2 = alice_sock16.emit(
            "send_message",
            {
                "conversation_id": conv_id,
                "chatbot_id": "technical_assistant",
                "message": "Consecutive question 2",
            },
            callback=True,
        )

    assert ack16_1.get("status") == "ok"
    assert ack16_2.get("status") == "ok"
    assert ack16_1["user_message_id"] != ack16_2["user_message_id"]
    assert ack16_1["assistant_message_id"] != ack16_2["assistant_message_id"]

    count_after16 = db.messages.count_documents({"conversation_id": ObjectId(conv_id)})
    assert count_after16 == count_before16 + 4, f"Expected 4 new messages across both turns, got {count_after16 - count_before16}"

    # Verify chronological sequence in database
    latest_msgs = list(
        db.messages.find({"conversation_id": ObjectId(conv_id)}).sort("created_at", 1)
    )
    assert latest_msgs[-4]["content"] == "Consecutive question 1"
    assert latest_msgs[-3]["content"] == "Consecutive turn 1 answer"
    assert latest_msgs[-2]["content"] == "Consecutive question 2"
    assert latest_msgs[-1]["content"] == "Consecutive turn 2 answer"

    alice_sock16.disconnect()

    # Clean up test conversations
    http_client.delete(f"/api/conversations/{conv_id}", headers=alice_headers)
    http_client.delete(f"/api/conversations/{eng_conv_id}", headers=alice_headers)

    # Single final cleanup restricted to Day 8 test users
    cleanup_day8_data(db)

    print(" -> PASSED: Consecutive socket messages processed atomically with guaranteed chronological sequence in MongoDB.")
    passed += 1

    # Single final summary
    print("\n" + "=" * 50)
    print(f"ALL {passed}/16 DAY 8 SOCKET.IO TESTS PASSED SUCCESSFULLY!")
    print("=" * 50)

    return passed


if __name__ == "__main__":
    run_tests()
