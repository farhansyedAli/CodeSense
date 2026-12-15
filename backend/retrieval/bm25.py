"""Pure-Python BM25 index for CodeSense code chunks."""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path

from retrieval.tokenizer import tokenize


def _chunk_index_text(chunk: dict) -> str:
    name = chunk.get("name", "") or ""
    code = (chunk.get("code", "") or "")[:2048]
    return f"{name} {name} {name}\n{code}"


class BM25Index:
    def __init__(
        self,
        N: int,
        avgdl: float,
        doc_lengths: list[int],
        df: dict[str, int],
        postings: dict[str, list[list[int]]],
        k1: float = 1.5,
        b: float = 0.75,
    ):
        self.N = N
        self.avgdl = avgdl
        self.doc_lengths = doc_lengths
        self.df = df
        self.postings = postings
        self.k1 = k1
        self.b = b

    @classmethod
    def build(cls, chunks: list[dict], k1: float = 1.5, b: float = 0.75) -> "BM25Index":
        doc_lengths: list[int] = []
        postings: dict[str, list[list[int]]] = {}
        df: dict[str, int] = {}

        for doc_id, chunk in enumerate(chunks):
            tf = Counter(tokenize(_chunk_index_text(chunk)))
            doc_lengths.append(sum(tf.values()))
            for term, count in tf.items():
                postings.setdefault(term, []).append([doc_id, count])
                df[term] = df.get(term, 0) + 1

        avgdl = (sum(doc_lengths) / len(chunks)) if chunks else 1.0
        return cls(len(chunks), avgdl, doc_lengths, df, postings, k1, b)

    def save(self, path: str) -> None:
        data = {
            "version": 1,
            "N": self.N,
            "avgdl": self.avgdl,
            "doc_lengths": self.doc_lengths,
            "df": self.df,
            "postings": self.postings,
            "k1": self.k1,
            "b": self.b,
        }
        Path(path).write_text(json.dumps(data, separators=(",", ":")))

    @classmethod
    def load(cls, path: str) -> "BM25Index":
        data = json.loads(Path(path).read_text())
        return cls(
            N=data["N"],
            avgdl=data["avgdl"],
            doc_lengths=data["doc_lengths"],
            df=data["df"],
            postings=data["postings"],
            k1=data.get("k1", 1.5),
            b=data.get("b", 0.75),
        )

    def query(self, query_text: str, top_k: int = 20) -> list[tuple[int, float]]:
        q_tokens = tokenize(query_text)
        if not q_tokens or self.N == 0:
            return []

        scores = [0.0] * self.N
        for term in set(q_tokens):
            if term not in self.postings:
                continue
            n_t = self.df[term]
            idf = math.log((self.N - n_t + 0.5) / (n_t + 0.5) + 1.0)
            for doc_id, tf in self.postings[term]:
                dl = self.doc_lengths[doc_id]
                numerator = tf * (self.k1 + 1.0)
                denominator = tf + self.k1 * (1.0 - self.b + self.b * dl / self.avgdl)
                scores[doc_id] += idf * (numerator / denominator)

        ranked = sorted(enumerate(scores), key=lambda item: item[1], reverse=True)
        return [(idx, float(score)) for idx, score in ranked[:top_k] if score > 0]
