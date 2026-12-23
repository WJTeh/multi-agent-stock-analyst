# Multi-Agent Stock Analyst

A LangGraph system that analyses a US stock and returns a cited Buy, Hold or Sell
recommendation. **Educational project, not financial advice.**

Status: phase 1 (foundations) in progress. See [SPEC.md](SPEC.md) for the design.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com/).

```shell
uv sync                # create .venv with the exact versions in uv.lock
cp .env.example .env   # then fill in your keys
uv run pytest
```

Models are chosen in `config.yaml`. To move one role to another model, add it under
`models.roles`, for example `judge: hosted`.
