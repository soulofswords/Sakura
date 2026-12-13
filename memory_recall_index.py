"""A replaceable numeric cache. SQLite remains the authoritative memory ledger."""

import json
from collections import defaultdict


def _dot(left, right):
    return (
        sum(a * b for a, b in zip(left, right))
        if left and len(left) == len(right)
        else 0.0
    )


class RecallIndex:
    def __init__(self):
        self.fingerprint = None
        self.lexical = []
        self.semantic = []
        self.matrices = {}

    def scores(self, rows, query_lexical, query_embedding, embedder):
        # Vector bytes and IDs catch external writes, reindexing and replacements.
        # Live rows are supplied afresh, so forgotten/retired facts never survive here.
        fingerprint = tuple(
            (row["id"], row["lexical"], row["embedding"], row["embedder"])
            for row in rows
        )
        if fingerprint != self.fingerprint:
            self.lexical = [json.loads(row["lexical"]) for row in rows]
            self.semantic = [
                json.loads(row["embedding"]) if row["embedding"] else [] for row in rows
            ]
            self.matrices = {}
            self.fingerprint = fingerprint
        lexical = self._scores(self.lexical, query_lexical, "lexical")
        semantic = [None] * len(rows)
        if query_embedding is not None:
            values = self._scores(self.semantic, query_embedding, "semantic")
            semantic = [
                score if row["embedding"] and row["embedder"] == embedder else None
                for row, score in zip(rows, values)
            ]
        return lexical, semantic

    def _scores(self, vectors, query, name):
        try:
            import numpy as np
        except ImportError:
            return [_dot(query, vector) for vector in vectors]
        if not query:
            return [0.0] * len(vectors)
        key = (name, len(query))
        if key not in self.matrices:
            for previous in list(self.matrices):
                if previous[0] == name:
                    self.matrices.pop(previous)
            positions = [
                i for i, vector in enumerate(vectors) if len(vector) == len(query)
            ]
            matrix = np.asarray([vectors[i] for i in positions], dtype=np.float64)
            self.matrices[key] = positions, matrix
        positions, matrix = self.matrices[key]
        scores = [0.0] * len(vectors)
        if positions:
            values = matrix @ np.asarray(query, dtype=np.float64)
            for position, value in zip(positions, values):
                scores[position] = float(value)
            # Preserve Python's original ordering for near-ties across BLAS versions.
            # Exact zeros need no work. Identical vectors share the same scalar dot.
            ties = defaultdict(list)
            for position in positions:
                if scores[position]:
                    ties[round(scores[position], 12)].append(position)
            for group in ties.values():
                if len(group) > 1:
                    exact = {}
                    for position in group:
                        vector = tuple(vectors[position])
                        if vector not in exact:
                            exact[vector] = _dot(query, vector)
                        scores[position] = exact[vector]
        return scores
