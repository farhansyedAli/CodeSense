# Debugging Repository Indexing and Retrieval

This note records the branch-selection fix and the retrieval checks performed
in this session. It does not describe unrelated worktree changes.

## GitHub branch selection

The connect dialog now preserves URLs in the form
`https://github.com/<owner>/<repo>/tree/<branch>`. The backend parses and
canonicalizes the URL, uses the repository and branch together when looking up
an existing record, and clones a selected branch with `git clone --branch
<branch> --single-branch`. The repository record keeps the canonical branch
URL, so re-indexing that record uses the same branch. A repository URL without
`/tree/<branch>` continues to use the GitHub default branch.

The sidebar displays the selected branch and includes it in repository
filtering. Branch names containing `/` must be URL-encoded (for example,
`/tree/feature%2Fsearch`); an unencoded slash is ambiguous with a subdirectory
path and is rejected. Root branch URLs with a trailing slash are accepted.
Subdirectory URLs such as `/tree/main/backend` are not supported.

Relevant implementation and tests:

- URL parsing: [`backend/indexing/github_url.py`](../indexing/github_url.py)
- Repository matching: [`backend/app/services/repository_service.py`](../app/services/repository_service.py)
- Clone selection: [`backend/indexing/pipeline.py`](../indexing/pipeline.py)
- Connect endpoint: [`backend/app/routers/repositories.py`](../app/routers/repositories.py)
- Frontend URL handling and branch display: [`frontend/src/lib/utils.js`](../../frontend/src/lib/utils.js), [`frontend/src/components/Sidebar.jsx`](../../frontend/src/components/Sidebar.jsx)
- Regression tests: [`backend/tests/test_github_url.py`](../tests/test_github_url.py), [`frontend/tests/utils.test.js`](../../frontend/tests/utils.test.js)

## Verify the selected branch and index

After connecting a branch URL, take its repository ID from the app and check
the saved metadata and clone:

```powershell
$id = "<repository-id>"
Get-Content ".\data\indexes\$id\metadata.json" -Raw | ConvertFrom-Json
git -C ".\data\repos\$id" branch --show-current
git -C ".\data\repos\$id" rev-parse HEAD
```

The branch in the clone should match the requested branch. The index metadata's
`repo_url` should retain `/tree/<branch>`. Compare the commit with the intended
remote branch commit when confirming which revision was indexed. Connecting a
different branch creates a separate repository record; re-indexing an existing
record uses its saved URL.

## Check retrieval quality for a query

The API uses `settings.retrieval_mode` (default: `hybrid_full`) and sends the
top five ranked chunks to answer generation, with graph neighbors added when
available. Supported modes are `dense_only`, `dense_filtered`, `bm25_only`,
`hybrid`, `hybrid_filtered`, and `hybrid_full`.

To select a mode for a local backend run, set the environment variable before
starting the server from `backend/`:

```powershell
$env:RETRIEVAL_MODE = "dense_only"
.\venv\Scripts\python.exe -c "from app.config import settings; print(settings.retrieval_mode)"
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000 --log-level debug
```

Restart the server after changing the mode. Use the same repository ID and
question when comparing modes. The persisted `bm25.json` must exist for BM25
and hybrid retrieval; dense-only modes do not require it.

Before judging the generated prose, inspect the `/api/query` response:

- `citations` and `top_results` show the ranked source locations. For a
  retrieval-mechanism question, check whether results include
  `backend/retrieval/pipeline.py`, `backend/retrieval/bm25.py`, and
  `backend/retrieval/fusion.py`.
- `graph_used` indicates whether graph context was attached.
- `answer_source` is `fallback` if answer generation was unavailable; the
  fallback only reports the top result's location.

The query response does not currently return the active retrieval mode.
Confirm it from `settings.retrieval_mode` at server startup. The retrieval
pipeline also does not currently emit per-stage query logs. To localize poor
rankings, temporarily log the selected mode, candidate counts before and after
filtering, dense and BM25 rankings, RRF weights and output, and final paths,
line ranges, and scores in
[`backend/retrieval/pipeline.py`](../retrieval/pipeline.py). In
[`backend/app/routers/query.py`](../app/routers/query.py), log the returned
ranked locations, `graph_used`, and `answer_source`. Log locations and scores,
not API keys or entire code chunks.

An offline replay against the `prototype_1` index for “Explain the Retrieval
mechanism” ranked evaluation-script chunks first in `hybrid_full`; the API
router and retrieval implementation appeared lower in the top results. This
explains why an answer can discuss the evaluation harness while omitting
details implemented in the retrieval package. It is evidence about that query
and index, not a general retrieval-quality benchmark.

## Run regression checks

From the repository root in PowerShell:

```powershell
.\backend\venv\Scripts\python.exe -m pytest backend\tests -rs
node --test frontend\tests\utils.test.js
```

The session run reported 21 backend tests passed and 61 skipped because the
Flask clone fixture expected by `backend/tests/test_chunker.py` was absent. All
four frontend URL/branch tests passed. The frontend production build also
succeeded; Vite reported its existing large-chunk warning.