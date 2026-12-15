"""
Embedding model registry for CodeSense.

    from indexing.embedder import load_embedding_model
    model = load_embedding_model("all-MiniLM-L6-v2")
    vecs = model.encode(["def add(a, b): ..."])          # (n, dim), L2-normalized
    qvecs = model.encode_queries(["function that sums"])  # query-side prefix applied
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ModelSpec:
    name: str
    loader: str            # "sentence_transformers" | "unixcoder"
    dim: int
    size_mb: int           # approximate size on disk
    note: str
    query_prefix: str = ""  # prepended to queries only, never to code chunks
    venv: str = ""     # for loader == "subprocess_venv": folder under backend/
    worker: str = ""   # worker script under backend/indexing/


REGISTRY: dict[str, ModelSpec] = {
    "all-MiniLM-L6-v2": ModelSpec(
        "all-MiniLM-L6-v2", "sentence_transformers", 384, 90,
        "Current baseline (general-purpose text model).",
    ),
    "microsoft/unixcoder-base": ModelSpec(
        "microsoft/unixcoder-base", "unixcoder", 768, 500,
        "Code model; <encoder-only> prefix + mean pooling.",
    ),
    "BAAI/bge-small-en-v1.5": ModelSpec(
        "BAAI/bge-small-en-v1.5", "sentence_transformers", 384, 130,
        "BGE small, general retrieval. Queries use an instruction prefix.",
        query_prefix="Represent this sentence for searching relevant passages: ",
    ),
        "microsoft/graphcodebert-base": ModelSpec(
        "microsoft/graphcodebert-base", "roberta_cls", 768, 500,
        "RoBERTa-style code model; CLS pooling (mean pooling was degenerate).",
    ),
        "jinaai/jina-embeddings-v2-base-code": ModelSpec(
        "jinaai/jina-embeddings-v2-base-code", "subprocess_venv", 768, 600,
        "Code model; needs transformers 4.37 + Python 3.11, so runs in venv_jina via subprocess.",
        venv="venv_jina", worker="jina_worker.py",
    ),
}

# Models evaluated on paper and dropped before testing (sizes from Hugging Face
# metadata, 2026-11). Both exceed the 2 GB free-tier RAM limit.
DROPPED: dict[str, str] = {
    "BAAI/bge-code-v1": "1.54B params, 6.19 GB of files; ~6 GB RAM in float32.",
    "nomic-ai/nomic-embed-code": "7.07B params, 28.3 GB of files; ~28 GB RAM in float32.",
}


def _normalize(x: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(x, axis=1, keepdims=True)
    return (x / np.clip(norms, 1e-12, None)).astype(np.float32)


class SentenceTransformerEmbedder:
    def __init__(self, spec: ModelSpec):
        from sentence_transformers import SentenceTransformer
        self.spec = spec
        self.model = SentenceTransformer(spec.name)

    @property
    def tokenizer(self):
        """Tokenizer of the underlying model (the chunker needs it)."""
        return self.model.tokenizer

    def encode(self, texts: list[str], batch_size: int = 32) -> np.ndarray:
        out = self.model.encode(
            texts, batch_size=batch_size, show_progress_bar=False,
            convert_to_numpy=True,
        )
        return _normalize(np.asarray(out))

    def encode_queries(self, texts: list[str], batch_size: int = 32) -> np.ndarray:
        return self.encode([self.spec.query_prefix + t for t in texts], batch_size)


class UniXcoderEmbedder:
    """UniXcoder: [CLS] <encoder-only> [SEP] tokens [SEP], then mean pooling."""

    def __init__(self, spec: ModelSpec, max_length: int = 512):
        import torch
        from transformers import AutoModel, AutoTokenizer
        self.spec = spec
        self.max_length = max_length
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(spec.name)
        self.model = AutoModel.from_pretrained(spec.name).eval()

    def _ids(self, text: str) -> list[int]:
        t = self.tok
        tokens = t.tokenize(text)[: self.max_length - 4]
        tokens = [t.cls_token, "<encoder-only>", t.sep_token] + tokens + [t.sep_token]
        return t.convert_tokens_to_ids(tokens)

    def encode(self, texts: list[str], batch_size: int = 16) -> np.ndarray:
        torch = self.torch
        pad = self.tok.pad_token_id
        chunks = []
        for i in range(0, len(texts), batch_size):
            batch = [self._ids(x) for x in texts[i : i + batch_size]]
            width = max(len(b) for b in batch)
            ids = torch.tensor([b + [pad] * (width - len(b)) for b in batch])
            mask = (ids != pad).unsqueeze(-1)
            with torch.no_grad():
                hidden = self.model(input_ids=ids, attention_mask=mask.squeeze(-1)).last_hidden_state
            pooled = (hidden * mask).sum(1) / mask.sum(1)
            chunks.append(pooled.cpu().numpy())
        return _normalize(np.concatenate(chunks))

    def encode_queries(self, texts: list[str], batch_size: int = 16) -> np.ndarray:
        return self.encode(texts, batch_size)

class RobertaClsEmbedder:
    """GraphCodeBERT-style encoder: CLS-token pooling (mean pooling was degenerate)."""

    def __init__(self, spec: ModelSpec, max_length: int = 512):
        import torch
        from transformers import AutoModel, AutoTokenizer
        self.spec = spec
        self.max_length = max_length
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(spec.name)
        self.model = AutoModel.from_pretrained(spec.name).eval()

    def encode(self, texts: list[str], batch_size: int = 16) -> np.ndarray:
        torch = self.torch
        chunks = []
        for i in range(0, len(texts), batch_size):
            enc = self.tok(
                texts[i : i + batch_size], padding=True, truncation=True,
                max_length=self.max_length, return_tensors="pt",
            )
            with torch.no_grad():
                hidden = self.model(**enc).last_hidden_state
            chunks.append(hidden[:, 0, :].cpu().numpy())
        return _normalize(np.concatenate(chunks))

    def encode_queries(self, texts: list[str], batch_size: int = 16) -> np.ndarray:
        return self.encode(texts, batch_size)

class SubprocessVenvEmbedder:
    """Runs a model in a separate venv (needed when its dependencies conflict).

    Each encode() call starts the worker, so the model reloads every time.
    Pass big batches, not single texts. Fine for evaluation; not for serving.
    """

    def __init__(self, spec: ModelSpec):
        import sys
        from pathlib import Path
        self.spec = spec
        backend = Path(__file__).resolve().parent.parent
        sub = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
        self.python = backend / spec.venv / sub
        self.worker = Path(__file__).resolve().parent / spec.worker
        if not self.python.exists():
            raise FileNotFoundError(f"{self.python} not found. Create {spec.venv} first.")

    def encode(self, texts: list[str], batch_size: int = 16) -> np.ndarray:
        import json, subprocess, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            inp, out = Path(tmp) / "in.json", Path(tmp) / "out.npy"
            inp.write_text(json.dumps({"texts": texts}), encoding="utf-8")
            r = subprocess.run(
                [str(self.python), str(self.worker), str(inp), str(out)],
                capture_output=True, text=True,
            )
            if r.returncode != 0:
                raise RuntimeError(f"{self.spec.name} worker failed:\n{r.stderr[-800:]}")
            return np.load(out)

    def encode_queries(self, texts: list[str], batch_size: int = 16) -> np.ndarray:
        return self.encode(texts, batch_size)


_LOADERS = {
    "sentence_transformers": SentenceTransformerEmbedder,
    "unixcoder": UniXcoderEmbedder,
    "roberta_cls": RobertaClsEmbedder,
    "subprocess_venv": SubprocessVenvEmbedder,
}


def load_embedding_model(name: str):
    if name not in REGISTRY:
        raise ValueError(f"Unknown model '{name}'. Available: {list(REGISTRY)}")
    spec = REGISTRY[name]
    return _LOADERS[spec.loader](spec)