from flask import Blueprint, jsonify, current_app
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from app import mongo_client, db

health_bp = Blueprint("health", __name__)

@health_bp.route("/health", methods=["GET"])
def health_check():
    db_status = "disconnected"
    db_details = "Not initialized"
    is_healthy = False
    
    if mongo_client is not None:
        try:
            mongo_client.admin.command("ping")
            db_status = "connected"
            db_details = f"Connected to database '{current_app.config.get('MONGO_DB_NAME')}'"
            is_healthy = True
        except (ConnectionFailure, ServerSelectionTimeoutError) as err:
            current_app.logger.warning(f"Health check MongoDB unavailable: {err}")
            db_status = "unavailable"
            db_details = "MongoDB connection is currently unavailable."
            is_healthy = False
        except Exception as err:
            current_app.logger.exception(f"Health check MongoDB error: {err}")
            db_status = "error"
            db_details = "Database health check encountered an unexpected error."
            is_healthy = False
    else:
        db_status = "not_configured"
        db_details = "MongoDB client has not been initialized"
        is_healthy = False

    response_payload = {
        "status": "healthy" if is_healthy else "unhealthy",
        "service": "TechBot Backend API",
        "version": "1.0.0",
        "database": {
            "status": db_status,
            "details": db_details
        }
    }

    # Return HTTP 200 when Flask and MongoDB are both healthy, HTTP 503 if MongoDB is unavailable
    status_code = 200 if is_healthy else 503
    return jsonify(response_payload), status_code
