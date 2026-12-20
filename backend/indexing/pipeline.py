"""
CodeSense indexing pipeline — reusable library.

This is a refactored version of indexing_spike_v3.py, adapted to be called
from FastAPI. The core algorithms are identical; only the entry point and
the progress reporting have changed.
"""

import os
import json
import logging
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Callable

import numpy as np
import networkx as nx
from tree_sitter import Parser, Language
import tree_sitter_python as tspython

from .chunker import CHUNKERS
from .embedder import REGISTRY, load_embedding_model
from .graph_builder import (
    build_dependency_graph as ast_build_dependency_graph,
    GRAPH_BUILDER_VERSION as AST_GRAPH_BUILDER_VERSION,
)
from .github_url import parse_github_url

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────────────────────

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
REPOS_DIR = DATA_DIR / "repos"
INDEXES_DIR = DATA_DIR / "indexes"

# Chosen in FYP-9 (backend/docs/embedding_model_evaluation.md). Override per call
# with the embedding_model argument of index_repository().
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
# Chunks are cut at 256 tokens, the budget used in the FYP-9 evaluation. It is fixed
# here (not read from the model) so chunking does not change with the model.
CHUNK_TOKEN_BUDGET = 256
# Default picked by Sprint-2 chunker eval on a 20-query Flask ground truth:
# greedy_sibling_merge scored R@5 = 0.80 / MRR = 0.58, versus the next-best
# at R@5 = 0.60 / MRR = 0.49. See backend/evaluation/results/chunker_eval.json.
CHUNKER_NAME = os.environ.get("CODESENSE_CHUNKER", "greedy_sibling_merge")
GRAPH_BUILDER_VERSION = AST_GRAPH_BUILDER_VERSION
MAX_REPO_LOC = 100_000                 # Prototype size cap


# ─────────────────────────────────────────────────────────────────────────────
# Parsing
# ─────────────────────────────────────────────────────────────────────────────

def _get_parser():
    lang = Language(tspython.language())
    parser = Parser()
    parser.language = lang
    return parser, lang


def parse_python_file(parser, language, file_path: str):
    """Extract function and class nodes from a single file."""
    from tree_sitter import Query, QueryCursor

    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        code = f.read()

    tree = parser.parse(bytes(code, "utf-8"))
    query = Query(language, """
        (function_definition) @func
        (class_definition) @class
    """)
    cursor = QueryCursor(query)
    matches = cursor.matches(tree.root_node)

    nodes = []
    for _pattern_idx, captures in matches:
        for capture_type, node_list in captures.items():
            for node in node_list:
                name = None
                for child in node.children:
                    if child.type == "identifier":
                        name = code[child.start_byte:child.end_byte]
                        break
                if name is None:
                    name = capture_type
                nodes.append({
                    "type": capture_type,
                    "name": name,
                    "file_path": str(file_path),
                    "start_line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "source": code[node.start_byte:node.end_byte],
                })
    return nodes, code


def chunk_repository(
    repo_path: Path,
    tokenizer,
    budget: int,
    chunker_name: str = CHUNKER_NAME,
    on_progress: Callable | None = None,
):
    """Walk the repository and produce chunks via the configured chunker.

    Returns (chunks, skipped_files). Each skipped entry is {file, reason}.
    """
    chunker = CHUNKERS.get(chunker_name)
    if chunker is None:
        raise ValueError(
            f"Unknown chunker {chunker_name!r}; valid: {sorted(CHUNKERS)}"
        )
    chunks, skipped = chunker(repo_path, tokenizer, budget, on_progress=on_progress)
    return chunks, skipped


# ─────────────────────────────────────────────────────────────────────────────
# Embeddings
# ─────────────────────────────────────────────────────────────────────────────

def generate_embeddings(chunks, model, on_progress: Callable | None = None):
    """Embed every chunk's header-prefixed embed_text. Returns the embeddings array."""
    texts = [c["embed_text"] for c in chunks]

    if on_progress:
        on_progress("embedding", 40)

    print(f"[pipeline] Embedding {len(texts)} chunks...")
    embeddings = model.encode(texts, batch_size=32)
    embeddings = np.asarray(embeddings, dtype=np.float32)

    if on_progress:
        on_progress("embedding", 75)

    return embeddings


def _load_embedding_model(name: str):
    if name not in REGISTRY:
        raise ValueError(f"Unknown embedding model {name!r}; valid: {list(REGISTRY)}")
    print(f"[pipeline] Loading embedding model: {name}")
    return load_embedding_model(name)


# ─────────────────────────────────────────────────────────────────────────────
# Graph
# ─────────────────────────────────────────────────────────────────────────────

def build_dependency_graph(chunks, repo_path=None, trace_file=None):
    """AST-based dependency graph. Delegates to `graph_builder.py`.

    Signature extended with `repo_path` (optional, required for real analysis)
    and `trace_file` (optional, overlays dynamic call edges). Old callers that
    pass only `chunks` get an empty graph with the builder version stamped,
    and a warning on stderr.
    """
    return ast_build_dependency_graph(chunks, repo_path=repo_path, trace_file=trace_file)


# ─────────────────────────────────────────────────────────────────────────────
# Full Pipeline
# ─────────────────────────────────────────────────────────────────────────────

def remove_dir(path: Path) -> None:
    """Delete a folder, including git's read-only files (needed on Windows)."""
    def _make_writable_and_retry(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_make_writable_and_retry)
    else:
        shutil.rmtree(path, onerror=_make_writable_and_retry)


def clone_repository(
    repo_url: str,
    repo_id: str,
    pat: str | None = None,
    run_id: str | None = None,
) -> Path:
    """Clone a GitHub repository or the selected branch to local disk."""
    REPOS_DIR.mkdir(parents=True, exist_ok=True)
    target = REPOS_DIR / repo_id
    parsed_url = parse_github_url(repo_url)
    context = {"repo_id": repo_id, "run_id": run_id or "-", "stage": "clone"}

    if target.exists():
        logger.info("Removing previous repository clone", extra=context)
        remove_dir(target)

    url = parsed_url.clone_url
    if pat:
        url = url.replace("https://", f"https://{pat}@")

    logger.info(
        "Cloning repository branch=%s destination=%s",
        parsed_url.branch or "default",
        target,
        extra=context,
    )
    command = ["git", "clone", "--depth=1"]
    if parsed_url.branch is not None:
        command.extend(["--branch", parsed_url.branch, "--single-branch"])
    command.extend([url, str(target)])
    started = time.perf_counter()
    try:
        result = subprocess.run(
            command,
            capture_output=True, text=True, timeout=300,
        )
    except subprocess.TimeoutExpired:
        logger.error("Git clone timed out after 300 seconds", extra=context)
        raise RuntimeError("git clone timed out after 300 seconds") from None
    except OSError:
        logger.exception("Could not start Git clone process", extra=context)
        raise RuntimeError("could not start Git clone process") from None
    if result.returncode != 0:
        safe_stderr = re.sub(
            r"(https?://)[^/@\s]+@",
            r"\1[REDACTED]@",
            result.stderr,
        )
        logger.error(
            "Git clone exited with code %s: %s",
            result.returncode,
            safe_stderr.strip()[-2000:],
            extra=context,
        )
        raise RuntimeError(f"git clone failed with exit code {result.returncode}")

    commit = subprocess.run(
        ["git", "-C", str(target), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    logger.info(
        "Repository clone completed in %.2fs branch=%s commit=%s",
        time.perf_counter() - started,
        parsed_url.branch or "default",
        commit.stdout.strip() if commit.returncode == 0 else "unavailable",
        extra=context,
    )

    return target


def index_repository(
    repo_id: str,
    repo_url: str,
    on_progress: Callable[[str, int], None] | None = None,
    pat: str | None = None,
    embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    run_id: str | None = None,
) -> dict:
    """
    Full indexing pipeline for one repository.

    on_progress(stage, percent) is called as the pipeline advances.
    Returns a summary dict.
    """
    run_id = run_id or uuid.uuid4().hex[:12]
    context = {"repo_id": repo_id, "run_id": run_id}

    def report(stage, pct):
        logger.info(
            "Indexing progress percent=%s",
            pct,
            extra={**context, "stage": stage},
        )
        if on_progress:
            on_progress(stage, pct)

    def run_stage(stage, operation):
        stage_context = {**context, "stage": stage}
        started = time.perf_counter()
        logger.info("Indexing stage started", extra=stage_context)
        try:
            result = operation()
        except Exception:
            logger.exception("Indexing stage failed", extra=stage_context)
            raise
        logger.info(
            "Indexing stage completed duration_seconds=%.3f",
            time.perf_counter() - started,
            extra=stage_context,
        )
        return result

    parsed_url = parse_github_url(repo_url)
    logger.info(
        "Indexing started branch=%s embedding_model=%s chunker=%s token_budget=%s",
        parsed_url.branch or "default",
        embedding_model,
        CHUNKER_NAME,
        CHUNK_TOKEN_BUDGET,
        extra=context,
    )

    report("cloning", 5)
    repo_path = run_stage(
        "clone",
        lambda: clone_repository(repo_url, repo_id, pat=pat, run_id=run_id),
    )
    report("cloning", 10)

    model = run_stage("embedding_model_load", lambda: _load_embedding_model(embedding_model))
    tokenizer = getattr(model, "tokenizer", None)
    if tokenizer is None:
        logger.error(
            "Embedding model has no tokenizer",
            extra={**context, "stage": "embedding_model_load"},
        )
        raise ValueError(f"{embedding_model!r} cannot be used for indexing: no tokenizer.")
    budget = CHUNK_TOKEN_BUDGET

    chunks, skipped_files = run_stage(
        "chunking",
        lambda: chunk_repository(
            repo_path, tokenizer, budget,
            chunker_name=CHUNKER_NAME,
            on_progress=on_progress,
        ),
    )
    report("parsing", 30)
    logger.info(
        "Chunking produced chunks=%s skipped_files=%s",
        len(chunks),
        len(skipped_files),
        extra={**context, "stage": "chunking"},
    )
    for skipped in skipped_files[:100]:
        logger.warning(
            "File skipped during chunking file=%s error_type=%s",
            skipped["file"],
            skipped["reason"].split(":", 1)[0],
            extra={**context, "stage": "chunking"},
        )
    if len(skipped_files) > 100:
        logger.warning(
            "Additional skipped files omitted from log count=%s",
            len(skipped_files) - 100,
            extra={**context, "stage": "chunking"},
        )

    embeddings = run_stage(
        "embedding",
        lambda: generate_embeddings(chunks, model, on_progress=on_progress),
    )
    logger.info(
        "Embeddings generated shape=%s dtype=%s",
        embeddings.shape,
        embeddings.dtype,
        extra={**context, "stage": "embedding"},
    )
    report("embedding", 80)

    graph = run_stage(
        "graph",
        lambda: build_dependency_graph(chunks, repo_path=repo_path),
    )
    logger.info(
        "Dependency graph built nodes=%s edges=%s",
        graph.number_of_nodes(),
        graph.number_of_edges(),
        extra={**context, "stage": "graph"},
    )
    report("graph", 90)

    index_dir = INDEXES_DIR / repo_id

    def persist_chunks():
        index_dir.mkdir(parents=True, exist_ok=True)
        with open(index_dir / "chunks_full.json", "w", encoding="utf-8") as f:
            json.dump(chunks, f)
        np.savez_compressed(index_dir / "embeddings.npz", embeddings=embeddings)

        graph_stats = {
            "edge_counts_by_type": dict(graph.graph.pop("edge_counts_by_type", {})),
            "edge_counts_by_source": dict(graph.graph.pop("edge_counts_by_source", {})),
            "edge_counts_by_confidence": dict(graph.graph.pop("edge_counts_by_confidence", {})),
            "node_counts_by_tag": graph.graph.pop("node_counts_by_tag", {}),
            "call_phase_stats": graph.graph.pop("call_phase_stats", {}),
        }
        nx.write_graphml(graph, index_dir / "graph.graphml")

        with open(index_dir / "metadata.json", "w", encoding="utf-8") as f:
            json.dump({
                "repo_id": repo_id,
                "repo_url": parsed_url.canonical_url,
                "chunk_count": len(chunks),
                "graph_nodes": graph.number_of_nodes(),
                "graph_edges": graph.number_of_edges(),
                "embedding_model": embedding_model,
                "embedding_dim": int(embeddings.shape[1]),
                "chunker_name": CHUNKER_NAME,
                "token_budget": budget,
                "graph_builder_version": GRAPH_BUILDER_VERSION,
                "graph_stats": graph_stats,
                "skipped_files": skipped_files,
            }, f, indent=2)

    run_stage("persist_index", persist_chunks)

    from retrieval.bm25 import BM25Index
    bm25 = run_stage("bm25_build", lambda: BM25Index.build(chunks))
    run_stage("bm25_persist", lambda: bm25.save(str(index_dir / "bm25.json")))
    logger.info(
        "BM25 index persisted terms=%s documents=%s avg_document_length=%.2f",
        len(bm25.df),
        bm25.N,
        bm25.avgdl,
        extra={**context, "stage": "bm25_persist"},
    )

    report("complete", 100)
    summary = {
        "chunk_count": len(chunks),
        "graph_nodes": graph.number_of_nodes(),
        "graph_edges": graph.number_of_edges(),
        "embedding_model": embedding_model,
        "embedding_dim": int(embeddings.shape[1]),
        "chunker_name": CHUNKER_NAME,
        "skipped_files": skipped_files,
    }
    logger.info(
        "Indexing completed chunks=%s graph_nodes=%s graph_edges=%s "
        "embedding_dim=%s skipped_files=%s",
        summary["chunk_count"],
        summary["graph_nodes"],
        summary["graph_edges"],
        summary["embedding_dim"],
        len(skipped_files),
        extra=context,
    )
    return summary