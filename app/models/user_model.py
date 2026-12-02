import re
from datetime import datetime, timezone
import bcrypt
from bson import ObjectId

VALID_ROLES = ["user", "admin"]
VALID_THEMES = ["system", "light", "dark"]
VALID_DEFAULT_CATEGORIES = ["general", "casual", "professional", "creative"]
MAX_BOT_NAME_LENGTH = 40

DEFAULT_PREFERENCES = {
    "theme": "system",
    "custom_bot_names": {
        "technical_assistant": "",
        "english_learning_assistant": "",
    },
    "default_category": "general",
}


class UserModel:
    @staticmethod
    def get_normalized_preferences(user_doc) -> dict:
        raw = (user_doc or {}).get("preferences") or {}
        raw_names = raw.get("custom_bot_names") if isinstance(raw.get("custom_bot_names"), dict) else {}
        theme = raw.get("theme") if raw.get("theme") in VALID_THEMES else "system"
        default_category = (
            raw.get("default_category")
            if raw.get("default_category") in VALID_DEFAULT_CATEGORIES
            else "general"
        )
        return {
            "theme": theme,
            "custom_bot_names": {
                "technical_assistant": str(raw_names.get("technical_assistant") or "").strip()[:MAX_BOT_NAME_LENGTH],
                "english_learning_assistant": str(raw_names.get("english_learning_assistant") or "").strip()[:MAX_BOT_NAME_LENGTH],
            },
            "default_category": default_category,
        }

    @staticmethod
    def update_preferences(db, user_id, updates: dict):
        if not isinstance(updates, dict):
            raise ValueError("Preferences payload must be a JSON object.")

        obj_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
        user_doc = db.users.find_one({"_id": obj_id}, {"password_hash": 0})
        if not user_doc:
            return None

        prefs = UserModel.get_normalized_preferences(user_doc)

        if "theme" in updates:
            theme = updates["theme"]
            if theme not in VALID_THEMES:
                raise ValueError(f"Invalid theme. Allowed values: {', '.join(VALID_THEMES)}")
            prefs["theme"] = theme

        if "default_category" in updates:
            cat = updates["default_category"]
            if cat not in VALID_DEFAULT_CATEGORIES:
                raise ValueError(f"Invalid default_category. Allowed values: {', '.join(VALID_DEFAULT_CATEGORIES)}")
            prefs["default_category"] = cat

        if "custom_bot_names" in updates:
            names = updates["custom_bot_names"]
            if not isinstance(names, dict):
                raise ValueError("custom_bot_names must be an object.")
            for bot_key in ("technical_assistant", "english_learning_assistant"):
                if bot_key in names:
                    val = names[bot_key]
                    if val is None:
                        prefs["custom_bot_names"][bot_key] = ""
                    elif not isinstance(val, str):
                        raise ValueError(f"Custom name for '{bot_key}' must be a string.")
                    else:
                        cleaned = val.strip()
                        if len(cleaned) > MAX_BOT_NAME_LENGTH:
                            raise ValueError(
                                f"Custom name for '{bot_key}' cannot exceed {MAX_BOT_NAME_LENGTH} characters."
                            )
                        prefs["custom_bot_names"][bot_key] = cleaned

        now = datetime.now(timezone.utc)
        db.users.update_one(
            {"_id": obj_id},
            {"$set": {"preferences": prefs, "updated_at": now}},
        )
        return prefs

    @staticmethod
    def validate_registration_input(name, email, password):
        errors = []
        if not name or not isinstance(name, str) or len(name.strip()) < 2:
            errors.append("Name must be at least 2 characters long.")
        
        email_regex = r"^[\w\.-]+@[\w\.-]+\.\w+$"
        if not email or not isinstance(email, str) or not re.match(email_regex, email.strip()):
            errors.append("A valid email address is required.")
            
        if not password or not isinstance(password, str) or len(password) < 6:
            errors.append("Password must be at least 6 characters long.")

        return errors

    @staticmethod
    def hash_password(password: str) -> str:
        salt = bcrypt.gensalt()
        hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
        return hashed.decode("utf-8")

    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        if not plain_password or not hashed_password:
            return False
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))

    @staticmethod
    def create_user(db, name: str, email: str, password: str, role: str = "user"):
        resolved_role = role if role in VALID_ROLES else "user"
        now = datetime.now(timezone.utc)
        user_doc = {
            "name": name.strip(),
            "email": email.strip().lower(),
            "role": resolved_role,
            "password_hash": UserModel.hash_password(password),
            "created_at": now,
            "updated_at": now
        }
        result = db.users.insert_one(user_doc)
        user_doc["_id"] = result.inserted_id
        return user_doc

    @staticmethod
    def find_by_email(db, email: str):
        if not email:
            return None
        return db.users.find_one({"email": email.strip().lower()})

    @staticmethod
    def find_by_id(db, user_id):
        # Projection excludes the password hash: this lookup runs on every authenticated request
        # and never needs the credential.
        try:
            obj_id = ObjectId(user_id) if isinstance(user_id, str) else user_id
            return db.users.find_one({"_id": obj_id}, {"password_hash": 0})
        except Exception:
            return None

    @staticmethod
    def serialize_user(user_doc):
        if not user_doc:
            return None
        return {
            "id": str(user_doc["_id"]),
            "name": user_doc.get("name", ""),
            "email": user_doc.get("email", ""),
            "role": user_doc.get("role", "user"),
            "preferences": UserModel.get_normalized_preferences(user_doc),
            "created_at": user_doc["created_at"].isoformat() if isinstance(user_doc.get("created_at"), datetime) else str(user_doc.get("created_at", "")),
            "updated_at": user_doc["updated_at"].isoformat() if isinstance(user_doc.get("updated_at"), datetime) else str(user_doc.get("updated_at", ""))
        }
