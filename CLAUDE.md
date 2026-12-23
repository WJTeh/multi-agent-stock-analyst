# Multi-Agent Stock Analyst

Read `SPEC.md` before starting any task. It is the source of truth. If the code and the spec disagree, or the spec is unclear, ask before choosing.

## How to work
- Work on one checklist item from the build plan at a time.
- Build phases in order. Do not start the next phase until I confirm the current one is done.
- Prefer the simplest version that meets the spec.
- Before coding, give a short plan and list the files you will change.
- Write tests along with the code. Run them before saying a task is done.
- Explain important design choices briefly. I need to be able to defend them in an interview.
- Do not add features, agents or dependencies that are not in the spec without asking.
- Design from the spec. Do not copy code from other stock-agent repositories.

## Rules that must not be broken
- All calculations happen in Python, never in an LLM prompt.
- Every data function takes `as_of` and excludes anything published later.
- Agent outputs are validated Pydantic models.
- Scores, confidence and recommendations are set by code. The judge may adjust the score by at most 0.15.
- Citations must refer to chunks that were actually retrieved.
- A failed analyst is marked as failed. Never invent placeholder data.
- Model names and thresholds live in `config.yaml`.
- Trading code connects only to the paper account. Never add a real-money option.
- No order is sent without human approval. Limits and the kill switch are enforced in code.
- Secrets live in `.env`, which is never committed.

## LangChain and LangGraph
- Use the 1.x APIs and check the current official docs, since older examples are often outdated.
- Use `create_agent` from `langchain.agents`, not `create_react_agent`.
- Do not use `langgraph-supervisor`.
- Keep tool calling and structured output in separate steps.
- Keep prompts under about 6000 tokens, because the model runs locally.

## Style
- Python 3.11+, type hints, small functions, ruff formatting
- `analysis/` contains pure functions: no network and no LLM calls
- Tests never call the network or a real LLM; use fixtures and a fake model
