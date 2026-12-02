"""
Day 11 Verification Test Suite — Admin Panel & Analytics
Tests:
  1. Unauthenticated access to /api/admin/analytics returns 401
  2. Invalid JWT token returns 401
  3. Normal registered user receives role='user' and is denied with 403 Forbidden
  4. Registration self-promotion attempt (role='admin' in payload) is ignored -> 403 Forbidden
  5. DB-promoted admin user (role='admin') receives 200 OK and accurate analytics
  6. Security regression: registering with an email listed in ADMIN_EMAILS still creates
     role='user' and is strictly denied with 403 Forbidden (no unverified email promotion)
  7. Persisted MongoDB metrics accuracy (users, active users, conversations, messages,
     chatbot usage, categories, ratings, cache telemetry, unmeasured latency=None, 7d daily)
  8. Security & privacy audit: no password_hash, tokens, API keys, or user emails exposed;
     security headers present on admin endpoint
  9. Empty-activity database state: zero counts, None rates, no division-by-zero errors
"""

import os
import sys
import json
from bson import ObjectId

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app, get_db, mongo_client
from app.config import Config
from app.models.conversation_model import ConversationModel
from app.models.message_model import MessageModel
from app.services.cache_service import ai_response_cache

DAY11_NORMAL_EMAIL = "day11_normal@techbot-test.local"
DAY11_PROMO_EMAIL = "day11_selfpromo@techbot-test.local"
DAY11_ADMIN_EMAIL = "day11_admin@techbot-test.local"
DAY11_ENV_ADMIN_EMAIL = "day11_env_admin@techbot-test.local"

DAY11_TEST_EMAILS = [
    DAY11_NORMAL_EMAIL,
    DAY11_PROMO_EMAIL,
    DAY11_ADMIN_EMAIL,
    DAY11_ENV_ADMIN_EMAIL,
]


class Day11TestConfig(Config):
    TESTING = True
    MONGO_DB_NAME = "techbot_test_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-day11-verify"
    RATELIMIT_ENABLED = False
    ADMIN_EMAILS = [DAY11_ENV_ADMIN_EMAIL]


class Day11EmptyDbConfig(Config):
    TESTING = True
    MONGO_DB_NAME = "techbot_test_empty_day11_db"
    JWT_SECRET_KEY = "test-jwt-secret-key-day11-empty"
    RATELIMIT_ENABLED = False
    ADMIN_EMAILS = []


def cleanup_day11_users(db):
    if db is None:
        return
    users = list(db.users.find({"email": {"$in": DAY11_TEST_EMAILS}}, {"_id": 1}))
    user_ids = [u["_id"] for u in users]
    if user_ids:
        db.messages.delete_many({"user_id": {"$in": user_ids}})
        db.conversations.delete_many({"user_id": {"$in": user_ids}})
        db.users.delete_many({"_id": {"$in": user_ids}})


def register_user(client, name, email, password="Password123!", extra=None):
    payload = {"name": name, "email": email, "password": password}
    if extra:
        payload.update(extra)
    return client.post("/api/auth/register", json=payload)


def run_tests():
    passed = 0
    failed = 0

    def check(name, condition, detail=""):
        nonlocal passed, failed
        if condition:
            print(f"  [PASS] {name}")
            passed += 1
        else:
            print(f"  [FAIL] {name}" + (f" -> {detail}" if detail else ""))
            failed += 1

    print("=" * 68)
    print("DAY 11 TEST SUITE — ADMIN PANEL & ANALYTICS")
    print("=" * 68)

    app = create_app(Day11TestConfig)
    client = app.test_client()
    db = get_db()
    assert db is not None, "MongoDB must be running for Day 11 tests."

    try:
        cleanup_day11_users(db)

        # Test 1: Unauthenticated access -> 401
        res = client.get("/api/admin/analytics")
        check("Test 1: Unauthenticated /api/admin/analytics returns 401", res.status_code == 401, f"got {res.status_code}")

        # Test 2: Invalid JWT -> 401
        res = client.get("/api/admin/analytics", headers={"Authorization": "Bearer invalid.jwt.token"})
        check("Test 2: Invalid JWT returns 401", res.status_code == 401, f"got {res.status_code}")

        # Test 3: Normal user registration defaults to role='user' and gets 403
        reg_normal = register_user(client, "Day11 Normal User", DAY11_NORMAL_EMAIL)
        normal_data = reg_normal.get_json()
        normal_token = normal_data["token"]
        normal_user_id = normal_data["user"]["id"]
        check(
            "Test 3a: Newly registered user defaults to role='user'",
            reg_normal.status_code == 201 and normal_data["user"].get("role") == "user",
            f"status={reg_normal.status_code}, role={normal_data['user'].get('role')}",
        )

        res_normal_admin = client.get(
            "/api/admin/analytics",
            headers={"Authorization": f"Bearer {normal_token}"},
        )
        check(
            "Test 3b: Normal user is strictly denied /api/admin/analytics with 403",
            res_normal_admin.status_code == 403 and res_normal_admin.get_json().get("error") == "forbidden",
            f"status={res_normal_admin.status_code}, body={res_normal_admin.get_json()}",
        )

        # Test 4: Self-promotion attempt via registration payload is ignored
        reg_promo = register_user(
            client,
            "Day11 SelfPromo",
            DAY11_PROMO_EMAIL,
            extra={"role": "admin"},
        )
        promo_data = reg_promo.get_json()
        promo_token = promo_data["token"]
        res_promo_admin = client.get(
            "/api/admin/analytics",
            headers={"Authorization": f"Bearer {promo_token}"},
        )
        check(
            "Test 4: Registration payload role='admin' is ignored and returns 403",
            reg_promo.status_code == 201
            and promo_data["user"].get("role") == "user"
            and res_promo_admin.status_code == 403,
            f"role={promo_data['user'].get('role')}, admin_status={res_promo_admin.status_code}",
        )

        # Test 5: DB-promoted admin user receives 200 OK
        reg_admin = register_user(client, "Day11 Admin User", DAY11_ADMIN_EMAIL)
        admin_data = reg_admin.get_json()
        admin_token = admin_data["token"]
        admin_user_id = admin_data["user"]["id"]
        db.users.update_one({"_id": ObjectId(admin_user_id)}, {"$set": {"role": "admin"}})

        me_admin = client.get("/api/auth/me", headers={"Authorization": f"Bearer {admin_token}"})
        res_baseline = client.get("/api/admin/analytics", headers={"Authorization": f"Bearer {admin_token}"})
        baseline = res_baseline.get_json()
        check(
            "Test 5: DB-promoted admin user gets role='admin' on /me and 200 on /api/admin/analytics",
            me_admin.status_code == 200
            and me_admin.get_json()["user"].get("role") == "admin"
            and res_baseline.status_code == 200,
            f"me={me_admin.status_code}, analytics={res_baseline.status_code}",
        )

        # Test 6: Security regression — ADMIN_EMAILS must NOT promote unverified newly registered accounts
        reg_env_admin = register_user(client, "Day11 Unverified Admin Email", DAY11_ENV_ADMIN_EMAIL)
        env_admin_data = reg_env_admin.get_json()
        env_admin_token = env_admin_data["token"]
        me_env_admin = client.get("/api/auth/me", headers={"Authorization": f"Bearer {env_admin_token}"})
        res_env_admin = client.get(
            "/api/admin/analytics",
            headers={"Authorization": f"Bearer {env_admin_token}"},
        )
        check(
            "Test 6: Public registration with email in ADMIN_EMAILS stays role='user' and is denied with 403",
            reg_env_admin.status_code == 201
            and env_admin_data["user"].get("role") == "user"
            and me_env_admin.status_code == 200
            and me_env_admin.get_json()["user"].get("role") == "user"
            and res_env_admin.status_code == 403
            and res_env_admin.get_json().get("error") == "forbidden",
            f"reg_role={env_admin_data['user'].get('role')}, me_role={me_env_admin.get_json()['user'].get('role')}, status={res_env_admin.status_code}",
        )

        # Re-capture baseline right after all 4 test users exist
        baseline = client.get(
            "/api/admin/analytics",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).get_json()

        # Test 7: Persisted data accuracy (conversations, messages, chatbots, categories, ratings, cache)
        conv_tech = ConversationModel.create_conversation(
            db, normal_user_id, "technical_assistant", title="Day11 Tech Chat", category="professional"
        )
        conv_eng = ConversationModel.create_conversation(
            db, normal_user_id, "english_learning_assistant", title="Day11 English Chat", category="creative"
        )
        MessageModel.create_message(db, conv_tech["_id"], normal_user_id, "user", "Explain B-trees")
        msg_tech_ai = MessageModel.create_message(db, conv_tech["_id"], normal_user_id, "assistant", "B-trees are balanced search trees.")
        MessageModel.create_message(db, conv_eng["_id"], normal_user_id, "user", "Correct my grammar")
        msg_eng_ai = MessageModel.create_message(db, conv_eng["_id"], normal_user_id, "assistant", "Here is the corrected sentence.")

        MessageModel.rate_message(db, msg_tech_ai["_id"], normal_user_id, rating="up", feedback="Clear explanation")
        MessageModel.rate_message(db, msg_eng_ai["_id"], normal_user_id, rating="down", feedback="Too brief")

        # Exercise AI response cache: 1 miss, 1 set, 1 hit -> 50.0% hit rate
        ai_response_cache.clear()
        cache_key = ai_response_cache.build_key("technical_assistant", "professional", "llama", [], "explain b-trees")
        _ = ai_response_cache.get(cache_key)  # miss
        ai_response_cache.set(cache_key, "B-trees are balanced search trees.")
        _ = ai_response_cache.get(cache_key)  # hit

        res_after = client.get(
            "/api/admin/analytics",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        after = res_after.get_json()

        b_ov = baseline["overview"]
        a_ov = after["overview"]
        check(
            "Test 7a: Overview deltas match persisted conversations & messages",
            a_ov["total_conversations"] == b_ov["total_conversations"] + 2
            and a_ov["total_messages"] == b_ov["total_messages"] + 4
            and a_ov["user_messages"] == b_ov["user_messages"] + 2
            and a_ov["assistant_messages"] == b_ov["assistant_messages"] + 2
            and a_ov["active_users_24h"] >= 1
            and a_ov["active_users_7d"] >= 1,
            f"before={b_ov}, after={a_ov}",
        )

        b_bots = {b["chatbot_id"]: b for b in baseline["chatbot_usage"]}
        a_bots = {b["chatbot_id"]: b for b in after["chatbot_usage"]}
        check(
            "Test 7b: Chatbot usage breakdown tracks conversations & messages per assistant",
            a_bots["technical_assistant"]["conversations_count"] == b_bots["technical_assistant"]["conversations_count"] + 1
            and a_bots["technical_assistant"]["messages_count"] == b_bots["technical_assistant"]["messages_count"] + 2
            and a_bots["english_learning_assistant"]["conversations_count"] == b_bots["english_learning_assistant"]["conversations_count"] + 1
            and a_bots["english_learning_assistant"]["messages_count"] == b_bots["english_learning_assistant"]["messages_count"] + 2,
            f"after_bots={a_bots}",
        )

        b_cats = {c["category"]: c["conversations_count"] for c in baseline["category_breakdown"]}
        a_cats = {c["category"]: c["conversations_count"] for c in after["category_breakdown"]}
        check(
            "Test 7c: Category breakdown increments professional (+1) and creative (+1)",
            a_cats["professional"] == b_cats["professional"] + 1
            and a_cats["creative"] == b_cats["creative"] + 1,
            f"before={b_cats}, after={a_cats}",
        )

        b_rat = baseline["ratings_summary"]
        a_rat = after["ratings_summary"]
        check(
            "Test 7d: Ratings summary increments thumbs_up (+1), thumbs_down (+1), total_rated (+2)",
            a_rat["thumbs_up"] == b_rat["thumbs_up"] + 1
            and a_rat["thumbs_down"] == b_rat["thumbs_down"] + 1
            and a_rat["total_rated"] == b_rat["total_rated"] + 2
            and a_rat["satisfaction_rate"] is not None,
            f"before={b_rat}, after={a_rat}",
        )

        perf = after["performance"]
        check(
            "Test 7e: Performance reports real cache telemetry (50.0% hit rate) & honest unmeasured latency",
            perf["cache"]["hits"] == 1
            and perf["cache"]["misses"] == 1
            and perf["cache"]["size"] == 1
            and perf["cache"]["hit_rate"] == 50.0
            and perf["avg_response_latency_ms"] is None
            and perf["latency_tracking_available"] is False,
            f"perf={perf}",
        )

        check(
            "Test 7f: Daily 7-day activity contains 7 UTC days with today's message delta (+4)",
            len(after["daily_activity_7d"]) == 7
            and after["daily_activity_7d"][-1]["messages_count"]
            == baseline["daily_activity_7d"][-1]["messages_count"] + 4,
            f"daily={after['daily_activity_7d']}",
        )

        # Test 8: Security & Privacy audit
        raw_payload = json.dumps(after)
        allowed_recent_keys = {"id", "name", "role", "conversations_count", "messages_count", "created_at"}
        recent_keys_ok = all(set(item.keys()) == allowed_recent_keys for item in after["recent_activity"])
        no_emails_leaked = all(email not in raw_payload for email in DAY11_TEST_EMAILS)
        no_secrets_leaked = (
            "password_hash" not in raw_payload
            and "Bearer" not in raw_payload
            and (app.config.get("JWT_SECRET_KEY") or "___") not in raw_payload
        )
        headers_ok = (
            res_after.headers.get("X-Content-Type-Options") == "nosniff"
            and res_after.headers.get("X-Frame-Options") == "DENY"
            and res_after.headers.get("Cache-Control") == "no-store"
        )
        check(
            "Test 8: Security & privacy audit (no password_hash/tokens/secrets/emails, strict keys & headers)",
            recent_keys_ok and no_emails_leaked and no_secrets_leaked and headers_ok,
            f"keys={recent_keys_ok}, no_emails={no_emails_leaked}, no_secrets={no_secrets_leaked}, headers={headers_ok}",
        )

    finally:
        cleanup_day11_users(db)

    # Test 9: Empty-activity database state (isolated temporary DB)
    empty_app = create_app(Day11EmptyDbConfig)
    empty_client = empty_app.test_client()
    empty_db = get_db()
    try:
        empty_db.messages.delete_many({})
        empty_db.conversations.delete_many({})
        empty_db.users.delete_many({})

        reg_e = register_user(empty_client, "Empty DB Admin", DAY11_ADMIN_EMAIL)
        e_data = reg_e.get_json()
        e_token = e_data["token"]
        empty_db.users.update_one({"_id": ObjectId(e_data["user"]["id"])}, {"$set": {"role": "admin"}})

        res_empty = empty_client.get(
            "/api/admin/analytics",
            headers={"Authorization": f"Bearer {e_token}"},
        )
        e_json = res_empty.get_json()
        check(
            "Test 9: Empty-activity DB returns 200 with 0 counts, None rates, and 7 zeroed daily buckets",
            res_empty.status_code == 200
            and e_json["overview"]["total_users"] == 1
            and e_json["overview"]["active_users_24h"] == 0
            and e_json["overview"]["active_users_7d"] == 0
            and e_json["overview"]["total_conversations"] == 0
            and e_json["overview"]["total_messages"] == 0
            and e_json["overview"]["avg_messages_per_conversation"] is None
            and e_json["ratings_summary"]["total_rated"] == 0
            and e_json["ratings_summary"]["satisfaction_rate"] is None
            and e_json["performance"]["cache"]["hit_rate"] is None
            and e_json["performance"]["avg_response_latency_ms"] is None
            and e_json["performance"]["latency_tracking_available"] is False
            and len(e_json["daily_activity_7d"]) == 7
            and all(d["messages_count"] == 0 for d in e_json["daily_activity_7d"]),
            f"status={res_empty.status_code}, json={e_json}",
        )
    finally:
        if mongo_client is not None:
            mongo_client.drop_database("techbot_test_empty_day11_db")

    print("=" * 68)
    print(f"DAY 11 RESULTS: {passed} passed, {failed} failed")
    print("=" * 68)
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    run_tests()
