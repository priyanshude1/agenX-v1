# 07 Embedder interface, Gemini implementation, fake

Status: todo
Stage: 1.5 (bridge). Depends on: 06.

## Goal
Turn text into vectors behind a small `Embedder` interface. The real implementation calls the Gemini free-tier embedding API through `httpx`. Tests use a fake. Swapping to a local model later must mean writing one new class in one file.

## Requirement IDs
FR-63 (retrieval support), facts index and style index requirements of the job spec (RAG over the user's facts). FR-66 note below.

## Context
- New `src/agenx/embeddings.py` holds: `EMBEDDING_DIM` (a single constant, chosen once, 768, because the vector column size in later migrations depends on it and changing it needs a re-embed), `Embedder` Protocol with `async embed(texts: list[str], *, kind: Literal["document","query"]) -> list[list[float]]`, `GeminiEmbedder`, `FakeEmbedder`, `build_embedder(settings)`.
- Gemini: request the model's output dimensionality as `EMBEDDING_DIM`; use the batch endpoint to limit calls; read the API key from the new `GEMINI_API_KEY` setting (`SecretStr | None`, `.env` only, same style as `anthropic_api_key`); send it in a header, never in a URL that could be logged. `build_embedder` refuses with a clear error when the key is missing.
- Free-tier handling: retries with backoff on HTTP 429 and 5xx (capped number of tries, honours `Retry-After`), a typed `EmbeddingError` after that, batch size limit, and no logging of text or key.
- `FakeEmbedder` is deterministic: the same text always gives the same unit-length vector of `EMBEDDING_DIM`, similar texts need not be similar. It also supports a tiny keyword mode only if needed by story 08; otherwise keep it simple.
- Caveat on file (put it in the module docstring): the Gemini free tier is hosted, so the text of the user's private facts leaves the machine. Check Google's current free-tier data terms before embedding real facts. The interface exists so a local embedder replaces `GeminiEmbedder` by editing only this file (and `build_embedder`).
- Real personal data never goes in tests or repo. Use synthetic strings.
- Do not use the wrapper: embeddings are not chat model calls and are not priced in `llm_usage` in this stage.

## Files to touch (3)
1. `tests/test_embeddings.py` (new)
2. `src/agenx/embeddings.py` (new)
3. `src/agenx/config.py` (add `gemini_api_key`)

## Tests first
Use `httpx.MockTransport` (no network):
- Returns vectors of the right length and count for a batch; request carries the dimension and the key header, and the key never appears in the URL.
- 429 then success: retried and succeeds; 429 forever: `EmbeddingError` after the capped tries (patch the sleep so the test is fast).
- Malformed or wrong-dimension response raises `EmbeddingError`.
- `FakeEmbedder` is deterministic, unit length, correct dimension.
- `build_embedder` without a key raises a clear error.
- Opt-in live smoke test (skipped unless `GEMINI_API_KEY` is set and an opt-in flag like the existing live Claude test): embeds one synthetic sentence and checks the dimension. Report real output or "skipped".

## Acceptance criteria
1. `pytest tests/test_embeddings.py -q` passes with the live test shown as skipped.
2. Full `pytest -q`, `ruff`, `mypy` clean.
3. `EMBEDDING_DIM` is referenced from exactly one definition (grep shows no other literal 768).
4. No test or log line prints the key (grep the captured logs in the retry test).

## Out of scope
Migrations or tables for vectors (story 08 tests the mechanism; the real facts table is in the job module), chunking logic, a local model, recording embedding cost, rate-limit queueing across processes.
