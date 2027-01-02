"""Stage 1.5: the libraries the job module needs are installed."""

import importlib


def test_pydantic_is_v2() -> None:
    import pydantic

    assert int(pydantic.VERSION.split(".")[0]) == 2


def test_agent_and_vector_libraries_import() -> None:
    for name in ("langchain_core", "langgraph", "pgvector.sqlalchemy"):
        assert importlib.import_module(name) is not None
