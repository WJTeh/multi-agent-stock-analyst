"""The vector store, and the embedding and reranking models, which run on the CPU."""

from pathlib import Path

from chromadb.config import Settings
from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder
from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings

from stock_agents.config import Config

# Raise this when parsing, chunking or labels change, so that old chunks are not reused.
CHUNK_VERSION = 2


class CpuEmbeddings(Embeddings):
    """Keeps the GPU free for the LLM."""

    def __init__(self, model: str, cache_path: Path) -> None:
        self._model = TextEmbedding(model, cache_dir=str(cache_path / "models"), cuda=False)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.passage_embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed(text))).tolist()

    def count_tokens(self, text: str) -> int:
        return self._model.token_count(text)


class CpuReranker:
    """Reads the question and a text together: slower than embeddings, but more accurate."""

    def __init__(self, model: str, cache_path: Path) -> None:
        self._model = TextCrossEncoder(
            model, cache_dir=str(cache_path / "models"), cuda=False, lazy_load=True
        )

    def __call__(self, question: str, texts: list[str]) -> list[float]:
        return [float(score) for score in self._model.rerank(question, texts)]


def open_store(config: Config, embeddings: Embeddings) -> Chroma:
    """Each combination of model and chunk settings has its own collection."""
    rag = config.rag
    model = rag.embedding_model.split("/")[-1]
    return Chroma(
        collection_name=f"{model}-{rag.max_chunk_tokens}-{rag.overlap_tokens}-v{CHUNK_VERSION}",
        embedding_function=embeddings,
        persist_directory=str(config.data.cache_path / "chroma"),
        client_settings=Settings(anonymized_telemetry=False, is_persistent=True),
        collection_metadata={"hnsw:space": "cosine"},
    )
