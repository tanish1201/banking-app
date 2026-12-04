import json

from rag import ENC, chunk_id, chunk_text, parse_answer

CHUNKS = [{"document": "fees.txt", "page": 1, "text": "..."}, {"document": "savings.txt", "page": 2, "text": "..."}]


def test_chunks_respect_size_and_overlap():
    text = " ".join(f"word{i}" for i in range(2000))
    chunks = chunk_text(text, size=300, overlap=50)
    assert len(chunks) > 1
    assert all(len(ENC.encode(c)) <= 301 for c in chunks)
    tail = ENC.decode(ENC.encode(chunks[0])[-50:])
    assert chunks[1].strip().startswith(tail.strip()[:10])  # second chunk begins inside the overlap


def test_chunk_ids_are_deterministic():
    assert chunk_id("bank-policies/a.txt", 1, 0) == chunk_id("bank-policies/a.txt", 1, 0)
    assert chunk_id("bank-policies/a.txt", 1, 0) != chunk_id("bank-policies/a.txt", 1, 1)


def test_valid_answer_keeps_only_retrieved_sources():
    raw = json.dumps({"answer": "x", "confidence": 0.9,
                      "sources": [{"document": "fees.txt", "page": 1}, {"document": "made-up.pdf", "page": 9}]})
    ans, problem = parse_answer(raw, CHUNKS)
    assert [s.document for s in ans.sources] == ["fees.txt"]
    assert "dropped 1" in problem


def test_invalid_json_is_rejected():
    ans, problem = parse_answer("Sure! The fee is 3%", CHUNKS)
    assert ans is None and "invalid JSON" in problem


def test_confidence_out_of_range_is_rejected():
    ans, _ = parse_answer(json.dumps({"answer": "x", "sources": [], "confidence": 7}), CHUNKS)
    assert ans is None
