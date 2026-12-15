"""
LLM answer generation for CodeSense.

Takes the user's question plus the retrieved code chunks and asks Groq to
write a grounded, formatted answer. Every failure path returns None so the
caller can fall back to the deterministic template answer instead of
returning a 500 to the user.
"""

import asyncio
import logging
from typing import Any, Optional

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_groq import ChatGroq

from app.config import settings
from app.services.diagram_service import (
    DIAGRAM_PROMPT, fix_citations, insert_diagram, parse_diagram_reply, quality_problems,
    strip_diagrams, wants_diagram,
)

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are CodeSense, an assistant that helps developers understand an unfamiliar Python codebase.

You will receive a question and a numbered list of code snippets retrieved from the repository. Each snippet has a file path and a line range. Some snippets may include a `related:` line showing their callers and callees extracted from the AST call graph; use these to explain how the code is wired.

Rules:
1. Answer ONLY using the provided snippets. Do not invent files, functions, or behaviour that the snippets do not show.
2. If the snippets do not contain enough information to answer, say so plainly and mention what the snippets do cover. Do not guess.
3. Cite sources inline as `path/to/file.py:START-END` right after each claim they support. Use only the paths and line ranges given in the snippets.
4. Be concise and direct. Start with the answer, then briefly explain how the code works.
5. Format with Markdown: short paragraphs or bullet points, `inline code` for identifiers, and fenced code blocks only for short excerpts that help the explanation. Do not paste whole snippets.
6. Do not draw diagrams and do not add a "Diagram" heading; a diagram is added separately when it helps."""

# per-snippet character limit for the diagram call
DIAGRAM_CHUNK_CHARS = 1200

_llm: Optional[ChatGroq] = None
_diagram_llm: Optional[Any] = None


def _get_llm() -> Optional[ChatGroq]:
    """Create the Groq client once and reuse it. Returns None if no API key is set."""
    global _llm
    if not settings.groq_api_key:
        return None
    if _llm is None:
        _llm = ChatGroq(
            model=settings.groq_model,
            api_key=settings.groq_api_key,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
            timeout=settings.llm_timeout_seconds,
            max_retries=1,
        )
    return _llm


def _get_diagram_llm():
    """A second client for diagrams that must reply with a JSON object."""
    global _diagram_llm
    if not settings.groq_api_key:
        return None
    if _diagram_llm is None:
        _diagram_llm = ChatGroq(
            model=settings.groq_model,
            api_key=settings.groq_api_key,
            temperature=0.2,
            max_tokens=2500,
            timeout=settings.llm_timeout_seconds,
            max_retries=1,
        ).bind(response_format={"type": "json_object"})
    return _diagram_llm


def build_context(chunks: list[dict[str, Any]], limit: Optional[int] = None) -> str:
    """Format retrieved chunks into a numbered context block for the prompt.

    A chunk may carry an optional `graph` dict with `callers` and `callees`
    (short names) — rendered as a `related:` line under the header.
    """
    limit = limit or settings.llm_max_chunk_chars
    parts = []
    for i, c in enumerate(chunks, start=1):
        code = c.get("code", "") or ""
        if len(code) > limit:
            code = code[:limit] + "\n# ... (truncated)"
        header = (
            f"[{i}] {c['file']}:{c['start_line']}-{c['end_line']} "
            f"({c['chunk_type']} `{c['name']}`)"
        )
        graph = c.get("graph") or {}
        callers = graph.get("callers") or []
        callees = graph.get("callees") or []
        if callers or callees:
            parts_related = []
            if callers:
                parts_related.append(f"called by {', '.join(callers)}")
            if callees:
                parts_related.append(f"calls {', '.join(callees)}")
            header += "\nrelated: " + "; ".join(parts_related)
        parts.append(f"{header}\n```python\n{code}\n```")
    return "\n\n".join(parts)


def _extract_text(content: Any) -> str:
    """LangChain message content is usually a str, but can be a list of parts."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        texts = []
        for part in content:
            if isinstance(part, str):
                texts.append(part)
            elif isinstance(part, dict) and part.get("type") == "text":
                texts.append(part.get("text", ""))
        return "".join(texts).strip()
    return ""


async def generate_answer(
    question: str, chunks: list[dict[str, Any]]
) -> Optional[str]:
    """
    Ask the LLM to answer `question` using `chunks`.

    Each chunk dict needs: file, start_line, end_line, name, chunk_type, code.
    Returns the answer text, or None if the LLM is unavailable or fails.
    """
    if not chunks:
        return None

    llm = _get_llm()
    if llm is None:
        logger.warning("GROQ_API_KEY is not set; using fallback answer.")
        return None

    question_block = (
        f"Question: {question}\n\n"
        f"Retrieved code snippets:\n\n{build_context(chunks)}"
    )
    # The diagram call gets shorter snippets: it needs the structure, not every
    # line, and this keeps the two requests within Groq's token limits.
    diagram_block = (
        f"Question: {question}\n\n"
        f"Retrieved code snippets:\n\n{build_context(chunks, limit=DIAGRAM_CHUNK_CHARS)}"
    )

    # The answer and the diagram are written by two separate calls that run at
    # the same time, so adding a diagram does not make the answer slower.
    answer, spec = await asyncio.gather(
        _ask_answer(llm, question_block),
        generate_diagram(diagram_block),
    )
    if not answer:
        return None
    answer = fix_citations(strip_diagrams(answer), chunks)
    if not spec and wants_diagram(question):
        # The snippets alone were not enough: draw what the finished answer explains.
        logger.warning("No diagram from the snippets; trying again with the answer.")
        spec = await generate_diagram(diagram_block, answer=answer)
    if spec:
        answer = insert_diagram(answer, spec)
    return answer


async def _ask_answer(llm: ChatGroq, question_block: str) -> Optional[str]:
    messages = [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=question_block)]
    try:
        response = await llm.ainvoke(messages)
    except Exception:
        logger.exception("Groq call failed; using fallback answer.")
        return None
    return _extract_text(response.content) or None


async def generate_diagram(question_block: str, answer: Optional[str] = None) -> Optional[dict]:
    """
    Ask the LLM for a diagram of the code in question_block.
    Returns a cleaned diagram spec, or None when no diagram helps or anything fails.
    A failed diagram never affects the answer itself.
    """
    llm = _get_diagram_llm()
    if llm is None:
        return None
    content = question_block
    if answer:
        content += (
            "\n\nThis answer will be shown next to the diagram:\n\n" + answer +
            "\n\nDraw the flow or structure this answer explains. You may use names from the "
            "answer as well as the snippets. Do not return null."
        )
    messages = [SystemMessage(content=DIAGRAM_PROMPT), HumanMessage(content=content)]
    try:
        try:
            response = await llm.ainvoke(messages)
        except Exception:
            # some models do not support strict JSON mode; ask again without it
            logger.info("JSON mode failed for the diagram call; retrying without it.")
            response = await _get_llm().ainvoke(messages)
        reply = _extract_text(response.content)
        spec = parse_diagram_reply(reply)
        problems = quality_problems(spec) if spec else []
        if problems:
            # too plain: ask once more, saying exactly what is missing
            messages += [
                AIMessage(content=reply),
                HumanMessage(content=(
                    "This diagram is too plain because " + "; ".join(problems) + ". "
                    "Redo it following the quality rules and the examples, using the same snippets. "
                    "Return only the JSON object."
                )),
            ]
            response = await llm.ainvoke(messages)
            better = parse_diagram_reply(_extract_text(response.content))
            if better and len(quality_problems(better)) < len(problems):
                spec = better
            if quality_problems(spec):
                logger.warning("Diagram is still plain: %s", "; ".join(quality_problems(spec)))
        elif spec is None:
            logger.warning("Diagram model returned no usable diagram: %s", (reply or "")[:200])
    except Exception as exc:
        logger.warning("Diagram call failed (%s); answering without a diagram.", exc)
        return None
    return spec
