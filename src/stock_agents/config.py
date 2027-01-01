"""Load and validate config.yaml."""

import math
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"

# The LLM nodes in SPEC.md section 3, plus the retrieval grader from section 5.
Role = Literal[
    "router",
    "technical_analyst",
    "financial_analyst",
    "sentiment_analyst",
    "retrieval_grader",
    "bull",
    "bear",
    "judge",
    "report_writer",
    "qa_agent",
]


class StrictModel(BaseModel):
    """Reject unknown keys, so a typo in the config fails at startup."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class OllamaProfile(StrictModel):
    provider: Literal["ollama"]
    model: str
    num_ctx: int = Field(gt=0)
    num_predict: int = Field(gt=0)
    temperature: float = Field(default=0, ge=0)
    seed: int | None = None
    reasoning: bool = False
    base_url: str | None = None
    timeout_seconds: float = Field(default=300, gt=0)

    @model_validator(mode="after")
    def output_fits_in_context(self) -> Self:
        if self.num_predict >= self.num_ctx:
            raise ValueError("num_predict must be smaller than num_ctx")
        return self


class AnthropicProfile(StrictModel):
    """Has no temperature setting because current Claude models reject it."""

    provider: Literal["anthropic"]
    model: str
    max_tokens: int = Field(gt=0)
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    timeout_seconds: float = Field(default=300, gt=0)


class ClaudeCodeProfile(AnthropicProfile):
    """Claude through `claude_code_api.py`, which uses the personal login on this computer."""

    provider: Literal["claude_code"]
    base_url: str = Field(default="http://127.0.0.1:8765", pattern=r"^http://127\.0\.0\.1:\d+$")


ModelProfile = Annotated[
    OllamaProfile | AnthropicProfile | ClaudeCodeProfile, Field(discriminator="provider")
]


class ModelsConfig(StrictModel):
    profiles: dict[str, ModelProfile]
    default: str
    roles: dict[Role, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def referenced_profiles_exist(self) -> Self:
        unknown = {self.default, *self.roles.values()} - self.profiles.keys()
        if unknown:
            raise ValueError(f"unknown model profiles: {sorted(unknown)}")
        return self

    def using(self, profile: str) -> Self:
        """The same profiles, with every role on one of them."""
        return type(self)(profiles=self.profiles, default=profile)

    def for_role(self, role: Role) -> ModelProfile:
        return self.profiles[self.roles.get(role, self.default)]

    def describe(self) -> str:
        """The model behind an analysis, and any role in it that uses another one."""
        main = self.profiles[self.default].model
        others = [
            f"{role}: {self.for_role(role).model}"
            for role in sorted(self.roles)
            if role not in ("router", "qa_agent")  # they answer questions after the analysis
            and self.for_role(role).model != main
        ]
        return f"{main} ({', '.join(others)})" if others else main


class DataConfig(StrictModel):
    cache_dir: Path
    price_start: date
    predecessor_ciks: dict[str, list[int]] = Field(default_factory=dict)
    news_archive_dir: Path
    news_start: date
    news_lookback_days: int = Field(gt=0)
    news_symbols: dict[str, str] = Field(default_factory=dict)

    @property
    def cache_path(self) -> Path:
        return PROJECT_ROOT / self.cache_dir

    @property
    def news_archive_path(self) -> Path:
        return PROJECT_ROOT / self.news_archive_dir


class Band(StrictModel):
    """Beyond `good` scores +1 and beyond `bad` scores -1. good < bad: lower is better."""

    good: float
    bad: float

    @model_validator(mode="after")
    def limits_differ(self) -> Self:
        if self.good == self.bad:
            raise ValueError("good and bad must differ")
        return self


class TechnicalWeights(StrictModel):
    trend: float = Field(ge=0)
    momentum: float = Field(ge=0)
    macd: float = Field(ge=0)
    rsi: float = Field(ge=0)
    obv: float = Field(ge=0)

    @model_validator(mode="after")
    def sum_to_one(self) -> Self:
        if not math.isclose(sum(self.model_dump().values()), 1):
            raise ValueError("technical weights must sum to 1")
        return self


class TechnicalConfig(StrictModel):
    weights: TechnicalWeights
    momentum: Band
    rsi: Band


class FinancialConfig(StrictModel):
    revenue_growth: Band
    margin_change: Band
    return_on_equity: Band
    debt_to_equity: Band
    fcf_yield: Band
    pe_to_median: Band


class SentimentConfig(StrictModel):
    half_life_days: float = Field(gt=0)
    min_relevance: float = Field(ge=0, le=1)
    full_confidence_articles: int = Field(gt=0)


class AnalystWeights(StrictModel):
    financial: float = Field(gt=0)
    technical: float = Field(gt=0)
    sentiment: float = Field(gt=0)


class ScoringConfig(StrictModel):
    technical: TechnicalConfig
    financial: FinancialConfig
    sentiment: SentimentConfig
    analyst_weights: AnalystWeights
    min_analysts: int = Field(ge=1, le=3)
    judge_moves_score: bool
    max_adjustment: float = Field(ge=0, le=0.15)  # the spec allows no more
    buy_from: float = Field(gt=0, le=1)
    sell_from: float = Field(ge=-1, lt=0)
    pe_history_months: int = Field(gt=0)
    pe_min_months: int = Field(gt=0)

    @model_validator(mode="after")
    def minimum_fits_in_history(self) -> Self:
        if self.pe_min_months > self.pe_history_months:
            raise ValueError("pe_min_months must not exceed pe_history_months")
        return self


class RiskConfig(StrictModel):
    volatility_days: int = Field(gt=1)
    high_volatility: float = Field(gt=0)
    earnings_days: int = Field(ge=0)
    low_confidence: float = Field(ge=0, le=1)


class RagConfig(StrictModel):
    embedding_model: str
    reranker_model: str
    max_chunk_tokens: int = Field(gt=0)
    overlap_tokens: int = Field(ge=0)
    filings: dict[Literal["10-K", "10-Q", "8-K"], int]
    candidates: int = Field(gt=0)
    results: int = Field(gt=0)
    max_passage_tokens: int = Field(gt=0)
    recent_days: int = Field(ge=0)
    max_rewrites: int = Field(ge=0, le=2)  # SPEC.md section 5: at most twice

    @model_validator(mode="after")
    def overlap_is_small(self) -> Self:
        if self.overlap_tokens > self.max_chunk_tokens / 2:
            raise ValueError("overlap_tokens must be at most half of max_chunk_tokens")
        return self

    @model_validator(mode="after")
    def enough_candidates(self) -> Self:
        if self.results > self.candidates:
            raise ValueError("results must not exceed candidates")
        return self


class AgentsConfig(StrictModel):
    articles_per_batch: int = Field(gt=0)
    evidence_articles: int = Field(gt=0)
    max_filing_questions: int = Field(ge=0)


class Config(StrictModel):
    demo_tickers: list[str]
    data: DataConfig
    scoring: ScoringConfig
    risk: RiskConfig
    rag: RagConfig
    agents: AgentsConfig
    models: ModelsConfig


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> Config:
    return Config.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
