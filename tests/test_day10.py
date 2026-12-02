"""
Day 10 Backend Test Suite: Security & Performance Improvements
(CORS & Security Headers, Payload Limits, Input Validation, Request Caching, Optimized Indexes)
Database: techbot_test_db
Cleanup is strictly restricted to explicit Day 10 test users (never delete_many({})).
"""

import os
import sys
import time
from unittest.mock import MagicMock, patch
from bson import ObjectId
from openai import APITimeoutError

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import Config
from app.models.db_init import create_database_indexes
from app.services.cache_service import ResponseCache, ai_response_cache

DAY10_TEST_EMAILS = [
    "day10_alice@testexample.com",
]


class TestConfig(Config):
    MONGO_DB_NAME = "techbot_test_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-32-bytes-long-super-safe"
    SECRET_KEY = "test-secret-key-32-bytes-long-super-safe"
    AI_API_KEY = "sk-test-secret-do-not-leak-12345"
    CORS_ORIGINS = ["http://localhost:3000"]
    MAX_CONTENT_LENGTH = 32 * 1024  # 32 KB for payload limit test
    AI_CACHE_ENABLED = True
    AI_CACHE_TTL_SECONDS = 300
    AI_CACHE_MAX_SIZE = 128
    TESTING = True
    RATELIMIT_ENABLED = True
    RATELIMIT_STORAGE_URI = "memory://"
    RATE_LIMIT_CHAT = "100 per minute"


def cleanup_day10_data(db):
    """Safely delete ONLY data belonging to explicit Day 10 test users."""
    users = list(db.users.find({"email": {"$in": DAY10_TEST_EMAILS}}, {"_id": 1}))
    uids = [u["_id"] for u in users]
    if uids:
        db.messages.delete_many({"user_id": {"$in": uids}})
        db.conversations.delete_many({"user_id": {"$in": uids}})
        db.users.delete_many({"_id": {"$in": uids}})


def run_tests():
    print("=== STARTING DAY 10 SECURITY & PERFORMANCE TEST SUITE (DATABASE: techbot_test_db) ===")
    app = create_app(TestConfig)
    import app as backend_app

    if backend_app.mongo_client is None:
        raise RuntimeError("MongoDB client is not connected")
    db = backend_app.mongo_client["techbot_test_db"]

    cleanup_day10_data(db)
    client = app.test_client()
    passed = 0

    try:
        # Setup: register Alice
        reg = client.post(
            "/api/auth/register",
            json={"name": "Day10 Alice", "email": "day10_alice@testexample.com", "password": "Password123!"},
        )
        assert reg.status_code == 201
        alice_token = reg.get_json()["token"]
        alice_id = reg.get_json()["user"]["id"]
        headers = {"Authorization": f"Bearer {alice_token}"}

        # [1] Baseline HTTP Security Headers
        print("\n[1] Testing HTTP Security Headers on API Endpoints...")
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.headers.get("X-Content-Type-Options") == "nosniff"
        assert health.headers.get("X-Frame-Options") == "DENY"
        assert health.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
        assert health.headers.get("Cache-Control") == "no-store"
        print(" -> PASSED: All baseline HTTP security headers present on API responses.")
        passed += 1

        # [2] Strict CORS Policy Enforcement
        print("\n[2] Testing Strict CORS Enforcement...")
        res_allowed = client.get("/api/health", headers={"Origin": "http://localhost:3000"})
        assert res_allowed.headers.get("Access-Control-Allow-Origin") == "http://localhost:3000"

        res_blocked = client.get("/api/health", headers={"Origin": "https://evil.example.com"})
        assert res_blocked.headers.get("Access-Control-Allow-Origin") is None
        print(" -> PASSED: Allowed origin permitted; unauthorized origin blocked by CORS.")
        passed += 1

        # [3] Request Payload Size Limit (HTTP 413)
        print("\n[3] Testing Request Payload Size Limit (MAX_CONTENT_LENGTH -> HTTP 413)...")
        oversized_body = '{"email":"a@b.com","password":"' + ("x" * (40 * 1024)) + '"}'
        res_413 = client.post(
            "/api/auth/login",
            data=oversized_body,
            content_type="application/json",
        )
        assert res_413.status_code == 413
        assert res_413.get_json()["error"] == "payload_too_large"
        print(" -> PASSED: Oversized payload cleanly rejected with HTTP 413 JSON.")
        passed += 1

        # [4] Input Type Hardening (Reject Non-String Credentials)
        print("\n[4] Testing Non-String Credential Rejection (NoSQL/Type Injection Guard)...")
        res_dict_email = client.post(
            "/api/auth/login",
            json={"email": {"$ne": None}, "password": "Password123!"},
        )
        assert res_dict_email.status_code == 400

        res_list_pw = client.post(
            "/api/auth/login",
            json={"email": "day10_alice@testexample.com", "password": ["Password123!"]},
        )
        assert res_list_pw.status_code == 400
        print(" -> PASSED: Non-string login payloads safely rejected with 400.")
        passed += 1

        # Create 2 fresh conversations with same persona & category for repeated-query cache test
        conv1 = client.post(
            "/api/conversations",
            headers=headers,
            json={"chatbot_id": "technical_assistant", "title": "Cache Conv 1", "category": "professional"},
        ).get_json()["conversation"]["id"]

        conv2 = client.post(
            "/api/conversations",
            headers=headers,
            json={"chatbot_id": "technical_assistant", "title": "Cache Conv 2", "category": "professional"},
        ).get_json()["conversation"]["id"]

        conv3_casual = client.post(
            "/api/conversations",
            headers=headers,
            json={"chatbot_id": "technical_assistant", "title": "Cache Conv Casual", "category": "casual"},
        ).get_json()["conversation"]["id"]

        # [5] Request Caching for Repeated Identical Queries
        print("\n[5] Testing Request Caching for Repeated Identical Queries...")
        ai_response_cache.clear()
        with patch("app.services.ai_service.OpenAI") as mock_openai:
            mock_choice = MagicMock()
            mock_choice.message.content = "QuickSort averages O(n log n) time."
            mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

            r1 = client.post(
                "/api/chat/message",
                headers=headers,
                json={
                    "conversation_id": conv1,
                    "chatbot_id": "technical_assistant",
                    "message": "  Explain   QuickSort complexity  ",
                },
            )
            assert r1.status_code == 200
            assert r1.get_json()["assistant_message"]["content"] == "QuickSort averages O(n log n) time."

            # Same normalized question in fresh conv2 with same persona + category -> cache HIT
            r2 = client.post(
                "/api/chat/message",
                headers=headers,
                json={
                    "conversation_id": conv2,
                    "chatbot_id": "technical_assistant",
                    "message": "explain quicksort complexity",
                },
            )
            assert r2.status_code == 200
            assert r2.get_json()["assistant_message"]["content"] == "QuickSort averages O(n log n) time."
            assert mock_openai.return_value.chat.completions.create.call_count == 1, "Provider must be called only once on cache hit!"

        stats = ai_response_cache.stats()
        assert stats["hits"] == 1 and stats["misses"] == 1 and stats["size"] == 1
        print(" -> PASSED: Repeated query served from cache; AI provider called only once.")
        passed += 1

        # [6] Cache Isolation Across Categories
        print("\n[6] Testing Cache Isolation Across Categories...")
        with patch("app.services.ai_service.OpenAI") as mock_openai:
            mock_choice = MagicMock()
            mock_choice.message.content = "Casual QuickSort explanation with pizza analogy!"
            mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

            r3 = client.post(
                "/api/chat/message",
                headers=headers,
                json={
                    "conversation_id": conv3_casual,
                    "chatbot_id": "technical_assistant",
                    "message": "explain quicksort complexity",
                },
            )
            assert r3.status_code == 200
            assert r3.get_json()["assistant_message"]["content"] == "Casual QuickSort explanation with pizza analogy!"
            assert mock_openai.return_value.chat.completions.create.call_count == 1
        print(" -> PASSED: Different category produced a cache miss and fresh response.")
        passed += 1

        # [7] Failed AI Calls Are Never Cached
        print("\n[7] Testing Failed AI Calls Are Never Cached...")
        conv4 = client.post(
            "/api/conversations",
            headers=headers,
            json={"chatbot_id": "technical_assistant", "title": "Error Cache Test", "category": "general"},
        ).get_json()["conversation"]["id"]

        with patch("app.services.ai_service.OpenAI") as mock_openai:
            mock_openai.return_value.chat.completions.create.side_effect = APITimeoutError(request=MagicMock())
            err_res = client.post(
                "/api/chat/message",
                headers=headers,
                json={
                    "conversation_id": conv4,
                    "chatbot_id": "technical_assistant",
                    "message": "Uncached timeout query",
                },
            )
            assert err_res.status_code == 504

        with patch("app.services.ai_service.OpenAI") as mock_openai:
            mock_choice = MagicMock()
            mock_choice.message.content = "Recovered reply after timeout"
            mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

            ok_res = client.post(
                "/api/chat/message",
                headers=headers,
                json={
                    "conversation_id": conv4,
                    "chatbot_id": "technical_assistant",
                    "message": "Uncached timeout query",
                },
            )
            assert ok_res.status_code == 200
            assert ok_res.get_json()["assistant_message"]["content"] == "Recovered reply after timeout"
            assert mock_openai.return_value.chat.completions.create.call_count == 1
        print(" -> PASSED: Timeout errors are never cached; subsequent retry calls provider cleanly.")
        passed += 1

        # [8] ResponseCache LRU Eviction & TTL Expiration
        print("\n[8] Testing ResponseCache LRU Eviction & TTL Expiration...")
        local_cache = ResponseCache(max_size=2, ttl_seconds=1)
        local_cache.set("k1", "v1")
        local_cache.set("k2", "v2")
        assert local_cache.get("k1") == "v1"  # k1 becomes most recently used
        local_cache.set("k3", "v3")  # evicts k2
        assert local_cache.get("k2") is None
        assert local_cache.get("k1") == "v1"
        assert local_cache.get("k3") == "v3"
        time.sleep(1.05)
        assert local_cache.get("k1") is None, "Expired cache entry must not be returned"
        print(" -> PASSED: LRU eviction and TTL expiration verified.")
        passed += 1

        # [9] Cache Disable Flag (AI_CACHE_ENABLED = False)
        print("\n[9] Testing Cache Disable Flag (AI_CACHE_ENABLED = False)...")
        app.config["AI_CACHE_ENABLED"] = False
        try:
            conv5 = client.post(
                "/api/conversations",
                headers=headers,
                json={"chatbot_id": "technical_assistant", "title": "No Cache Conv", "category": "professional"},
            ).get_json()["conversation"]["id"]

            with patch("app.services.ai_service.OpenAI") as mock_openai:
                mock_choice = MagicMock()
                mock_choice.message.content = "Fresh uncached QuickSort reply"
                mock_openai.return_value.chat.completions.create.return_value = MagicMock(choices=[mock_choice])

                res_uncached = client.post(
                    "/api/chat/message",
                    headers=headers,
                    json={
                        "conversation_id": conv5,
                        "chatbot_id": "technical_assistant",
                        "message": "explain quicksort complexity",
                    },
                )
                assert res_uncached.status_code == 200
                assert res_uncached.get_json()["assistant_message"]["content"] == "Fresh uncached QuickSort reply"
                assert mock_openai.return_value.chat.completions.create.call_count == 1
        finally:
            app.config["AI_CACHE_ENABLED"] = True
        print(" -> PASSED: Disabling AI_CACHE_ENABLED bypasses cache cleanly.")
        passed += 1

        # [10] Optimized Database Indexes & IXSCAN Verification
        print("\n[10] Testing Optimized Database Indexes & IXSCAN Query Plans...")
        ok, _ = create_database_indexes(db)
        assert ok is True

        conv_indexes = {i["name"] for i in db.conversations.list_indexes()}
        msg_indexes = {i["name"] for i in db.messages.list_indexes()}
        assert "idx_conversations_user_category_created" in conv_indexes
        assert "idx_messages_conv_user_created" in msg_indexes
        assert "idx_messages_user_rating" in msg_indexes

        cat_plan = str(
            db.conversations.find({"user_id": ObjectId(alice_id), "category": "professional"})
            .sort("created_at", -1)
            .explain()["queryPlanner"]["winningPlan"]
        )
        assert "IXSCAN" in cat_plan and "COLLSCAN" not in cat_plan, f"Category list query not indexed: {cat_plan}"

        msg_plan = str(
            db.messages.find({"conversation_id": ObjectId(conv1), "user_id": ObjectId(alice_id)})
            .sort("created_at", 1)
            .explain()["queryPlanner"]["winningPlan"]
        )
        assert "IXSCAN" in msg_plan and "COLLSCAN" not in msg_plan, f"Message history query not indexed: {msg_plan}"

        rating_plan = str(
            db.messages.find({"user_id": ObjectId(alice_id), "rating": "up"}).explain()["queryPlanner"]["winningPlan"]
        )
        assert "IXSCAN" in rating_plan and "COLLSCAN" not in rating_plan, f"Rating query not indexed: {rating_plan}"
        print(" -> PASSED: All Day 10 compound indexes present and verified with IXSCAN.")
        passed += 1
    finally:
        cleanup_day10_data(db)

    remaining = db.users.count_documents({"email": {"$in": DAY10_TEST_EMAILS}})
    assert remaining == 0, f"Expected 0 Day 10 test users remaining, found {remaining}"

    print("\n" + "=" * 50)
    print(f"ALL {passed}/10 DAY 10 SECURITY & PERFORMANCE TESTS PASSED SUCCESSFULLY!")
    print("=" * 50)
    return passed


if __name__ == "__main__":
    run_tests()
