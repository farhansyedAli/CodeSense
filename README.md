# CodeSense README

A guide to the current project structure, architecture, setup, and testing.

---

# CodeSense

**A Semantic Understanding and Onboarding Platform for Python Codebases**

Final Year Project · Department of Data Science · University of the Punjab

**Team:** Syed Farhan Ali Shah · Muhammad Rizwan · Muqnit-ur-Rehman · Muhammad Shahzad Shafiq
**Advisor:** Dr. Muhammad Ali

---

## Table of Contents

1. [What Is CodeSense?](#1-what-is-codesense)
2. [Current Capabilities and Scope](#2-current-capabilities-and-scope)
3. [Project Structure](#3-project-structure)
4. [How the Pipeline Works](#4-how-the-pipeline-works)
5. [How the Query Flow Works](#5-how-the-query-flow-works)
6. [Prerequisites](#6-prerequisites)
7. [Installation](#7-installation)
8. [Configuration](#8-configuration)
9. [Running the Application](#9-running-the-application)
10. [Testing End-to-End](#10-testing-end-to-end)
11. [API Reference](#11-api-reference)
12. [What Works and What Does Not](#12-what-works-and-what-does-not)
13. [Troubleshooting](#13-troubleshooting)
14. [Dependency Security Analysis](#14-dependency-security-analysis)

---

## 1. What Is CodeSense?

CodeSense is a web-based tool that lets a developer connect a public GitHub repository and ask natural language questions about its code. Every answer is paired with a citation to a specific file and line range so the answer can be verified.

The problem it solves:

- Understanding an unfamiliar codebase takes weeks.
- Traditional search returns strings, not answers.
- Existing AI code tools are built for writing code, not for understanding it.

CodeSense is built for the person whose task is **understanding** a codebase, not writing it.

---

## 2. Current Capabilities and Scope

CodeSense currently provides an end-to-end workflow for understanding Python
repositories:

- Connect a GitHub repository or a root-level branch URL, then index it in the
  background. Branch names containing `/` must be URL-encoded in the URL.
- Parse and chunk Python source, create dense embeddings, build a dependency
  graph, and persist the search artifacts locally.
- Ask natural-language questions using configurable dense, BM25, or hybrid
  retrieval, with graph-related context available to answer generation.
- View citations in the source panel, explore architecture and impact views,
  and scan declared Python/npm dependencies against OSV.dev.
- Re-index or remove a repository from the UI.

The application is a prototype: retrieval quality depends on the chunks and
ranking returned for each question, graph edges are approximate, and dependency
scanning covers only supported manifests and known OSV advisories. See
[What Works and What Does Not](#12-what-works-and-what-does-not) for details.

---

## 3. Project Structure

```
CodeSense/
│
├── backend/                        FastAPI application and indexing logic
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                 FastAPI app, lifecycle, router registration
│   │   ├── config.py               Database, LLM, and retrieval settings
│   │   ├── database.py             Async SQLAlchemy engine and sessions
│   │   ├── logging_config.py       Console and rotating file logging
│   │   │
│   │   ├── models/
│   │   │   └── repository.py       SQLAlchemy model for the repositories table
│   │   │
│   │   ├── routers/                HTTP endpoints grouped by concern
│   │   │   ├── repositories.py     Connect, list, re-index, delete, status
│   │   │   ├── query.py            Retrieval, graph context, answer, citations
│   │   │   ├── graph.py            Architecture graph API
│   │   │   ├── file.py             Cited source lines
│   │   │   └── security.py         Dependency vulnerability scan
│   │   │
│   │   └── services/
│   │       ├── repository_service.py  Repository lifecycle and indexing task
│   │       ├── dependency_parser.py   Parses supported dependency manifests
│   │       ├── osv_service.py         OSV lookups and severity calculations
│   │       └── llm_service.py         Grounded answers and diagram generation
│   │
│   ├── indexing/
│   │   ├── pipeline.py             Clone through persisted index artifacts
│   │   ├── github_url.py           GitHub repository and branch URL parsing
│   │   ├── chunker.py              Python parsing and chunking strategies
│   │   ├── embedder.py             Embedding model registry and wrappers
│   │   └── graph_builder.py        Dependency graph construction
│   ├── retrieval/                  Dense, BM25, hybrid ranking and graph expansion
│   ├── tests/                      Backend unit and regression tests
│   ├── docs/                       Developer and evaluation documentation
│   ├── logs/                       Generated application log (gitignored)
│   │
│   ├── requirements.txt            Python dependencies
│   ├── .env                        Environment variables (DB URL, API keys)
│   └── venv/                       Virtual environment (not committed)
│
├── frontend/                       The web UI (React 18 + Vite)
│   ├── index.html                  Vite entry page
│   ├── package.json                Frontend dependencies and npm scripts
│   ├── vite.config.js              Dev server on :5173, forwards /api to :8000
│   └── src/
│       ├── App.jsx                 Layout, routing between views, app state
│       ├── components/             Sidebar, source panel, dialogs, states
│       ├── views/                  Ask, Architecture, Security, Impact views
│       ├── lib/                    API client, hooks, helpers
│       └── styles/                 Design tokens (dark/light) and CSS
│
├── data/                           Runtime data (not committed to git)
│   ├── repos/                      Cloned GitHub repositories, one folder per
│   │   └── {repo_id}/              repository, named by its UUID
│   │
│   └── indexes/                    Processed artifacts for each repository
│       └── {repo_id}/
│           ├── chunks_full.json    Chunk metadata and code
│           ├── embeddings.npz      Dense embedding matrix
│           ├── bm25.json           Persisted lexical index
│           ├── graph.graphml       Dependency graph
│           └── metadata.json       Branch, model, chunk and graph metadata
│
└── docs/                           Project-level plans and demo materials
```

### Why the Structure Is Organized This Way

- **`backend/app/`** — everything the HTTP server needs. Routers stay thin; services hold business logic.
- **`backend/indexing/` and `backend/retrieval/`** — indexing and search logic are separate from FastAPI routes. Indexing persists local files; the database stores repository records and status.
- **`frontend/`** — the React app (Vite). In development it runs on its own dev server (`npm run dev`, port 5173) and forwards `/api` calls to FastAPI. After `npm run build`, FastAPI also serves the built app from `frontend/dist/` on port 8000.
- **`data/`** — holds repository clones and generated indexes. Removing an indexed repository in the UI deletes its clone and index; deleting all of `data/` removes all local repository artifacts.
- **`docs/`** — anything that is read by a human (sprint plans, demo scripts) lives here.

---

## 4. How the Pipeline Works

When you connect or re-index a repository, the backend runs these stages in the
background:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          INDEXING PIPELINE                                  │
│                                                                             │
│ GitHub URL ──► Clone ──► Parse/chunk ──► Embed ──► Graph ──► BM25 ──► Store │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Stage 1 — Clone

The URL is validated and cloned to `data/repos/{repo_id}/`. A repository URL
uses the GitHub default branch; a root-level URL such as
`https://github.com/owner/repo/tree/prototype_1` selects that branch. When a
branch name contains `/`, encode the slash (for example
`feature%2Fsearch`). The current connector is for public GitHub repositories.

### Stage 2 — Parse

Python source files are parsed with **Tree-sitter**. Functions, classes,
decorators, and module-level code are grouped into chunks with source line
ranges. Non-Python files are not embedded for code Q&A; generated and
environment directories are excluded.

### Stage 3 — Chunk

The default strategy is `greedy_sibling_merge`. Available strategies are
`function_level`, `class_level`, `sliding_window`, and
`greedy_sibling_merge`; all use a 256-token budget and validate chunk
boundaries. Each chunk carries:

- its file path
- its start line and end line
- its type (`func`, `class`, or `module`)
- the code text

Chunking at function/class level (not at arbitrary character boundaries) is what allows the answer to point at a real, meaningful code block.

### Stage 4 — Embed

Each chunk is embedded with `BAAI/bge-small-en-v1.5` by default, producing a
normalized 384-dimensional vector. Query encoding uses the model's retrieval
instruction prefix. The model is downloaded on first use and cached locally by
the model library.

### Stage 5 — Graph

A directed dependency/call graph is built from parsed Python symbols and stored
as GraphML. It is an approximate static graph, not a fully resolved runtime
call graph.

### Stage 6 — Store

The chunks, dense embeddings, BM25 index, graph, and metadata are written under
`data/indexes/{repo_id}/`. PostgreSQL stores repository records and indexing
status; vector search is currently performed from the local index files, not
from pgvector.

Indexing progress is persisted to the repository record and shown in the
sidebar. Stage logs are correlated by repository and indexing run ID; see
[Pipeline Logs](#pipeline-logs).

---

## 5. How the Query Flow Works

When the user types a question, the following happens:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                             QUERY FLOW                                      │
│                                                                             │
│ Question ──► Filter ──► Dense + BM25 ──► Fuse ──► Graph context ──► LLM     │
│                                                ──► Answer + Citations       │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

1. The API loads the repository's chunks, dense vectors, embedding model,
   optional BM25 index, and dependency graph.
2. The configured retrieval mode optionally filters candidates, ranks them
   using dense cosine similarity and/or BM25, fuses hybrid rankings, and may
   deduplicate results. See [Retrieval modes](#retrieval-modes).
3. Up to `LLM_TOP_K` ranked chunks are returned as citations. The API also
   expands the strongest results by one graph hop and can include those related
   chunks as additional LLM context.
4. When configured, Groq receives the question and retrieved code context and
   generates a grounded answer. The response's `answer_source` is `"llm"` or
   `"fallback"`; without an available LLM, the fallback identifies the top
   retrieved code location.
5. The response includes citations and top results with file paths and line
   ranges. Generated diagrams may accompany questions where a diagram is useful.

### What Happens When You Click a Citation

The frontend calls `GET /api/file` with the file path and line range. The
backend reads the cloned source under `data/repos/{repo_id}/` and returns the
surrounding lines for the source panel.

### Retrieval Modes

Set `RETRIEVAL_MODE` in `backend/.env` to one of the following values:

| Mode                | Dense | BM25 | Filtering | Deduplication | Notes                                             |
| :------------------ | :---- | :--- | :-------- | :------------ | :------------------------------------------------ |
| `dense_only`      | Yes   | No   | No        | No            | Dense cosine ranking                              |
| `dense_filtered`  | Yes   | No   | Yes       | Yes           | Dense ranking after candidate filtering           |
| `bm25_only`       | No    | Yes  | No        | No            | Lexical BM25 ranking                              |
| `hybrid`          | Yes   | Yes  | No        | No            | Dense and BM25 rankings fused                     |
| `hybrid_filtered` | Yes   | Yes  | Yes       | Yes           | Filtered hybrid ranking                           |
| `hybrid_full`     | Yes   | Yes  | Yes       | Yes           | Default; includes query-type weighting heuristics |

The hybrid modes use reciprocal-rank fusion. If a hybrid mode is selected but
the BM25 index is unavailable, the pipeline logs a warning and falls back to
the dense ranking.

---

## 6. Prerequisites

| Requirement | Version            | Notes                              |
| :---------- | :----------------- | :--------------------------------- |
| Python      | 3.10 or higher     | Python 3.12 is used in development |
| PostgreSQL  | 14 or higher       | Stores repository records/status   |
| Git         | Any recent version | Must be on PATH                    |
| Node.js     | 18 or higher       | Needed to run the React frontend   |

---

## 7. Installation

### 7.1 Clone the Project Repository

```bash
git clone <your-team-repo-url> codesense
cd codesense
```

### 7.2 Create the Python Virtual Environment

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
```

On macOS/Linux, activate the environment with:

```bash
source venv/bin/activate
```

### 7.3 Install Dependencies

```bash
pip install -r requirements.txt
```

### 7.4 Create the Database

Open a terminal as the PostgreSQL superuser:

```bash
psql -U postgres
```

```sql
CREATE DATABASE codesense_dev;
\c codesense_dev
\q
```

The current query index is stored in local files; the database does not need
the pgvector extension for the running application.

---

## 8. Configuration

Create `backend/.env` with the following contents:

```env
DEBUG=true
DATABASE_URL=postgresql+asyncpg://postgres:YOUR_PASSWORD@localhost:5432/codesense_dev
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-120b
RETRIEVAL_MODE=hybrid_full
LLM_TOP_K=5
```

Replace `YOUR_PASSWORD` with the password you set during PostgreSQL installation.

`GROQ_API_KEY` is used to generate answers with an LLM. Create a key in the Groq console and keep it only in your local `.env` (the file is gitignored; never commit it). If the key is empty, `/api/query` still works but returns the template fallback answer.

`GROQ_MODEL` defaults to `openai/gpt-oss-120b`. Groq retires models from time to time, so if answers suddenly fall back, check Groq's deprecation page and set `GROQ_MODEL` to a supported model.

`RETRIEVAL_MODE` selects the retrieval pipeline; the valid values and behavior
are listed in [Retrieval Modes](#retrieval-modes). `LLM_TOP_K` sets the number
of ranked results used as citations and the initial graph expansion seeds.
Changing retrieval configuration requires restarting the backend. A repository
must be re-indexed if its embedding model or chunking strategy changes.

The indexer defaults to `BAAI/bge-small-en-v1.5` and
`greedy_sibling_merge`. To choose another chunking strategy, set
`CODESENSE_CHUNKER` in the shell before starting the backend; supported values
are `function_level`, `class_level`, `sliding_window`, and
`greedy_sibling_merge`.

The **Security** tab needs no configuration and no API key. It queries the public [OSV.dev](https://osv.dev) database over HTTPS, so the backend machine needs outbound internet access. Only package names and versions are sent to OSV, never source code.

---

## 9. Running the Application

### 9.1 Start the Backend

```bash
cd backend
# Make sure the venv is active
uvicorn app.main:app --reload --port 8000
```

The server creates `backend/logs/codesense.log` automatically and writes
structured stage logs to both the console and file. Startup output includes
the active retrieval mode.

You should see Uvicorn startup output and CodeSense application log entries,
including `Application database tables ready` after the database connection
succeeds.

**Leave this terminal open.** The server must stay running.

### 9.2 Start the Frontend (React)

Open a **second terminal** (keep the backend running in the first one):

```bash
cd frontend
npm install        # first time only, or after package.json changes
npm run dev
```

Then open:

```
http://localhost:5173
```

The Vite dev server forwards every `/api` request to the backend on port 8000, so there are no CORS issues. Edits to files in `frontend/src` show up in the browser instantly.

### 9.3 Optional: Serve Everything from Port 8000

To use the app without the Vite dev server (for a demo, for example), build it once:

```bash
cd frontend
npm run build
```

FastAPI then serves the built app from `frontend/dist/` at `http://localhost:8000`. Run `npm run build` again after any frontend change, or the page on port 8000 will show the old build.

---

## 10. Testing End-to-End

Use these steps to verify repository indexing, retrieval, citations, and the
available analysis views.

### 10.1 Connect a Repository

**Option A — From the UI**

1. Type a GitHub repository or root-level branch URL into the URL bar at the
   top of the page. Examples:
   ```
   https://github.com/pallets/flask
   https://github.com/farhansyedAli/CodeSense/tree/prototype_1
   ```

   Branch names containing slashes need URL encoding, such as
   `/tree/feature%2Fsearch`. Subfolder URLs are not accepted.
2. Click **Connect / Re-index**.
3. Watch the sidebar. A new card appears with the repository name.
4. The card displays indexing progress and the selected repository branch.

**Option B — From the Terminal**

```powershell
$repository = Invoke-RestMethod `
  -Uri "http://localhost:8000/api/repositories" `
  -Method Post `
  -ContentType "application/json" `
  -Body (@{ url = "https://github.com/pallets/flask/tree/main" } | ConvertTo-Json)
$repository
$repoId = $repository.id
```

Response:

```json
{
  "id": "42dd7fd7-aecd-495a-aa6d-780217aca7df",
  "name": "pallets/flask",
  "status": "pending",
  "message": "Indexing started."
}
```

Copy the `id` value — you will use it in the next steps.

### 10.2 Wait for Indexing to Complete

Poll the status endpoint using the UUID from the previous step:

```powershell
Invoke-RestMethod -Uri "http://localhost:8000/api/repositories/$repoId/status"
```

The status response reports the current stage and progress. For example:

```json
{"id":"...","status":"indexing","stage":"cloning","progress":5,"error":null}
{"id":"...","status":"indexing","stage":"parsing","progress":30,"error":null}
{"id":"...","status":"indexing","stage":"embedding","progress":75,"error":null}
{"id":"...","status":"ready","stage":"complete","progress":100,"error":null}
```

You can re-index from the UI or with `POST /api/repositories/{repo_id}/reindex`.
Re-indexing updates the existing repository entry and uses the same saved
branch URL.

Indexing time depends on repository size, available memory/CPU, model download
state, and network speed.

### 10.3 Ask a Question

```powershell
$query = @{
  repo_id = $repoId
  question = "How are URL routes registered?"
} | ConvertTo-Json
Invoke-RestMethod `
  -Uri "http://localhost:8000/api/query" `
  -Method Post `
  -ContentType "application/json" `
  -Body $query
```

Expected response:

```json
{
  "question": "How are URL routes registered?",
  "answer": "<Markdown answer written by the LLM, citing file paths and line ranges>",
  "answer_source": "llm",
  "citations": [
    {"file":"src/flask/sansio/scaffold.py","start_line":344,"end_line":373,"name":"route","score":0.57},
    ...
  ],
  "top_results": [...]
}
```

### 10.4 Test in the Browser

1. Open `http://localhost:5173` (or `http://localhost:8000` if you ran `npm run build`).
2. Click the repository card in the sidebar.
3. Type a question in the chat box:
   ```
   How are URL routes registered?
   ```
4. Press Enter.
5. The answer appears in the chat with clickable citation chips.
6. Click a citation. The right-hand panel opens showing the source file with the cited lines highlighted.

### 10.5 Suggested Smoke-Test Repositories

These repositories provide a useful range of project sizes:

| # | Repository           | URL                                     | Purpose                              |
| :- | :------------------- | :-------------------------------------- | :----------------------------------- |
| 1 | `psf/requests`     | `https://github.com/psf/requests`     | Small, fast index — good first test |
| 2 | `pallets/flask`    | `https://github.com/pallets/flask`    | Medium — the standard test case     |
| 3 | `tiangolo/fastapi` | `https://github.com/tiangolo/fastapi` | Large — stresses the pipeline       |

For each repository, record:

- Indexing time
- Chunk count
- Whether the query returned a citation
- Whether the cited file was plausible

### 10.6 Useful Test Queries

For `psf/requests`:

- *"Where is the Session class defined?"*
- *"How are query parameters encoded into the URL?"*
- *"Where is Basic Authentication applied to a request?"*

For `pallets/flask`:

- *"How are URL routes registered?"*
- *"Where does the request context get pushed?"*
- *"Explain the error handling middleware."*

For `tiangolo/fastapi`:

- *"How are dependencies resolved?"*
- *"Where is the request validation logic?"*
- *"How are background tasks scheduled?"*

### 10.7 Check Dependency Vulnerabilities

1. Open `http://localhost:5173` and click an indexed repository in the sidebar.
2. Open the **Security** tab. The scan starts automatically and takes a few seconds.
3. Check the result:
   - The summary cards show the number of vulnerabilities per severity.
   - The table lists each vulnerable package with its version, advisory ID (click it to open the OSV page), severity, CVSS score, and the version that fixes it.
   - Versions marked **inferred** come from a version range such as `^4.17.0` or `>=2.0`, not an exact pin.
   - The collapsible lists show clean packages, packages that could not be checked, and skipped lines.
4. Click **Re-scan** to run the check again.

To call the endpoint directly:

```powershell
$body = @{ repo_id = $repoId } | ConvertTo-Json
Invoke-RestMethod `
  -Uri "http://localhost:8000/api/security/analyze" `
  -Method Post `
  -ContentType "application/json" `
  -Body $body
```

A repository with up-to-date dependencies usually reports no vulnerabilities. To see results in the table, index a project that pins older versions of popular packages.

### 10.8 Run Backend Tests

From the repository root, run:

```powershell
.\backend\venv\Scripts\python.exe -m pytest backend\tests -rs
```

Some chunker tests use a local Flask repository fixture and are skipped when
that fixture is not present. The GitHub URL, graph-builder, and logging tests
run without it.

---

## 11. API Reference

All endpoints are served by FastAPI. Interactive documentation is available at `http://localhost:8000/docs`.

| Method     | Endpoint                                | Purpose                                     |
| :--------- | :-------------------------------------- | :------------------------------------------ |
| `GET`    | `/health`                             | Health check                                |
| `GET`    | `/api/repositories`                   | List all connected repositories             |
| `POST`   | `/api/repositories`                   | Connect a new repository                    |
| `POST`   | `/api/repositories/{repo_id}/reindex` | Re-index an existing repository             |
| `DELETE` | `/api/repositories/{repo_id}`         | Delete its record, clone, and index         |
| `GET`    | `/api/repositories/{repo_id}/status`  | Get indexing status and progress            |
| `POST`   | `/api/query`                          | Ask a question about an indexed repository  |
| `GET`    | `/api/file`                           | Fetch source lines for the citation preview |
| `GET`    | `/api/graph/{repo_id}`                | Get package, module, or function graph data |
| `POST`   | `/api/security/analyze`               | Scan dependencies for known vulnerabilities |
| `GET`    | `/langgraph-test`                     | LangGraph smoke-test endpoint               |

### Request and Response Shapes

**`POST /api/repositories`**

```json
// Request
{ "url": "https://github.com/pallets/flask" }

// Response (202 Accepted)
{ "id": "uuid", "name": "pallets/flask", "status": "pending", "message": "Indexing started." }
```

**`POST /api/query`**

```json
// Request
{ "repo_id": "uuid", "question": "How are URL routes registered?" }

// Response (200 OK)
{
  "question": "How are URL routes registered?",
  "answer": "<LLM answer; template text if answer_source is fallback>",
  "answer_source": "llm",
  "citations": [
    { "file": "...", "start_line": 344, "end_line": 373, "name": "route", "score": 0.57 }
  ],
  "top_results": [...]
}
```

**`GET /api/file`**

```
GET /api/file?repo_id=<uuid>&path=src/flask/app.py&start=344&end=373
```

```json
{
  "path": "src/flask/app.py",
  "start": 344,
  "end": 373,
  "lines": [
    { "n": 344, "text": "def route(self, rule, **options):" },
    ...
  ]
}
```

**`POST /api/security/analyze`**

Reads `requirements*.txt` and `package.json` (plus `package-lock.json` when present) from the cloned repository and checks every package against OSV.dev. Source code is never scanned.

```json
// Request
{ "repo_id": "uuid" }

// Response (200 OK, abbreviated)
{
  "repo_id": "uuid",
  "status": "ok",
  "message": null,
  "source": "OSV.dev",
  "scanned_at": "2026-10-14T10:30:00+00:00",
  "manifests": ["backend/requirements.txt", "web/package.json"],
  "truncated": false,
  "summary": {
    "packages_total": 18,
    "packages_vulnerable": 1,
    "packages_clean": 16,
    "packages_unchecked": 1,
    "vulnerabilities_total": 2,
    "by_severity": { "Critical": 0, "High": 2, "Medium": 0, "Low": 0, "Unknown": 0 }
  },
  "by_ecosystem": { "PyPI": { "packages": 17, ... }, "npm": { "packages": 1, ... } },
  "results": [
    {
      "ecosystem": "npm",
      "name": "lodash",
      "version": "4.17.15",
      "declared": "^4.17.0",
      "exact": true,
      "source_files": ["web/package.json"],
      "dev": false,
      "note": "exact version taken from web/package-lock.json",
      "status": "vulnerable",
      "max_severity": "High",
      "vulnerabilities": [
        {
          "id": "GHSA-35jh-r3h4-6jhm",
          "cve": "CVE-2021-23337",
          "summary": "Command Injection in lodash",
          "score": 7.2,
          "severity": "High",
          "fixed_version": "4.17.21",
          "url": "https://osv.dev/vulnerability/GHSA-35jh-r3h4-6jhm"
        }
      ]
    }
  ],
  "skipped": [
    { "file": "backend/requirements.txt", "entry": "-r base.txt", "reason": "pip option or include, not a package" }
  ]
}
```

`status` is `"ok"` or `"no_dependencies"` (no dependency files found, or none readable; `message` explains which). Each result has a `status` of `vulnerable`, `clean`, or `unchecked`.

| HTTP status | When                                                   |
| :---------- | :----------------------------------------------------- |
| `400`     | `repo_id` is not a valid identifier                  |
| `404`     | The repository files are not on disk (not indexed yet) |
| `503`     | OSV.dev could not be reached or timed out              |

---

## 12. What Works and What Does Not

### ✅ Available

- Connecting public GitHub repositories and selecting root-level branches
- Background indexing without blocking the API
- Live progress reporting in the sidebar
- Tree-sitter parsing and configurable Python chunking strategies with line ranges
- Persisting chunk text, BGE embeddings, BM25 data, graph, and metadata on disk
- Dense, BM25, and hybrid retrieval, selectable with `RETRIEVAL_MODE`
- Graph context expansion for query answers
- Groq-generated answers grounded in retrieved code, with a template fallback
- Clickable citations, source preview, architecture graph, and impact view
- Dependency vulnerability scan for `requirements.txt` and `package.json`: known CVEs, CVSS severity, and fix versions in the Security tab
- Repository listing, re-indexing, and deletion
- Correlated console and rotating file logs for indexing and retrieval

### ⚠️ Working but Limited

- **Answer quality** depends on whether retrieval returns the relevant code. `hybrid_full` is the default, but no retrieval mode guarantees a complete answer. Inspect citations and the ranked results when validating responses.
- **Graph expansion** uses a static dependency graph and is approximate; it does not resolve every runtime call or dynamic behavior.
- **Index storage** is local files under `data/`; PostgreSQL stores repository metadata and status, not embedding vectors.
- **Embedding and chunking changes** require re-indexing repositories so chunks and vectors remain compatible.
- **No authentication** is implemented; the current UI/API is intended for local or trusted environments.
- **The dependency scan** checks declared versions only. When a file uses a range (`>=2.0`, `^4.17.0`) and there is no lockfile entry, the lowest allowed version is checked and marked *inferred*, which can over-report. Transitive dependencies are not scanned, only Python (`requirements*.txt`) and npm (`package.json`) are supported, and CVSS v4-only advisories show as *Unknown* severity. See [section 14](#14-dependency-security-analysis).

### ❌ Not Implemented

- Private repositories
- User accounts and authentication
- Automated verification that every generated citation supports its claim
- Source-code security scan (static analysis of the code itself; dependency scanning is covered in [section 14](#14-dependency-security-analysis))
- Streaming responses

---

## 13. Troubleshooting

| Symptom                                              | Cause                                                                 | Fix                                                                           |
| :--------------------------------------------------- | :-------------------------------------------------------------------- | :---------------------------------------------------------------------------- |
| Backend fails during startup                         | Database is unavailable or `DATABASE_URL` is invalid                | Check PostgreSQL is running and verify `backend/.env`                       |
| Browser shows a blank page or the old frontend       | Opening the HTML file directly, or an old build in `frontend/dist`  | Run `npm run dev` in `frontend/` and open `http://localhost:5173`       |
| `Failed to fetch` / API errors in the browser      | The FastAPI server is not running                                     | Start it from `backend/` with `uvicorn app.main:app --reload --port 8000` |
| CORS error in the browser console                    | Frontend opened on a port that does not proxy `/api`                | Use `http://localhost:5173` (Vite proxy) or `http://localhost:8000`       |
| `Could not establish connection` in the console    | A browser extension, not CodeSense                                    | Ignore it, or test in an incognito window                                     |
| `Repository not found` on `/status`              | Wrong `repo_id`                                                     | Run `GET /api/repositories` and copy the correct `id`                     |
| `Repository is not ready to be queried`            | Indexing still running                                                | Poll`/status` until `status` is `ready`                                 |
| Indexing appears stuck or fails                      | A clone, model, parsing, embedding, graph, or persistence step failed | Check `backend/logs/codesense.log` for the failed stage and run ID          |
| `git: command not found`                           | Git not on PATH                                                       | Install Git and restart the terminal                                          |
| Query unexpectedly uses another retrieval strategy   | `RETRIEVAL_MODE` differs from the intended mode                     | Check `backend/.env`, restart the backend, then inspect query logs          |
| Hybrid retrieval falls back to dense results         | BM25 data is missing or could not be loaded                           | Check the `bm25_load`/`bm25_rank` stages; re-index the repository         |
| Query returns a model or index error                 | Index metadata and available model/files are incompatible             | Re-index after checking the `index_load` and `model_load` log entries     |
| Out-of-memory during embedding of a large repository | The dense model is processing many chunks                             | Try a smaller repository or a lighter supported embedding model               |

### Pipeline Logs

The backend creates `backend/logs/codesense.log` automatically. Logs are
written to both the server console and a rotating UTF-8 file (10 MiB per file,
up to five backups). Each record includes a stage and, where applicable, a
repository ID, indexing run ID, query ID, and retrieval mode. Query text and
retrieved code snippets are not intentionally included in pipeline stage
messages.

To follow the log from PowerShell while running the app from the repository
root:

```powershell
Get-Content .\backend\logs\codesense.log -Wait
```

To enable debug-level logging, set the environment variable in the same shell
before starting the backend:

```powershell
$env:CODESENSE_LOG_LEVEL = "DEBUG"
Set-Location .\backend
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

For a query, search the log by its `query_id` and follow the stages from
`request` through `index_load`, `bm25_load`, `retrieve`, `graph_expand`, and
`answer_generation`. The retrieval record includes the selected mode and
whether dense ranking, BM25 ranking, filtering, deduplication, and fusion ran.
For indexing, find the `run_id` and inspect `clone`, `embedding_model_load`,
`chunking`, `embedding`, `graph`, `persist_index`, and BM25 stages in order.

To compare retrieval modes, change `RETRIEVAL_MODE` in `backend/.env` to one of
the [supported modes](#retrieval-modes), restart the backend, and ask the same
question against the same indexed repository. No re-index is required when
only the retrieval mode changes.

### Checking the Database Directly

```bash
psql -U postgres -d codesense_dev
```

```sql
SELECT id, name, status, stage, progress, chunk_count
FROM repositories
ORDER BY created_at DESC;
```

### Cleaning Up a Repository

Use the repository's **Delete** action in the sidebar. It removes the database
record, cloned source, and index files. Connect the repository again to create a
fresh index.

---

## 14. Dependency Security Analysis

The **Security** tab reports known vulnerabilities in a repository's third-party packages. It looks only at the dependencies a repository declares. It does not scan source code.

### 14.1 How It Works

```
Cloned repository (data/repos/<repo_id>)
        │
        ▼
Find manifests ── requirements*.txt, package.json (+ package-lock.json)
        │
        ▼
Parse ── package name, version, exact pin or range
        │
        ▼
OSV.dev ── one batch query, then one lookup per advisory
        │
        ▼
Score ── CVSS v3 base score → Critical / High / Medium / Low
        │
        ▼
Security tab ── table, summary counts, fix versions
```

1. **Find manifests.** The repository is searched up to four folders deep for `requirements*.txt`, files inside a `requirements/` folder, and `package.json`. Folders such as `node_modules`, `venv` and `.git` are skipped, and at most 25 files are read.
2. **Parse.** Python entries handle extras (`uvicorn[standard]`), environment markers, comments, hashes, and the `==`, `~=` and `>=` specifiers. npm entries cover `dependencies`, `devDependencies` and `optionalDependencies`. When a `package-lock.json` sits next to a `package.json`, its exact versions are used.
3. **Look up.** All packages are sent to OSV.dev in one batch request. OSV returns advisory IDs, and each distinct advisory is then fetched for its description, severity and fixed versions. Advisory details are cached in memory for one hour.
4. **Score.** OSV provides a CVSS vector string. The backend calculates the numeric base score (CVSS v3.0 and v3.1) and maps it to a severity band. Advisories without a v3 vector use the severity label GitHub supplies, or show as *Unknown*.
5. **Merge.** The same flaw often appears under several IDs (`PYSEC-…`, `GHSA-…`, `CVE-…`). These are merged into one row, keeping the record with the best severity data.

### 14.2 Severity Bands

| Severity | CVSS score                                   |
| :------- | :------------------------------------------- |
| Critical | 9.0 – 10.0                                  |
| High     | 7.0 – 8.9                                   |
| Medium   | 4.0 – 6.9                                   |
| Low      | 0.1 – 3.9                                   |
| Unknown  | No CVSS v3 score or severity label available |

### 14.3 How Versions Are Resolved

| Declared in the file                          | Version checked                    | Shown as                |
| :-------------------------------------------- | :--------------------------------- | :---------------------- |
| `requests==2.19.0`                          | `2.19.0`                         | exact                   |
| `django>=2.2`                               | `2.2` (lowest allowed)           | *inferred*            |
| `"lodash": "^4.17.0"` with a lockfile entry | version from `package-lock.json` | exact                   |
| `"lodash": "^4.17.0"` without a lockfile    | `4.17.0`                         | *inferred*            |
| `numpy` (no version)                        | not checked                        | listed as "not checked" |
| Git URLs, local paths, `-r other.txt`       | not checked                        | listed as "skipped"     |

Inferred versions can over-report, because pip or npm usually install a newer release than the lowest allowed one.

### 14.4 Limitations

- Only direct dependencies declared in the manifests are checked. Transitive dependencies are not.
- Only Python (`requirements*.txt`) and npm (`package.json`) are supported. Other files such as `pyproject.toml`, `Pipfile` or `yarn.lock` are ignored.
- A vulnerability database lists known issues only. An empty result does not prove the code is secure.
- CVSS v4-only advisories are not scored and appear as *Unknown* unless GitHub supplies a severity label.
- The scan needs outbound internet access to `api.osv.dev`. If OSV is unreachable, the endpoint returns a clear `503` message.

---

## Project Status

The application supports repository indexing and branch selection, file-based
dense and BM25 indexes, hybrid retrieval, graph-backed context, citations,
architecture/impact views, and dependency vulnerability checks. See
[Current Capabilities and Scope](#2-current-capabilities-and-scope) and
[What Works and What Does Not](#12-what-works-and-what-does-not) for current
behavior and limitations.
