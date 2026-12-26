"""The only place where chat models are created."""

import os

from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_ollama import ChatOllama

from stock_agents.config import (
    PROJECT_ROOT,
    AnthropicProfile,
    ClaudeCodeProfile,
    Config,
    ModelProfile,
    OllamaProfile,
    Role,
)


class MissingCredentialError(RuntimeError):
    """A secret needed by the chosen model is not set."""


def get_model(role: Role, config: Config) -> BaseChatModel:
    """Return the chat model configured for an agent role."""
    return build_model(config.models.for_role(role))


def build_model(profile: ModelProfile) -> BaseChatModel:
    """Create a chat model from a profile. This does not contact the provider."""
    match profile:
        case OllamaProfile():
            return _build_ollama(profile)
        case ClaudeCodeProfile():  # before its parent class, AnthropicProfile
            # The key is a placeholder, so that a real one is never sent to the local endpoint.
            return _build_claude(profile, api_key="local", base_url=profile.base_url)
        case AnthropicProfile():
            return _build_claude(profile, api_key=_anthropic_key(profile))


def _build_ollama(profile: OllamaProfile) -> ChatOllama:
    return ChatOllama(
        model=profile.model,
        num_ctx=profile.num_ctx,
        num_predict=profile.num_predict,
        temperature=profile.temperature,
        seed=profile.seed,
        reasoning=profile.reasoning,
        base_url=profile.base_url,
        client_kwargs={"timeout": profile.timeout_seconds},
    )


def _anthropic_key(profile: AnthropicProfile) -> str:
    load_dotenv(PROJECT_ROOT / ".env")
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise MissingCredentialError(
            f"ANTHROPIC_API_KEY is not set, but config.yaml uses {profile.model}. Add it to .env."
        )
    return api_key


def _build_claude(profile: AnthropicProfile, **connection: str) -> ChatAnthropic:
    return ChatAnthropic(
        model=profile.model,
        max_tokens=profile.max_tokens,
        effort=profile.effort,
        timeout=profile.timeout_seconds,
        **connection,
    )
