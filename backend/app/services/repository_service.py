import asyncio
import logging
import uuid
from datetime import datetime
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models import Repository
from indexing.pipeline import INDEXES_DIR, REPOS_DIR, index_repository, remove_dir
from indexing.github_url import parse_github_url

ACTIVE_STATUSES = ("pending", "indexing")
logger = logging.getLogger(__name__)


def _repo_name_from_url(url: str) -> str:
    """Extract 'owner/name' from a GitHub repository or branch URL."""
    return parse_github_url(url).name


def normalize_url(url: str) -> str:
    """Canonicalize a repository URL while preserving its selected branch."""
    return parse_github_url(url).canonical_url


async def find_by_url(db: AsyncSession, url: str) -> Repository | None:
    """Find the record for this repository and branch, not another branch."""
    target_url = normalize_url(url)
    name = _repo_name_from_url(url).lower()
    result = await db.execute(
        select(Repository)
        .where(func.lower(Repository.name) == name)
        .order_by(Repository.created_at.desc())
    )
    for repo in result.scalars():
        try:
            if normalize_url(repo.url) == target_url:
                return repo
        except ValueError:
            continue
    return None


async def reset_for_reindex(db: AsyncSession, repo: Repository) -> Repository:
    """Put an existing record back to 'pending' so the same row is re-indexed."""
    repo.status = "pending"
    repo.stage = None
    repo.progress = 0
    repo.error_message = None
    await db.commit()
    await db.refresh(repo)
    return repo


async def delete_repository(db: AsyncSession, repo: Repository) -> None:
    """Delete the DB record plus the cloned source and the index files on disk."""
    repo_id = repo.id
    await db.delete(repo)
    await db.commit()
    for folder in (REPOS_DIR / repo_id, INDEXES_DIR / repo_id):
        if folder.exists():
            remove_dir(folder)


async def create_repository(db: AsyncSession, url: str) -> Repository:
    """Insert a new repository record with status 'pending'."""
    normalized_url = normalize_url(url)
    repo_id = str(uuid.uuid4())
    repo = Repository(
        id=repo_id,
        url=normalized_url,
        name=_repo_name_from_url(url),
        status="pending",
        progress=0,
    )
    db.add(repo)
    await db.commit()
    await db.refresh(repo)
    return repo


async def get_repository(db: AsyncSession, repo_id: str) -> Repository | None:
    result = await db.execute(select(Repository).where(Repository.id == repo_id))
    return result.scalar_one_or_none()


async def list_repositories(db: AsyncSession) -> list[Repository]:
    result = await db.execute(
        select(Repository).order_by(Repository.created_at.desc())
    )
    return list(result.scalars().all())


async def run_indexing(repo_id: str, url: str) -> None:
    """
    Background task: run the pipeline and update the DB as it progresses.

    This function opens its own DB session because background tasks run
    after the request session has been closed.
    """
    run_id = uuid.uuid4().hex[:12]
    context = {"repo_id": repo_id, "run_id": run_id}
    logger.info("Repository indexing task started", extra={**context, "stage": "starting"})

    try:
        async with async_session() as db:
            repo = await get_repository(db, repo_id)
            if not repo:
                logger.warning(
                    "Repository row missing; indexing task will not run",
                    extra={**context, "stage": "starting"},
                )
                return
            repo.status = "indexing"
            repo.stage = "starting"
            repo.progress = 1
            await db.commit()
    except Exception:
        logger.exception("Could not mark repository as indexing", extra=context)
        raise

    loop = asyncio.get_running_loop()

    def report_progress_write(future, stage: str):
        try:
            future.result()
        except Exception as exc:
            logger.error(
                "Could not persist indexing progress stage=%s",
                stage,
                exc_info=(type(exc), exc, exc.__traceback__),
                extra={**context, "stage": stage},
            )

    def on_progress(stage: str, percent: int):
        logger.info(
            "Indexing progress stage=%s percent=%s",
            stage,
            percent,
            extra={**context, "stage": stage},
        )
        future = asyncio.run_coroutine_threadsafe(
            _update_progress(repo_id, stage, percent), loop
        )
        future.add_done_callback(lambda completed: report_progress_write(completed, stage))

    try:
        summary = await asyncio.to_thread(
            index_repository, repo_id, url, on_progress, run_id=run_id
        )

        async with async_session() as db:
            repo = await get_repository(db, repo_id)
            if repo:
                repo.status = "ready"
                repo.stage = "complete"
                repo.progress = 100
                repo.chunk_count = summary["chunk_count"]
                repo.indexed_at = datetime.utcnow()
                await db.commit()
        logger.info(
            "Repository indexing task completed chunks=%s graph_nodes=%s "
            "graph_edges=%s skipped_files=%s",
            summary["chunk_count"],
            summary["graph_nodes"],
            summary["graph_edges"],
            len(summary["skipped_files"]),
            extra={**context, "stage": "complete"},
        )

    except Exception as exc:
        logger.exception("Repository indexing task failed", extra={**context, "stage": "error"})
        try:
            async with async_session() as db:
                repo = await get_repository(db, repo_id)
                if repo:
                    repo.status = "failed"
                    repo.stage = "error"
                    repo.error_message = str(exc)[:500]
                    await db.commit()
        except Exception:
            logger.exception(
                "Could not persist failed indexing status",
                extra={**context, "stage": "error"},
            )
            raise


async def _update_progress(repo_id: str, stage: str, percent: int) -> None:
    async with async_session() as db:
        repo = await get_repository(db, repo_id)
        if repo:
            repo.stage = stage
            repo.progress = percent
            await db.commit()
        else:
            logger.warning(
                "Repository row missing while updating progress",
                extra={"repo_id": repo_id, "stage": stage},
            )