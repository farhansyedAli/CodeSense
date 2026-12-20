# Sprint 1 — Complete File and Flow Guide

This is the definitive walkthrough of every file in Sprint 1, what it does, and how a user action flows through the codebase from a click in the browser to a database row.

---

## Part 1: File Inventory

### Backend — Application Layer

| File                                           | Purpose                                                                               |
| :--------------------------------------------- | :------------------------------------------------------------------------------------ |
| `backend/app/main.py`                        | FastAPI app factory. Wires CORS, lifespan, routers, and the static file mount.        |
| `backend/app/config.py`                      | Loads settings (DB URL, CORS origins, Groq key) from`.env`.                         |
| `backend/app/database.py`                    | Creates the async SQLAlchemy engine, session factory, and the`Base` class.          |
| `backend/app/models/repository.py`           | SQLAlchemy model — the`repositories` table.                                        |
| `backend/app/routers/health.py`              | `GET /health` — smoke test.                                                        |
| `backend/app/routers/repositories.py`        | `GET/POST /api/repositories`, `GET /api/repositories/{id}/status`.                |
| `backend/app/routers/query.py`               | `POST /api/query` — the semantic search endpoint.                                  |
| `backend/app/routers/file.py`                | `GET /api/file` — returns source lines for the citation preview.                   |
| `backend/app/routers/langgraph_test.py`      | `GET /langgraph-test` — Sprint 0 smoke test.                                       |
| `backend/app/services/repository_service.py` | Business logic — create records, run indexing in a background task, update progress. |

### Backend — Indexing Layer

| File                                  | Purpose                                                                                    |
| :------------------------------------ | :----------------------------------------------------------------------------------------- |
| `backend/indexing/pipeline.py`      | The core pipeline. Clones, parses, chunks, embeds, builds the graph, and persists to disk. |
| `backend/indexing/graph_example.py` | Sprint 0 LangGraph two-agent proof of concept (not part of the production flow).           |

### Frontend

| File                    | Purpose                                                                   |
| :---------------------- | :------------------------------------------------------------------------ |
| `frontend/index.html` | Page structure — sidebar, tabs, chat panel, source preview pane.         |
| `frontend/index.css`  | All styling — dark theme, three-column layout.                           |
| `frontend/script.js`  | All JavaScript — fetch calls, dynamic rendering, polling, tab switching. |

### Data (Generated at Runtime)

| Path                                        | Purpose                             |
| :------------------------------------------ | :---------------------------------- |
| `data/repos/{repo_id}/`                   | The cloned GitHub repository.       |
| `data/indexes/{repo_id}/chunks_full.json` | Every chunk with code + metadata.   |
| `data/indexes/{repo_id}/embeddings.npz`   | The vector matrix.                  |
| `data/indexes/{repo_id}/graph.graphml`    | NetworkX graph in GraphML format.   |
| `data/indexes/{repo_id}/metadata.json`    | Repo name, chunk count, model name. |

---

## Part 2: The Two Flows That Matter

Sprint 1 has exactly two user-initiated flows. Everything else is supporting infrastructure.

1. **Connect a repository** — user pastes a URL and clicks Connect
2. **Ask a question** — user types a query and presses Enter

Each flows through the same layers but in different directions.

---

## Flow 1: Connecting a Repository

### Step-by-step Trace

```
[Browser]                          [Backend]
   │                                    │
   │ 1. User pastes URL                 │
   │    Clicks "Connect / Re-index"     │
   │                                    │
   ├──── POST /api/repositories ───────►│
   │    { "url": "github.com/psf/..." } │
   │                                    │
   │                          ┌─────────┴─────────┐
   │                          │ repositories.py   │
   │                          │ connect_repository│
   │                          └─────────┬─────────┘
   │                                    │
   │                                    ▼
   │                          ┌────────────────────┐
   │                          │ repository_service │
   │                          │ .create_repository │
   │                          └─────────┬──────────┘
   │                                    │
   │                                    ▼
   │                          ┌────────────────────┐
   │                          │ database.py        │
   │                          │ INSERT INTO repos  │
   │                          └─────────┬──────────┘
   │                                    │
   │                          ┌─────────┴──────────┐
   │                          │ background.add_task│
   │                          │ (.run_indexing)    │
   │                          └─────────┬──────────┘
   │                                    │
   │◄──── 202 Accepted ─────────────────┤
   │    { "id": "42dd...", "status":"pending" }
```

**Notice:** The response returns **before indexing finishes.** Indexing runs in the background.

### The Background Task

Once the HTTP response is sent, the background task starts:

```
[Background Task]
   │
   │ repository_service.run_indexing(repo_id, url)
   │
   ├──► updates DB: status="indexing", stage="starting"
   │
   ├──► calls indexing.pipeline.index_repository(repo_id, url, on_progress)
   │    │
   │    ├── stage 1: clone_repository()         ──► data/repos/{repo_id}/
   │    ├── stage 2: chunk_repository()         ──► chunks in memory
   │    ├── stage 3: generate_embeddings()      ──► embeddings in memory
   │    ├── stage 4: build_dependency_graph()   ──► graph in memory
   │    └── stage 5: write files               ──► data/indexes/{repo_id}/
   │
   ├──► on_progress callback fires at each stage
   │    └──► _update_progress() ──► UPDATE repositories SET progress=N
   │
   └──► on success: UPDATE status="ready", progress=100
        on failure: UPDATE status="failed", error_message=...
```

### File → Function Map

| Step                 | File                               | Function Called                                 |
| :------------------- | :--------------------------------- | :---------------------------------------------- |
| HTTP entry           | `routers/repositories.py`        | `connect_repository(payload, background, db)` |
| Business logic       | `services/repository_service.py` | `create_repository(db, url)`                  |
| DB session           | `database.py`                    | `get_db()` (dependency)                       |
| Background schedule  | `routers/repositories.py`        | `background.add_task(svc.run_indexing, ...)`  |
| Background execution | `services/repository_service.py` | `run_indexing(repo_id, url)`                  |
| Clone                | `indexing/pipeline.py`           | `clone_repository(url, repo_id, pat)`         |
| Parse + chunk        | `indexing/pipeline.py`           | `chunk_repository(repo_path, on_progress)`    |
| Embed                | `indexing/pipeline.py`           | `generate_embeddings(chunks, on_progress)`    |
| Graph                | `indexing/pipeline.py`           | `build_dependency_graph(chunks)`              |
| Persist              | `indexing/pipeline.py`           | inline file writes in`index_repository`       |
| Progress update      | `services/repository_service.py` | `_update_progress(repo_id, stage, pct)`       |

---

## Flow 2: Polling Status (Frontend ↔ Backend)

The frontend polls every 2 seconds while indexing is in progress.

```
[Browser]                                   [Backend]
   │                                            │
   │ setInterval(startPolling, 2000)            │
   │                                            │
   ├──── GET /api/repositories/{id}/status ────►│
   │                                            │
   │                              ┌─────────────┴──────────────┐
   │                              │ repositories.py            │
   │                              │ get_status(repo_id, db)    │
   │                              └─────────────┬──────────────┘
   │                                            │
   │                                            ▼
   │                              ┌────────────────────────────┐
   │                              │ repository_service         │
   │                              │ .get_repository(db, id)    │
   │                              └─────────────┬──────────────┘
   │                                            │
   │                                            ▼
   │                              ┌────────────────────────────┐
   │                              │ database.py — SELECT       │
   │                              └─────────────┬──────────────┘
   │                                            │
   │◄──── 200 OK ───────────────────────────────┤
   │    { "status":"indexing", "stage":"...",   │
   │      "progress": 75 }                      │
   │                                            │
   │  if status in ("ready","failed"):          │
   │    clearInterval(pollTimer)                │
```

**File → Function Map**

| Step                         | File                               | Function Called                 |
| :--------------------------- | :--------------------------------- | :------------------------------ |
| Browser polling              | `frontend/script.js`             | `startPolling(repoId)`        |
| HTTP entry                   | `routers/repositories.py`        | `get_status(repo_id, db)`     |
| DB read                      | `services/repository_service.py` | `get_repository(db, repo_id)` |
| List all repos (for sidebar) | `routers/repositories.py`        | `list_repositories(db)`       |
| List all repos (service)     | `services/repository_service.py` | `list_repositories(db)`       |
| Render sidebar               | `frontend/script.js`             | `loadRepositories()`          |

---

## Flow 3: Asking a Question

This is the core Sprint 1 demonstration.

```
[Browser]                                  [Backend]
   │                                          │
   │ 1. User types question                   │
   │    Presses Enter                         │
   │                                          │
   ├──── POST /api/query ────────────────────►│
   │    { "repo_id": "42dd...",               │
   │      "question": "How are URL routes..." }│
   │                                          │
   │                            ┌─────────────┴──────────────┐
   │                            │ query.py                   │
   │                            │ query(payload, db)         │
   │                            └─────────────┬──────────────┘
   │                                          │
   │                                          ▼
   │                            ┌────────────────────────────┐
   │                            │ repository_service         │
   │                            │ .get_repository(db, id)    │
   │                            └─────────────┬──────────────┘
   │                                          │
   │                                          ▼
   │                            ┌────────────────────────────┐
   │                            │ query.py: _load_index()    │
   │                            │ - reads chunks_full.json   │
   │                            │ - reads embeddings.npz     │
   │                            │ - reads metadata.json      │
   │                            │ - loads MiniLM model       │
   │                            └─────────────┬──────────────┘
   │                                          │
   │                                          ▼
   │                            ┌────────────────────────────┐
   │                            │ query.py inline            │
   │                            │ 1. embed the question      │
   │                            │ 2. cosine_similarity(...)  │
   │                            │ 3. np.argsort → top-3      │
   │                            │ 4. build answer template   │
   │                            │ 5. build citations list    │
   │                            └─────────────┬──────────────┘
   │                                          │
   │◄──── 200 OK ─────────────────────────────┤
   │    { "answer": "...",                    │
   │      "citations": [ {file, lines}, ... ] }│
   │                                          │
   │  renderAiMessage(answer, citations)      │
```

### File → Function Map

| Step                 | File                               | Function Called                        |
| :------------------- | :--------------------------------- | :------------------------------------- |
| Send message         | `frontend/script.js`             | `sendMessage()`                      |
| HTTP entry           | `routers/query.py`               | `query(payload, db)`                 |
| Validate repo exists | `services/repository_service.py` | `get_repository(db, repo_id)`        |
| Load index files     | `routers/query.py`               | `_load_index(repo_id)`               |
| Embed question       | `sentence_transformers`          | `model.encode([question])`           |
| Score all chunks     | `sklearn.metrics.pairwise`       | `cosine_similarity(...)`             |
| Pick top-3           | `numpy`                          | `np.argsort(similarities)[::-1][:3]` |
| Render answer        | `frontend/script.js`             | `renderAiMessage(answer, citations)` |

---

## Flow 4: Clicking a Citation

When the user clicks a citation chip, the source preview loads.

```
[Browser]                                  [Backend]
   │                                          │
   │ 2. User clicks citation chip             │
   │                                          │
   ├──── GET /api/file?repo_id=...&           │
   │      path=src/flask/app.py&              │
   │      start=344&end=373 ─────────────────►│
   │                                          │
   │                            ┌─────────────┴──────────────┐
   │                            │ file.py                    │
   │                            │ get_file(repo_id, path,    │
   │                            │          start, end)       │
   │                            └─────────────┬──────────────┘
   │                                          │
   │                                          ▼
   │                            ┌────────────────────────────┐
   │                            │ Path.read_text()           │
   │                            │ slice lines[start-5:end+5] │
   │                            └─────────────┬──────────────┘
   │                                          │
   │◄──── 200 OK ─────────────────────────────┤
   │    { "lines": [ {"n":344,"text":"..."} ] }│
   │                                          │
   │  render preview in right panel           │
```

### File → Function Map

| Step           | File                   | Function Called                         |
| :------------- | :--------------------- | :-------------------------------------- |
| Click handler  | `frontend/script.js` | `showFile(path, line)`                |
| HTTP entry     | `routers/file.py`    | `get_file(repo_id, path, start, end)` |
| Read source    | `pathlib.Path`       | `.read_text()`                        |
| Render preview | `frontend/script.js` | inline (updates`#preview-code`)       |

---

## Part 3: Entry Points Summary

There are exactly **five entry points** into the backend. Everything else is a helper called by one of these.

| Entry Point                           | File                        | Function                                        |
| :------------------------------------ | :-------------------------- | :---------------------------------------------- |
| `GET /health`                       | `routers/health.py`       | `health_check()`                              |
| `GET /api/repositories`             | `routers/repositories.py` | `list_repositories(db)`                       |
| `POST /api/repositories`            | `routers/repositories.py` | `connect_repository(payload, background, db)` |
| `GET /api/repositories/{id}/status` | `routers/repositories.py` | `get_status(repo_id, db)`                     |
| `POST /api/query`                   | `routers/query.py`        | `query(payload, db)`                          |
| `GET /api/file`                     | `routers/file.py`         | `get_file(repo_id, path, start, end)`         |

---

## Part 4: The Full Call Graph

Here is every function call between files, in one place.

```
main.py
  └── create_app()
        ├── includes health.router
        ├── includes repositories.router
        ├── includes query.router
        ├── includes file.router
        └── mounts frontend/ as static

repositories.py
  ├── list_repositories()
  │     └── repository_service.list_repositories(db)
  │           └── database.get_db()
  │
  ├── connect_repository()
  │     ├── repository_service.create_repository(db, url)
  │     │     └── database.get_db()
  │     └── background.add_task(repository_service.run_indexing, id, url)
  │           └── (runs after response)
  │                 ├── repository_service.get_repository(db, id)
  │                 ├── indexing.pipeline.index_repository(...)
  │                 │     ├── clone_repository(url, id)
  │                 │     ├── chunk_repository(path, on_progress)
  │                 │     ├── generate_embeddings(chunks, on_progress)
  │                 │     ├── build_dependency_graph(chunks)
  │                 │     └── writes to data/indexes/{id}/
  │                 └── repository_service._update_progress(id, stage, pct)
  │
  └── get_status()
        └── repository_service.get_repository(db, id)

query.py
  └── query()
        ├── repository_service.get_repository(db, id)
        ├── _load_index(repo_id)
        │     ├── reads chunks_full.json
        │     ├── reads embeddings.npz
        │     └── reads metadata.json
        ├── model.encode([question])
        ├── cosine_similarity(query_vec, embeddings)
        └── np.argsort(...)

file.py
  └── get_file()
        └── Path.read_text()
```

---

## Part 5: What Sprint 1 Does Not Yet Do

For your evaluation, be clear about what is deliberately deferred:

| Not in Sprint 1               | When It Arrives |
| :---------------------------- | :-------------- |
| LLM-generated answers         | Sprint 4        |
| Citation-pairing check        | Sprint 4        |
| Controlled refusal            | Sprint 4        |
| Streaming responses           | Sprint 4        |
| User accounts and JWT         | Sprint 3        |
| Private repositories          | Sprint 3        |
| BM25 + RRF hybrid retrieval   | Sprint 2        |
| Code-specific embedding model | Sprint 2        |
| Impact analysis               | Sprint 5        |
| Architecture diagram          | Sprint 5        |
| Role-based onboarding         | Sprint 6        |
| Security scan                 | Sprint 7        |
| Repository deletion           | Sprint 7        |

When an evaluator asks *"does the system hallucinate?"* — the honest Sprint 1 answer is: *"The answer is generated from a template that names the top retrieved chunk. There is no LLM generation in Sprint 1, so there is no hallucination risk yet. Sprint 4 adds LLM generation and the citation-pairing check together, so the guarantee holds."*

---

## Part 6: One-Sentence Summary of Each File

| File                               | One-Sentence Summary                                             |
| :--------------------------------- | :--------------------------------------------------------------- |
| `main.py`                        | Builds the FastAPI app, registers routers, mounts the frontend.  |
| `config.py`                      | Reads`.env` into a typed `Settings` object.                  |
| `database.py`                    | Provides the async engine, session, and`Base` class.           |
| `models/repository.py`           | Defines the`repositories` table.                               |
| `routers/repositories.py`        | Handles repository connection, listing, and status.              |
| `routers/query.py`               | Handles the semantic search endpoint.                            |
| `routers/file.py`                | Serves source lines for the citation preview.                    |
| `routers/health.py`              | Health check.                                                    |
| `routers/langgraph_test.py`      | Sprint 0 LangGraph proof of concept.                             |
| `services/repository_service.py` | Business logic — the bridge between HTTP and the pipeline.      |
| `indexing/pipeline.py`           | The core pipeline — clone, parse, chunk, embed, graph, persist. |
| `frontend/index.html`            | Page structure.                                                  |
| `frontend/index.css`             | All styling.                                                     |
| `frontend/script.js`             | Fetch calls, rendering, polling, tab switching.                  |

---

# How Retrieval Actually Works — From Vector to Chunk

This is the most important question to understand about how CodeSense works. Let me walk through the entire mechanism from first principles.

---

## The Core Confusion

An embedding is just a list of 384 numbers. It contains no text, no file path, no function name. So how does the system go from "here is a vector that matches your query" to "here is the actual code at `src/flask/app.py` lines 344-373"?

The answer is: **the embedding and the chunk are stored together, and the system uses the vector only as a lookup key to find its paired chunk.**

---

## Step 1: What an Embedding Actually Is

When the pipeline calls:

```python
embeddings = model.encode([chunk["code"]])
```

the model returns a NumPy array like:

```python
array([ 0.021, -0.145,  0.087, ...,  0.032], dtype=float32)
# Length: 384
```

That array is the **embedding** of the chunk. It is a point in 384-dimensional space. Its position encodes the *meaning* of the code as the model has learned to represent it.

**Key insight:** The embedding does not contain the code. It is a fingerprint derived from the code. The code itself is stored separately.

---

## Step 2: How Chunks and Embeddings Are Paired

The pipeline stores two separate artifacts:

**Artifact 1 — `chunks_full.json`**

```json
[
  {
    "chunk_id": "src/flask/app.py::Flask.route",
    "file_path": "src/flask/app.py",
    "start_line": 1250,
    "end_line": 1280,
    "chunk_type": "func",
    "name": "route",
    "code": "def route(self, rule, **options):\n    ..."
  },
  {
    "chunk_id": "src/flask/app.py::Flask.add_url_rule",
    "file_path": "src/flask/app.py",
    "start_line": 1285,
    "end_line": 1320,
    "chunk_type": "func",
    "name": "add_url_rule",
    "code": "def add_url_rule(self, rule, endpoint=None, ...):\n    ..."
  },
  ...
]
```

**Artifact 2 — `embeddings.npz`**

A NumPy matrix with the same number of rows as the JSON array has entries:

```
Row 0:  [0.021, -0.145, ..., 0.032]   ← embedding of chunks_full[0]
Row 1:  [0.187, -0.098, ..., 0.045]   ← embedding of chunks_full[1]
Row 2:  [-0.032, 0.211, ..., 0.019]   ← embedding of chunks_full[2]
...
```

**The pairing is positional.** Row `i` in `embeddings.npz` is the embedding of `chunks_full.json[i]`. If you know the row index, you know the chunk.

This is the critical thing. The system does not need to store the chunk inside the vector. It stores them in parallel arrays, and uses the row index as the link.

---

## Step 3: When a Query Comes In

When you ask *"How are URL routes registered?"*, the pipeline does this:

**3.1 — Embed the question with the same model**

```python
query_vec = model.encode(["How are URL routes registered?"])
```

Result: a single vector, same 384-dimensional space as the chunks.

```
query_vec = [0.053, 0.112, ..., -0.018]
```

**3.2 — Compare the query vector to every chunk vector**

The pipeline calls:

```python
similarities = cosine_similarity(query_vec, embeddings)
```

`cosine_similarity` here does the following for every row in `embeddings`:

**Mathematically:**

```
similarity(q, c) = dot_product(q, c) / (||q|| * ||c||)
```

Where:

- `q` = query vector
- `c` = chunk vector
- `||q||` = the magnitude (length) of `q`
- `dot_product(q, c)` = the sum of element-wise products

**In plain words:** the cosine similarity measures the *angle* between the two vectors. A value of 1.0 means the vectors point in exactly the same direction — maximum similarity. A value of 0.0 means they are perpendicular — no relationship. A value of -1.0 means they point in opposite directions.

**What this produces:**

```
similarities = [0.21, 0.89, 0.34, 0.05, ...]
```

One similarity score per chunk. Same length as `chunks_full.json`.

**Row 1 has the highest score (0.89), so `chunks_full.json[1]` is the most relevant chunk.**

---

## Step 4: Mapping Back to the Chunk

Now the crucial step. The system has an array of numbers (the similarities). It needs to find the top 3.

```python
top_indices = np.argsort(similarities)[::-1][:3]
```

This says:

- Sort the indices of the similarities array by score, descending.
- Take the first 3.

Result: `[1, 17, 45]` — three row indices into the embeddings matrix.

**Now the mapping is trivial:**

```python
top_chunks = [chunks_full[i] for i in top_indices]
```

The `chunks_full[i]` returns the dictionary that corresponds to row `i`:

```python
{
    "chunk_id": "src/flask/app.py::Flask.add_url_rule",
    "file_path": "src/flask/app.py",
    "start_line": 1285,
    "end_line": 1320,
    "chunk_type": "func",
    "name": "add_url_rule",
    "code": "def add_url_rule(self, rule, endpoint=None, ...):\n    ..."
}
```

**The user now sees the file path, line range, function name, and code text — all from the chunk dictionary, not from the embedding.**

---

## Step 5: The Full Mental Model

Here is the whole pipeline in one diagram:

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        INDEXING (once per repository)                   │
│                                                                         │
│  chunks_full[0]  =  {code: "...", file: "a.py", lines: [10, 20], ...}   │
│  chunks_full[1]  =  {code: "...", file: "b.py", lines: [45, 78], ...}   │
│  chunks_full[2]  =  {code: "...", file: "c.py", lines: [1, 30], ...}    │
│         │                                                               │
│         │  each chunk is passed through the embedding model             │
│         ▼                                                               │
│  embeddings[0]  =  [0.021, -0.145, ...]   ← 384 numbers                 │
│  embeddings[1]  =  [0.187, -0.098, ...]                                 │
│  embeddings[2]  =  [-0.032, 0.211, ...]                                 │
│                                                                         │
│  Stored together.  Same length.  Same order.  Row i ↔ chunks_full[i]    │
└─────────────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────────────┐
│                        QUERY (once per question)                        │
│                                                                         │
│  question = "How are URL routes registered?"                            │
│         │                                                               │
│         │  same embedding model                                         │
│         ▼                                                               │
│  query_vec = [0.053, 0.112, ..., -0.018]   ← 384 numbers                │
│         │                                                               │
│         │  cosine_similarity(query_vec, embeddings)                     │
│         ▼                                                               │
│  similarities = [0.21, 0.89, 0.34, ...]                                 │
│         │                                                               │
│         │  argsort, take top-3                                          │
│         ▼                                                               │
│  top_indices = [1, 17, 45]                                              │
│         │                                                               │
│         │  lookup in chunks_full                                        │
│         ▼                                                               │
│  top_chunks = [chunks_full[1], chunks_full[17], chunks_full[45]]        │
│                                                                         │
│  →  Now we have the file path, line range, function name, code text.    │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## Step 6: Why This Works

The embedding model was trained so that semantically similar text lands close together in vector space. This is the magic — the model has learned to convert meaning into geometry.

Examples of what ends up close together:

- *"How are routes registered?"* ↔ `def route(self, rule, **options)`
- *"Where is the session class?"* ↔ `class Session:`
- *"How does authentication work?"* ↔ `def validate_password(...)`

None of these share many words. But the embedding model has learned that, conceptually, they are about the same thing. So their vectors point in similar directions.

**The cosine similarity is just a measurement of how similar the directions are.**

---

## Step 7: What the Model Actually Sees

When the pipeline embeds a chunk, it does not embed the whole file. It embeds only the chunk's `code` field.

```python
texts = [c["code"][:EMBED_CHAR_LIMIT] for c in chunks]
```

For a 384-dimensional MiniLM model, that text is:

1. Tokenized (split into subword tokens)
2. Passed through a transformer neural network
3. Pooled (averaged) into a single 384-number vector
4. L2-normalized (so its length is 1)

The normalization is important: it means the cosine similarity is just a dot product. The model can compare two vectors efficiently.

---

## Step 8: What the Vector Does Not Contain

This is worth emphasizing because it clarifies why the pairing matters:

| Contained in the vector        | NOT contained in the vector |
| :----------------------------- | :-------------------------- |
| Semantic meaning of the code   | File path                   |
| Relationship to other concepts | Line numbers                |
| Direction of "about-ness"      | Function name               |
| 384 floating-point numbers     | The actual code text        |
| (Nothing else)                 | The chunk ID                |

**The vector is a key. The chunk dictionary is the value. They are stored together and looked up by index.**

---

## Step 9: Why We Do Not Just Search the Text Directly

A fair question: if we have to store the code text anyway, why not just search for keywords?

Three reasons:

**Reason 1: Synonyms.** A user asks *"How does the app handle routing?"* — the code has `def route()`. Keyword search would fail unless you already know the exact words used.

**Reason 2: Conceptual matches.** A user asks *"Where is user authentication handled?"* — the code has `def validate_password()` and `class PasswordChangeView`. No shared words, but semantically related.

**Reason 3: Scale.** With 10,000 chunks, reading every chunk to score it would be slow. Comparing vectors is fast — one matrix operation covers all chunks.

**But keyword search is not useless.** It is actually excellent at *exact symbol matches*. If a user asks *"Where is `add_url_rule` defined?"*, keyword matching is more accurate than embeddings. This is why Sprint 2 adds BM25 (keyword search) on top of the embedding search, and fuses the two.

---

## Step 10: The Retrieval Pipeline After Sprint 2

Sprint 1 uses only cosine similarity. Sprint 2 will add two more retrieval signals and fuse them. Here is what the retrieval pipeline will look like after Sprint 2:

```
Query: "How are URL routes registered?"

    ┌──────────────┐    ┌──────────────┐    ┌──────────────┐
    │  Dense       │    │  Sparse      │    │  Structural  │
    │  Retrieval   │    │  Retrieval   │    │  Filter      │
    │              │    │              │    │              │
    │  embed +     │    │  BM25 over   │    │  if query    │
    │  cosine      │    │  identifiers │    │  names a fn, │
    │              │    │              │    │  boost its   │
    │              │    │              │    │  neighbors   │
    └──────┬───────┘    └──────┬───────┘    └──────┬───────┘
           │                   │                   │
           ▼                   ▼                   ▼
       ranked list A       ranked list B       ranked list C
           │                   │                   │
           └───────────────────┼───────────────────┘
                               │
                               ▼
                    ┌────────────────────┐
                    │ Reciprocal Rank    │
                    │ Fusion (RRF)       │
                    │                    │
                    │score = Σ 1/(rank+k)│
                    └─────────┬──────────┘
                              │
                              ▼
                    Fused top-K chunks
```

**Why this beats cosine alone:** Different retrieval methods fail on different queries. Dense embeddings fail on exact symbol names. BM25 fails on paraphrases. Combining them via rank fusion improves both. This is exactly what Sprint 2 measures.

---

## Step 11: What the Citation Points To

Once the top-3 chunks are chosen, the citation is built from the chunk's metadata — not from the embedding:

```python
citation = {
    "file": chunk["file_path"],           # "src/flask/app.py"
    "start_line": chunk["start_line"],     # 1285
    "end_line": chunk["end_line"],         # 1320
    "name": chunk["name"],                 # "add_url_rule"
    "score": float(similarity),            # 0.89
}
```

**The line numbers come from the chunk dictionary, which was populated during parsing by Tree-sitter.** Tree-sitter gives the exact byte offsets, and the chunker converts those to line numbers. The embedding plays no role in determining line numbers.

---

## Summary

| Question                           | Answer                                                                                                            |
| :--------------------------------- | :---------------------------------------------------------------------------------------------------------------- |
| What is an embedding?              | A 384-number vector that encodes the semantic meaning of a chunk.                                                 |
| Does the vector contain the code?  | No. The code is stored separately in`chunks_full.json`.                                                         |
| How are they linked?               | By position. Row`i` in the embedding matrix corresponds to `chunks_full[i]`.                                  |
| How does retrieval work?           | The query is embedded, cosine similarity is computed against every chunk vector, and the top-K indices are taken. |
| How do we get the actual chunk?    | We use the top-K indices to look up entries in`chunks_full`.                                                    |
| Where does the citation come from? | The chunk's metadata (file path, line range, name) that was stored during parsing.                                |
| Why not just search the text?      | Embeddings find semantic matches that keyword search misses, and they scale to thousands of chunks.               |
| What is Sprint 2 adding?           | BM25 keyword search plus Reciprocal Rank Fusion, to combine two complementary retrieval signals.                  |

---

# Complete End-to-End Flow: From URL Paste to Citation Click

This is the full story of what happens in Sprint 1, told at the level of data structures, function calls, and disk writes. Every step is explained.

---

## Overview

The complete user journey has **two distinct phases**:

1. **Connect Phase** — user pastes a URL, waits for indexing to finish
2. **Query Phase** — user asks a question, receives an answer, clicks a citation

The Connect Phase runs once per repository. The Query Phase runs many times.

---

## PHASE 1: CONNECT — From URL Paste to Indexed Repository

---

### Step 1: User Pastes URL and Clicks Connect

**In the browser:**

The user types `https://github.com/psf/requests` into the URL bar and clicks the Connect button.

The button's `onclick` handler is `connectRepository()` in `script.js`.

```javascript
async function connectRepository() {
    const input = document.querySelector(".url-input");
    const url = input.value.trim();
    // ...
    const res = await fetch(`/api/repositories`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
    });
    // ...
}
```

**What the browser sends over the wire:**

```
POST /api/repositories HTTP/1.1
Host: localhost:8000
Content-Type: application/json

{"url": "https://github.com/psf/requests"}
```

The request goes to port 8000 — the same origin the page was loaded from. No CORS. No intermediate server.

---

### Step 2: FastAPI Routes the Request

**In `main.py`**, the router is registered:

```python
app.include_router(repositories.router, prefix="/api")
```

So `POST /api/repositories` maps to the function `connect_repository` in `repositories.py`.

**In `routers/repositories.py`:**

```python
@router.post("/repositories", status_code=202)
async def connect_repository(
    payload: dict,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    url = payload.get("url", "").strip()
    if not url or "github.com" not in url:
        raise HTTPException(status_code=400, detail="A valid GitHub URL is required.")

    repo = await svc.create_repository(db, url)
    background.add_task(svc.run_indexing, repo.id, url)

    return {
        "id": repo.id,
        "name": repo.name,
        "status": repo.status,
        "message": "Indexing started.",
    }
```

**What this function does:**

1. Validates the URL string.
2. Calls `svc.create_repository(db, url)` to insert a new row.
3. Schedules `svc.run_indexing` as a background task.
4. Returns immediately with a 202 Accepted.

**Key insight:** The response returns **before indexing starts.** The `background.add_task` schedules the work to run *after* the HTTP response is sent. This is what makes the connect step feel instant to the user.

---

### Step 3: A Row Is Inserted into PostgreSQL

**In `services/repository_service.py`:**

```python
async def create_repository(db: AsyncSession, url: str) -> Repository:
    repo_id = str(uuid.uuid4())
    repo = Repository(
        id=repo_id,
        url=url,
        name=_repo_name_from_url(url),
        status="pending",
        progress=0,
    )
    db.add(repo)
    await db.commit()
    await db.refresh(repo)
    return repo
```

**What happens behind the scenes:**

- `uuid.uuid4()` generates a random UUID like `42dd7fd7-aecd-495a-aa6d-780217aca7df`.
- A new `Repository` object is created in memory.
- `db.add(repo)` stages it for insertion.
- `await db.commit()` sends the INSERT to PostgreSQL.

**SQL sent to PostgreSQL:**

```sql
INSERT INTO repositories (id, url, name, status, progress, created_at)
VALUES ('42dd7fd7-...', 'https://github.com/psf/requests', 'psf/requests',
        'pending', 0, NOW())
RETURNING id, url, name, status, progress, created_at, ...;
```

The row now exists in the `repositories` table. `status` is `"pending"` — the pipeline has not started yet.

**The HTTP response is sent:**

```json
{
  "id": "42dd7fd7-aecd-495a-aa6d-780217aca7df",
  "name": "psf/requests",
  "status": "pending",
  "message": "Indexing started."
}
```

The browser receives this and immediately starts polling.

---

### Step 4: Background Task Begins

After the response is sent, FastAPI's background task runs `svc.run_indexing(repo_id, url)`.

**In `services/repository_service.py`:**

```python
async def run_indexing(repo_id: str, url: str) -> None:
    async with async_session() as db:
        repo = await get_repository(db, repo_id)
        repo.status = "indexing"
        repo.stage = "starting"
        repo.progress = 1
        await db.commit()

    # bridge progress callback to DB updates
    def on_progress(stage: str, percent: int):
        # updates progress column asynchronously
        ...

    try:
        summary = await asyncio.to_thread(
            index_repository, repo_id, url, on_progress
        )
        async with async_session() as db:
            repo = await get_repository(db, repo_id)
            repo.status = "ready"
            repo.stage = "complete"
            repo.progress = 100
            repo.chunk_count = summary["chunk_count"]
            repo.indexed_at = datetime.utcnow()
            await db.commit()
    except Exception as e:
        # on failure, update status to "failed"
        ...
```

**Behind the scenes:**

- Opens a new DB session (the request session was already closed).
- Updates status to `"indexing"` with `stage = "starting"`.
- Calls `index_repository` — the pipeline function.
- Wraps the synchronous pipeline in `asyncio.to_thread` so it does not block the event loop.

**SQL sent:**

```sql
UPDATE repositories
SET status = 'indexing', stage = 'starting', progress = 1
WHERE id = '42dd7fd7-...';
```

---

### Step 5: The Pipeline Runs Six Stages

**In `indexing/pipeline.py`**, `index_repository(repo_id, repo_url, on_progress)` executes:

---

#### Stage 5.1 — Clone

```python
def clone_repository(repo_url: str, repo_id: str, pat: str | None = None) -> Path:
    target = REPOS_DIR / repo_id
    if target.exists():
        shutil.rmtree(target)

    url = repo_url
    if pat and "github.com" in repo_url:
        url = repo_url.replace("https://", f"https://{pat}@")

    result = subprocess.run(
        ["git", "clone", "--depth=1", url, str(target)],
        capture_output=True, text=True, timeout=300,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git clone failed: {result.stderr}")
    return target
```

**Behind the scenes:**

- A folder named after the repo_id is created at `data/repos/42dd7fd7-.../`.
- `git clone --depth=1` downloads only the latest commit (shallow clone) — much faster than a full history clone.
- The result is a folder with the full repo checked out on disk.

**Progress is updated:**

```python
on_progress("cloning", 5)
# → UPDATE repositories SET stage='cloning', progress=5 WHERE id='...'
on_progress("cloning", 10)
```

---

#### Stage 5.2 — Parse and Chunk

```python
def chunk_repository(repo_path: Path, on_progress=None):
    parser, language = _get_parser()   # Tree-sitter
    all_chunks = []

    py_files = [f for f in repo_path.rglob("*.py")
                if not any(skip in str(f) for skip in
                           ("site-packages", "venv", ".venv", "node_modules"))]

    for i, file_path in enumerate(py_files):
        try:
            nodes, code = parse_python_file(parser, language, str(file_path))
            rel_path = str(file_path.relative_to(repo_path)).replace("\\", "/")

            # Module overview chunk
            lines = code.split("\n")
            all_chunks.append({
                "chunk_id": f"{rel_path}::overview",
                "file_path": rel_path,
                "start_line": 1,
                "end_line": min(len(lines), 120),
                "chunk_type": "module",
                "name": Path(rel_path).stem,
                "code": "\n".join(lines[:120]),
            })

            # Function and class chunks
            for node in nodes:
                all_chunks.append({
                    "chunk_id": f"{rel_path}::{node['name']}",
                    "file_path": rel_path,
                    "start_line": node["start_line"],
                    "end_line": node["end_line"],
                    "chunk_type": node["type"],
                    "name": node["name"],
                    "code": node["source"],
                })
        except Exception as e:
            print(f"[pipeline] Skipping {file_path}: {e}")

        if on_progress:
            pct = int(10 + (i + 1) / len(py_files) * 20)
            on_progress("parsing", pct)

    return all_chunks
```

**What Tree-sitter does here:**

For each `.py` file, `parse_python_file` returns a list of nodes. Each node is:

```python
{
    "type": "func" or "class",
    "name": "route",
    "file_path": "src/flask/app.py",
    "start_line": 1250,
    "end_line": 1280,
    "source": "def route(self, rule, **options):\n    ..."
}
```

**The critical thing:** Tree-sitter provides `start_line` and `end_line` from its own node position tracking. It works at the byte level. The chunker converts byte offsets to line numbers.

**What `chunks` looks like in memory:**

```python
[
  {"chunk_id": "src/flask/app.py::overview", "chunk_type": "module", ...},
  {"chunk_id": "src/flask/app.py::Flask", "chunk_type": "class", ...},
  {"chunk_id": "src/flask/app.py::Flask.route", "chunk_type": "func", ...},
  {"chunk_id": "src/flask/app.py::Flask.add_url_rule", "chunk_type": "func", ...},
  ...
]
```

For `psf/requests` (~10k LOC), this produces roughly 500-800 chunks.

---

#### Stage 5.3 — Embed

```python
def generate_embeddings(chunks, on_progress=None):
    model = SentenceTransformer("all-MiniLM-L6-v2")
    texts = [c["code"][:2048] for c in chunks]

    on_progress("embedding", 40)

    embeddings = model.encode(texts, show_progress_bar=True, batch_size=32)
    embeddings = np.asarray(embeddings, dtype=np.float32)

    on_progress("embedding", 75)
    return embeddings, model, "all-MiniLM-L6-v2"
```

**Behind the scenes:**

- Each chunk's `code` text is truncated to 2048 characters.
- The model tokenizes, runs inference, and pools the outputs into a 384-dim vector.
- `embeddings` is a NumPy matrix of shape `(N, 384)`, where `N` is the number of chunks.

**For 800 chunks:**
```
embeddings.shape = (800, 384)
```

**The positional pairing is established here:** `embeddings[i]` is the embedding of `chunks[i]`.

---

#### Stage 5.4 — Graph

```python
def build_dependency_graph(chunks):
    graph = nx.DiGraph()
    name_to_ids = {}

    for chunk in chunks:
        if chunk["chunk_type"] in ("func", "class"):
            node_id = f"{chunk['file_path']}::{chunk['name']}"
            graph.add_node(node_id, ...)
            name_to_ids.setdefault(chunk["name"], []).append(node_id)

    for chunk in chunks:
        if chunk["chunk_type"] not in ("func", "class"):
            continue
        source_id = f"{chunk['file_path']}::{chunk['name']}"
        tokens = set(ident_re.findall(chunk["code"]))
        for name, targets in name_to_ids.items():
            if name == chunk["name"] or len(name) < 3:
                continue
            if name not in tokens:
                continue
            for target_id in targets:
                if source_id != target_id:
                    graph.add_edge(source_id, target_id)

    return graph
```

**Behind the scenes:**

- Every function/class chunk becomes a graph node.
- For each node, the code is tokenized and matched against other node names.
- If `def process_data` contains the identifier `Database` and `Database` is a class in another file, an edge is added.

**The graph is an approximation, not a real call graph.** It is identifier-based. This is documented as a known limitation and will be upgraded in Sprint 5.

**Result:**
```
graph.nodes = {
    "src/flask/app.py::Flask",
    "src/flask/app.py::Flask.route",
    "src/flask/app.py::Flask.add_url_rule",
    ...
}

graph.edges = [
    ("src/flask/app.py::Flask.route", "src/flask/app.py::Flask.add_url_rule"),
    ...
]
```

---

#### Stage 5.5 — Persist

```python
index_dir = INDEXES_DIR / repo_id
index_dir.mkdir(parents=True, exist_ok=True)

with open(index_dir / "chunks.json", "w") as f:
    json.dump(chunks_metadata, f)   # metadata only
with open(index_dir / "chunks_full.json", "w") as f:
    json.dump(chunks, f)            # metadata + code
np.savez_compressed(index_dir / "embeddings.npz", embeddings=embeddings)
nx.write_graphml(graph, index_dir / "graph.graphml")
with open(index_dir / "metadata.json", "w") as f:
    json.dump({...}, f)
```

**Five files are written to disk:**

| File | Contents | Approx size (800 chunks) |
| :--- | :--- | :--- |
| `chunks.json` | Metadata only (no code) | ~200 KB |
| `chunks_full.json` | Metadata + code | ~2 MB |
| `embeddings.npz` | Compressed NumPy matrix | ~2.5 MB |
| `graph.graphml` | XML graph | ~300 KB |
| `metadata.json` | Summary (name, count, model) | ~500 bytes |

**The disk layout for a repository is:**

```
data/indexes/42dd7fd7-aecd-495a-aa6d-780217aca7df/
├── chunks.json
├── chunks_full.json
├── embeddings.npz
├── graph.graphml
└── metadata.json
```

And the cloned repo is at:

```
data/repos/42dd7fd7-aecd-495a-aa6d-780217aca7df/
├── requests/
├── setup.py
└── ...
```

---

#### Stage 5.6 — Complete

```python
on_progress("complete", 100)
```

**SQL sent:**

```sql
UPDATE repositories
SET status = 'ready', stage = 'complete', progress = 100,
    chunk_count = 800, indexed_at = NOW()
WHERE id = '42dd7fd7-...';
```

The background task ends. The row in PostgreSQL now reflects a fully indexed repository.

---

### Step 6: Frontend Polling Detects Completion

While indexing ran, the frontend was polling `GET /api/repositories/{id}/status` every 2 seconds.

**In `script.js`:**

```javascript
function startPolling(repoId) {
    pollTimer = setInterval(async () => {
        const res = await fetch(`/api/repositories/${repoId}/status`);
        const data = await res.json();
        loadRepositories();
        if (data.status === "ready" || data.status === "failed") {
            clearInterval(pollTimer);
        }
    }, 2000);
}
```

When the status flips to `"ready"`, polling stops, the sidebar card updates to show `✓ Indexed · 800 chunks`, and the user can now ask questions.

---

## PHASE 2: QUERY — From Question to Cited Chunk

---

### Step 7: User Asks a Question

The user types *"How are URL routes registered?"* into the chat box and presses Enter.

**In `script.js`:**

```javascript
async function sendMessage() {
    const text = input.value.trim();
    // ...
    const res = await fetch(`/api/query`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ repo_id: currentRepoId, question: text }),
    });
    const data = await res.json();
    renderAiMessage(data.answer, data.citations);
}
```

**What the browser sends:**

```
POST /api/query HTTP/1.1
Host: localhost:8000
Content-Type: application/json

{
  "repo_id": "42dd7fd7-aecd-495a-aa6d-780217aca7df",
  "question": "How are URL routes registered?"
}
```

---

### Step 8: FastAPI Routes to the Query Endpoint

**In `main.py`:**

```python
app.include_router(query.router, prefix="/api")
```

So `POST /api/query` maps to the function `query` in `routers/query.py`.

**In `routers/query.py`:**

```python
@router.post("/query")
async def query(payload: dict, db: AsyncSession = Depends(get_db)):
    repo_id = payload.get("repo_id")
    question = payload.get("question", "").strip()

    if not repo_id or not question:
        raise HTTPException(status_code=400, detail="Both repo_id and question are required.")

    repo = await svc.get_repository(db, repo_id)
    if not repo or repo.status != "ready":
        raise HTTPException(status_code=409, detail="Repository is not ready to be queried.")

    chunks, embeddings, model, _metadata = _load_index(repo_id)

    query_vec = model.encode([question], show_progress_bar=False)
    similarities = cosine_similarity(query_vec, embeddings)[0]
    top_indices = np.argsort(similarities)[::-1][:3]

    results = []
    for idx in top_indices:
        chunk = chunks[idx]
        results.append({
            "score": float(similarities[idx]),
            "file": chunk["file_path"],
            "start_line": chunk["start_line"],
            "end_line": chunk["end_line"],
            "name": chunk["name"],
            "chunk_type": chunk["chunk_type"],
            "code_preview": chunk["code"][:400],
        })

    top = results[0]
    answer = (
        f"The most relevant code is in {top['file']} "
        f"(lines {top['start_line']}-{top['end_line']}), "
        f"in the {top['chunk_type']} `{top['name']}`."
    )

    return {
        "question": question,
        "answer": answer,
        "citations": [...],
        "top_results": results,
    }
```

---

### Step 9: The Index Is Loaded from Disk

```python
def _load_index(repo_id: str):
    index_dir = INDEXES_DIR / repo_id
    if not index_dir.exists():
        raise HTTPException(status_code=404, detail="Repository has not been indexed yet.")

    with open(index_dir / "chunks_full.json") as f:
        chunks = json.load(f)
    with open(index_dir / "metadata.json") as f:
        metadata = json.load(f)

    embeddings = np.load(index_dir / "embeddings.npz")["embeddings"]
    model_name = metadata["embedding_model"]

    if model_name not in _model_cache:
        _model_cache[model_name] = SentenceTransformer(model_name)
    model = _model_cache[model_name]

    return chunks, embeddings, model, metadata
```

**Behind the scenes:**

- Reads `chunks_full.json` — a list of ~800 dictionaries, each with code and metadata.
- Reads `metadata.json` — the model name and chunk count.
- Loads `embeddings.npz` — the (800, 384) NumPy matrix.
- Loads the SentenceTransformer model if not already cached.

**The cache is important.** Loading MiniLM takes 3-5 seconds. It happens once, and every subsequent query reuses the model.

**After loading, the in-memory state is:**

```
chunks      → list of 800 dicts
embeddings  → NumPy array of shape (800, 384)
model       → SentenceTransformer instance
```

The pairing is by index. `chunks[i]` ↔ `embeddings[i]`.

---

### Step 10: Query Embedding

```python
query_vec = model.encode([question], show_progress_bar=False)
```

**Behind the scenes:**

- The question *"How are URL routes registered?"* is tokenized.
- It passes through the same MiniLM model.
- The model outputs a single 384-dim vector.

```
query_vec.shape = (1, 384)
```

The vector lives in the same semantic space as the chunk embeddings because the same model produced both.

---

### Step 11: Cosine Similarity Comparison

```python
similarities = cosine_similarity(query_vec, embeddings)[0]
```

**Behind the scenes:**

`cosine_similarity` from `sklearn.metrics.pairwise` does this:

For each row `embeddings[i]`:
```
similarity[i] = dot(query_vec, embeddings[i]) / (||query_vec|| * ||embeddings[i]||)
```

**Because MiniLM L2-normalizes its output**, the magnitudes are 1. So the division becomes 1 and the similarity reduces to just the dot product. This is efficient — one matrix multiplication covers all 800 chunks.

**The result:**

```
similarities = [0.21, 0.89, 0.34, 0.05, ..., 0.67, ...]
# length = 800, one value per chunk
```

---

### Step 12: Top-K Selection

```python
top_indices = np.argsort(similarities)[::-1][:3]
```

**Behind the scenes:**

1. `np.argsort(similarities)` returns the indices that would sort the array ascending. Example: `[2, 5, 0, 17, 3, ...]`.
2. `[::-1]` reverses it — descending order.
3. `[:3]` takes the first 3 — the top 3 indices.

**Result:**

```
top_indices = [342, 155, 21]
```

These are **positions in the `chunks` list** — nothing more. Row 342 of the embeddings matrix scored highest. So `chunks[342]` is the best match.

---

### Step 13: Mapping Back to Chunks

```python
results = []
for idx in top_indices:
    chunk = chunks[idx]
    results.append({
        "score": float(similarities[idx]),
        "file": chunk["file_path"],
        "start_line": chunk["start_line"],
        "end_line": chunk["end_line"],
        "name": chunk["name"],
        "chunk_type": chunk["chunk_type"],
        "code_preview": chunk["code"][:400],
    })
```

**Behind the scenes:**

This is where the retrieval becomes concrete. The embedding's role ends here. Everything the user will see comes from `chunks[idx]`:

- `chunks[342]["file_path"]` → `"src/flask/sansio/scaffold.py"`
- `chunks[342]["start_line"]` → `344`
- `chunks[342]["end_line"]` → `373`
- `chunks[342]["name"]` → `"route"`
- `chunks[342]["chunk_type"]` → `"func"`

The path and line numbers were captured by Tree-sitter during parsing. They have been sitting in `chunks_full.json` since indexing. The retrieval step just retrieves them by index.

---

### Step 14: Answer Generation

```python
top = results[0]
answer = (
    f"The most relevant code is in {top['file']} "
    f"(lines {top['start_line']}-{top['end_line']}), "
    f"in the {top['chunk_type']} `{top['name']}`."
)
```

**Result:**

```
"The most relevant code is in src/flask/sansio/scaffold.py (lines 344-373), in the func `route`."
```

**Note:** The answer text is a **template string**, not an LLM completion. The system is not "generating" prose; it is filling placeholders with values from the retrieved chunk. This is intentional in Sprint 1 and will be replaced in Sprint 4.

---

### Step 15: Response Back to the Browser

The endpoint returns:

```json
{
  "question": "How are URL routes registered?",
  "answer": "The most relevant code is in src/flask/sansio/scaffold.py (lines 344-373), in the func `route`.",
  "citations": [
    {
      "file": "src/flask/sansio/scaffold.py",
      "start_line": 344,
      "end_line": 373,
      "name": "route",
      "score": 0.89
    },
    { "file": "...", "start_line": ..., "end_line": ... },
    { "file": "...", "start_line": ..., "end_line": ... }
  ],
  "top_results": [...]
}
```

**In `script.js`:**

```javascript
function renderAiMessage(answerText, citations) {
    const citationHtml = citations.map(c =>
        `<a class="cite" onclick="showFile('${c.file}', ${c.start_line})">
           📄 ${c.file.split('/').pop()}:${c.start_line}-${c.end_line}
         </a>`
    ).join(" ");

    const aiMsg = document.createElement("div");
    aiMsg.className = "msg";
    aiMsg.innerHTML = `
        <div class="msg-avatar ai">CS</div>
        <div class="msg-body">
            <div class="msg-role">CodeSense · ${citations.length} sources</div>
            <div class="msg-text">
                <p>${escHtml(answerText)}</p>
                <p>${citationHtml}</p>
            </div>
        </div>`;
    messages.insertBefore(aiMsg, typingMsg);
    messages.scrollTop = messages.scrollHeight;
}
```

**Behind the scenes:**

- The answer text is inserted as a `<p>`.
- Each citation becomes an `<a class="cite">` with an `onclick` handler.
- The `onclick` captures the file path and line number — these are baked into the HTML.

The user now sees the answer with three clickable citation chips.

---

## PHASE 3: CITATION CLICK — From Chip to Source Preview

---

### Step 16: User Clicks a Citation

The user clicks the chip for `scaffold.py:344-373`.

The browser fires the `onclick` handler:

```javascript
showFile('src/flask/sansio/scaffold.py', 344)
```

---

### Step 17: Frontend Requests the File

**In `script.js`:**

```javascript
async function showFile(path, line) {
    if (!currentRepoId) return;

    const res = await fetch(
        `/api/file?repo_id=${currentRepoId}&path=${encodeURIComponent(path)}&start=${line}&end=${line + 30}`
    );
    if (!res.ok) return;

    const data = await res.json();
    document.getElementById("right-title").textContent = "Source · " + path.split("/").pop();
    document.getElementById("preview-path").textContent = path;

    const codeHtml = data.lines.map(l =>
        `<span class="line ${l.n >= line && l.n <= line + 20 ? 'highlight' : ''}">
           <span class="line-num">${l.n}</span>${escHtml(l.text)}
         </span>`
    ).join("");

    document.getElementById("preview-code").innerHTML = codeHtml;
    document.getElementById("right-panel").style.display = "flex";
}
```

**What the browser sends:**

```
GET /api/file?repo_id=42dd7fd7-...&path=src%2Fflask%2Fsansio%2Fscaffold.py&start=344&end=374
```

---

### Step 18: FastAPI Routes to the File Endpoint

**In `routers/file.py`:**

```python
@router.get("/file")
async def get_file(repo_id: str, path: str, start: int = 1, end: int = 80):
    repo_root = REPOS_DIR / repo_id
    if not repo_root.exists():
        raise HTTPException(status_code=404, detail="Repository not found.")

    file_path = repo_root / path
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found.")

    lines = file_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    window = lines[max(0, start - 5):min(len(lines), end + 5)]

    return {
        "path": path,
        "start": start,
        "end": end,
        "lines": [
            {"n": start + i, "text": line}
            for i, line in enumerate(window)
        ],
    }
```

**Behind the scenes:**

- Resolves `data/repos/42dd7fd7-.../src/flask/sansio/scaffold.py`.
- Reads the entire file into memory (a few hundred KB at most).
- Slices lines 339 to 379 (5 lines before, 5 lines after the requested range).
- Returns the slice as JSON.

**The file is read from the cloned repo, not from any index.** This means the displayed code is exactly what `git clone` produced. If the repository is updated later, the file shown will reflect the new version — but the citations still point to the line numbers stored at indexing time, which will be stale. This is a known limitation.

---

### Step 19: Rendering the Preview

**Response:**

```json
{
  "path": "src/flask/sansio/scaffold.py",
  "start": 344,
  "end": 374,
  "lines": [
    { "n": 339, "text": "" },
    { "n": 340, "text": "    def add_url_rule(self, rule, endpoint=None, ...):" },
    { "n": 341, "text": "        ..." },
    ...
    { "n": 344, "text": "    def route(self, rule, **options):" },
    { "n": 345, "text": "        \"\"\"Decorate a view function to register it...\"\"\"" },
    ...
    { "n": 373, "text": "        return decorator" }
  ]
}
```

**In `script.js`:**

The render loop builds `<span class="line">` for each line. Lines inside the target range get the `highlight` class:

```javascript
`<span class="line ${l.n >= line && l.n <= line + 20 ? 'highlight' : ''}">`
```

**In `index.css`:**

```css
.line.highlight {
    background: rgba(79,142,247,0.08);
    margin: 0 -12px;
    padding: 0 12px;
    border-left: 2px solid var(--accent);
}
```

The right-hand panel opens, showing the source file with the cited lines highlighted. The user can now verify the answer.

---

## The Complete Story in One Paragraph

The user pastes a URL. The browser POSTs to `/api/repositories`. The backend inserts a row in PostgreSQL with status `"pending"`, schedules a background task, and returns immediately. The background task runs the pipeline: it clones the repo to `data/repos/{repo_id}/`, parses every `.py` file with Tree-sitter to extract functions and classes with their exact line ranges, chunks them into a list of dictionaries, embeds each chunk's code into a 384-dim vector using MiniLM, builds an identifier-based call graph, and writes five files to `data/indexes/{repo_id}/`. The status column updates to `"ready"` and the frontend's polling notices. The user then asks a question. The browser POSTs to `/api/query`. The backend loads `chunks_full.json`, `embeddings.npz`, and the model from disk, embeds the question into a 384-dim vector, computes cosine similarity against all ~800 chunk vectors, sorts the scores, and takes the top 3 indices. Using those indices, it retrieves the corresponding chunk dictionaries — which contain the file paths and line numbers captured during parsing — and builds a template answer plus a list of citations. The browser renders the answer and three clickable chips. When the user clicks a chip, the browser GETs `/api/file`, the backend reads the actual file from `data/repos/{repo_id}/` and returns the requested line range, and the frontend renders it with the cited lines highlighted in the right panel.

**The embedding never contains code, file paths, or line numbers. It is a ranking key. The chunk dictionary is the answer.**

---

# LLM Response Generation — The Full Flow

## The Core Principle

Before answering any part of this question, understand one design rule that governs everything:

**In CodeSense, the LLM never answers from its own knowledge. Ever.**

This is not a preference. It is the architectural commitment that makes the citation-pairing guarantee possible. If the LLM were allowed to answer "on its own," it could hallucinate, and the entire product's differentiator would collapse.

The LLM in CodeSense is a **natural-language summarizer of retrieved evidence**, not a knowledge source. It receives retrieved code, graph data, and metadata, and it produces prose. It never invents facts.

This is exactly what your D1 Story 3.2 says:

> *"Every claim in the response must be paired with a citation token referencing a file and line range that was actually present in the retrieved context passed to the LLM. Claims without such structural pairing are dropped."*

If the LLM has nothing to cite, the system does not let it answer. It refuses.

---

## The Complete Flow, From Question to Answer

Here is the full sequence, executed every time a user submits a question.

```
┌──────────────────────────────────────────────────────────────────────────┐
│  1. USER QUERY                                                           │
│     "How are URL routes registered?"                                     │
└──────────────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  2. COORDINATOR — Intent Classification                                  │
│     Classifies: semantic | impact | security | onboarding | architecture │
│     Decides which agents to invoke.                                      │
└──────────────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  3. RETRIEVAL — One or more retrievers run                               │
│                                                                          │
│     • Dense retrieval (embeddings)     → top-20 chunks                   │
│     • Sparse retrieval (BM25)          → top-20 chunks                   │
│     • Graph traversal (if applicable)  → callers, callees, nodes         │
│     • Fusion (RRF)                     → ranked top-K                    │
└──────────────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  4. CONTEXT ASSEMBLY                                                     │
│     Build the prompt payload:                                            │
│     • Original question                                                  │
│     • Retrieved code chunks (each tagged with file:line-range)           │
│     • Graph results (if any)                                             │
│     • Module summaries (if any)                                          │
│     • System instructions                                                │
└──────────────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  5. LLM GENERATION                                                       │
│     Prompt sent to the LLM.                                              │
│     LLM produces answer with inline citations like [file.py:344-373].    │
└──────────────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  6. STRUCTURAL PAIRING CHECK                                             │
│     For every claim in the answer:                                       │
│       Does its [file:line] citation match a chunk that was actually      │
│       passed to the LLM in step 4?                                       │
│                                                                          │
│       If YES → keep the claim.                                           │
│       If NO  → drop the claim.                                           │
└──────────────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  7. RESPONSE OR REFUSAL                                                  │
│     If paired claims ≥ threshold → return the answer.                    │
│     If paired claims < threshold → return controlled refusal.            │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## What Actually Gets Fed Into the LLM

The prompt has a specific shape. Here is a realistic example.

```
<system>
You are CodeSense, a code comprehension assistant.
Answer only using the retrieved context below.
Cite every claim with the exact format [file_path:start_line-end_line].
Do not invent file paths, line numbers, or function names.
If the context does not contain the answer, say so explicitly.
</system>

<user_question>
How are URL routes registered?
</user_question>

<retrieved_context>

<chunk id="1" file="src/flask/sansio/scaffold.py" lines="344-373">
def route(self, rule: str, **options):
    """Decorate a view function to register it with the given URL rule."""
    def decorator(f):
        endpoint = options.pop("endpoint", None)
        self.add_url_rule(rule, endpoint, f, **options)
        return f
    return decorator
</chunk>

<chunk id="2" file="src/flask/sansio/scaffold.py" lines="376-441">
def add_url_rule(self, rule, endpoint=None, view_func=None, ...):
    """Register a rule for routing incoming requests and building URLs."""
    if endpoint is None:
        endpoint = _endpoint_from_view_func(view_func)
    ...
</chunk>

<chunk id="3" file="src/flask/sansio/blueprints.py" lines="656-670">
def app_errorhandler(self, code):
    ...
</chunk>

</retrieved_context>

<instructions>
Compose a 2–4 sentence answer. Cite every factual claim.
</instructions>
```

**Notice what is not in the prompt:**

- No full file contents — only the retrieved chunks
- No system prompt saying "you are a Python expert with knowledge of Flask" — because it does not need to be one
- No conversation history for the first query
- No other repository's code
- No documentation files that were not retrieved

The LLM sees exactly what retrieval found, nothing more.

---

## Query-Type Routing: Different Intent, Different Retrieval, Same LLM Principle

The Coordinator classifies each query and routes it to the right combination of agents. The LLM is always the last step, but what it receives differs.

### Query Type 1: Semantic Q&A (most common)

**Example:** *"How are URL routes registered?"*

| Step | What happens |
| :--- | :--- |
| Retrieval | Dense + sparse retrieval, RRF fusion, top-5 chunks |
| Graph | Not used |
| LLM receives | The 5 chunks |
| LLM produces | Prose answer with `[file:line-range]` citations |
| Pairing check | Every claim must cite one of the 5 chunks |

**What the LLM is doing:** Summarizing the code that was retrieved. Not answering from memory.

---

### Query Type 2: Impact Analysis

**Example:** *"What calls the `login` function?"*

| Step | What happens |
| :--- | :--- |
| Retrieval | Minimal — mostly a symbol lookup to find the function node |
| Graph | Reverse call-edge traversal from the `login` node |
| LLM receives | The graph result: a list of caller functions with file:line metadata |
| LLM produces | A short prose summary of the callers |
| Pairing check | Every claim must cite a node that came from the graph result |

**What the LLM is doing:** Phrasing the graph result. The *facts* come from the graph, which is deterministic. The LLM cannot hallucinate a caller that the graph did not return.

**If the graph finds nothing**, the LLM is not asked to guess. The system returns *"No callers found for `login` in the indexed repository."*

---

### Query Type 3: Security Scan

**Example:** *"Are there any SQL injection risks?"*

| Step | What happens |
| :--- | :--- |
| Retrieval | Semgrep is run against the repository. Findings are filtered by reachability from public entry points. |
| Graph | Forward reachability traversal from entry points |
| LLM receives | Only the *reachable* findings, each with file:line and a rule description |
| LLM produces | A plain-English explanation of each finding and a suggested fix |
| Pairing check | Every finding must cite the Semgrep location |

**What the LLM is doing:** Explaining vulnerabilities that Semgrep already identified. It is not *finding* vulnerabilities — that is the static analyzer's job. The LLM never sees the full repository; it only sees the already-filtered findings.

---

### Query Type 4: Onboarding Tour

**Example:** *"Where should a new backend engineer start?"*

| Step | What happens |
| :--- | :--- |
| Retrieval | Not semantic retrieval — this uses pre-computed graph rankings and role-based heuristics |
| Graph | PageRank and in-degree centrality, filtered by role-specific attributes |
| LLM receives | A pre-generated module summary cache (created at indexing time, not query time) |
| LLM produces | An ordered reading list with one-line explanations |
| Pairing check | Each module citation must reference a real file that was ranked |

**What the LLM is doing:** Ordering and phrasing modules that were selected by deterministic ranking. It is not deciding what matters; it is presenting what the ranking already decided.

---

### Query Type 5: Architecture Questions

**Example:** *"Show me the module structure."*

| Step | What happens |
| :--- | :--- |
| Retrieval | Not used |
| Graph | Full graph is rendered as a Mermaid diagram |
| LLM receives | Nothing for this query — the diagram is the answer |
| LLM produces | A one-sentence caption |
| Pairing check | Not applicable — the diagram is not prose |

**What the LLM is doing:** Writing a caption for a diagram. The diagram itself is generated by code, not the LLM.

---

## When Does the LLM Answer "On Its Own"?

**Never.** But there are three edge cases worth being explicit about.

### Edge Case 1: General Questions With No Repository Context

**Example:** *"What is Python?"*

- Retrieval returns low-similarity chunks (nonsense matches).
- The LLM generates something, but every claim fails the pairing check.
- The system returns a controlled refusal: *"I cannot answer this question because it is not about the indexed repository."*

**This is a feature, not a bug.** CodeSense is a code comprehension tool, not a general-purpose chatbot. If you want to know what Python is, use ChatGPT.

---

### Edge Case 2: Repository-Level Questions

**Example:** *"What does this project do?"*

- Retrieval returns the README and the top-level module overviews.
- The LLM synthesizes an answer from those.
- Every claim cites the README or the module overview.
- Pairing check passes.

**The LLM is still grounded.** It is reading what retrieval gave it, not describing the project from memory.

---

### Edge Case 3: Ambiguous Queries

**Example:** *"How does authentication work?"* in a repository with no authentication code.

- Retrieval returns the closest semantic matches — usually session handling or login-adjacent code.
- The LLM produces an answer, but the pairing check drops claims that cannot be cited.
- If too many claims are dropped, the system refuses: *"The indexed repository does not appear to contain authentication logic. Try asking about session management instead."*

**The suggested alternative comes from the retrieved chunks**, not from the LLM's imagination. If session handling code was retrieved but did not fully answer the question, the system surfaces that.

---

## The Pairing Check — What It Actually Verifies

The pairing check is the mechanical guarantee. It works like this:

1. The LLM returns prose with inline citations:

```
User authentication in Flask is handled by the SessionInterface class
[src/flask/sessions.py:100-270], which is implemented by the concrete
SecureCookieSessionInterface subclass [src/flask/sessions.py:284-385].
```

2. The system extracts every `[file:line-range]` token.

3. For each token, it checks: **was this specific file and line range actually present in the prompt that was sent to the LLM?**

4. If yes → the claim is verified. Keep it.
5. If no → the claim is unverified. Drop it.

6. If the surviving answer has fewer than the required minimum number of paired claims, the system returns a refusal.

**This is not the LLM checking itself.** It is a deterministic Python function that compares citation tokens against a set of chunks that were passed into the prompt. The LLM cannot fool it, because it does not control the set of acceptable citations.

---

## Why This Design Cannot Hallucinate

Putting it plainly:

- The LLM is not asked about anything outside the retrieved chunks.
- The retrieved chunks are the only permitted sources of citations.
- Every claim must carry a citation.
- Claims without valid citations are dropped.
- If not enough valid claims remain, the system refuses.

**There is no path through the pipeline where the LLM invents facts and the system presents them.** Either the facts were in the retrieved chunks and cited, or the answer is a refusal.

The one caveat — documented in your own D2 — is that the pairing check verifies **structural** pairing, not **semantic entailment**. A claim could be paired with a citation whose content does not actually support the claim. This is why the evaluation plan includes human annotators scoring a stratified sample of 100 responses. The pairing check catches the majority of hallucinations; the human evaluation catches the remainder.

---

## Summary Table

| Query type | Retrieval used? | Graph used? | LLM role | Can it answer "on its own"? |
| :--- | :--- | :--- | :--- | :--- |
| Semantic Q&A | ✅ Dense + Sparse | Optional | Summarize retrieved chunks | No |
| Impact analysis | ✅ Symbol lookup | ✅ Reverse call edges | Phrase graph result | No |
| Security scan | ✅ Semgrep + reachability filter | ✅ Forward reachability | Explain filtered findings | No |
| Onboarding tour | ⚠️ Cache lookup | ✅ PageRank + role heuristics | Order and phrase modules | No |
| Architecture diagram | ❌ | ✅ Full graph rendered | Caption only | No |
| General question | N/A (irrelevant matches) | ❌ | N/A | Refuses |

---

## The One-Line Answer

**Every CodeSense query goes through retrieval. The LLM never answers from its own knowledge. It receives retrieved chunks, graph results, or pre-computed summaries, and it produces prose with citations. The pairing check verifies every citation, and if not enough citations survive, the system refuses rather than answers.**

This is exactly what makes the system defensible against hallucination — and it is the property your D1 Story 3.2 was written to guarantee.

---

# Dense Retrieval, Sparse Retrieval, and Reciprocal Rank Fusion

Here is a brief explanation of each, in plain language.

---

## 1. Dense Retrieval

**What it is:** Search based on meaning.

**How it works:** Every code chunk is converted into an embedding — a list of numbers (a vector). When a user asks a question, the question is also converted into a vector. The system finds chunks whose vectors point in a similar direction (high cosine similarity).

**Strengths:**
- Finds code that is conceptually related, even if it shares no words with the query.
- Example: A query like "How are passwords checked?" can match a function named `validate_password` even though the words do not overlap.

**Weaknesses:**
- Weak at exact-symbol matching. A query for `add_url_rule` might not rank the actual `add_url_rule` function first, because the embedding model has averaged away the exact name in favor of broader meaning.
- Cannot be inspected. When it fails, it is hard to explain why.

**Sprint 1 uses only this.** It is the single signal you currently rely on.

---

## 2. Sparse Retrieval

**What it is:** Search based on exact terms.

**How it works:** Every chunk is tokenized into a bag of words (including identifiers like `add_url_rule`, split into `add`, `url`, `rule`). A scoring algorithm called **BM25** measures how often each query word appears in a chunk, weighted by how rare that word is across the whole corpus.

**Strengths:**
- Excellent at exact matches. If you ask "Where is `add_url_rule`?", it will find the function named `add_url_rule` immediately.
- Interpretable. You can point to exactly why a result scored high.
- Fast. No neural network involved.

**Weaknesses:**
- Cannot find synonyms. A query for "password check" will miss code that only contains `validate_credentials`.
- Cannot handle semantic paraphrases. "How does authentication flow work?" will not match `login()` unless "authentication" appears literally.

**Sprint 2 adds this.** It complements dense retrieval by covering the exact-match cases where dense fails.

---

## 3. Reciprocal Rank Fusion (RRF)

**What it is:** A method to combine multiple ranked lists into one.

**The problem it solves:** Dense retrieval produces scores like `0.85, 0.72, 0.68`. Sparse retrieval produces scores like `12.4, 9.7, 8.1`. These scores are on completely different scales — you cannot just add them. RRF solves this by **ignoring the scores and using only the ranks**.

**How it works:**

For each chunk that appears in any ranked list, compute:

```
score = Σ over each retriever R:  1 / (k + rank_R(chunk))
```

Where:
- `k` is a smoothing constant, typically 60.
- `rank_R(chunk)` is the position of that chunk in retriever R's list (1st, 2nd, 3rd, ...).

**Example:**

| Chunk | Dense rank | Sparse rank | RRF score |
| :--- | :--- | :--- | :--- |
| `add_url_rule` | 5 | 1 | 1/65 + 1/61 = 0.0318 |
| `route` | 1 | 8 | 1/61 + 1/68 = 0.0311 |
| `Session` | 2 | 40 | 1/62 + 1/100 = 0.0261 |

**Why it works:** A chunk that ranks highly in both retrievers gets the highest combined score. A chunk that ranks 1st in one but 50th in the other gets less. The math rewards consensus.

**Strengths:**
- No score normalization needed.
- No weights to tune (the `k` constant is standard).
- Robust to one retriever being much worse than the other.
- Simple to implement — about 20 lines of Python.

**Weaknesses:**
- Does not learn from data. A cross-encoder reranker (Sprint 5 work) would be more accurate but is more expensive.

**Sprint 2 adds this.** It is the glue that makes dense and sparse work together.

---

## Summary Table

| Aspect | Dense | Sparse | RRF |
| :--- | :--- | :--- | :--- |
| **Signal** | Meaning | Exact terms | Rank combination |
| **Data structure** | Vector matrix | Inverted index | None (a function) |
| **Strength** | Synonyms, paraphrases | Exact matches, identifiers | Combines both |
| **Weakness** | Exact-symbol lookups | Semantic queries | No learning |
| **Sprint 1** | ✅ Used | ❌ Not used | ❌ Not used |
| **Sprint 2** | ✅ Kept | ✅ Added | ✅ Added |

---

## Why CodeSense Uses All Three

Sprint 1 used dense retrieval alone. It worked reasonably well on semantic queries but had two gaps:

1. **Exact symbol lookups were weak.** If a user asked "Where is `validate_password`?", the system sometimes ranked a different password-related function higher.
2. **No safety net.** If the embedding model misrepresented a chunk, retrieval had no other signal to fall back on.

Sprint 2 closes both gaps by adding BM25 and fusing the two lists with RRF. The hybrid system now covers two complementary query types:

- **Semantic queries** ("How does routing work?") → dense retrieval wins.
- **Exact queries** ("`add_url_rule`") → sparse retrieval wins.
- **Everything else** → RRF takes the best of both.

This is the entire point of Sprint 2. The evaluation harness will prove, with numbers, that the hybrid pipeline outperforms the dense-only baseline on the ground-truth query set.