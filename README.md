# TechBot Backend API

Production **Flask + Flask-SocketIO + MongoDB** backend for **TechBot – AI Multi-Assistant Chatbot**, powering two specialized assistants (**Technical Assistant** and **English Learning Assistant**) with JWT authentication, `bcrypt` password hashing, real-time Socket.IO messaging, MongoDB persistence, LRU+TTL AI response caching, rate limiting, and database-backed Admin Analytics RBAC.

- **Live Backend URL (Render):** https://techbot-backend-d5fd.onrender.com
- **Live Health Endpoint:** https://techbot-backend-d5fd.onrender.com/api/health
- **Live Frontend URL (Vercel):** https://tech-bot-frontend.vercel.app
- **Backend GitHub Repository:** https://github.com/ShraddhaThitte28/TechBot-Backend
- **Frontend GitHub Repository:** https://github.com/ShraddhaThitte28/TechBot-Frontend
- **Shared System Architecture:** https://github.com/ShraddhaThitte28/TechBot-Frontend/blob/main/docs/ARCHITECTURE.md
- **Shared Project Documentation:** https://github.com/ShraddhaThitte28/TechBot-Frontend/blob/main/docs/PROJECT_DOCUMENTATION.md

---

## Technology Stack & Versions

| Package / Tool | Version | Purpose |
| :--- | :--- | :--- |
| Python | `3.14` (local) / `3.x` (Render) | Runtime environment |
| `Flask` | `3.1.0` | REST API framework & Blueprints |
| `Flask-Cors` | `5.0.1` | Strict origin-based CORS enforcement |
| `Flask-Limiter` | `3.12` | Per-user/IP API rate limiting |
| `Flask-SocketIO` | `5.5.1` | Real-time WebSocket & room messaging |
| `gunicorn` | `23.0.0` | Production WSGI server (`gthread` worker) |
| `simple-websocket` | `1.1.0` | Native WebSocket support for Gunicorn `gthread` |
| `pymongo` | `4.10.1` | MongoDB & MongoDB Atlas driver |
| `dnspython` | `2.7.0` | SRV DNS resolution for `mongodb+srv://` Atlas URIs |
| `PyJWT` | `2.10.1` | `HS256` JWT token issuance & verification |
| `bcrypt` | `4.2.1` | Salted password hashing |
| `openai` | `1.63.2` | OpenAI-compatible Python SDK (configured for **OpenRouter** in production) |
| `python-dotenv` | `1.0.1` | Local `.env` loading |

---

## Flask Project Structure

```text
backend/
├── app/
│   ├── __init__.py               # create_app(), CORS, security headers, error handlers, init_mongo()
│   ├── config.py                 # Environment-driven Config class
│   ├── extensions.py             # Shared Limiter (rate_limit_key) & SocketIO instances
│   ├── socket_events.py          # Authenticated Socket.IO handlers & room management
│   ├── middleware/
│   │   └── auth_middleware.py    # JWT helpers, @token_required, DB-backed @admin_required
│   ├── models/
│   │   ├── db_init.py            # Automatic idempotent creation of 8 MongoDB indexes
│   │   ├── user_model.py         # Users, bcrypt hashing, preferences normalization
│   │   ├── conversation_model.py # Conversations CRUD, atomic rename/category, cascade delete
│   │   └── message_model.py      # Messages persistence, ratings & feedback
│   ├── routes/
│   │   ├── health_routes.py      # GET /api/health
│   │   ├── auth_routes.py        # /api/auth/*
│   │   ├── conversation_routes.py# /api/conversations/*
│   │   ├── chat_routes.py        # /api/chat/*
│   │   ├── preferences_routes.py # /api/preferences
│   │   └── admin_routes.py       # GET /api/admin/analytics ($facet aggregation)
│   └── services/
│       ├── ai_service.py         # OpenAI-compatible AI client (OpenRouter), error translation, caching
│       ├── cache_service.py      # Thread-safe bounded LRU+TTL ResponseCache
│       └── prompts.py            # Dual-persona system prompts & category tone modifiers
├── tests/                        # test_day2.py – test_day11.py (107 automated tests)
├── .env.example                  # Environment variable template (placeholders only)
├── .gitignore
├── requirements.txt
└── run.py                        # WSGI entrypoint (`run:app`) & local dev runner
```

---

## Application Architecture & Security

- **App Factory (`app/__init__.py`):** `create_app()` loads `Config`, applies strict `CORS_ORIGINS` to `/api/*` and Socket.IO, initializes `ResponseCache`, `Flask-Limiter`, HTTP security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Cache-Control: no-store` on `/api/*`), JSON error handlers (`404`, `405`, `413`, `429`, `500`), MongoDB connection + indexes, and registers all 6 Blueprints.
- **Authentication & RBAC (`app/middleware/auth_middleware.py`):**
  - Passwords hashed with `bcrypt.gensalt()` + `bcrypt.hashpw()`; `password_hash` is projected out on authenticated lookups (`UserModel.find_by_id`) and never serialized.
  - `@token_required` validates `Authorization: Bearer <jwt>` (`HS256`) and attaches `request.current_user`.
  - Public registration (`POST /api/auth/register`) always sets `role = "user"` and ignores any client-supplied `role`.
  - `@admin_required` enforces strictly database-backed authorization (`user.get("role") == "admin"`), returning HTTP `403 forbidden` to normal users and HTTP `401` to unauthenticated callers.
- **Data Isolation & Persistence Safety:** Every conversation and message query filters strictly by both resource `_id` and authenticated `user_id`. Chat persistence uses compensating rollback if assistant message persistence or timestamp updates fail.
- **Caching & Rate Limiting:** `ResponseCache` (thread-safe LRU+TTL, default 256 entries / 300s TTL) keys on persona, category, model, 20-message context digest, and normalized user prompt; failed AI calls are never cached. `Flask-Limiter` rate-limits login (`20/min`), registration (`10/min`), and chat (`30/min`) using hashed bearer tokens or client IPs.

---

## MongoDB Database Design (`techbot_db`)

`init_mongo()` connects with `serverSelectionTimeoutMS=5000`, pings MongoDB (`admin.command("ping")`), and runs `create_database_indexes(db)` to auto-create collections and **8 idempotent indexes**:

### Collections & Fields
1. **`users`**: `_id`, `name`, `email` (unique: `idx_users_email_unique`), `role` (`"user"|"admin"`), `password_hash`, `preferences` (`{theme, custom_bot_names: {technical_assistant, english_learning_assistant}, default_category}`), `created_at`, `updated_at`.
2. **`conversations`**: `_id`, `user_id`, `chatbot_id` (`technical_assistant` | `english_learning_assistant`), `category` (`general` | `casual` | `professional` | `creative`), `title`, `created_at`, `updated_at`.
   - Indexes: `idx_conversations_user_created`, `idx_conversations_chatbot_id`, `idx_conversations_user_chatbot_created`, `idx_conversations_user_category_created`.
3. **`messages`**: `_id`, `conversation_id`, `user_id`, `sender` (`"user"|"assistant"`), `content`, `rating` (`"up"|"down"|null`), `feedback` (optional string <= 500 chars), `rated_at`, `created_at`.
   - Indexes: `idx_messages_conversation_created`, `idx_messages_conv_user_created`, `idx_messages_user_rating`.

---

## Complete REST API Reference (**15 Verified Endpoints**)

| # | Method | Endpoint | Auth | Description |
| :-: | :--- | :--- | :---: | :--- |
| 1 | `GET` | `/api/health` | Public | MongoDB ping health check (`200 healthy` or `503 unhealthy`) |
| 2 | `POST` | `/api/auth/register` | Public | Register user (`role="user"`), bcrypt hash, issue JWT |
| 3 | `POST` | `/api/auth/login` | Public | Validate string credentials, issue JWT |
| 4 | `GET` | `/api/auth/me` | JWT | Fetch authenticated user profile & preferences |
| 5 | `POST` | `/api/conversations` | JWT | Create conversation (`chatbot_id`, optional `title`, `category`) |
| 6 | `GET` | `/api/conversations` | JWT | List user's conversations (`?chatbot_id=`, `?category=`) |
| 7 | `GET` | `/api/conversations/<conversation_id>` | JWT | Fetch owned conversation + chronological messages |
| 8 | `PATCH` | `/api/conversations/<conversation_id>/rename` | JWT | Atomically rename owned conversation (`find_one_and_update`) |
| 9 | `PATCH` | `/api/conversations/<conversation_id>/category` | JWT | Atomically update category (`find_one_and_update`) |
| 10 | `DELETE` | `/api/conversations/<conversation_id>` | JWT | Delete owned conversation & cascade-delete messages |
| 11 | `POST` | `/api/chat/message` | JWT | Send message (<= 8,000 chars), 20-msg context, OpenRouter AI, persist |
| 12 | `PATCH` | `/api/chat/messages/<message_id>/rating` | JWT | Rate owned assistant message (`up`/`down`/`null`) + feedback |
| 13 | `GET` | `/api/preferences` | JWT | Retrieve normalized user preferences |
| 14 | `PATCH` | `/api/preferences` | JWT | Update & persist user preferences |
| 15 | `GET` | `/api/admin/analytics` | JWT + Admin | `$facet` aggregated user, chat, rating & cache analytics (`403` for normal users) |

---

## Real-Time Socket.IO Events (`app/socket_events.py`)

| Event | Direction | Auth / Verification | Behavior |
| :--- | :--- | :--- | :--- |
| `connect` | Client → Server | JWT in `auth.token` | Rejects missing/invalid/expired tokens; stores session in `authenticated_sessions` |
| `disconnect` | Client → Server | Session SID | Evicts session cleanly |
| `join_conversation` | Client → Server | Owned `conversation_id` | Joins room `conv:<id>` and returns ack `{status: "ok"|"error"}` |
| `leave_conversation` | Client → Server | Session SID | Leaves room `conv:<id>` |
| `send_message` | Client → Server | Owned conv + persona match | Calls `AIService`, persists turn with compensating rollback, broadcasts `new_message` to room, returns ack |

---

## AI Provider Integration & Personas (`app/services/ai_service.py`, `prompts.py`)

- **Production AI Provider:** **OpenRouter** via the OpenAI-compatible Python SDK (`AI_PROVIDER_BASE_URL=https://openrouter.ai/api/v1`, `AI_MODEL_NAME=openrouter/free`, `AI_MAX_TOKENS=2048`, `AI_MAX_RETRIES=0`). Provider base URL and model ID are fully environment-configurable.
- **Personas:** `technical_assistant` (CS, programming, DSA, SQL, interview prep with off-topic guardrails) and `english_learning_assistant` (grammar rules with accurate verb/auxiliary classifications, vocabulary, pronunciation, and clean Markdown formatting).
- **Category Tone Modifiers:** `general`, `casual`, `professional`, and `creative` dynamically adjust system instructions.
- **Error Translation:** Maps provider `429`, timeouts (`504`), auth/status/connection errors (`502`), and missing `AI_API_KEY` (`503 ai_unconfigured`) into safe JSON responses without leaking API keys.

---

## Environment Variables (Placeholders Only)

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `FLASK_ENV` | Yes (Prod) | — | Set to `production` on Render (enforces `SECRET_KEY` & `JWT_SECRET_KEY`) |
| `FLASK_DEBUG` | No | `False` | Local `run.py` debug flag (keep `False` in production) |
| `PORT` | No | `5000` | Server port for `run.py` (Render injects `$PORT` automatically) |
| `SECRET_KEY` | Yes (Prod) | — | Strong random 32+ char Flask secret |
| `JWT_SECRET_KEY` | Yes (Prod) | — | Distinct strong random 32+ char JWT secret |
| `JWT_ACCESS_TOKEN_EXPIRES_HOURS` | No | `24` | JWT lifetime in hours |
| `JWT_ALGORITHM` | No | `HS256` | JWT signing algorithm |
| `MONGO_URI` | Yes (Prod) | `mongodb://localhost:27017` | MongoDB Atlas SRV URI (RFC 3986 encoded) |
| `MONGO_DB_NAME` | No | `techbot_db` | MongoDB database name |
| `CORS_ORIGINS` | Yes (Prod) | `http://localhost:3000` | Comma-separated allowed frontend origins (no trailing slash) |
| `AI_API_KEY` | Yes (for AI) | — | OpenRouter API key (or compatible provider key) |
| `AI_PROVIDER_BASE_URL` | Yes (Prod) | `https://generativelanguage.googleapis.com/v1beta/openai/` | Set to `https://openrouter.ai/api/v1` for OpenRouter |
| `AI_MODEL_NAME` | Yes (Prod) | `gemini-3.5-flash-lite` | Set to `openrouter/free` for OpenRouter |
| `AI_MAX_TOKENS` | No | `1024` | Max completion tokens per AI response |
| `AI_TEMPERATURE` | No | `0.7` | Sampling temperature |
| `AI_REQUEST_TIMEOUT` | No | `25` | Upstream AI request timeout (seconds) |
| `AI_MAX_RETRIES` | No | `0` | SDK auto-retries (`0` prevents duplicate calls) |
| `MAX_CONTENT_LENGTH` | No | `1048576` | Max HTTP request body size (1 MB; returns `413`) |
| `AI_CACHE_ENABLED` | No | `true` | Enable LRU+TTL response cache |
| `AI_CACHE_TTL_SECONDS` | No | `300` | Cache entry TTL in seconds |
| `AI_CACHE_MAX_SIZE` | No | `256` | Maximum cached responses |
| `RATELIMIT_ENABLED` | No | `true` | Enable Flask-Limiter |
| `RATELIMIT_STORAGE_URI` | No | `memory://` | Rate-limiter storage backend |
| `RATE_LIMIT_LOGIN` | No | `20 per minute` | Login endpoint rate limit |
| `RATE_LIMIT_REGISTER` | No | `10 per minute` | Registration endpoint rate limit |
| `RATE_LIMIT_CHAT` | No | `30 per minute` | Chat message endpoint rate limit |

---

## Local Installation & Execution

```bash
git clone https://github.com/ShraddhaThitte28/TechBot-Backend.git
cd TechBot-Backend
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS / Linux:      source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # Fill in local secrets (never commit .env)
python run.py
```

---

## Testing Results

All 9 automated backend suites run against isolated `techbot_test_db` with targeted test-user cleanup:
- `test_day2.py`: **12/12** | `test_day3.py`: **12/12** | `test_day5.py`: **10/10** | `test_day6.py`: **12/12** | `test_day7.py`: **10/10** | `test_day8.py`: **16/16** | `test_day9.py`: **10/10** | `test_day10.py`: **10/10** | `test_day11.py`: **15/15**
- **Total Backend Automated Tests:** **107/107 passed, 0 failed** (exit code `0`).

---

## Render Deployment Configuration (Free `$0/month` Plan)

- **Repository:** `ShraddhaThitte28/TechBot-Backend` (`main` branch)
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:**
  ```bash
  gunicorn --worker-class gthread -w 1 --threads 100 --timeout 120 --bind 0.0.0.0:$PORT run:app
  ```
- **Health Check Path:** `/api/health`
- **Live Status:** Verified HTTP `200 OK` (`"status": "healthy"`, MongoDB Atlas `"connected"` to `techbot_db`, `access-control-allow-origin: https://tech-bot-frontend.vercel.app`).

---

## Current Limitations
- **Render Free Tier:** Spins down after ~15 minutes of inactivity (~30–60s cold start on first request).
- **In-Memory State:** `ResponseCache` and `Flask-Limiter` (`memory://`) reset on restart; `-w 1` single worker is required.
- **Latency Tracking:** Per-message AI response latency is not persisted in MongoDB (`avg_response_latency_ms: null`).

---

## Application Screenshots

*(Hosted in the central documentation folder of [TechBot-Frontend](https://github.com/ShraddhaThitte28/TechBot-Frontend/tree/main/docs/screenshots).)*

### Authentication (Login, Registration & Password Visibility)
![Login Page](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/01_Login_Page.jpg)
![Registration Page](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/02_Registration_Page.png)
![Registration Password Visible and Mismatch Validation](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/09_Registration_password_Visible.png)

### Landing & Assistant Workspaces
![Assistant Selection](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/05_Assistant_Selection.png)
![Technical Assistant Workspace](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/03_Technical_Assistant.png)
![English Learning Assistant Workspace](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/04_English-Learning-Assistant.png)

### Live AI Responses, Chat History & Feedback Ratings
![Technical Assistant Live Response](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/12_Technical_Assistance_Response.jpg)
![English Learning Assistant Live Response](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/13_English_Learning_Assistance_Response.jpg)
![Chat History](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/14_Chat_History.jpg)
![Response Ratings and Feedback](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/15_Feedback.jpg)

### Conversation Management (Rename & Delete)
![Rename Conversation](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/10_Rename_Conversation.png)
![Delete Conversation](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/08_Delete_Conversation.png)

### Personalization Settings & Themes
![Settings Page](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/11_Settings_Page.png)
![Light Theme](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/07_Light_Theme.png)
![Dark Theme](https://raw.githubusercontent.com/ShraddhaThitte28/TechBot-Frontend/main/docs/screenshots/06_Dark_Theme.png)
