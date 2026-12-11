"""Kho trí nhớ các cuộc họp: chia bản chép lời thành đoạn, lưu Postgres + pgvector, tìm lại.

Ba cách tìm (để so trong bộ chấm):
- `vector`: theo ý nghĩa (embedding, khoảng cách cosine).
- `text`: theo từ khoá (tsvector trên chữ đã bỏ dấu, OR các âm tiết, xếp bằng ts_rank_cd).
- `hybrid`: gộp hai danh sách trên bằng Reciprocal Rank Fusion.
"""

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol

import psycopg
from openai import OpenAI

from meety.text import search_terms

DIM = 1536
Mode = Literal["vector", "text", "hybrid"]

SCHEMA_SQL = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS bot;
CREATE TABLE IF NOT EXISTS bot.meetings (
    id text PRIMARY KEY,
    title text NOT NULL,
    held_on date NOT NULL
);
CREATE TABLE IF NOT EXISTS bot.utterances (
    meeting_id text NOT NULL REFERENCES bot.meetings (id) ON DELETE CASCADE,
    idx integer NOT NULL,
    speaker text,
    start_s real NOT NULL,
    end_s real NOT NULL,
    text text NOT NULL,
    PRIMARY KEY (meeting_id, idx)
);
CREATE TABLE IF NOT EXISTS bot.chunks (
    id bigserial PRIMARY KEY,
    meeting_id text NOT NULL REFERENCES bot.meetings (id) ON DELETE CASCADE,
    first_idx integer NOT NULL,
    last_idx integer NOT NULL,
    start_s real NOT NULL,
    end_s real NOT NULL,
    text text NOT NULL,
    embedding vector({DIM}) NOT NULL,
    tsv tsvector NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_tsv ON bot.chunks USING gin (tsv);
"""


@dataclass(frozen=True)
class Utterance:
    speaker: str
    start_s: float
    end_s: float
    text: str


@dataclass(frozen=True)
class Chunk:
    first_idx: int
    last_idx: int
    start_s: float
    end_s: float
    text: str


@dataclass(frozen=True)
class Hit:
    meeting_id: str
    title: str
    held_on: date
    first_idx: int
    last_idx: int
    start_s: float
    end_s: float
    text: str
    score: float


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class OpenAIEmbedder:
    def __init__(self, model: str = "text-embedding-3-small", api_key: str | None = None) -> None:
        self.model = model
        self._client = OpenAI(api_key=api_key, max_retries=6)
        self.tokens = 0

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        response = self._client.embeddings.create(model=self.model, input=list(texts))
        self.tokens += response.usage.total_tokens
        return [d.embedding for d in response.data]


class HashEmbedder:
    """Embedding giả cho test: túi âm tiết băm vào DIM chiều. Không gọi API."""

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * DIM
            for word in search_terms(text):
                vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIM] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


def chunk_utterances(utterances: list[Utterance], size: int = 3, stride: int = 2) -> list[Chunk]:
    """Cửa sổ `size` lượt nói, trượt `stride` lượt (gối nhau một lượt để không cắt mất ý)."""
    chunks = []
    for start in range(0, max(len(utterances) - size + stride, 1), stride):
        window = utterances[start : start + size]
        if not window:
            break
        chunks.append(
            Chunk(
                first_idx=start,
                last_idx=start + len(window) - 1,
                start_s=window[0].start_s,
                end_s=window[-1].end_s,
                text="\n".join(f"[{u.speaker}] {u.text}" for u in window),
            )
        )
    return chunks


def rrf(rankings: list[list[int]], k: int = 60) -> list[int]:
    """Reciprocal Rank Fusion: gộp nhiều danh sách id đã xếp hạng."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda item: -scores[item])


def _vector(values: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in values) + "]"


class MemoryStore:
    def __init__(self, conninfo: str, embedder: Embedder) -> None:
        self.conninfo = conninfo
        self.embedder = embedder

    def setup(self) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute(SCHEMA_SQL)

    def add_meeting(
        self, meeting_id: str, title: str, held_on: date, utterances: list[Utterance]
    ) -> int:
        """Lưu (hoặc lưu lại) một cuộc họp; trả số đoạn đã tạo."""
        chunks = chunk_utterances(utterances)
        # tiêu đề và ngày đi kèm mỗi đoạn để câu hỏi kiểu "cuộc họp Tết" cũng tìm ra
        header = f"{title} ({held_on:%d/%m/%Y})"
        vectors = self.embedder.embed([f"{header}\n{c.text}" for c in chunks])
        with psycopg.connect(self.conninfo) as conn:
            conn.execute("DELETE FROM bot.meetings WHERE id = %s", (meeting_id,))
            conn.execute(
                "INSERT INTO bot.meetings VALUES (%s, %s, %s)", (meeting_id, title, held_on)
            )
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO bot.utterances VALUES (%s, %s, %s, %s, %s, %s)",
                    [
                        (meeting_id, i, u.speaker, u.start_s, u.end_s, u.text)
                        for i, u in enumerate(utterances)
                    ],
                )
                cur.executemany(
                    "INSERT INTO bot.chunks (meeting_id, first_idx, last_idx, start_s, end_s, "
                    "text, embedding, tsv) VALUES (%s, %s, %s, %s, %s, %s, %s::vector, "
                    "to_tsvector('simple', %s))",
                    [
                        (
                            meeting_id, c.first_idx, c.last_idx, c.start_s, c.end_s, c.text,
                            _vector(v), " ".join(search_terms(f"{header} {c.text}")),
                        )
                        for c, v in zip(chunks, vectors, strict=True)
                    ],
                )  # fmt: skip
        return len(chunks)

    def search(
        self,
        query: str,
        k: int = 6,
        mode: Mode = "hybrid",
        date_from: date | None = None,
        date_to: date | None = None,
        query_vector: Sequence[float] | None = None,
    ) -> list[Hit]:
        where = "TRUE"
        params: list = []
        if date_from:
            where += " AND m.held_on >= %s"
            params.append(date_from)
        if date_to:
            where += " AND m.held_on <= %s"
            params.append(date_to)
        pool = max(k * 4, 20)
        base = (
            "SELECT c.id, c.meeting_id, m.title, m.held_on, c.first_idx, c.last_idx, "
            "c.start_s, c.end_s, c.text FROM bot.chunks c JOIN bot.meetings m "
            f"ON m.id = c.meeting_id WHERE {where}"
        )
        rows: dict[int, tuple] = {}
        rankings: list[list[int]] = []
        with psycopg.connect(self.conninfo) as conn:
            if mode in ("vector", "hybrid"):
                vec = query_vector or self.embedder.embed([query])[0]
                found = conn.execute(
                    f"{base} ORDER BY c.embedding <=> %s::vector LIMIT {pool}",
                    [*params, _vector(vec)],
                ).fetchall()
                rankings.append([r[0] for r in found])
                rows.update({r[0]: r for r in found})
            terms = search_terms(query)
            if mode in ("text", "hybrid") and terms:
                tsquery = " | ".join(terms)
                found = conn.execute(
                    f"{base} AND c.tsv @@ to_tsquery('simple', %s) "
                    f"ORDER BY ts_rank_cd(c.tsv, to_tsquery('simple', %s)) DESC LIMIT {pool}",
                    [*params, tsquery, tsquery],
                ).fetchall()
                rankings.append([r[0] for r in found])
                rows.update({r[0]: r for r in found})
        order = rrf(rankings) if mode == "hybrid" else (rankings[0] if rankings else [])
        hits = []
        for rank, chunk_id in enumerate(order[:k], start=1):
            r = rows[chunk_id]
            hits.append(Hit(r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], 1.0 / rank))
        return hits
