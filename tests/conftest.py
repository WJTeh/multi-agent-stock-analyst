import pytest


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
