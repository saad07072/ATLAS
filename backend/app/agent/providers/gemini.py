from __future__ import annotations

import json
import time
from typing import Any

from google import genai
from google.genai import types
from google.genai.errors import APIError, ClientError, ServerError

from backend.app.agent.providers.base import LLMProvider
from backend.app.agent.providers.errors import (
    InvalidStructuredOutputError,
    ProviderAPIError,
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    RetryExhaustedError,
)
from backend.app.agent.providers.models import (
    LLMHealthStatus,
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMStructuredRequest,
    LLMStructuredResponse,
    LLMToolCallRequest,
    LLMToolResult,
    LLMUsage,
)
from backend.app.config.settings import Settings


class GeminiProvider(LLMProvider):
    def __init__(
        self,
        settings: Settings | None = None,
        client: Any | None = None,
    ) -> None:
        self.settings = settings or Settings()
        if not self.settings.gemini_api_key:
            raise ProviderConfigurationError("GEMINI_API_KEY is not configured.")

        self.model_name = self.settings.gemini_model
        self.timeout = max(1.0, float(self.settings.llm_timeout_seconds))
        self.max_retries = max(0, int(self.settings.llm_max_retries))
        self.client = client or genai.Client(
            api_key=self.settings.gemini_api_key,
            http_options=types.HttpOptions(timeout=int(self.timeout * 1000)),
        )

    @property
    def model_name(self) -> str:
        return self._model_name

    @model_name.setter
    def model_name(self, value: str) -> None:
        self._model_name = value or "gemini-flash-latest"

    def generate(self, request: LLMRequest) -> LLMResponse:
        models_to_try = [request.model or self.model_name]
        for fallback in ("gemini-3.5-flash", "gemini-2.5-flash", "gemini-3.5-flash-lite"):
            if fallback not in models_to_try:
                models_to_try.append(fallback)

        last_exc: Exception | None = None
        for idx, model_to_use in enumerate(models_to_try):
            def _operation() -> LLMResponse:
                try:
                    response = self.client.models.generate_content(
                        model=model_to_use,
                        contents=self._to_contents(request.messages),
                        config=self._build_config(request),
                    )
                except Exception as call_exc:
                    # If google_search grounding tool is rejected or fails on this model, retry gracefully without it
                    if request.enable_grounding:
                        no_grounding_req = request.model_copy(update={"enable_grounding": False})
                        response = self.client.models.generate_content(
                            model=model_to_use,
                            contents=self._to_contents(no_grounding_req.messages),
                            config=self._build_config(no_grounding_req),
                        )
                    else:
                        raise call_exc
                return self._map_response(response, model_to_use)

            try:
                return self._retry(_operation, f"generate[{model_to_use}]")
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if idx == len(models_to_try) - 1 or isinstance(exc, (ProviderAuthenticationError, ProviderConfigurationError)):
                    raise

        if last_exc is not None:
            raise last_exc
        raise RetryExhaustedError("All generative models exhausted without response.")

    def generate_structured(
        self,
        request: LLMStructuredRequest,
    ) -> LLMStructuredResponse:
        schema = self._normalize_schema(request.response_schema)
        models_to_try = [request.model or self.model_name]
        for fallback in ("gemini-3.5-flash", "gemini-2.5-flash", "gemini-3.5-flash-lite"):
            if fallback not in models_to_try:
                models_to_try.append(fallback)

        last_exc: Exception | None = None
        for idx, model_to_use in enumerate(models_to_try):
            def _operation() -> LLMStructuredResponse:
                response = self.client.models.generate_content(
                    model=model_to_use,
                    contents=self._to_contents(request.messages),
                    config=self._build_config(request, schema=schema),
                )
                parsed = self._parse_structured_payload(response)
                return LLMStructuredResponse(
                    content=json.dumps(parsed, ensure_ascii=False),
                    model=model_to_use,
                    finish_reason=self._extract_finish_reason(response),
                    usage=self._extract_usage(response),
                    parsed=parsed,
                )

            try:
                return self._retry(_operation, f"generate_structured[{model_to_use}]")
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if idx == len(models_to_try) - 1 or isinstance(exc, (ProviderAuthenticationError, ProviderConfigurationError)):
                    raise

        if last_exc is not None:
            raise last_exc
        raise RetryExhaustedError("All generative models exhausted without response.")

    def call_tools(
        self,
        tool_calls: list[LLMToolCallRequest],
    ) -> list[LLMToolResult]:
        return [
            LLMToolResult(
                name=call.name,
                content=(
                    "Tool execution is intentionally deferred to the ATLAS agent layer; "
                    "provider adapters do not execute external actions."
                ),
                success=False,
            )
            for call in tool_calls
        ]

    def stream(self, request: LLMRequest):
        raise NotImplementedError("Streaming is intentionally deferred to later phases.")

    def health_check(self) -> LLMHealthStatus:
        if not self.settings.gemini_api_key:
            raise ProviderConfigurationError("GEMINI_API_KEY is not configured.")

        return LLMHealthStatus(
            provider="gemini",
            healthy=True,
            model=self.model_name,
            message="Gemini provider configured successfully.",
        )

    def _build_config(
        self,
        request: LLMRequest,
        *,
        schema: dict[str, Any] | None = None,
    ) -> types.GenerateContentConfig:
        config_kwargs: dict[str, Any] = {
            "temperature": request.temperature,
            "max_output_tokens": (
                request.max_output_tokens
                if request.max_output_tokens is not None
                else self.settings.llm_max_output_tokens
            ),
            "system_instruction": (
                request.system_instruction
                or self.settings.llm_default_system_instruction
            ),
        }

        if schema:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = schema
        elif getattr(request, "enable_grounding", True) and getattr(self.settings, "gemini_grounding_enabled", True):
            # Ground output using Google Search for continuous real-time live data
            try:
                config_kwargs["tools"] = [types.Tool(google_search=types.GoogleSearch())]
            except Exception:
                pass

        return types.GenerateContentConfig(**config_kwargs)

    def _to_contents(self, messages: list[LLMMessage]) -> list[Any]:
        # Preserve single-turn flat parts for existing callers/tests; map roles cleanly for multi-turn inputs.
        if len(messages) == 1:
            contents: list[Any] = []
            img = getattr(messages[0], "image_data", None)
            if img:
                contents.append(self._image_part(img))
            contents.append(messages[0].content)
            return [c for c in contents if c is not None]

        contents = []
        for message in messages:
            parts: list[Any] = []
            img = getattr(message, "image_data", None)
            if img:
                part = self._image_part(img)
                if part is not None:
                    parts.append(part)
            parts.append(types.Part.from_text(text=message.content))
            role = "model" if message.role == "assistant" else "user"
            contents.append(types.Content(role=role, parts=parts))
        return contents

    @staticmethod
    def _image_part(img: str) -> Any:
        try:
            import base64

            raw_b64 = img.split(",", 1)[1] if "," in img else img
            return types.Part.from_bytes(
                data=base64.b64decode(raw_b64), mime_type="image/jpeg"
            )
        except Exception:
            return None

    def _map_response(
        self,
        response: Any,
        model_name: str,
    ) -> LLMResponse:
        content = self._extract_text(response)
        grounding_meta = self._extract_grounding_metadata(response)
        return LLMResponse(
            content=content,
            model=model_name,
            finish_reason=self._extract_finish_reason(response),
            usage=self._extract_usage(response),
            grounding_metadata=grounding_meta,
        )

    def _extract_grounding_metadata(self, response: Any) -> dict[str, Any] | None:
        try:
            candidates = getattr(response, "candidates", None) or []
            if not candidates:
                return None
            gm = getattr(candidates[0], "grounding_metadata", None)
            if not gm:
                return None

            web_queries = list(getattr(gm, "web_search_queries", None) or [])
            chunks = getattr(gm, "grounding_chunks", None) or []
            sources: list[dict[str, str]] = []
            for chunk in chunks:
                web = getattr(chunk, "web", None)
                if web:
                    uri = getattr(web, "uri", None)
                    title = getattr(web, "title", None)
                    if uri:
                        sources.append({"title": str(title or uri), "url": str(uri)})

            if not web_queries and not sources:
                return None

            return {
                "web_search_queries": web_queries,
                "sources": sources,
            }
        except Exception:
            return None

    def _extract_text(self, response: Any) -> str:
        if hasattr(response, "text") and response.text:
            return str(response.text)

        candidates = getattr(response, "candidates", None) or []
        for candidate in candidates:
            content = getattr(candidate, "content", None)
            parts = getattr(content, "parts", None) or []
            text_chunks = []
            for part in parts:
                if getattr(part, "text", None):
                    text_chunks.append(str(part.text))
            if text_chunks:
                return "".join(text_chunks)

        return ""

    def _extract_finish_reason(self, response: Any) -> str | None:
        try:
            candidates = getattr(response, "candidates", None) or []
            if not candidates:
                return None
            finish_reason = getattr(candidates[0], "finish_reason", None)
            if finish_reason is None:
                return None
            if hasattr(finish_reason, "name"):
                return str(finish_reason.name)
            return str(finish_reason)
        except (AttributeError, TypeError, IndexError):
            return None

    def _extract_usage(self, response: Any) -> LLMUsage | None:
        usage = getattr(response, "usage_metadata", None)
        if usage is None:
            return None

        return LLMUsage(
            input_tokens=getattr(usage, "prompt_token_count", None),
            output_tokens=getattr(usage, "completion_token_count", None),
            total_tokens=getattr(usage, "total_token_count", None),
        )

    def _normalize_schema(
        self,
        schema: dict[str, Any] | type[Any] | None,
    ) -> dict[str, Any] | None:
        if schema is None:
            return None
        if isinstance(schema, dict):
            return schema
        if hasattr(schema, "model_json_schema"):
            return schema.model_json_schema()
        raise InvalidStructuredOutputError(
            "Structured output schemas must be either a JSON schema dict or a Pydantic model."
        )

    def _parse_structured_payload(self, response: Any) -> dict[str, Any]:
        payload = getattr(response, "parsed", None)
        if payload is not None:
            if hasattr(payload, "model_dump"):
                return payload.model_dump()
            if isinstance(payload, dict):
                return payload

        text = self._extract_text(response)
        if not text:
            raise InvalidStructuredOutputError(
                "Structured generation returned no parseable content."
            )

        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise InvalidStructuredOutputError(
                "Structured output did not contain valid JSON."
            ) from exc

        if not isinstance(parsed, dict):
            raise InvalidStructuredOutputError(
                "Structured output must decode to a JSON object."
            )

        return parsed

    def _retry(self, operation, operation_name: str):
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 2):
            try:
                return operation()
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                translated = self._translate_exception(exc)
                if attempt >= self.max_retries + 1:
                    raise RetryExhaustedError(
                        f"{operation_name} failed after {self.max_retries + 1} attempts."
                    ) from translated
                if not self._is_retryable(translated):
                    raise translated
                time.sleep(min(2**attempt, 8))

        if last_error is not None:
            raise self._translate_exception(last_error)

        raise RetryExhaustedError(f"{operation_name} failed without a captured error.")

    def _translate_exception(self, exc: Exception) -> Exception:
        if isinstance(exc, ProviderConfigurationError):
            return exc
        if isinstance(exc, ProviderAuthenticationError):
            return exc
        if isinstance(exc, ProviderTimeoutError):
            return exc
        if isinstance(exc, ProviderRateLimitError):
            return exc
        if isinstance(exc, InvalidStructuredOutputError):
            return exc

        status = (
            getattr(exc, "status", None)
            or getattr(exc, "status_code", None)
            or getattr(exc, "code", None)
        )
        message = str(exc).lower()

        if isinstance(exc, TimeoutError):
            return ProviderTimeoutError("Gemini request timed out.")
        if status == 401 or "api key" in message or "unauthorized" in message:
            return ProviderAuthenticationError("Gemini authentication failed.")
        if status == 429 or "rate limit" in message:
            return ProviderRateLimitError("Gemini rate limit exceeded.")
        if status in {400, 500} or isinstance(exc, (APIError, ClientError, ServerError)):
            return ProviderAPIError(f"Gemini API request failed: {exc}")

        return ProviderAPIError(f"Gemini provider request failed: {exc}")

    def _is_retryable(self, exc: Exception) -> bool:
        return isinstance(
            exc,
            (ProviderTimeoutError, ProviderRateLimitError),
        )
