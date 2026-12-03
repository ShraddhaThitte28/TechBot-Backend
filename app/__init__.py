from flask import Flask, jsonify
from flask_cors import CORS
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from app.config import Config
from app.models.db_init import create_database_indexes

mongo_client = None
db = None

def get_db():
    return db

def init_mongo(app):
    global mongo_client, db
    mongo_uri = app.config.get("MONGO_URI")
    db_name = app.config.get("MONGO_DB_NAME")
    try:
        mongo_client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
        mongo_client.admin.command("ping")
        db = mongo_client[db_name]
        
        # Initialize database indexes safely
        create_database_indexes(db)
        
        app.logger.info("MongoDB connection and indexes initialized successfully.")
        return True, "MongoDB connected successfully"
    except (ConnectionFailure, ServerSelectionTimeoutError) as err:
        app.logger.warning(f"MongoDB connection failed: {err}")
        return False, f"MongoDB connection failed: {err}"
    except Exception as err:
        app.logger.warning(f"Unexpected MongoDB error: {err}")
        return False, f"MongoDB error: {err}"

def register_error_handlers(app):
    """Consistent JSON error responses that never leak stack traces or internal details."""
    @app.errorhandler(429)
    def handle_rate_limit(err):
        # Flask-Limiter adds Retry-After / X-RateLimit-* headers to this response automatically.
        return jsonify({
            "error": "rate_limit_exceeded",
            "message": "Too many requests. Please wait a moment and try again."
        }), 429

    @app.errorhandler(404)
    def handle_not_found(err):
        return jsonify({"error": "not_found", "message": "The requested resource was not found."}), 404

    @app.errorhandler(405)
    def handle_method_not_allowed(err):
        return jsonify({"error": "method_not_allowed", "message": "This HTTP method is not allowed for the requested resource."}), 405

    @app.errorhandler(413)
    def handle_too_large(err):
        return jsonify({"error": "payload_too_large", "message": "The request body is too large."}), 413

    @app.errorhandler(Exception)
    def handle_unexpected(err):
        from werkzeug.exceptions import HTTPException
        if isinstance(err, HTTPException):
            return jsonify({"error": (err.name or "error").lower().replace(" ", "_"), "message": err.description}), err.code
        app.logger.exception(f"Unhandled server error: {err}")
        return jsonify({"error": "internal_server_error", "message": "An unexpected server error occurred. Please try again later."}), 500

def register_security_headers(app):
    """Apply baseline HTTP security headers to every response."""
    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-XSS-Protection", "0")
        from flask import request as flask_request
        if flask_request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    cors_origins = app.config.get("CORS_ORIGINS", ["http://localhost:3000"])
    CORS(
        app,
        resources={
            r"/api/*": {
                "origins": cors_origins,
                "methods": ["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
                "allow_headers": ["Content-Type", "Authorization"],
                "expose_headers": [
                    "Retry-After",
                    "X-RateLimit-Limit",
                    "X-RateLimit-Remaining",
                    "X-RateLimit-Reset",
                ],
                "max_age": 600,
            }
        },
    )

    # Configure and reset AI response cache for clean app initialization
    from app.services.cache_service import ai_response_cache
    ai_response_cache.clear()
    ai_response_cache.configure(
        max_size=app.config.get("AI_CACHE_MAX_SIZE", 256),
        ttl_seconds=app.config.get("AI_CACHE_TTL_SECONDS", 300),
    )

    # Rate limiting + JSON error handlers + Security headers
    from app.extensions import limiter, socketio
    limiter.init_app(app)
    register_error_handlers(app)
    register_security_headers(app)

    # Attempt database connection and index setup
    init_mongo(app)

    # Initialize Flask-SocketIO
    socketio.init_app(app, cors_allowed_origins=cors_origins)

    # Register Socket.IO event handlers
    from app import socket_events

    # Register Blueprints
    from app.routes.health_routes import health_bp
    from app.routes.auth_routes import auth_bp
    from app.routes.conversation_routes import conversation_bp
    from app.routes.chat_routes import chat_bp
    from app.routes.preferences_routes import preferences_bp
    from app.routes.admin_routes import admin_bp

    app.register_blueprint(health_bp, url_prefix="/api")
    app.register_blueprint(auth_bp, url_prefix="/api/auth")
    app.register_blueprint(conversation_bp, url_prefix="/api/conversations")
    app.register_blueprint(chat_bp, url_prefix="/api/chat")
    app.register_blueprint(preferences_bp, url_prefix="/api/preferences")
    app.register_blueprint(admin_bp, url_prefix="/api/admin")

    return app
