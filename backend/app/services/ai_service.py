"""The AI providers an org can choose from (#207): Claude, OpenAI, Microsoft
Foundry and Ollama.

Features don't use this module directly. They call ai_generation_service, which
uses the provider the org's admin selected and no other.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
from typing import Protocol
from urllib.parse import urlsplit

from app.core.config import settings
from app.models.ai_config import AiConfig
from app.services import secret_box

logger = logging.getLogger(__name__)

PROVIDER_LABELS = {
    "anthropic": "Claude (Anthropic)",
    "openai": "OpenAI",
    "foundry": "Microsoft Foundry",
    "ollama": "Ollama",
}

# Includes what the model thinks before it answers, so far more than the text.
# How long the text gets is up to the prompt.
MAX_OUTPUT_TOKENS = 16_000
# Local models are slow, and this also sizes the memory they need
OLLAMA_MAX_OUTPUT_TOKENS = 4_000

# Two attempts stay below the 300 s limit of the Celery tasks
_REQUEST_TIMEOUT = 130.0
_MAX_RETRIES = 1
_OLLAMA_TIMEOUT = 280.0

_SECRET_LABEL = b"irdoc-ai-api-key-v1"


class AIError(Exception):
    """AI text could not be generated. The message is shown to users."""

    def __init__(self, message: str, *, temporary: bool = False):
        super().__init__(message)
        self.temporary = temporary  # trying again later may help


class AIProvider(Protocol):
    async def complete(self, system: str, user: str) -> str: ...

    async def list_models(self) -> list[str]: ...


# ─── House style ─────────────────────────────────────────────────────────────

# Applied to every provider call: IRDoc text uses a plain hyphen, never em/en dashes.
_DASH_RULE = "Use a plain hyphen (-) for dashes. Never use em dashes or en dashes."


def with_style_rules(system: str) -> str:
    """Append IRDoc's house style rules to a system prompt."""
    return f"{system}\n\n{_DASH_RULE}"


def normalize_dashes(text: str) -> str:
    """Replace em and en dashes in model output with a plain hyphen."""
    return text.replace("—", "-").replace("–", "-")


def _finished(text: str | None) -> str:
    text = normalize_dashes(text or "").strip()
    if not text:
        raise AIError("The AI returned an empty answer. Try again.", temporary=True)
    return text


_CUT_OFF = "The AI's answer was too long and was cut off, so it was not saved. Ask for a shorter text in the prompt."
_DECLINED = "The AI provider declined to write about this incident. Try another model or provider."


# ─── Addresses ───────────────────────────────────────────────────────────────

# Cloud metadata services outside the link-local range
_METADATA_ADDRESSES = {ipaddress.ip_address(a) for a in ("fd00:ec2::254", "100.100.100.200", "168.63.129.16")}


def validate_ollama_url(url: str) -> None:
    """Refuse addresses an Ollama server can't have but an attacker might want
    (SSRF): IRDoc's own loopback and cloud metadata services. Private addresses
    are fine, that is where Ollama normally runs. Raises ValueError."""
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Ollama URL must use http or https scheme")
    host = (parsed.hostname or "").rstrip(".").lower()
    # httpx and the resolver turn other characters into different names, so the
    # address checked here would not be the one used
    if not host or not host.isascii():
        raise ValueError("Ollama URL must have a host name in plain letters")
    if parsed.username is not None or parsed.password is not None:
        # It would show up in messages, the log and the admin page
        raise ValueError("The Ollama URL must not contain a user name or password")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port)
    except (socket.gaierror, UnicodeError):
        raise ValueError(f"The Ollama host {host} was not found. Is Ollama running?")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if (
            ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified
            or ip in _METADATA_ADDRESSES
        ):
            raise ValueError(f"The Ollama URL leads to an address that is not allowed ({ip})")


_FOUNDRY_DOMAINS = ("openai.azure.com", "services.ai.azure.com", "cognitiveservices.azure.com")


def foundry_base_url(endpoint: str) -> str:
    """The API address for an endpoint copied from the Foundry portal, whatever
    path it was copied with. Raises ValueError for anything but Microsoft."""
    parsed = urlsplit(endpoint.strip())
    try:
        default_port = parsed.port in (None, 443)
    except ValueError:
        default_port = False
    host = (parsed.hostname or "").lower()
    resource, _, domain = host.partition(".")
    is_microsoft = domain in _FOUNDRY_DOMAINS and resource.isascii() and resource.replace("-", "").isalnum()
    if parsed.scheme != "https" or not default_port or not is_microsoft:
        raise ValueError(
            "Enter the endpoint from the Foundry portal, such as https://my-resource.openai.azure.com"
        )
    return f"https://{host}/openai/v1/"


# ─── Providers ───────────────────────────────────────────────────────────────

def _api_error(label: str, exc: Exception) -> AIError:
    """Both SDKs have the same error classes. Their own messages can contain
    parts of the key or the prompt, so they only go to the log."""
    status = getattr(exc, "status_code", None)
    logger.warning("%s: %s (status %s)", label, type(exc).__name__, status)
    if status == 401:
        return AIError(f"{label} refused the API key.")
    if status == 403:
        return AIError(f"The API key has no access to this model at {label}.")
    if status == 404:
        return AIError(f"{label} does not know this model. Check its name.")
    if status == 429:
        return AIError(f"{label} refused the request: too many requests, or no credit left.", temporary=True)
    if status is not None and status < 500:
        return AIError(f"{label} did not accept the request (error {status}). Check the model.")
    if status is not None:
        return AIError(f"{label} has a problem right now (error {status}). Try again later.", temporary=True)
    return AIError(f"{label} can't be reached. Check the connection to the internet.", temporary=True)


# Current Claude models can decline security topics. These can hand such a
# request to another Claude model, which Anthropic picks.
_CLAUDE_WITH_FALLBACK = (
    "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1", "claude-fable-5",
)


class AnthropicProvider:
    label = PROVIDER_LABELS["anthropic"]

    def __init__(self, api_key: str, model: str):
        self.api_key, self.model = api_key, model

    def _client(self):
        import anthropic

        # The address is fixed: the environment must not redirect incident data
        return anthropic.AsyncAnthropic(
            api_key=self.api_key, base_url="https://api.anthropic.com", timeout=_REQUEST_TIMEOUT,
            max_retries=_MAX_RETRIES,
        )

    async def complete(self, system: str, user: str) -> str:
        import anthropic

        request = {
            "model": self.model,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "system": with_style_rules(system),
            "messages": [{"role": "user", "content": user}],
        }
        try:
            async with self._client() as client:
                if self.model in _CLAUDE_WITH_FALLBACK:
                    response = await client.beta.messages.create(
                        **request, fallbacks="default", betas=["server-side-fallback-2026-07-01"],
                    )
                else:
                    response = await client.messages.create(**request)
        except anthropic.APIError as exc:
            raise _api_error(self.label, exc) from exc
        if response.stop_reason == "refusal":
            raise AIError(_DECLINED)
        if response.stop_reason == "max_tokens":
            raise AIError(_CUT_OFF)
        return _finished("".join(block.text for block in response.content if block.type == "text"))

    async def list_models(self) -> list[str]:
        import anthropic

        try:
            async with self._client() as client:
                return [model.id async for model in client.models.list(limit=100)]
        except anthropic.APIError as exc:
            raise _api_error(self.label, exc) from exc


# The list also has models for speech, images, embeddings and so on
_OPENAI_TEXT_MODEL = re.compile(r"(gpt-|o\d|chatgpt-)")
_OPENAI_OTHER_MODEL = re.compile(r"audio|realtime|image|tts|transcribe|search|instruct|codex|live")


class OpenAIProvider:
    """OpenAI, and Microsoft Foundry, which has the same API at another address."""

    def __init__(self, api_key: str, model: str, base_url: str | None = None):
        self.label = PROVIDER_LABELS["foundry" if base_url else "openai"]
        self.api_key, self.model, self.base_url = api_key, model, base_url

    def _client(self):
        import openai

        return openai.AsyncOpenAI(
            api_key=self.api_key, base_url=self.base_url or "https://api.openai.com/v1", timeout=_REQUEST_TIMEOUT,
            max_retries=_MAX_RETRIES,
        )

    async def complete(self, system: str, user: str) -> str:
        import openai

        try:
            async with self._client() as client:
                response = await client.responses.create(
                    model=self.model,
                    instructions=with_style_rules(system),
                    input=user,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                    store=False,  # otherwise incident data is kept to be read back later
                )
        except openai.APIError as exc:
            raise _api_error(self.label, exc) from exc
        if response.status == "incomplete":
            reason = response.incomplete_details.reason if response.incomplete_details else None
            raise AIError(_DECLINED if reason == "content_filter" else _CUT_OFF)
        if response.status == "failed":
            raise AIError(f"{self.label} could not finish the text. Try again.", temporary=True)
        parts = [part for item in response.output if item.type == "message" for part in item.content]
        if any(part.type == "refusal" for part in parts):
            raise AIError(_DECLINED)
        return _finished(response.output_text)

    async def list_models(self) -> list[str]:
        """Empty for Foundry: it lists what could be deployed, not what is."""
        import openai

        if self.base_url:
            return []
        try:
            async with self._client() as client:
                names = [model.id async for model in client.models.list()]
        except openai.APIError as exc:
            raise _api_error(self.label, exc) from exc
        return sorted(
            (n for n in names if _OPENAI_TEXT_MODEL.match(n) and not _OPENAI_OTHER_MODEL.search(n)), reverse=True,
        )


class OllamaProvider:
    """Local models for networks without internet access (llama, mistral, qwen...)."""

    label = PROVIDER_LABELS["ollama"]

    def __init__(self, base_url: str, model: str):
        self.base_url = base_url.rstrip("/")
        self.model = model

    async def _request(self, method: str, path: str, timeout: float, **kwargs) -> dict:
        import asyncio

        import httpx

        try:
            await asyncio.to_thread(validate_ollama_url, self.base_url)
        except ValueError as exc:
            raise AIError(str(exc)) from exc
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.request(method, f"{self.base_url}{path}", **kwargs)
                if response.status_code == 404:
                    raise AIError(f"Ollama does not have the model {self.model}. {self.pull_hint()}")
                response.raise_for_status()
                return response.json()
        except httpx.TimeoutException as exc:
            raise AIError("Ollama took too long to answer. Try a smaller model.", temporary=True) from exc
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Ollama at %s: %s", self.base_url, exc)
            raise AIError(f"Ollama at {self.base_url} can't be reached. Is it running?", temporary=True) from exc

    def pull_hint(self) -> str:
        return f"Pull it with: docker compose --profile ai exec ollama ollama pull {self.model}"

    async def complete(self, system: str, user: str) -> str:
        system = with_style_rules(system)
        # Ollama silently drops the beginning of what doesn't fit its context,
        # and that is where the instructions are. About 3 characters per token.
        needed = (len(system) + len(user)) // 3 + OLLAMA_MAX_OUTPUT_TOKENS
        answer = await self._request("POST", "/api/generate", _OLLAMA_TIMEOUT, json={
            "model": self.model,
            "system": system,
            "prompt": user,
            "stream": False,
            "options": {
                "num_predict": OLLAMA_MAX_OUTPUT_TOKENS,
                "num_ctx": min(-(-needed // 2048) * 2048, 32_768),
            },
        })
        if answer.get("done_reason") == "length":
            raise AIError(_CUT_OFF)
        return _finished(answer.get("response"))

    async def list_models(self) -> list[str]:
        answer = await self._request("GET", "/api/tags", 10)
        return [m.get("name", "") for m in answer.get("models") or []]


# ─── The org's choice ────────────────────────────────────────────────────────

def encrypt_api_key(api_key: str) -> str:
    return secret_box.encrypt(api_key, _SECRET_LABEL)


def environment_api_key(provider: str) -> str:
    """A key set on the server, for the selected provider only."""
    return {"anthropic": settings.ANTHROPIC_API_KEY, "openai": settings.OPENAI_API_KEY}.get(provider, "")


def api_key_for(config: AiConfig) -> str:
    if config.api_key_encrypted:
        return secret_box.decrypt(config.api_key_encrypted, _SECRET_LABEL)
    return environment_api_key(config.provider)


def build_provider(
    provider: str, *, model: str, api_key: str = "", endpoint_url: str | None = None, ollama_base_url: str | None = None,
) -> AIProvider:
    """Raises AIError when something is missing."""
    if provider == "ollama":
        return OllamaProvider(ollama_base_url or settings.OLLAMA_BASE_URL, model)
    if provider not in PROVIDER_LABELS:
        raise AIError("No AI provider is selected. Choose one in Integrations → AI.")
    if not api_key:
        raise AIError(f"The API key for {PROVIDER_LABELS[provider]} is missing.")
    if provider == "anthropic":
        return AnthropicProvider(api_key, model)
    if provider == "openai":
        return OpenAIProvider(api_key, model)
    try:
        return OpenAIProvider(api_key, model, foundry_base_url(endpoint_url or ""))
    except ValueError as exc:
        raise AIError(str(exc)) from exc


def get_ai_provider(config: AiConfig | None) -> AIProvider:
    """The provider the org's admin selected. There is no other one to fall back
    to: incident data only goes where the admin decided."""
    if config is None or not config.is_enabled:
        raise AIError("AI is disabled. Enable it in Integrations → AI.")
    if not config.model_name:
        raise AIError("No AI model is selected. Choose one in Integrations → AI.")
    return build_provider(
        config.provider, model=config.model_name, api_key=api_key_for(config) if config.provider != "ollama" else "",
        endpoint_url=config.endpoint_url, ollama_base_url=config.ollama_base_url,
    )
