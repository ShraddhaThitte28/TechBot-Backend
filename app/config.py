import os
from dotenv import load_dotenv

_BACKEND_ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
load_dotenv(_BACKEND_ENV_PATH)
load_dotenv()

class Config:
    # SECRET_KEY for sessions
    SECRET_KEY = os.getenv("SECRET_KEY")
    if not SECRET_KEY and os.getenv("FLASK_ENV") == "production":
        raise ValueError("CRITICAL: SECRET_KEY environment variable must be set in production mode.")

    # JWT Authentication Configuration - read independently without fallback
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
    if not JWT_SECRET_KEY and os.getenv("FLASK_ENV") == "production":
        raise ValueError("CRITICAL: JWT_SECRET_KEY environment variable must be set in production mode.")

    try:
        expires_val = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRES_HOURS", "24"))
        if expires_val <= 0:
            raise ValueError()
        JWT_ACCESS_TOKEN_EXPIRES_HOURS = expires_val
    except ValueError:
        raise ValueError("JWT_ACCESS_TOKEN_EXPIRES_HOURS must be a positive integer.")

    JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")

    # MongoDB Configuration
    MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
    MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "techbot_db")

    # CORS Configuration
    CORS_ORIGINS = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if origin.strip()]

    # AI Model Provider Configuration (Google Gemini OpenAI-Compatible API)
    # Note: Flask will start even if AI_API_KEY is not configured
    AI_PROVIDER_BASE_URL = os.getenv("AI_PROVIDER_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    AI_API_KEY = os.getenv("AI_API_KEY")
    AI_MODEL_NAME = os.getenv("AI_MODEL_NAME", "gemini-3.5-flash-lite")
    AI_MAX_TOKENS = int(os.getenv("AI_MAX_TOKENS", "1024"))
    AI_TEMPERATURE = float(os.getenv("AI_TEMPERATURE", "0.7"))
    AI_REQUEST_TIMEOUT = int(os.getenv("AI_REQUEST_TIMEOUT", "25"))
    # Number of automatic SDK-level retries. Default 0: never silently repeat AI requests.
    AI_MAX_RETRIES = int(os.getenv("AI_MAX_RETRIES", "0"))

    # Request payload limit (1 MB default; protects against oversized request bodies -> HTTP 413)
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_CONTENT_LENGTH", str(1024 * 1024)))

    # Request Caching for Repeated AI Queries (Day 10)
    AI_CACHE_ENABLED = os.getenv("AI_CACHE_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
    AI_CACHE_TTL_SECONDS = int(os.getenv("AI_CACHE_TTL_SECONDS", "300"))
    AI_CACHE_MAX_SIZE = int(os.getenv("AI_CACHE_MAX_SIZE", "256"))

    # Rate limiting (Flask-Limiter). Format: "<count> per <second|minute|hour|day>"
    RATELIMIT_ENABLED = os.getenv("RATELIMIT_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
    RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True
    RATE_LIMIT_LOGIN = os.getenv("RATE_LIMIT_LOGIN", "20 per minute")
    RATE_LIMIT_REGISTER = os.getenv("RATE_LIMIT_REGISTER", "10 per minute")
    RATE_LIMIT_CHAT = os.getenv("RATE_LIMIT_CHAT", "30 per minute")
