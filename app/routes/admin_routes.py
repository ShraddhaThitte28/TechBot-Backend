from datetime import datetime, timedelta, timezone
from flask import Blueprint, jsonify
from app import get_db
from app.middleware.auth_middleware import token_required, admin_required
from app.models.conversation_model import VALID_CHATBOT_IDS, VALID_CHAT_CATEGORIES
from app.services.cache_service import ai_response_cache

admin_bp = Blueprint("admin", __name__)

CHATBOT_LABELS = {
    "technical_assistant": "Technical Assistant",
    "english_learning_assistant": "English Learning Assistant",
}


def _to_iso(value) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value is not None else ""


@admin_bp.route("/analytics", methods=["GET"])
@token_required
@admin_required
def get_admin_analytics():
    """
    Admin-only analytics endpoint aggregating persisted MongoDB user activity,
    conversation/message volume, chatbot usage, categories, ratings, and
    in-memory AI cache performance. Uses consolidated $facet pipelines to
    minimize database round-trips and never exposes secrets, password hashes,
    tokens, or private user emails.
    """
    db = get_db()
    if db is None:
        return jsonify({
            "error": "Database unavailable",
            "message": "MongoDB connection is not active."
        }), 503

    now = datetime.now(timezone.utc)
    cutoff_24h = now - timedelta(hours=24)
    cutoff_7d = now - timedelta(days=7)
    today_utc = now.date()
    seven_day_start = datetime(
        today_utc.year, today_utc.month, today_utc.day, tzinfo=timezone.utc
    ) - timedelta(days=6)

    # 1. Total users + recent users (2 lightweight queries)
    total_users = db.users.count_documents({})
    recent_users = list(
        db.users.find(
            {},
            {"_id": 1, "name": 1, "role": 1, "created_at": 1}
        ).sort("created_at", -1).limit(10)
    )
    recent_user_ids = [u["_id"] for u in recent_users]

    # 2. Consolidated conversations $facet aggregation (1 round-trip)
    conv_facet_result = next(
        db.conversations.aggregate([
            {
                "$facet": {
                    "total": [{"$count": "count"}],
                    "by_bot": [{"$group": {"_id": "$chatbot_id", "count": {"$sum": 1}}}],
                    "by_category": [
                        {
                            "$group": {
                                "_id": {"$ifNull": ["$category", "general"]},
                                "count": {"$sum": 1},
                            }
                        }
                    ],
                    "active_24h": [
                        {"$match": {"updated_at": {"$gte": cutoff_24h}}},
                        {"$group": {"_id": "$user_id"}},
                    ],
                    "active_7d": [
                        {"$match": {"updated_at": {"$gte": cutoff_7d}}},
                        {"$group": {"_id": "$user_id"}},
                    ],
                    "recent_user_counts": [
                        {"$match": {"user_id": {"$in": recent_user_ids}}},
                        {"$group": {"_id": "$user_id", "count": {"$sum": 1}}},
                    ],
                }
            }
        ]),
        {},
    )

    total_conversations = (
        int(conv_facet_result["total"][0]["count"])
        if conv_facet_result.get("total")
        else 0
    )

    conv_by_bot = {bot_id: 0 for bot_id in VALID_CHATBOT_IDS}
    for row in conv_facet_result.get("by_bot", []):
        if row["_id"] in conv_by_bot:
            conv_by_bot[row["_id"]] = int(row["count"])

    conv_by_category = {cat: 0 for cat in VALID_CHAT_CATEGORIES}
    for row in conv_facet_result.get("by_category", []):
        cat = row["_id"] if row["_id"] in conv_by_category else "general"
        conv_by_category[cat] += int(row["count"])

    user_conv_counts = {
        row["_id"]: int(row["count"])
        for row in conv_facet_result.get("recent_user_counts", [])
    }

    # 3. Consolidated messages $facet aggregation (1 round-trip)
    msg_facet_result = next(
        db.messages.aggregate([
            {
                "$facet": {
                    "total": [{"$count": "count"}],
                    "by_sender": [{"$group": {"_id": "$sender", "count": {"$sum": 1}}}],
                    "ratings": [
                        {"$match": {"sender": "assistant", "rating": {"$in": ["up", "down"]}}},
                        {"$group": {"_id": "$rating", "count": {"$sum": 1}}},
                    ],
                    "active_24h": [
                        {"$match": {"created_at": {"$gte": cutoff_24h}}},
                        {"$group": {"_id": "$user_id"}},
                    ],
                    "active_7d": [
                        {"$match": {"created_at": {"$gte": cutoff_7d}}},
                        {"$group": {"_id": "$user_id"}},
                    ],
                    "daily_7d": [
                        {"$match": {"created_at": {"$gte": seven_day_start}}},
                        {
                            "$group": {
                                "_id": {
                                    "$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}
                                },
                                "messages_count": {"$sum": 1},
                                "unique_users": {"$addToSet": "$user_id"},
                            }
                        },
                    ],
                    "recent_user_counts": [
                        {"$match": {"user_id": {"$in": recent_user_ids}}},
                        {"$group": {"_id": "$user_id", "count": {"$sum": 1}}},
                    ],
                }
            }
        ]),
        {},
    )

    total_messages = (
        int(msg_facet_result["total"][0]["count"])
        if msg_facet_result.get("total")
        else 0
    )

    sender_counts = {"user": 0, "assistant": 0}
    for row in msg_facet_result.get("by_sender", []):
        if row["_id"] in sender_counts:
            sender_counts[row["_id"]] = int(row["count"])

    rating_counts = {"up": 0, "down": 0}
    for row in msg_facet_result.get("ratings", []):
        if row["_id"] in rating_counts:
            rating_counts[row["_id"]] = int(row["count"])

    user_msg_counts = {
        row["_id"]: int(row["count"])
        for row in msg_facet_result.get("recent_user_counts", [])
    }

    active_24h_ids = {
        row["_id"] for row in conv_facet_result.get("active_24h", [])
    } | {
        row["_id"] for row in msg_facet_result.get("active_24h", [])
    }
    active_7d_ids = {
        row["_id"] for row in conv_facet_result.get("active_7d", [])
    } | {
        row["_id"] for row in msg_facet_result.get("active_7d", [])
    }

    avg_messages_per_conversation = (
        round(total_messages / total_conversations, 2)
        if total_conversations > 0
        else None
    )

    # 4. Messages per chatbot via $lookup (1 round-trip)
    msg_by_bot = {bot_id: 0 for bot_id in VALID_CHATBOT_IDS}
    if total_messages > 0:
        for row in db.messages.aggregate([
            {
                "$lookup": {
                    "from": "conversations",
                    "localField": "conversation_id",
                    "foreignField": "_id",
                    "as": "conv",
                }
            },
            {"$unwind": "$conv"},
            {"$group": {"_id": "$conv.chatbot_id", "count": {"$sum": 1}}},
        ]):
            if row["_id"] in msg_by_bot:
                msg_by_bot[row["_id"]] = int(row["count"])

    chatbot_usage = [
        {
            "chatbot_id": bot_id,
            "label": CHATBOT_LABELS.get(bot_id, bot_id),
            "conversations_count": conv_by_bot[bot_id],
            "messages_count": msg_by_bot[bot_id],
        }
        for bot_id in VALID_CHATBOT_IDS
    ]

    category_breakdown = [
        {
            "category": cat,
            "conversations_count": conv_by_category[cat],
        }
        for cat in VALID_CHAT_CATEGORIES
    ]

    total_rated = rating_counts["up"] + rating_counts["down"]
    satisfaction_rate = (
        round((rating_counts["up"] / total_rated) * 100, 1)
        if total_rated > 0
        else None
    )

    # 5. Performance & cache telemetry (honest reporting: response latency is not persisted)
    raw_cache = ai_response_cache.stats()
    cache_total_lookups = raw_cache["hits"] + raw_cache["misses"]
    cache_hit_rate = (
        round((raw_cache["hits"] / cache_total_lookups) * 100, 1)
        if cache_total_lookups > 0
        else None
    )

    # 6. Daily activity over last 7 UTC calendar days
    daily_map = {
        row["_id"]: {
            "messages_count": int(row["messages_count"]),
            "active_users": len(row.get("unique_users", [])),
        }
        for row in msg_facet_result.get("daily_7d", [])
    }

    daily_activity_7d = []
    for offset in range(6, -1, -1):
        day_str = (today_utc - timedelta(days=offset)).isoformat()
        entry = daily_map.get(day_str, {"messages_count": 0, "active_users": 0})
        daily_activity_7d.append({
            "date": day_str,
            "messages_count": entry["messages_count"],
            "active_users": entry["active_users"],
        })

    # 7. Recent user activity (safe non-PII fields only)
    recent_activity = [
        {
            "id": str(u["_id"]),
            "name": u.get("name", "User"),
            "role": u.get("role", "user"),
            "conversations_count": user_conv_counts.get(u["_id"], 0),
            "messages_count": user_msg_counts.get(u["_id"], 0),
            "created_at": _to_iso(u.get("created_at")),
        }
        for u in recent_users
    ]

    return jsonify({
        "overview": {
            "total_users": total_users,
            "active_users_24h": len(active_24h_ids),
            "active_users_7d": len(active_7d_ids),
            "total_conversations": total_conversations,
            "total_messages": total_messages,
            "user_messages": sender_counts["user"],
            "assistant_messages": sender_counts["assistant"],
            "avg_messages_per_conversation": avg_messages_per_conversation,
        },
        "chatbot_usage": chatbot_usage,
        "category_breakdown": category_breakdown,
        "ratings_summary": {
            "thumbs_up": rating_counts["up"],
            "thumbs_down": rating_counts["down"],
            "total_rated": total_rated,
            "satisfaction_rate": satisfaction_rate,
        },
        "performance": {
            "cache": {
                **raw_cache,
                "hit_rate": cache_hit_rate,
            },
            "avg_response_latency_ms": None,
            "latency_tracking_available": False,
        },
        "daily_activity_7d": daily_activity_7d,
        "recent_activity": recent_activity,
        "generated_at": now.isoformat(),
    }), 200
