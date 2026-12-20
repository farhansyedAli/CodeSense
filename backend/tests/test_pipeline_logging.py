from __future__ import annotations

import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import networkx as nx
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.logging_config import configure_logging  # noqa: E402
from indexing import pipeline as indexing_pipeline  # noqa: E402
from retrieval.graph_expand import expand_with_graph  # noqa: E402
from retrieval.pipeline import DEFAULT_CONFIGS, retrieve  # noqa: E402


class _Model:
    def encode(self, _texts):
        return np.array([[1.0, 0.0]], dtype=np.float32)


class _BM25:
    def query(self, _question, top_k):
        return [(1, 2.0), (0, 1.0)][:top_k]


@pytest.fixture
def chunks():
    return [
        {
            "chunk_id": "pkg/a.py::first",
            "file_path": "pkg/a.py",
            "start_line": 1,
            "end_line": 4,
            "name": "first",
            "chunk_type": "func",
        },
        {
            "chunk_id": "pkg/b.py::second",
            "file_path": "pkg/b.py",
            "start_line": 5,
            "end_line": 8,
            "name": "second",
            "chunk_type": "func",
        },
    ]


def test_configure_logging_creates_log_file_and_is_idempotent(tmp_path):
    root = logging.getLogger()
    old_handlers = list(root.handlers)
    old_level = root.level
    log_dir = tmp_path / "backend" / "logs"
    try:
        log_path = configure_logging(log_dir)
        configure_logging(log_dir)
        logger = logging.getLogger("test.persistent.logging")
        logger.info(
            "logging smoke test",
            extra={"retrieval_mode": "hybrid_full", "stage": "test"},
        )
        for handler in root.handlers:
            handler.flush()

        assert log_path.exists()
        text = log_path.read_text(encoding="utf-8")
        assert text.count("logging smoke test") == 1
        assert "mode=hybrid_full" in text
        assert "stage=test" in text
        assert sum(
            1 for handler in root.handlers
            if getattr(handler, "baseFilename", None) == str(log_path.resolve())
        ) == 1
    finally:
        for handler in list(root.handlers):
            if handler not in old_handlers:
                root.removeHandler(handler)
                handler.close()
        root.setLevel(old_level)


@pytest.mark.parametrize("mode", list(DEFAULT_CONFIGS))
def test_retrieval_logs_selected_mode_and_ranked_results(caplog, chunks, mode):
    embeddings = np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)

    with caplog.at_level(logging.INFO, logger="retrieval.pipeline"):
        ranked = retrieve(
            question="Explain the retrieval mechanism",
            chunks=chunks,
            embeddings=embeddings,
            model=_Model(),
            bm25_index=_BM25(),
            mode=mode,
            top_k=2,
            repo_id="repo-test",
            query_id="query-test",
        )

    assert ranked
    start_record = next(
        record for record in caplog.records
        if record.name == "retrieval.pipeline" and record.getMessage().startswith("Retrieval started")
    )
    assert start_record.retrieval_mode == mode
    assert start_record.repo_id == "repo-test"
    assert start_record.query_id == "query-test"
    assert any(
        record.name == "retrieval.pipeline"
        and record.getMessage().startswith("Retrieval completed")
        for record in caplog.records
    )


def test_hybrid_mode_logs_missing_bm25_and_falls_back_to_dense(caplog, chunks):
    embeddings = np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)

    with caplog.at_level(logging.WARNING, logger="retrieval.pipeline"):
        ranked = retrieve(
            question="Explain the retrieval mechanism",
            chunks=chunks,
            embeddings=embeddings,
            model=_Model(),
            bm25_index=None,
            mode="hybrid_full",
            top_k=2,
        )

    assert ranked
    assert any(
        record.getMessage() == "BM25 mode requested but no BM25 index is available"
        for record in caplog.records
    )
    assert any(
        record.getMessage() == "Hybrid retrieval has no BM25 results; returning dense ranking"
        for record in caplog.records
    )


def test_unknown_mode_is_logged_and_raised(caplog, chunks):
    with caplog.at_level(logging.ERROR, logger="retrieval.pipeline"):
        with pytest.raises(ValueError, match="Unknown retrieval mode"):
            retrieve(
                question="test",
                chunks=chunks,
                embeddings=np.zeros((2, 2), dtype=np.float32),
                model=_Model(),
                bm25_index=None,
                mode="not-a-mode",
            )

    assert any(
        record.getMessage() == "Retrieval pipeline failed"
        and record.retrieval_mode == "not-a-mode"
        for record in caplog.records
    )


def test_graph_id_mismatch_is_logged(caplog, chunks):
    graph = nx.DiGraph()
    graph.add_node("pkg/other.py::unrelated")

    with caplog.at_level(logging.WARNING, logger="retrieval.graph_expand"):
        expanded, graph_context = expand_with_graph(
            [(0, 1.0)],
            chunks,
            graph,
            repo_id="repo-test",
            query_id="query-test",
        )

    assert expanded == [0]
    assert graph_context == {}
    assert any(
        record.getMessage().startswith("No retrieved chunk IDs matched graph nodes")
        and record.repo_id == "repo-test"
        and record.query_id == "query-test"
        for record in caplog.records
    )


def test_clone_failure_logs_redact_pat(monkeypatch, caplog, tmp_path):
    secret = "github_pat_sensitive_value"
    monkeypatch.setattr(indexing_pipeline, "REPOS_DIR", tmp_path / "repos")
    monkeypatch.setattr(
        indexing_pipeline.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=128,
            stderr=f"fatal: https://{secret}@github.com/owner/repo.git",
        ),
    )

    with caplog.at_level(logging.ERROR, logger="indexing.pipeline"):
        with pytest.raises(RuntimeError, match="exit code 128"):
            indexing_pipeline.clone_repository(
                "https://github.com/owner/repo",
                "repo-test",
                pat=secret,
            )

    assert secret not in caplog.text
    assert "[REDACTED]@" in caplog.text
