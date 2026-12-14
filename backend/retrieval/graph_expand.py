"""Graph-expanded retrieval.

After dense/BM25 retrieval returns top-k chunks, walk the AST call graph
one hop to add callers and callees. The extra chunks give the LLM more of
the call context; a small per-seed summary (callers/callees names) is also
returned so it can be surfaced in the prompt.

Graph node ids are `file_path::qualname`, the same string the chunker
writes as `chunk_id` (see backend/indexing/ids.py), so chunks join the
graph with no translation.
"""

from __future__ import annotations

import networkx as nx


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
            indices in the order they were discovered.
        graph_ctx: for every seed that has a matching graph node, a dict
            {"callers": [short_names], "callees": [short_names]}. Short name
            is the part after the last "::".
    """
    if not ranked or graph is None or graph.number_of_nodes() == 0:
        return [idx for idx, _ in ranked], {}

    id_to_idx: dict[str, int] = {}
    for i, c in enumerate(chunks):
        cid = c.get("chunk_id")
        if cid:
            id_to_idx[cid] = i

    seeds = [idx for idx, _ in ranked]
    seen = set(seeds)
    added: list[int] = []
    graph_ctx: dict[int, dict] = {}

    for idx in seeds:
        cid = chunks[idx].get("chunk_id")
        if not cid or cid not in graph:
            continue

        callees_ids = [
            n for n in graph.successors(cid)
            if "::" in n and not n.startswith("external::")
        ][:max_neighbors_per_seed]
        callers_ids = [
            n for n in graph.predecessors(cid)
            if "::" in n and not n.startswith("external::")
        ][:max_neighbors_per_seed]

        graph_ctx[idx] = {
            "callers": [n.rsplit("::", 1)[-1] for n in callers_ids],
            "callees": [n.rsplit("::", 1)[-1] for n in callees_ids],
        }

        for n in callees_ids + callers_ids:
            if len(added) >= max_total_added:
                break
            ni = id_to_idx.get(n)
            if ni is not None and ni not in seen:
                seen.add(ni)
                added.append(ni)
        if len(added) >= max_total_added:
            break

    return seeds + added, graph_ctx
