"""A local stand-in for the Claude API that answers through your own Claude Code login.

Optional: it is used only by roles set to the `claude_code` profile. Start it first with

    python -m stock_agents.claude_code_api

It answers this computer only, because a Claude plan may not serve other people's requests. Do not
use it behind a dashboard that others can open. It supports text messages, an effort level and a
JSON schema, but not tools.
"""

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

HOST = "127.0.0.1"  # never 0.0.0.0, which would let other computers use your plan
PORT = 8765
TIMEOUT_SECONDS = 280  # just under the app's own 300 seconds


class ClaudeCodeError(RuntimeError):
    """Claude Code did not answer, for example because the plan's limit was reached."""


def build_command(request: dict) -> list[str]:
    if request.get("tools"):
        raise ClaudeCodeError("This endpoint does not support tools.")
    output = request.get("output_config", {})
    command = [
        shutil.which("claude") or "claude",
        "--print",
        *("--model", request["model"]),
        *("--effort", output.get("effort", "medium")),
        *("--output-format", "json"),
        *("--system-prompt", request.get("system") or "Follow the user's instructions."),
        *("--tools", ""),  # it can only write text: no files, commands or web
        "--safe-mode",  # ignores CLAUDE.md, skills, hooks and plugins
        "--strict-mcp-config",
        "--no-session-persistence",
    ]
    if schema := output.get("format", {}).get("schema"):
        command += ["--json-schema", json.dumps(schema)]
    return command


def build_prompt(messages: list[dict]) -> str:
    """A single message is sent unchanged. A retry is sent as a labelled conversation."""
    if len(messages) == 1:
        return _text(messages[0]["content"])
    return "\n\n".join(f"[{m['role']}]\n{_text(m['content'])}" for m in messages)


def _text(content: str | list[dict]) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(block["text"] for block in content if block["type"] == "text")


def child_environment(environment: dict[str, str]) -> dict[str, str]:
    """Without the ANTHROPIC settings, which would bill an API key or call this server again."""
    return {k: v for k, v in environment.items() if not k.upper().startswith("ANTHROPIC_")}


def build_response(result: dict, model: str) -> dict:
    """Turn Claude Code's JSON result into a Messages API response."""
    if result.get("is_error"):
        raise ClaudeCodeError(str(result.get("result") or result.get("subtype")))
    if "structured_output" in result:
        text = json.dumps(result["structured_output"])
    else:
        text = result.get("result", "")
    usage = result["usage"]
    cached = ("cache_creation_input_tokens", "cache_read_input_tokens")
    return {
        "id": f"msg_{uuid.uuid4().hex}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": usage["input_tokens"] + sum(usage.get(key, 0) for key in cached),
            "output_tokens": usage["output_tokens"],
        },
    }


def ask_claude_code(request: dict) -> dict:
    with tempfile.TemporaryDirectory() as empty_folder:  # so it cannot see the project
        done = subprocess.run(
            build_command(request),
            input=build_prompt(request["messages"]),
            capture_output=True,
            encoding="utf-8",
            cwd=empty_folder,
            env=child_environment(dict(os.environ)),
            timeout=TIMEOUT_SECONDS,
        )
    try:
        result = json.loads(done.stdout)
    except json.JSONDecodeError as error:
        raise ClaudeCodeError(done.stderr.strip() or "Claude Code gave no JSON.") from error
    return build_response(result, request["model"])


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.headers.get("Origin"):  # a web page open in the browser, not our code
            return self._send(403, _error("permission_error", "Browsers may not use this."))
        if self.path.split("?")[0] != "/v1/messages":
            return self._send(404, _error("not_found_error", self.path))
        try:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self._send(200, ask_claude_code(request))
        except (ClaudeCodeError, subprocess.TimeoutExpired, KeyError, ValueError) as error:
            # 400, because the client would retry a 429 or 5xx and use up more of the plan.
            message = f"{type(error).__name__}: {error}"
            self._send(400, _error("invalid_request_error", message))

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _error(kind: str, message: str) -> dict:
    return {"type": "error", "error": {"type": kind, "message": message}}


def main() -> None:
    print(f"Listening on http://{HOST}:{PORT} (this computer only). Ctrl+C stops it.", flush=True)
    HTTPServer((HOST, PORT), Handler).serve_forever()  # one request at a time


if __name__ == "__main__":
    main()
