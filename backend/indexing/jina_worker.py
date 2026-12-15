"""
Runs inside venv_jina (Python 3.11, transformers 4.37.0).
Usage: python jina_worker.py <in.json> <out.npy>
in.json: {"texts": [...]}   out.npy: float32 array (n, 768), L2-normalized.
"""
import json
import sys

import numpy as np
from sentence_transformers import SentenceTransformer

NAME = "jinaai/jina-embeddings-v2-base-code"


def main(in_path: str, out_path: str) -> None:
    texts = json.load(open(in_path, encoding="utf-8"))["texts"]
    model = SentenceTransformer(NAME, trust_remote_code=True)
    vecs = model.encode(texts, batch_size=16, normalize_embeddings=True, show_progress_bar=False)
    np.save(out_path, np.asarray(vecs, dtype=np.float32))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])