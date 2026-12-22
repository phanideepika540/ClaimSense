"""Clause search: in-process BM25 over data/clauses.jsonl (DECISIONS.md 2026-12-03).

Deterministic and auditable. `ClauseSearch` is created per request and records every clause ID
it returns; the output guard only accepts clause citations from that record.

Source: DECISIONS.md 2026-12-03 "Clause retrieval is in-process BM25, not a managed vector store";
architecture.md flow 8 ("Code records every retrieved clause ID for the guard") and "Box by box" (Clause search);
success-criteria.md guardrail 4; risk-register.md #2.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..config import SETTINGS

_TOK = re.compile(r"[a-z0-9]+")
_STOP = set("a an and or the of to in on for by is are be with your you we our any as at it its this that "
            "if not no from which such shown".split())


def tokenize(text: str) -> list[str]:
    """Lower-case words and numbers, minus common stop words."""
    return [t for t in _TOK.findall(text.lower()) if t not in _STOP]


@dataclass(frozen=True)
class Clause:
    """One policy clause from data/clauses.jsonl (the synthetic 31-clause corpus)."""
    clause_id: str
    section: str
    text: str
    applies_to: tuple[str, ...]
    version: str


class BM25Index:
    """A BM25 keyword index over the clauses (the section title counts twice). Same query -> same results."""
    def __init__(self, clauses: list[Clause], k1: float = 1.5, b: float = 0.75):
        self.clauses = clauses
        self.k1, self.b = k1, b
        self.docs = [tokenize(f"{c.section} {c.section} {c.text} {' '.join(c.applies_to)}") for c in clauses]
        self.tf = [Counter(d) for d in self.docs]
        self.avgdl = sum(len(d) for d in self.docs) / max(1, len(self.docs))
        df = Counter(t for d in self.docs for t in set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = 5) -> list[tuple[Clause, float]]:
        """The top k clauses for the query with their scores; ties broken by clause id, so results are stable
        (deterministic and auditable, DECISIONS.md 2026-12-03)."""
        q = tokenize(query)
        scores = []
        for i, tf in enumerate(self.tf):
            dl = len(self.docs[i])
            s = 0.0
            for t in q:
                if t in tf:
                    f = tf[t]
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            if s > 0:
                scores.append((s, i))
        scores.sort(key=lambda z: (-z[0], self.clauses[z[1]].clause_id))   # stable tie-break
        return [(self.clauses[i], round(s, 4)) for s, i in scores[:k]]


@lru_cache(maxsize=4)
def load_index(path: Path | None = None) -> BM25Index:
    """Load data/clauses.jsonl and build the index once per process (cached)."""
    path =path or SETTINGS.clauses_path
    clauses = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            clauses.append(Clause(r["clause_id"], r["section"], r["text"], tuple(r["applies_to"]), r["version"]))
    return BM25Index(clauses)


@dataclass
class ClauseSearch:
    """Per-request search tool. `retrieved` is the guard's allow-list for clause citations."""
    index: BM25Index = field(default_factory=load_index)
    retrieved: dict[str, Clause] = field(default_factory=dict)
    queries: list[str] = field(default_factory=list)

    def __call__(self, query: str, k: int = 5) -> list[dict]:
        """Search, remember every returned clause id in `retrieved` (guard G1's allow-list), and return the hits."""
        self.queries.append(query)
        hits = self.index.search(query, k)
        for c, _ in hits:
            self.retrieved[c.clause_id] = c
        return [{"clause_id": c.clause_id, "section": c.section, "text": c.text, "version": c.version, "score": s}
                for c, s in hits]
