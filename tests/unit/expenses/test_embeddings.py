import pytest

from polaris.expenses._embeddings import (
    HashingEmbedder,
    LLMEmbedder,
    cosine_similarity,
)

# ── HashingEmbedder ──────────────────────────────────────────────────────


class TestHashingEmbedder:
    def test_identical_text_full_similarity(self):
        e = HashingEmbedder()
        a, b = e.embed(["aluguel", "aluguel"])
        assert cosine_similarity(a, b) == pytest.approx(1.0, abs=1e-6)

    def test_similar_text_partial_similarity(self):
        e = HashingEmbedder()
        a, b = e.embed(["aluguel", "aluguel apto"])
        sim = cosine_similarity(a, b)
        # Shared token "aluguel" → at least 0.4 similarity (more in practice
        # since the sparse vector only has 1 vs 2 non-zero entries).
        assert sim > 0.4

    def test_dissimilar_text_low_similarity(self):
        e = HashingEmbedder()
        a, b = e.embed(["aluguel", "internet"])
        sim = cosine_similarity(a, b)
        assert sim < 0.3

    def test_normalised_to_unit_length(self):
        e = HashingEmbedder()
        (vec,) = e.embed(["aluguel apto"])
        norm = sum(v * v for v in vec) ** 0.5
        assert norm == pytest.approx(1.0, abs=1e-6)

    def test_empty_string_returns_zero_vector(self):
        e = HashingEmbedder(bucket_size=8)
        (vec,) = e.embed([""])
        assert vec == [0.0] * 8

    def test_deterministic_across_calls(self):
        e = HashingEmbedder()
        a = e.embed(["aluguel apto"])[0]
        b = e.embed(["aluguel apto"])[0]
        assert a == b

    def test_uses_stable_hash_not_python_builtin(self):
        """Stability across processes requires hashlib-based hashing, since
        Python's `hash(str)` is randomised per interpreter (PYTHONHASHSEED).

        This test verifies the embedder's tokens land at *known* indices that
        we can compute from `hashlib.md5` — proving the implementation does
        not rely on the builtin.
        """
        import hashlib

        bucket = 4096
        e = HashingEmbedder(bucket_size=bucket)
        (vec,) = e.embed(["aluguel"])
        expected_idx = (
            int.from_bytes(hashlib.md5(b"aluguel").digest()[:4], "big") % bucket
        )
        # The single token gets mass 1, then L2-normalised → still 1.
        assert vec[expected_idx] == pytest.approx(1.0, abs=1e-9)


# ── cosine_similarity ────────────────────────────────────────────────────


class TestCosineSimilarity:
    def test_identical_vectors(self):
        a = [1.0, 0.0, 1.0]
        assert cosine_similarity(a, a) == pytest.approx(1.0, abs=1e-9)

    def test_orthogonal_vectors(self):
        assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0

    def test_zero_vector_returns_zero(self):
        assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0
        assert cosine_similarity([1.0, 1.0], [0.0, 0.0]) == 0.0

    def test_length_mismatch_raises(self):
        with pytest.raises(ValueError, match="length mismatch"):
            cosine_similarity([1.0], [1.0, 0.0])


# ── LLMEmbedder ──────────────────────────────────────────────────────────


class TestLLMEmbedder:
    def test_embed_raises_not_implemented(self):
        e = LLMEmbedder()
        with pytest.raises(NotImplementedError, match="HashingEmbedder"):
            e.embed(["x"])
