"""Qdrant: one collection of text chunks, told apart by payload `kind`.

  code      one per symbol at HEAD           {symbol, file, service}
  commit    one per (commit, changed file)   {sha, file}
  incident  one per past incident            {incident, fingerprint}
"""

import hashlib
import math
import os
import re
import uuid
import warnings
from typing import Protocol

from qdrant_client import QdrantClient, models

from .build import Graph

COLLECTION = os.getenv("QDRANT_COLLECTION", "rootfix")
MAX_CHARS = 2000  # a diff or function longer than this is cut; the model reads ~512 tokens anyway


class Embedder(Protocol):
    dim: int
    def passages(self, texts: list[str]) -> list[list[float]]: ...
    def query(self, text: str) -> list[float]: ...


class FastEmbedder:
    """Local ONNX model via fastembed; no API key, ~70 MB download on first use."""

    def __init__(self, model: str | None = None):
        from fastembed import TextEmbedding
        self.name = model or os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
        self.model = TextEmbedding(self.name)
        self.dim = len(self.query("x"))

    def passages(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self.model.passage_embed(texts)]

    def query(self, text: str) -> list[float]:
        return next(iter(self.model.query_embed([text]))).tolist()


class HashEmbedder:
    """Bag of words hashed into a fixed vector. Lexical only: for tests and as a
    no-download fallback, not for measuring retrieval quality."""
    name = "hash"

    def __init__(self, dim: int = 256):
        self.dim = dim

    def _embed(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for tok in re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower()):
            v[int.from_bytes(hashlib.md5(tok.encode()).digest()[:4], "big") % self.dim] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def passages(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def query(self, text: str) -> list[float]:
        return self._embed(text)


def embedder() -> Embedder:
    return HashEmbedder() if os.getenv("EMBED_MODEL") == "hash" else FastEmbedder()


def chunks(g: Graph) -> list[dict]:
    """The code and commit chunks of a repo: {key, text, payload}."""
    out = []
    for s in g.symbols:
        if s["removed"] or s["id"] not in g.sources:
            continue
        text = f"{s['file']} {s['name']} ({s['kind']})\n{g.sources[s['id']]}"
        out.append({"key": f"code:{s['id']}", "text": text[:MAX_CHARS],
                    "payload": {"kind": "code", "symbol": s["id"], "file": s["file"], "service": s["service"]}})
    for c in g.history:
        for fc in c.files:
            body = "\n".join(l for l in fc.patch.splitlines()
                             if not l.startswith(("diff --git", "index ", "--- ", "+++ ", "new file", "deleted file")))
            out.append({"key": f"commit:{c.sha}:{fc.path}", "text": f"{c.message}\n\n{fc.path}\n{body}"[:MAX_CHARS],
                        "payload": {"kind": "commit", "sha": c.sha, "file": fc.path}})
    return out


class Index:
    def __init__(self, emb: Embedder, client: QdrantClient | None = None):
        self.emb = emb
        self.client = client or QdrantClient(url=os.getenv("QDRANT_URL", "http://localhost:6333"))

    def reset(self) -> None:
        if self.client.collection_exists(COLLECTION):
            self.client.delete_collection(COLLECTION)
        self.client.create_collection(COLLECTION, vectors_config=models.VectorParams(
            size=self.emb.dim, distance=models.Distance.COSINE))
        with warnings.catch_warnings():  # local (in-memory) mode warns that it ignores payload indexes
            warnings.simplefilter("ignore")
            self.client.create_payload_index(COLLECTION, "kind", models.PayloadSchemaType.KEYWORD)

    def add(self, items: list[dict]) -> int:
        if not items:
            return 0
        vectors = self.emb.passages([c["text"] for c in items])
        self.client.upsert(COLLECTION, points=[
            models.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, c["key"])), vector=v,
                               payload={**c["payload"], "text": c["text"]})
            for c, v in zip(items, vectors)])
        return len(items)

    def search(self, text: str, kind: str, limit: int = 50) -> list[dict]:
        """Chunks of one kind nearest to text: [{score, ...payload}]"""
        res = self.client.query_points(
            COLLECTION, query=self.emb.query(text), limit=limit, with_payload=True,
            query_filter=models.Filter(must=[models.FieldCondition(key="kind", match=models.MatchValue(value=kind))]))
        return [{"score": p.score, **p.payload} for p in res.points]
