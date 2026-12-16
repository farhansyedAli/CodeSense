"""Graph-expanded retrieval.

After dense/BM25 retrieval returns top-k chunks, walk the AST call graph
one hop to add callers and callees. The extra chunks give the LLM more of
the call context; a small per-seed summary (callers/callees names) is also
returned so it can be surfaced in the prompt.

Chunks and graph nodes don't share ids on the current pipeline: the graph
builder produces `file::qualname` symbol nodes (one per function/class)
without line attributes, while `greedy_sibling_merge` chunks look like
`file::<merged>@L15-30` (one per group of adjacent symbols). The join
here is therefore **file + name appearance**: a symbol node belongs to a
chunk when the symbol's short name occurs as a `def NAME(` or
`class NAME` definition inside the chunk's code.
"""

from __future__ import annotations

import re
from collections import defaultdict

import networkx as nx


_DEF_RE = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)


def _short_name(qualname: str) -> str:
    return qualname.rsplit(".", 1)[-1]


def expand_with_graph(
    ranked: list[tuple[int, float]],
    chunks: list[dict],
    graph: nx.DiGraph,
    max_neighbors_per_seed: int = 4,
    max_total_added: int = 10,
) -> tuple[list[int], dict[int, dict]]:
    """Add 1-hop graph neighbors of the top-ranked chunks.

    Returns:
        expanded_indices: seed indices (unchanged order) followed by neighbor
            chunk indices in the order they were discovered.
        graph_ctx: for every seed whose chunk overlaps at least one symbol
            node, a dict {"callers": [short_names], "callees": [short_names]}.
            Short name is the part after the last "::".
    """
    if not ranked or graph is None or graph.number_of_nodes() == 0:
        return [idx for idx, _ in ranked], {}

    # Index: file_path -> [(node_id, short_name), ...] for symbol nodes
    nodes_by_file: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for n, attrs in graph.nodes(data=True):
        if "::" not in n or n.startswith("external::"):
            continue
        qn = attrs.get("qualname") or n.split("::", 1)[-1]
        nodes_by_file[attrs.get("file", "")].append((n, _short_name(qn)))

    # Index: file_path -> [(chunk_idx, defined_names_set), ...]
    chunks_by_file: dict[str, list[tuple[int, set[str]]]] = defaultdict(list)
    for i, c in enumerate(chunks):
        defs = set(_DEF_RE.findall(c.get("code", "")))
        chunks_by_file[c.get("file_path", "")].append((i, defs))

    def chunk_for_node(node_id: str) -> int | None:
        attrs = graph.nodes[node_id]
        file = attrs.get("file", "")
        qn = attrs.get("qualname") or node_id.split("::", 1)[-1]
        name = _short_name(qn)
        for i, defs in chunks_by_file.get(file, ()):
            if name in defs:
                return i
        return None

    seeds = [idx for idx, _ in ranked]
    seen = set(seeds)
    added: list[int] = []
    graph_ctx: dict[int, dict] = {}

    for idx in seeds:
        chunk = chunks[idx]
        file = chunk.get("file_path", "")
        defs = set(_DEF_RE.findall(chunk.get("code", "")))

        # Which symbols live inside this chunk?
        symbols = [nid for nid, name in nodes_by_file.get(file, ()) if name in defs]
        if not symbols:
            continue

        caller_names: list[str] = []
        callee_names: list[str] = []
        caller_nodes: list[str] = []
        callee_nodes: list[str] = []
        seen_callers: set[str] = set()
        seen_callees: set[str] = set()

        for sym in symbols:
            for nb in graph.successors(sym):
                if nb.startswith("external::") or "::" not in nb:
                    continue
                if nb in symbols or nb in seen_callees:
                    continue
                seen_callees.add(nb)
                callee_nodes.append(nb)
                callee_names.append(nb.rsplit("::", 1)[-1])
            for nb in graph.predecessors(sym):
                if nb.startswith("external::") or "::" not in nb:
                    continue
                if nb in symbols or nb in seen_callers:
                    continue
                seen_callers.add(nb)
                caller_nodes.append(nb)
                caller_names.append(nb.rsplit("::", 1)[-1])

        graph_ctx[idx] = {
            "callers": caller_names[:max_neighbors_per_seed],
            "callees": callee_names[:max_neighbors_per_seed],
        }

        for nb in callee_nodes[:max_neighbors_per_seed] + caller_nodes[:max_neighbors_per_seed]:
            if len(added) >= max_total_added:
                break
            ci = chunk_for_node(nb)
            if ci is not None and ci not in seen:
                seen.add(ci)
                added.append(ci)
        if len(added) >= max_total_added:
            break

    return seeds + added, graph_ctx
