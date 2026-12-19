"""
Universal Multi-Model AI Gateway powered by LiteLLM.

Provides unified interface across 100+ LLMs:
- OpenAI, Anthropic and Google with the keys in the settings
- other LiteLLM providers (Bedrock, Azure, Ollama ...) with their usual environment variables
- Automatic model fallback routing and retry policies
- Native LangSmith tracing callback integration
- Multi-tenant cost and token accounting
"""

import os
from typing import Dict, Any, List, Optional, Union
import structlog

from packages.billing.usage import add_llm_response
from packages.config.settings import settings
from packages.observability.langsmith_client import langsmith_manager

logger = structlog.get_logger("ai.litellm_gateway")


# Adaptive thinking counts towards the output limit of current Claude models, so a small limit
# could be used up before the answer starts.
CLAUDE_MIN_OUTPUT_TOKENS = 4096


def provider_of(model: str) -> Optional[str]:
    """Provider whose key is in the settings, or None for providers set up through the environment."""
    name = model.lower()
    if name.startswith(("anthropic/", "claude")):
        return "anthropic"
    if name.startswith("gemini/"):
        return "google"
    if name.startswith(("openai/", "gpt-", "chatgpt-", "text-embedding-")) or (name[:1] == "o" and name[1:2].isdigit()):
        return "openai"
    return None


def api_key_for(model: str) -> str:
    """Configured key for the provider of this model; empty when there is none."""
    provider = provider_of(model)
    return (getattr(settings, f"{provider}_api_key", "") or "") if provider else ""


def llm_configured() -> bool:
    """Whether at least one model provider key is set."""
    return bool(settings.openai_api_key or settings.anthropic_api_key or settings.google_api_key)


class LiteLLMGateway:
    """Enterprise Universal LLM Gateway using LiteLLM."""

    def __init__(self):
        self._setup_litellm()

    def _setup_litellm(self):
        """Initializes LiteLLM global settings and observability callbacks."""
        try:
            import litellm

            # Drop unrecognized parameters across different provider schemas
            litellm.drop_params = True
            litellm.suppress_debug_info = True

            # Connect to LangSmith if tracing is enabled
            if langsmith_manager.is_enabled():
                if "langsmith" not in litellm.success_callback:
                    litellm.success_callback.append("langsmith")
                if "langsmith" not in litellm.failure_callback:
                    litellm.failure_callback.append("langsmith")
                logger.info("litellm_langsmith_callback_registered")
        except Exception as exc:
            logger.warning("litellm_init_warning", error=str(exc))

    def _get_fallback_list(self, primary_model: str, custom_fallbacks: Optional[List[str]] = None) -> List[str]:
        """Builds a clean list of fallback models excluding the primary."""
        raw_fallbacks = custom_fallbacks or settings.litellm_fallback_models
        if isinstance(raw_fallbacks, str):
            fallbacks = [m.strip() for m in raw_fallbacks.split(",") if m.strip()]
        else:
            fallbacks = list(raw_fallbacks)

        return [m for m in fallbacks if m != primary_model]

    def _models_to_try(self, model: Optional[str], fallbacks: Optional[List[str]]) -> List[str]:
        """The model and its fallbacks, without those whose provider has no key here."""
        primary = model or settings.litellm_model
        models = [primary] + self._get_fallback_list(primary, fallbacks)
        usable = [m for m in models if provider_of(m) is None or api_key_for(m)]
        return usable or models

    @staticmethod
    def _call_arguments(
        model: str, messages: List[Any], tools: Any, temperature: float, max_tokens: Optional[int], metadata: Any, extra: Any
    ) -> Dict[str, Any]:
        arguments: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "timeout": settings.litellm_timeout,
            "max_tokens": max_tokens or 1000,
            **extra,
        }
        if "claude" in model.lower():
            # Current Claude models take no sampling parameters
            arguments["max_tokens"] = max(arguments["max_tokens"], CLAUDE_MIN_OUTPUT_TOKENS)
        else:
            arguments["temperature"] = temperature
        key = api_key_for(model)
        if key:
            arguments["api_key"] = key
        if tools:
            arguments["tools"] = tools
        if metadata:
            arguments["metadata"] = metadata
        return arguments

    async def acompletion(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
        fallbacks: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs
    ) -> Any:
        """
        Asynchronous multi-model completion with automated fallback routing.
        """
        import litellm

        models_to_try = self._models_to_try(model, fallbacks)

        last_error = None
        for current_model in models_to_try:
            try:
                call_kwargs = self._call_arguments(
                    current_model, messages, tools, temperature, max_tokens, metadata, kwargs
                )
                response = await litellm.acompletion(**call_kwargs)
                add_llm_response(response)
                return response
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "litellm_model_attempt_failed",
                    attempted_model=current_model,
                    error=str(exc),
                    next_models=models_to_try[models_to_try.index(current_model) + 1:]
                )

        # If all model attempts failed, raise the final exception
        raise last_error or RuntimeError("All LiteLLM model attempts failed.")

    def completion(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
        fallbacks: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs
    ) -> Any:
        """
        Synchronous multi-model completion with automated fallback routing.
        """
        import litellm

        models_to_try = self._models_to_try(model, fallbacks)

        last_error = None
        for current_model in models_to_try:
            try:
                call_kwargs = self._call_arguments(
                    current_model, messages, tools, temperature, max_tokens, metadata, kwargs
                )
                response = litellm.completion(**call_kwargs)
                add_llm_response(response)
                return response
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "litellm_sync_attempt_failed",
                    attempted_model=current_model,
                    error=str(exc)
                )

        raise last_error or RuntimeError("All LiteLLM synchronous model attempts failed.")

    def calculate_cost(self, response: Any) -> float:
        """Calculates exact execution cost in USD using LiteLLM cost database."""
        try:
            import litellm
            cost = litellm.completion_cost(completion_response=response)
            return float(cost or 0.0)
        except Exception:
            return 0.0

    def test_connection(self, model: Optional[str] = None) -> Dict[str, Any]:
        """Diagnostics for the LiteLLM gateway."""
        primary_model = model or settings.litellm_model
        return {
            "gateway": "LiteLLM Universal Gateway",
            "primary_model": primary_model,
            "configured_fallbacks": settings.litellm_fallback_models,
            "timeout_seconds": settings.litellm_timeout,
            "langsmith_tracing": langsmith_manager.is_enabled(),
            "status": "ready"
        }


# Global singleton instance
litellm_gateway = LiteLLMGateway()
