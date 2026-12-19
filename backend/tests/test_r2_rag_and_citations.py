import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db import Base
from app.models.submission import SubmissionRecord
from app.models.user import User
from app.rag.citation_checker import (
    build_safe_citation_fallback,
    verify_citations,
)
from app.rag.reranker import rerank_candidates
from app.rag.service import execute_rag_pipeline
from app.services.llm import LLMService


CONTEXT_ITEMS = [
    {
        "submission_id": "12345",
        "problem_id": "CF-1001",
        "problem_title": "Knapsack DP",
        "platform": "codeforces",
        "language": "cpp",
        "verdict": "ACCEPTED",
        "has_source_code": True,
        "similarity_score": 0.72,
        "document_text": "Dynamic programming knapsack memoization",
    },
    {
        "submission_id": "67890",
        "problem_id": "1915C",
        "problem_title": "Can I Square?",
        "platform": "codeforces",
        "language": "cpp",
        "verdict": "ACCEPTED",
        "has_source_code": False,
        "similarity_score": 0.68,
        "document_text": "Binary search implementation sqrt check",
    },
]


def test_citation_checker_valid_and_invalid_refs():
    # Valid submission reference
    ok1 = verify_citations("Your solution for submission 12345 used dynamic programming.", CONTEXT_ITEMS)
    assert ok1["passed"] is True
    assert "12345" in ok1["verified_submission_ids"]

    # Invalid submission reference (hallucinated 99999)
    bad1 = verify_citations("Your solution for submission 99999 used greedy.", CONTEXT_ITEMS)
    assert bad1["passed"] is False
    assert "99999" in bad1["unsupported_submission_ids"]

    # Valid problem reference
    ok2 = verify_citations("In problem CF-1001 and 1915C, you solved them cleanly.", CONTEXT_ITEMS)
    assert ok2["passed"] is True

    # Multiple references: one valid + one invalid -> MUST FAIL!
    bad2 = verify_citations("Submission 12345 succeeded, and submission 55555 used DFS.", CONTEXT_ITEMS)
    assert bad2["passed"] is False
    assert "55555" in bad2["unsupported_ids"]

    # Ordinary numeric values (ratings, counts, complexities, years, sizes) MUST NOT be flagged!
    numeric_prose = (
        "You solved 5 problems at rating 1400 with 80% accuracy in O(n log n) time, "
        "using 256MB memory and 1000ms limit during 2026. Step 1: check edge case n=100."
    )
    ok3 = verify_citations(numeric_prose, CONTEXT_ITEMS)
    assert ok3["passed"] is True

    # Missing retrieved context: any invented ID fails
    bad3 = verify_citations("Submission 99999 used BFS.", [])
    assert bad3["passed"] is False


class _RegenOnceLLM(LLMService):
    """Fake LLM that hallucinates submission 99999 on call 1, fixes it on call 2."""

    def __init__(self):
        super().__init__(provider="mock", api_key="dummy")
        self.calls = 0

    def generate_response(self, user_prompt: str, system_prompt: str) -> str:
        self.calls += 1
        if self.calls == 1:
            return "Your solution for submission 99999 used greedy."
        return "Your solution for problem 1915C used binary search (submission 67890)."


class _AlwaysHallucinateLLM(LLMService):
    """Fake LLM that always hallucinates unsupported IDs."""

    def __init__(self):
        super().__init__(provider="mock", api_key="dummy")

    def generate_response(self, user_prompt: str, system_prompt: str) -> str:
        return "Submission 88888 solved problem 9999Z using magic."


def test_rag_regeneration_and_safe_fallback():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Session = sessionmaker(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = Session()
    try:
        u = User(id="cit_u", email="cit@example.com", username="cit_u", hashed_password="pw")
        db.add(u)
        db.add(
            SubmissionRecord(
                id="cit_u_cf_67890",
                user_id="cit_u",
                platform="codeforces",
                problem_id="1915C",
                problem_title="Can I Square?",
                problem_url="https://codeforces.com/problemset/problem/1915/C",
                submission_id="67890",
                language="cpp",
                verdict="ACCEPTED",
                tags=["binary search", "implementation"],
                submitted_at="2026-09-10T10:00:00Z",
                code="// meta",
                code_source="api_metadata",
            )
        )
        db.commit()

        # 1. Hallucination on 1st try -> regeneration fixes it!
        regen_llm = _RegenOnceLLM()
        r1 = execute_rag_pipeline(
            user_id="cit_u",
            query="Can I Square binary search",
            top_k=5,
            db=db,
            llm_service=regen_llm,
            use_reranker=False,
        )
        assert regen_llm.calls == 2
        assert r1["citation_check"]["regenerated"] is True
        assert r1["citation_check"]["passed"] is True
        assert "99999" in r1["citation_check"]["initial_unsupported_ids"]
        assert "99999" not in r1["answer"]

        # 2. Persistent hallucination -> safe verified fallback blocks unsupported IDs!
        bad_llm = _AlwaysHallucinateLLM()
        r2 = execute_rag_pipeline(
            user_id="cit_u",
            query="Can I Square binary search",
            top_k=5,
            db=db,
            llm_service=bad_llm,
            use_reranker=False,
        )
        assert r2["citation_check"]["passed"] is True
        assert r2["citation_check"]["fallback_used"] is True
        assert "88888" not in r2["answer"]
        assert "9999Z" not in r2["answer"]
    finally:
        db.close()


class _FakeCrossEncoder:
    name = "fake_ce"

    def predict(self, pairs):
        # Reverse order so item mentioning "Binary search" ranks first
        return [1.0 if "binary search" in p[1].lower() else -1.0 for p in pairs]


def test_cross_encoder_reranker_and_gold_dataset_integrity():
    reranked, meta = rerank_candidates(
        query="binary search sqrt",
        candidates=CONTEXT_ITEMS,
        top_k=2,
        model_override=_FakeCrossEncoder(),
    )
    assert meta["reranker_active"] is True
    assert reranked[0]["submission_id"] == "67890"
    assert "rerank_score" in reranked[0]

    # Verify committed gold_questions.json has >= 30 questions and real unique IDs
    gold_path = Path(__file__).resolve().parent.parent / "evaluation" / "gold_questions.json"
    assert gold_path.exists()
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    assert len(gold["questions"]) >= 30
    qids = [q["question_id"] for q in gold["questions"]]
    assert len(qids) == len(set(qids))
    assert all(q["expected_submission_ids"] for q in gold["questions"])

    # Safe citation fallback handles empty context cleanly
    fb = build_safe_citation_fallback([], ["99999"])
    assert "99999" not in fb
