"""The vectorised dense scorer must give the same answer as the scalar cosine.

The scalar loop is the definition; the matrix version is the optimisation. If
they disagree, a stored retrieval result would change, so this test pins the
two together.
"""
import numpy as np

from app.services.ai.embeddings import cosine, dense_scores


def _random_corpus(seed=7):
    rng = np.random.default_rng(seed)
    matrix = rng.normal(size=(120, 16)).astype(np.float32)
    matrix[3] = 0.0          # zero vector must score 0.0
    matrix[57] = 0.0
    query = rng.normal(size=16).astype(np.float32)
    return matrix, query


def test_scores_match_the_scalar_definition():
    matrix, query = _random_corpus()
    vectorised = dense_scores(matrix, query)
    scalar = np.array([cosine(row, query) for row in matrix])
    assert np.allclose(vectorised, scalar, atol=1e-6)


def test_ranking_order_is_identical():
    matrix, query = _random_corpus()
    vectorised = dense_scores(matrix, query)
    scalar = np.array([cosine(row, query) for row in matrix])
    assert list(np.argsort(-vectorised)) == list(np.argsort(-scalar))


def test_zero_query_scores_zero_everywhere():
    matrix, _ = _random_corpus()
    scores = dense_scores(matrix, np.zeros(16, dtype=np.float32))
    assert np.all(scores == 0.0)


def test_empty_corpus_returns_empty():
    assert dense_scores(np.zeros((0, 16), dtype=np.float32),
                        np.ones(16, dtype=np.float32)).shape == (0,)
