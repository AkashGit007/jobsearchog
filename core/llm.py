"""
LLM Abstraction Layer
Unified interface for Anthropic Claude and OpenAI GPT.
Supports provider switching via configuration.
"""
import json
from typing import Any, Dict, List, Optional, Union
from dataclasses import dataclass

from config.settings import settings
from core.logger import get_logger

logger = get_logger(__name__)


@dataclass
class LLMResponse:
    content: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    raw: Optional[Any] = None


class LLMClient:
    """
    Unified LLM client supporting Anthropic and OpenAI.
    Auto-selects provider from settings.
    """

    def __init__(
        self,
        provider: Optional[str] = None,
        model: Optional[str] = None,
    ):
        self.provider = provider or settings.llm_provider
        self.model = model or settings.llm_model
        self._client = None
        self._initialize_client()

    def _initialize_client(self):
        if self.provider == "anthropic":
            try:
                import anthropic
                self._client = anthropic.AsyncAnthropic(
                    api_key=settings.anthropic_api_key
                )
                logger.info(f"Anthropic client initialized (model={self.model})")
            except ImportError:
                raise ImportError("anthropic package not installed: pip install anthropic")
        elif self.provider == "openai":
            try:
                from openai import AsyncOpenAI
                self._client = AsyncOpenAI(api_key=settings.openai_api_key)
                logger.info(f"OpenAI client initialized (model={self.model})")
            except ImportError:
                raise ImportError("openai package not installed: pip install openai")
        else:
            raise ValueError(f"Unsupported LLM provider: {self.provider}")

    async def complete(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        """
        Send a completion request to the configured LLM provider.
        """
        _max_tokens = max_tokens or settings.llm_max_tokens
        _temperature = temperature if temperature is not None else settings.llm_temperature

        if json_mode and system_prompt:
            system_prompt += "\n\nRespond ONLY with valid JSON. No markdown, no preamble."
        elif json_mode:
            system_prompt = "Respond ONLY with valid JSON. No markdown, no preamble."

        try:
            if self.provider == "anthropic":
                return await self._anthropic_complete(
                    prompt, system_prompt, _max_tokens, _temperature
                )
            elif self.provider == "openai":
                return await self._openai_complete(
                    prompt, system_prompt, _max_tokens, _temperature, json_mode
                )
        except Exception as e:
            logger.error(f"LLM completion failed [{self.provider}]: {e}")
            raise

    async def _anthropic_complete(
        self,
        prompt: str,
        system_prompt: Optional[str],
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        kwargs = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system_prompt:
            kwargs["system"] = system_prompt

        response = await self._client.messages.create(**kwargs)
        content = response.content[0].text

        return LLMResponse(
            content=content,
            provider="anthropic",
            model=self.model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            raw=response,
        )

    async def _openai_complete(
        self,
        prompt: str,
        system_prompt: Optional[str],
        max_tokens: int,
        temperature: float,
        json_mode: bool,
    ) -> LLMResponse:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        kwargs = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        response = await self._client.chat.completions.create(**kwargs)
        content = response.choices[0].message.content

        return LLMResponse(
            content=content,
            provider="openai",
            model=self.model,
            input_tokens=response.usage.prompt_tokens,
            output_tokens=response.usage.completion_tokens,
            raw=response,
        )

    async def complete_json(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Complete and parse as JSON."""
        response = await self.complete(
            prompt=prompt,
            system_prompt=system_prompt,
            json_mode=True,
        )
        raw = response.content.strip()
        # Strip markdown code blocks if present
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        return json.loads(raw.strip())


# Singleton instance
_llm_client: Optional[LLMClient] = None


def get_llm_client() -> LLMClient:
    global _llm_client
    if _llm_client is None:
        _llm_client = LLMClient()
    return _llm_client