import pytest
from graph_fixtures import graph, models, services  # noqa: F401  (fixtures for every test)


@pytest.fixture
def raw_config() -> dict:
    """A minimal config with made-up model names, as parsed from YAML."""
    return {
        "demo_tickers": ["AAA"],
        "data": {
            "cache_dir": ".cache",
            "price_start": "2020-01-01",
            "news_archive_dir": "data/news",
            "news_start": "2024-01-01",
            "news_lookback_days": 14,
        },
        "scoring": {
            "technical": {
                "weights": {"trend": 0.35, "momentum": 0.25, "macd": 0.15, "rsi": 0.15, "obv": 0.1},
                "momentum": {"good": 0.10, "bad": -0.10},
                "rsi": {"good": 30, "bad": 70},
            },
            "financial": {
                "revenue_growth": {"good": 0.10, "bad": 0.0},
                "margin_change": {"good": 0.01, "bad": -0.01},
                "return_on_equity": {"good": 0.15, "bad": 0.05},
                "debt_to_equity": {"good": 0.5, "bad": 2.0},
                "fcf_yield": {"good": 0.05, "bad": 0.02},
                "pe_to_median": {"good": 0.85, "bad": 1.25},
            },
            "sentiment": {
                "half_life_days": 3,
                "min_relevance": 0.5,
                "full_confidence_articles": 10,
            },
            "analyst_weights": {"financial": 0.40, "technical": 0.35, "sentiment": 0.25},
            "min_analysts": 2,
            "judge_moves_score": True,
            "max_adjustment": 0.15,
            "buy_from": 0.25,
            "sell_from": -0.25,
            "pe_history_months": 60,
            "pe_min_months": 36,
        },
        "risk": {
            "volatility_days": 60,
            "high_volatility": 0.40,
            "earnings_days": 14,
            "low_confidence": 0.5,
        },
        "rag": {
            "embedding_model": "fake/embedding",
            "reranker_model": "fake/reranker",
            "max_chunk_tokens": 40,
            "overlap_tokens": 10,
            "filings": {"10-K": 1, "10-Q": 3, "8-K": 4},
            "candidates": 4,
            "results": 2,
            "max_passage_tokens": 1000,
            "recent_days": 45,
            "max_rewrites": 2,
        },
        "agents": {"articles_per_batch": 2, "evidence_articles": 2, "max_filing_questions": 3},
        "models": {
            "profiles": {
                "small": {
                    "provider": "ollama",
                    "model": "fake-local",
                    "num_ctx": 4096,
                    "num_predict": 512,
                    "temperature": 0.1,
                    "seed": 7,
                },
                "big": {
                    "provider": "anthropic",
                    "model": "fake-hosted",
                    "max_tokens": 1000,
                    "effort": "low",
                },
            },
            "default": "small",
            "roles": {"judge": "big"},
        },
    }
