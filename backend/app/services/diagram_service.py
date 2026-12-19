"""
Diagrams inside LLM answers.

The LLM may add one diagram to an answer as a fenced ```diagram block that
contains a small JSON description (boxes, arrows, groups). The browser turns
that JSON into a picture with Graphviz (WebAssembly), so no diagram server,
Docker or internet connection is needed.

This module checks every diagram block before the answer is returned:
it fixes small mistakes, caps the size, and removes blocks that cannot be
used, so the frontend only ever receives clean diagram data.
"""

import json
import re
from typing import Any, Optional

ROLES = {"input", "main", "step", "storage", "decision", "error", "result"}
EDGE_STYLES = {"solid", "dashed"}
EDGE_KINDS = {"flow", "extends"}
MAX_NODES = 14
MAX_EDGES = 24
MAX_GROUPS = 3
MAX_LABEL = 40
MAX_SUB = 40
MAX_TITLE = 120

# ```diagram ... ``` (also accepts ```json diagram blocks the model sometimes writes)
_BLOCK = re.compile(r"```[ \t]*diagram[ \t]*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_ID = re.compile(r"[^A-Za-z0-9_]")

DIAGRAM_PROMPT = """You design ONE diagram that explains how a part of a Python codebase works.
You get a developer's question and numbered code snippets (file path + line range). Read the code carefully and model what it REALLY does.

Return ONLY a JSON object. If a diagram would not help (a yes/no fact, a single value, a definition, or the snippets are unrelated), return {"diagram": null}.
Otherwise return {"diagram": { ...spec... }} with this spec:
- "title": one plain sentence used as the caption, e.g. "How Flask handles a request, from the browser to the response".
- "direction": "TB" for flows and processes; "BT" or "LR" for class or module relationships.
- "nodes": 7 to 12 items {"id", "label", "sub", "role"}.
    label = the real function/class/file name or a 2-4 word step name, taken from the snippets.
    sub   = a short note (max 5 words) saying WHAT that step does or holds. Give most nodes a sub.
    role  = one of:
      input    where the flow starts (caller, user, browser, CLI, incoming request)
      main     the single central function/class of the question (use exactly once)
      step     a normal processing step or helper
      storage  files, folders, config, database, cache, registry, global state
      decision a yes/no check from an if / try-except / validation in the code (label ends with "?")
      error    exception handling or a failure path
      result   the final outcome(s) (returned value, response, saved file)
- "edges": {"from", "to", "label", "style", "kind"}. EVERY edge needs a short verb label (calls, returns, reads, writes, creates, raises, registers, yes, no ...).
    style "dashed" for indirect, optional, background or error paths; otherwise "solid".
    kind "extends" only for class inheritance; otherwise "flow".
    Edges from a decision must be labelled "yes" and "no".
- "groups": 1 to 3 dashed boxes {"label", "nodes"} that show which function, class or file the steps live in (label = that function/class/file name, e.g. "full_dispatch_request()" or "src/flask/app.py"). Each group has 2+ nodes; a node is in at most one group.

Quality rules - the diagram must explain, not just list:
1. Do NOT draw a plain straight chain of boxes. Show the structure the code has: the branches (decision with yes/no), the error path (error node), what is read or stored (storage node), and which function contains which steps (groups).
2. If the code has an if, try/except, validation or early return on the path, include it as a decision.
3. If the code reads or writes something (config, templates, files, DB, cache, registry), include it as storage with a dashed edge.
4. Use only names that appear in the snippets. Never invent functions. No citations or file line numbers inside labels.
5. Keep labels short; put details in "sub".

Example of a GOOD answer for "How does a request flow through Flask?":
{"diagram": {"title": "How Flask handles a request, from the browser to the response", "direction": "TB",
 "nodes": [
  {"id": "b", "label": "Browser", "sub": "HTTP request", "role": "input"},
  {"id": "w", "label": "Flask.wsgi_app", "role": "main"},
  {"id": "ctx", "label": "Push app & request context", "role": "step"},
  {"id": "hk", "label": "before_request hooks", "role": "step"},
  {"id": "v", "label": "View function", "sub": "matched by URL rule", "role": "step"},
  {"id": "rt", "label": "render_template()", "role": "step"},
  {"id": "tpl", "label": "templates/", "role": "storage"},
  {"id": "err", "label": "Error raised?", "role": "decision"},
  {"id": "he", "label": "handle_exception()", "sub": "error page", "role": "error"},
  {"id": "ok", "label": "Response sent", "sub": "contexts popped", "role": "result"}],
 "edges": [
  {"from": "b", "to": "w", "label": "calls"}, {"from": "w", "to": "ctx", "label": "pushes"},
  {"from": "ctx", "to": "hk", "label": "runs"}, {"from": "hk", "to": "v", "label": "dispatches"},
  {"from": "v", "to": "rt", "label": "calls"}, {"from": "tpl", "to": "rt", "label": "Jinja loader", "style": "dashed"},
  {"from": "rt", "to": "err", "label": "returns"}, {"from": "err", "to": "he", "label": "yes"},
  {"from": "err", "to": "ok", "label": "no"}, {"from": "he", "to": "ok", "label": "converted", "style": "dashed"}],
 "groups": [{"label": "full_dispatch_request()", "nodes": ["hk", "v", "rt", "tpl"]}]}}

Example of a GOOD class diagram for "How are the main classes connected?":
{"diagram": {"title": "Flask's main classes and how they are connected", "direction": "BT",
 "nodes": [
  {"id": "sc", "label": "Scaffold", "sub": "route() · before_request()", "role": "step"},
  {"id": "fl", "label": "Flask", "sub": "wsgi_app()", "role": "main"},
  {"id": "bp", "label": "Blueprint", "sub": "register(app)", "role": "step"},
  {"id": "ac", "label": "AppContext", "sub": "push() · pop()", "role": "input"},
  {"id": "cfg", "label": "Config", "sub": "settings dict", "role": "storage"}],
 "edges": [
  {"from": "fl", "to": "sc", "label": "extends", "kind": "extends"}, {"from": "bp", "to": "sc", "label": "extends", "kind": "extends"},
  {"from": "bp", "to": "fl", "label": "registered on", "style": "dashed"}, {"from": "fl", "to": "ac", "label": "creates", "style": "dashed"},
  {"from": "fl", "to": "cfg", "label": "reads"}],
 "groups": [{"label": "src/flask", "nodes": ["sc", "fl", "bp"]}]}}

These examples only show the FORMAT and level of detail. Build the diagram for the actual question from the actual snippets."""


def _text(v: Any, limit: int) -> str:
    s = " ".join(str(v or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def clean_spec(raw: str) -> Optional[dict]:
    """Parse and normalise one diagram block. Returns None if it is unusable."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
        return None

    nodes, ids = [], {}
    for n in data["nodes"][:MAX_NODES]:
        if not isinstance(n, dict):
            continue
        raw_id = str(n.get("id") or "").strip()
        label = _text(n.get("label"), MAX_LABEL)
        if not raw_id or not label or raw_id in ids:
            continue
        safe = "n_" + _ID.sub("_", raw_id)
        ids[raw_id] = safe
        role = n.get("role") if n.get("role") in ROLES else "step"
        node = {"id": safe, "label": label, "role": role}
        sub = _text(n.get("sub"), MAX_SUB)
        if sub:
            node["sub"] = sub
        nodes.append(node)
    if len(nodes) < 2:
        return None

    edges = []
    for e in data.get("edges") or []:
        if not isinstance(e, dict) or len(edges) >= MAX_EDGES:
            continue
        a, b = ids.get(str(e.get("from"))), ids.get(str(e.get("to")))
        if not a or not b:
            continue
        edge = {
            "from": a, "to": b,
            "style": e.get("style") if e.get("style") in EDGE_STYLES else "solid",
            "kind": e.get("kind") if e.get("kind") in EDGE_KINDS else "flow",
        }
        label = _text(e.get("label"), MAX_LABEL)
        if label:
            edge["label"] = label
        edges.append(edge)
    if not edges:
        return None

    groups, used = [], set()
    for g in data.get("groups") or []:
        if not isinstance(g, dict) or len(groups) >= MAX_GROUPS:
            continue
        members = [ids[m] for m in (g.get("nodes") or []) if m in ids and ids[m] not in used]
        if len(members) < 2:
            continue
        used.update(members)
        groups.append({"label": _text(g.get("label"), MAX_LABEL), "nodes": members})

    direction = data.get("direction") if data.get("direction") in {"TB", "LR", "BT"} else "TB"
    return {
        "title": _text(data.get("title"), MAX_TITLE),
        "direction": direction,
        "nodes": nodes,
        "edges": edges,
        "groups": groups,
    }


def strip_diagrams(answer: str) -> str:
    """Remove any diagram block (or a bare 'Diagram' heading) the answer model wrote itself."""
    answer = _BLOCK.sub("", answer)
    answer = re.sub(r"(?im)^\s*(#+\s*|\*\*)?diagram:?(\*\*)?\s*$", "", answer)
    return re.sub(r"\n{3,}", "\n\n", answer).strip()


# Some models cite with markers such as 【2】 or 【2†L21-L22】, where the number is the
# snippet number. Rebuild them as `path/file.py:START-END` from that snippet.
_MARKER_RUN = re.compile(r"([ \t]?)((?:【[^】]*】[ \t]*)+)")
_MARKER = re.compile(r"【\s*(\d*)\s*†?\s*([^】]*)】")
_WANTS_DIAGRAM = re.compile(
    r"\b(how|flow|flows|work|works|process|lifecycle|architecture|structure|connect\w*|relat\w*|"
    r"interact\w*|diagram|steps|pipeline|sequence|handle\w*|explain)\b",
    re.IGNORECASE,
)


def wants_diagram(question: str) -> bool:
    """True for questions that ask how something works or fits together."""
    return bool(_WANTS_DIAGRAM.search(question or ""))


def fix_citations(answer: str, chunks: Optional[list] = None) -> str:
    chunks = chunks or []

    def one(m: re.Match) -> Optional[str]:
        num, inner = m.group(1), (m.group(2) or "").strip()
        if num and 1 <= int(num) <= len(chunks):
            c = chunks[int(num) - 1]
            return f"{c['file']}:{c['start_line']}-{c['end_line']}"
        if re.search(r"\.py:\d", inner):
            return inner
        return None

    def run(m: re.Match) -> str:
        before, markers = m.group(1), m.group(2)
        line_start = m.string.rfind("\n", 0, m.start()) + 1
        in_code = m.string.count("`", line_start, m.start()) % 2 == 1
        cites = []
        for mm in _MARKER.finditer(markers):
            c = one(mm)
            if c and c not in cites:
                cites.append(c)
        after = " " if markers[-1] in " \t" else ""
        if not cites:
            return before or after
        if in_code:  # already inside backticks: plain text only
            return (before or " ") + ", ".join(cites) + after
        return (before or " ") + ", ".join(f"`{c}`" for c in cites) + after

    out = _MARKER_RUN.sub(run, answer)
    return re.sub(r"[ \t]+([.,;:)])", r"\1", out)


def insert_diagram(answer: str, spec: dict) -> str:
    """Put the diagram after the answer's first paragraph, where the explanation starts."""
    block = "```diagram\n" + json.dumps(spec, ensure_ascii=False) + "\n```"
    parts = answer.split("\n\n", 1)
    if len(parts) == 1:
        return f"{answer}\n\n{block}"
    return f"{parts[0]}\n\n{block}\n\n{parts[1]}"


def quality_problems(spec: dict) -> list[str]:
    """What makes a diagram too plain to be useful (empty list = good enough)."""
    roles = {n["role"] for n in spec["nodes"]}
    problems = []
    if len(spec["nodes"]) < 6:
        problems.append("it has fewer than 6 nodes")
    if not spec["groups"]:
        problems.append("it has no group showing which function/class/file the steps belong to")
    if not roles & {"decision", "storage", "error"}:
        problems.append("it has no decision, storage or error node, so it is just a straight chain")
    if sum(1 for n in spec["nodes"] if n.get("sub")) < len(spec["nodes"]) // 3:
        problems.append("most nodes have no 'sub' note explaining what they do")
    if sum(1 for e in spec["edges"] if e.get("label")) < len(spec["edges"]) * 0.7:
        problems.append("many edges have no verb label")
    return problems


def parse_diagram_reply(text: str) -> Optional[dict]:
    """Read the diagram model's JSON reply and return a cleaned spec, or None."""
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    if isinstance(data, dict) and "diagram" in data:
        data = data["diagram"]
    if not isinstance(data, dict):
        return None
    return clean_spec(json.dumps(data))


def clean_answer(answer: str) -> str:
    """Keep the first valid diagram block (normalised) and drop all others."""
    kept = False

    def repl(m: re.Match) -> str:
        nonlocal kept
        if kept:
            return ""
        spec = clean_spec(m.group(1).strip())
        if spec is None:
            return ""
        kept = True
        return "```diagram\n" + json.dumps(spec, ensure_ascii=False) + "\n```"

    cleaned = _BLOCK.sub(repl, answer)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()
