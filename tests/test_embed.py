"""OllamaEmbedder: talking to Ollama's /api/embed, task prefixes, batching, and the errors it can report."""

from __future__ import annotations

import httpx
import pytest

from rca.config import LlmConfig
from rca.index.embed import EmbeddingError, OllamaEmbedder


def fake_ollama(expected_dims: int = 4) -> tuple[httpx.MockTransport, list[dict]]:
    """A fake /api/embed that returns one fixed-size vector per input and records every request body."""
    requests: list[dict] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content)
        requests.append(body)
        return httpx.Response(200, json={"embeddings": [[0.1] * expected_dims for _ in body["input"]]})

    return httpx.MockTransport(handle), requests


@pytest.fixture
def config() -> LlmConfig:
    return LlmConfig(embed_dims=4)


async def test_embed_documents_and_embed_query_use_their_own_prefix(config: LlmConfig) -> None:
    transport, requests = fake_ollama()
    embedder = OllamaEmbedder(config, transport=transport)
    await embedder.embed_documents(["cats"])
    await embedder.embed_query("cats?")
    await embedder.aclose()
    assert requests[0]["input"] == ["search_document: cats"]
    assert requests[1]["input"] == ["search_query: cats?"]


async def test_embed_query_returns_one_vector_not_a_list_of_one(config: LlmConfig) -> None:
    transport, _ = fake_ollama(expected_dims=4)
    embedder = OllamaEmbedder(config, transport=transport)
    vector = await embedder.embed_query("cats?")
    await embedder.aclose()
    assert vector == [0.1, 0.1, 0.1, 0.1]


async def test_large_inputs_are_split_into_batches(config: LlmConfig) -> None:
    transport, requests = fake_ollama()
    embedder = OllamaEmbedder(config, transport=transport)
    embedder.batch_size = 2
    vectors = await embedder.embed_documents(["a", "b", "c"])
    await embedder.aclose()
    assert [len(r["input"]) for r in requests] == [2, 1]
    assert len(vectors) == 3


async def test_embed_on_cpu_sets_num_gpu_zero() -> None:
    transport, requests = fake_ollama()
    embedder = OllamaEmbedder(LlmConfig(embed_dims=4, embed_on_cpu=True), transport=transport)
    await embedder.embed_query("cats?")
    await embedder.aclose()
    assert requests[0]["options"] == {"num_gpu": 0}


async def test_missing_model_explains_how_to_pull_it(config: LlmConfig) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    embedder = OllamaEmbedder(config, transport=transport)
    with pytest.raises(EmbeddingError, match="ollama pull nomic-embed-text"):
        await embedder.embed_query("cats?")
    await embedder.aclose()


async def test_wrong_dimensions_are_reported(config: LlmConfig) -> None:
    transport, _ = fake_ollama(expected_dims=99)  # the model doesn't match embed_dims in config
    embedder = OllamaEmbedder(config, transport=transport)
    with pytest.raises(EmbeddingError, match="99 dimensions"):
        await embedder.embed_query("cats?")
    await embedder.aclose()


async def test_unreachable_ollama_names_the_address(config: LlmConfig) -> None:
    transport = httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ConnectError("refused")))
    embedder = OllamaEmbedder(config, transport=transport)
    with pytest.raises(EmbeddingError, match="isn't reachable"):
        await embedder.embed_query("cats?")
    await embedder.aclose()
