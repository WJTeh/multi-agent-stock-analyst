from typing import get_args

import pytest
from pydantic import ValidationError

from stock_agents.config import DEFAULT_CONFIG_PATH, PROJECT_ROOT, Config, Role, load_config


def test_shipped_config_gives_every_role_a_model():
    config = load_config()
    for role in get_args(Role):
        assert config.models.for_role(role).model


def test_shipped_config_leaves_room_for_a_6000_token_prompt():
    for profile in load_config().models.profiles.values():
        if profile.provider == "ollama":
            assert profile.num_ctx - profile.num_predict >= 6000


def test_role_override_and_default(raw_config):
    models = Config.model_validate(raw_config).models
    assert models.for_role("judge").model == "fake-hosted"
    assert models.for_role("bull").model == "fake-local"


def test_models_are_described_with_the_roles_that_differ(raw_config):
    raw_config["models"]["roles"] = {"judge": "big", "bull": "small", "qa_agent": "big"}
    models = Config.model_validate(raw_config).models
    assert models.describe() == "fake-local (judge: fake-hosted)"
    assert models.using("big").describe() == "fake-hosted"


def test_unknown_key_is_rejected(raw_config):
    raw_config["models"]["profiles"]["small"]["temprature"] = 0
    with pytest.raises(ValidationError, match="temprature"):
        Config.model_validate(raw_config)


def test_unknown_role_is_rejected(raw_config):
    raw_config["models"]["roles"] = {"jugde": "big"}
    with pytest.raises(ValidationError, match="jugde"):
        Config.model_validate(raw_config)


@pytest.mark.parametrize("change", [{"default": "missing"}, {"roles": {"judge": "missing"}}])
def test_reference_to_missing_profile_is_rejected(raw_config, change):
    raw_config["models"].update(change)
    with pytest.raises(ValidationError, match="unknown model profiles"):
        Config.model_validate(raw_config)


def test_output_limit_must_fit_in_context(raw_config):
    raw_config["models"]["profiles"]["small"]["num_predict"] = 4096
    with pytest.raises(ValidationError, match="smaller than num_ctx"):
        Config.model_validate(raw_config)


def test_no_model_name_outside_config():
    names = {profile.model for profile in load_config(DEFAULT_CONFIG_PATH).models.profiles.values()}
    for path in (PROJECT_ROOT / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not [name for name in names if name in text], path
