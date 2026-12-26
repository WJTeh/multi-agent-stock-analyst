import json

import pytest

from stock_agents.claude_code_api import (
    HOST,
    ClaudeCodeError,
    build_command,
    build_prompt,
    build_response,
    child_environment,
)

REQUEST = {
    "model": "claude-opus-5-6",
    "messages": [{"role": "user", "content": "How many?"}],
    "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": {"a": 1}}},
}
USAGE = {"input_tokens": 2, "cache_creation_input_tokens": 1000, "output_tokens": 50}


def test_command_passes_the_settings_and_gives_no_tools():
    command = build_command(REQUEST)
    options = dict(zip(command, command[1:], strict=False))
    assert options["--model"] == "claude-opus-5-6"
    assert options["--effort"] == "low"
    assert json.loads(options["--json-schema"]) == {"a": 1}
    assert options["--tools"] == ""
    assert "--safe-mode" in command


def test_tools_are_refused_instead_of_ignored():
    with pytest.raises(ClaudeCodeError, match="tools"):
        build_command({**REQUEST, "tools": [{"name": "get_prices"}]})


def test_only_this_computer_can_connect():
    assert HOST == "127.0.0.1"


def test_retries_are_sent_as_a_conversation():
    reply = {"role": "assistant", "content": [{"type": "text", "text": "{}"}]}
    assert build_prompt(REQUEST["messages"]) == "How many?"
    prompt = build_prompt([*REQUEST["messages"], reply, {"role": "user", "content": "Invalid"}])
    assert prompt == "[user]\nHow many?\n\n[assistant]\n{}\n\n[user]\nInvalid"


def test_api_settings_are_not_passed_on():
    environment = {"ANTHROPIC_API_KEY": "x", "ANTHROPIC_BASE_URL": "y", "PATH": "z"}
    assert child_environment(environment) == {"PATH": "z"}


def test_response_holds_the_json_and_counts_cached_tokens():
    result = {"is_error": False, "result": "", "structured_output": {"n": 12}, "usage": USAGE}
    response = build_response(result, "claude-opus-5-6")
    assert json.loads(response["content"][0]["text"]) == {"n": 12}
    assert response["usage"] == {"input_tokens": 1002, "output_tokens": 50}


def test_a_failed_run_is_an_error_not_an_answer():
    with pytest.raises(ClaudeCodeError, match="limit"):
        build_response({"is_error": True, "result": "You've hit your session limit"}, "m")
