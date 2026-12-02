"""
CodeSense indexing pipeline — reusable library.

This is a refactored version of indexing_spike_v3.py, adapted to be called
from FastAPI. The core algorithms are identical; only the entry point and
the progress reporting have changed.
"""

import os
import json
import shutil
import stat
import subprocess
import sys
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


def chunk_repository(repo_path: Path, on_progress: Callable | None = None):
    """Walk the repository and produce chunks."""
    parser, language = _get_parser()
    all_chunks = []

    py_files = [
        f for f in repo_path.rglob("*.py")
        if not any(skip in str(f) for skip in
                   ("site-packages", "venv", ".venv", "node_modules"))
    ]
    total = len(py_files)

    for i, file_path in enumerate(py_files):
        try:
            nodes, code = parse_python_file(parser, language, str(file_path))
            rel_path = str(file_path.relative_to(repo_path)).replace("\\", "/")

            # Module overview chunk
            lines = code.split("\n")
            all_chunks.append({
                "chunk_id": f"{rel_path}::overview::{1}",
                "file_path": rel_path,
                "start_line": 1,
                "end_line": min(len(lines), 120),
                "chunk_type": "module",
                "name": Path(rel_path).stem,
                "code": "\n".join(lines[:120]),
            })

            # Function/class chunks
            for node in nodes:
                all_chunks.append({
                    "chunk_id": f"{rel_path}::{node['name']}::{node['start_line']}",
                    "file_path": rel_path,
                    "start_line": node["start_line"],
                    "end_line": node["end_line"],
                    "chunk_type": node["type"],
                    "name": node["name"],
                    "code": node["source"],
                })
        except Exception as e:
            print(f"[pipeline] Skipping {file_path}: {e}")

        if on_progress and total > 0:
            pct = int(10 + (i + 1) / total * 20)   # 10% to 30%
            on_progress("parsing", pct)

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


def clone_repository(repo_url: str, repo_id: str, pat: str | None = None) -> Path:
    """Clone a GitHub repo to local disk. Returns the local path."""
    REPOS_DIR.mkdir(parents=True, exist_ok=True)
    target = REPOS_DIR / repo_id

    if target.exists():
        remove_dir(target)

    url = repo_url
    if pat and "github.com" in repo_url:
        url = repo_url.replace("https://", f"https://{pat}@")

    print(f"[pipeline] Cloning {repo_url} -> {target}")
    result = subprocess.run(
        ["git", "clone", "--depth=1", url, str(target)],
        capture_output=True, text=True, timeout=300,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git clone failed: {result.stderr}")

    return target


def index_repository(
    repo_id: str,
    repo_url: str,
    on_progress: Callable[[str, int], None] | None = None,
    pat: str | None = None,
    embedding_model: str = DEFAULT_EMBEDDING_MODEL,
) -> dict:
    """
    Full indexing pipeline for one repository.

    on_progress(stage, percent) is called as the pipeline advances.
    Returns a summary dict.
    """
    def report(stage, pct):
        if on_progress:
            on_progress(stage, pct)

    # 1. Clone
    report("cloning", 5)
    repo_path = clone_repository(repo_url, repo_id, pat=pat)
    report("cloning", 10)

    # 2. Load embedding model (needed up-front so the chunker shares its tokenizer
    #    and token budget with the embedder).
    model = _load_embedding_model(embedding_model)
    tokenizer = getattr(model, "tokenizer", None)
    if tokenizer is None:
        raise ValueError(f"{embedding_model!r} cannot be used for indexing: no tokenizer.")
    budget = CHUNK_TOKEN_BUDGET

    # 3. Chunk
    chunks, skipped_files = chunk_repository(
        repo_path, tokenizer, budget,
        chunker_name=CHUNKER_NAME,
        on_progress=on_progress,
    )
    report("parsing", 30)
    print(f"[pipeline] {len(chunks)} chunks produced via {CHUNKER_NAME!r}")
    if skipped_files:
        print(f"[pipeline] skipped {len(skipped_files)} files")

    # 4. Embed
    embeddings = generate_embeddings(chunks, model, on_progress=on_progress)
    report("embedding", 80)

    # 5. Graph
    graph = build_dependency_graph(chunks, repo_path=repo_path)
    report("graph", 90)

    # 6. Persist to disk (chunks.json was unused — dropped).
    index_dir = INDEXES_DIR / repo_id
    index_dir.mkdir(parents=True, exist_ok=True)

    with open(index_dir / "chunks_full.json", "w") as f:
        json.dump(chunks, f)   # with code — needed for the query endpoint
    np.savez_compressed(index_dir / "embeddings.npz", embeddings=embeddings)

    # graphml cannot serialize Counter / dict graph-level attrs, so pop them
    # out and fold them into metadata.json. The graph itself only carries
    # scalar attrs on nodes/edges.
    graph_stats = {
        "edge_counts_by_type":       dict(graph.graph.pop("edge_counts_by_type", {})),
        "edge_counts_by_source":     dict(graph.graph.pop("edge_counts_by_source", {})),
        "edge_counts_by_confidence": dict(graph.graph.pop("edge_counts_by_confidence", {})),
        "node_counts_by_tag":        graph.graph.pop("node_counts_by_tag", {}),
        "call_phase_stats":          graph.graph.pop("call_phase_stats", {}),
    }
    nx.write_graphml(graph, index_dir / "graph.graphml")

    with open(index_dir / "metadata.json", "w") as f:
        json.dump({
            "repo_id": repo_id,
            "repo_url": repo_url,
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

    from retrieval.bm25 import BM25Index
    bm25 = BM25Index.build(chunks)
    bm25.save(str(index_dir / "bm25.json"))
    print(f"[pipeline] BM25 index saved ({len(bm25.df)} terms, "
          f"{bm25.N} docs, avgdl={bm25.avgdl:.1f})")

    report("complete", 100)

    return {
        "chunk_count": len(chunks),
        "graph_nodes": graph.number_of_nodes(),
        "graph_edges": graph.number_of_edges(),
        "embedding_model": embedding_model,
        "embedding_dim": int(embeddings.shape[1]),
        "chunker_name": CHUNKER_NAME,
        "skipped_files": skipped_files,
    }