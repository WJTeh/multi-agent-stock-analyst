import pytest
from langchain_anthropic import ChatAnthropic
from langchain_ollama import ChatOllama

from stock_agents import llm
from stock_agents.config import Config


@pytest.fixture
def config(raw_config, monkeypatch) -> Config:
    # Keep a developer's real .env out of the tests.
    monkeypatch.setattr(llm, "load_dotenv", lambda *args: None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return Config.model_validate(raw_config)


def test_default_role_gets_ollama_with_profile_settings(config):
    model = llm.get_model("bull", config)
    assert isinstance(model, ChatOllama)
    assert model.model == "fake-local"
    assert (model.num_ctx, model.num_predict) == (4096, 512)
    assert (model.temperature, model.seed, model.reasoning) == (0.1, 7, False)
    assert model.client_kwargs == {"timeout": 300}


def test_overridden_role_gets_hosted_model(config, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    model = llm.get_model("judge", config)
    assert isinstance(model, ChatAnthropic)
    assert model.model == "fake-hosted"
    assert (model.max_tokens, model.reasoning_effort) == (1000, "low")
    assert model.temperature is None
    assert "test-key" not in repr(model)


def test_hosted_model_without_key_fails_clearly(config):
    with pytest.raises(llm.MissingCredentialError, match="ANTHROPIC_API_KEY"):
        llm.get_model("judge", config)


def test_local_model_needs_no_key(config):
    assert llm.get_model("sentiment_analyst", config)
