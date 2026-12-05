import logging
from flask import current_app
from openai import (
    OpenAI,
    RateLimitError,
    APITimeoutError,
    APIConnectionError,
    AuthenticationError,
    PermissionDeniedError,
    APIStatusError,
)
from app.services.prompts import get_system_prompt
from app.services.cache_service import ai_response_cache

logger = logging.getLogger(__name__)

class AIServiceError(Exception):
    def __init__(self, message: str, status_code: int = 502, error_code: str = "ai_error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code

class AIService:
    @staticmethod
    def get_client():
        api_key = current_app.config.get("AI_API_KEY")
        if not api_key or not api_key.strip():
            logger.warning("AI invocation attempted but AI_API_KEY is missing or empty.")
            raise AIServiceError(
                message="The AI assistant is currently unavailable. Please try again later.",
                status_code=503,
                error_code="ai_unconfigured"
            )

        base_url = current_app.config.get("AI_PROVIDER_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
        timeout = current_app.config.get("AI_REQUEST_TIMEOUT", 25)
        # Default 0: the SDK must not silently repeat requests; retries are explicit, user-triggered actions.
        max_retries = current_app.config.get("AI_MAX_RETRIES", 0)

        return OpenAI(
            api_key=api_key.strip(),
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries
        )

    @staticmethod
    def generate_chat_response(chatbot_id: str, past_messages: list, current_user_message: str, category: str = "general") -> str:
        """
        Builds the message payload and calls the AI provider.
        - past_messages must be a chronologically sorted list of dicts: [{'sender': 'user'|'assistant', 'content': '...'}]
        - current_user_message is appended as the final 'user' message.
        """
        system_prompt = get_system_prompt(chatbot_id, category=category)
        if not system_prompt:
            raise AIServiceError(
                message=f"Invalid chatbot_id '{chatbot_id}'.",
                status_code=400,
                error_code="invalid_chatbot_id"
            )

        # Assemble OpenAI-compatible chat messages
        messages_payload = [{"role": "system", "content": system_prompt}]

        for msg in past_messages:
            role = "user" if msg.get("sender") == "user" else "assistant"
            messages_payload.append({
                "role": role,
                "content": msg.get("content", "")
            })

        # Append current user prompt
        messages_payload.append({
            "role": "user",
            "content": current_user_message
        })

        model_name = current_app.config.get("AI_MODEL_NAME", "gemini-3.5-flash-lite")
        max_tokens = current_app.config.get("AI_MAX_TOKENS", 1024)
        temperature = current_app.config.get("AI_TEMPERATURE", 0.7)
        cache_enabled = bool(current_app.config.get("AI_CACHE_ENABLED", True))

        cache_key = None
        if cache_enabled:
            cache_key = ai_response_cache.build_key(
                chatbot_id=chatbot_id,
                category=category,
                model_name=model_name,
                past_messages=past_messages,
                current_user_message=current_user_message,
            )
            cached_reply = ai_response_cache.get(cache_key)
            if cached_reply is not None:
                logger.info("AI response served from request cache.")
                return cached_reply

        client = AIService.get_client()

        try:
            response = client.chat.completions.create(
                model=model_name,
                messages=messages_payload,
                max_tokens=max_tokens,
                temperature=temperature
            )

            if not response.choices or not response.choices[0].message:
                logger.error("AI provider returned an empty choices array.")
                raise AIServiceError(
                    message="AI provider returned an empty response. Please try again.",
                    status_code=502,
                    error_code="empty_ai_response"
                )

            assistant_reply = response.choices[0].message.content
            if not assistant_reply or not assistant_reply.strip():
                logger.error("AI provider returned blank message content.")
                raise AIServiceError(
                    message="AI model produced an empty response. Please try again.",
                    status_code=502,
                    error_code="empty_ai_response"
                )

            cleaned_reply = assistant_reply.strip()
            if cache_enabled and cache_key:
                ttl = int(current_app.config.get("AI_CACHE_TTL_SECONDS", 300))
                ai_response_cache.set(cache_key, cleaned_reply, ttl_seconds=ttl)

            return cleaned_reply

        except RateLimitError as err:
            logger.warning(f"AI provider rate limit exceeded: {err}")
            raise AIServiceError(
                message="The AI service is temporarily busy due to rate limits. Please wait a moment and try again.",
                status_code=429,
                error_code="rate_limit_exceeded"
            )
        except APITimeoutError as err:
            logger.warning(f"AI provider timeout: {err}")
            raise AIServiceError(
                message="The AI model took too long to respond. Please try again.",
                status_code=504,
                error_code="ai_timeout"
            )
        except AuthenticationError as err:
            logger.error(f"AI provider authentication error: {err}")
            raise AIServiceError(
                message="The AI assistant is temporarily unavailable. Please try again later.",
                status_code=502,
                error_code="ai_auth_failed"
            )
        except PermissionDeniedError as err:
            logger.error(f"AI provider permission denied: {err}")
            raise AIServiceError(
                message="The AI assistant is temporarily unavailable. Please try again later.",
                status_code=502,
                error_code="ai_auth_failed"
            )
        except APIConnectionError as err:
            logger.error(f"AI provider connection error: {err}")
            raise AIServiceError(
                message="Could not reach the AI service. Please check your connection and try again.",
                status_code=502,
                error_code="ai_connection_error"
            )
        except APIStatusError as err:
            # Any other non-2xx provider response (e.g. 400, 404, 500, 503)
            logger.error(f"AI provider status error {getattr(err, 'status_code', '?')}: {err}")
            raise AIServiceError(
                message="The AI service returned an error. Please try again in a moment.",
                status_code=502,
                error_code="ai_provider_error"
            )
        except AIServiceError:
            raise
        except Exception as err:
            logger.exception(f"Unexpected error calling AI provider: {err}")
            raise AIServiceError(
                message="An unexpected error occurred while communicating with the AI service.",
                status_code=502,
                error_code="ai_unexpected_error"
            )
