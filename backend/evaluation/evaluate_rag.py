"""
Reproducible R2 RAG Retrieval & Citation Evaluation Script.

Measures:
  1. Phase-1 Baseline Recall@10 (before cross-encoder re-ranking)
  2. Candidate Pool Recall@40 (checks if relevant items enter the candidate pool)
  3. R2 Re-ranked Recall@10 (after cross-encoder/ms-marco-MiniLM-L-6-v2 re-ranking)
  4. Absolute & percentage improvement
  5. Citation Checker pass rate on final generated answers

Usage:
  cd backend
  ..\\.venv\\Scripts\\python.exe evaluation/evaluate_rag.py
"""
import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Ensure backend/ is on sys.path whether executed from repo root or backend/
EVAL_DIR = Path(__file__).resolve().parent
BACKEND_DIR = EVAL_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Use offline mode if models are already cached locally
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("LLM_PROVIDER", "mock")

from app.config import RERANKER_CANDIDATE_POOL
from app.db import SessionLocal
from app.models.submission import SubmissionRecord
from app.rag.citation_checker import verify_citations
from app.rag.reranker import rerank_candidates
from app.rag.service import (
    classify_user_intent,
    execute_rag_pipeline,
    get_hybrid_retrieved_submissions,
)
from app.services.llm import LLMService


def _compute_recall_at_k(retrieved_ids: list[str], expected_ids: list[str]) -> float:
    if not expected_ids:
        return 0.0
    exp_set = {str(x) for x in expected_ids}
    ret_set = {str(x) for x in retrieved_ids}
    return len(exp_set & ret_set) / len(exp_set)


def run_evaluation(
    gold_path: Path | None = None,
    output_json: Path | None = None,
    output_csv: Path | None = None,
    candidate_pool_size: int = RERANKER_CANDIDATE_POOL,
    top_k: int = 10,
) -> dict:
    gold_path = gold_path or (EVAL_DIR / "gold_questions.json")
    output_json = output_json or (EVAL_DIR / "evaluation_results.json")
    output_csv = output_csv or (EVAL_DIR / "evaluation_results.csv")

    with open(gold_path, "r", encoding="utf-8") as f:
        gold_data = json.load(f)

    user_id = gold_data["user_id"]
    questions = gold_data["questions"]

    db = SessionLocal()
    mock_llm = LLMService(provider="mock", api_key="")
    try:
        # Verify all expected submission IDs exist in DB
        existing_subs = {
            row[0]
            for row in db.query(SubmissionRecord.submission_id)
            .filter(SubmissionRecord.user_id == user_id)
            .all()
        }
        missing_refs = []
        for q in questions:
            for sid in q["expected_submission_ids"]:
                if sid not in existing_subs:
                    missing_refs.append((q["question_id"], sid))

        if missing_refs:
            raise RuntimeError(f"Gold dataset references missing submission IDs: {missing_refs}")

        per_question = []
        baseline_recalls = []
        pool_recalls = []
        reranked_recalls = []
        citation_passes = 0
        citation_regenerated = 0
        reranker_active_any = False
        reranker_status_sample = "unknown"

        for q in questions:
            qid = q["question_id"]
            query_text = q["question"]
            expected_ids = [str(s) for s in q["expected_submission_ids"]]
            intent = classify_user_intent(query_text)

            # 1. Phase-1 Baseline Retrieval (top_k=10, no cross-encoder re-ranking)
            base_items = get_hybrid_retrieved_submissions(
                user_id=user_id,
                query=query_text,
                intent=intent,
                db=db,
                top_k=top_k,
            )
            base_ids = [str(it.get("submission_id")) for it in base_items]
            base_recall = _compute_recall_at_k(base_ids, expected_ids)

            # 2. Candidate Pool (top candidate_pool_size) + Cross-Encoder Re-ranking -> top_k=10
            pool_items = get_hybrid_retrieved_submissions(
                user_id=user_id,
                query=query_text,
                intent=intent,
                db=db,
                top_k=candidate_pool_size,
            )
            pool_ids = [str(it.get("submission_id")) for it in pool_items]
            pool_recall = _compute_recall_at_k(pool_ids, expected_ids)

            reranked_items, rr_meta = rerank_candidates(
                query=query_text,
                candidates=pool_items,
                top_k=top_k,
            )
            if rr_meta.get("reranker_active"):
                reranker_active_any = True
            reranker_status_sample = rr_meta.get("reranker_status", "unknown")

            reranked_ids = [str(it.get("submission_id")) for it in reranked_items]
            rr_recall = _compute_recall_at_k(reranked_ids, expected_ids)

            # 3. End-to-End Citation Checker Verification
            rag_res = execute_rag_pipeline(
                user_id=user_id,
                query=query_text,
                top_k=top_k,
                db=db,
                llm_service=mock_llm,
                use_reranker=True,
            )
            cit = rag_res.get("citation_check") or verify_citations(rag_res["answer"], rag_res["sources"])
            cit_passed = bool(cit.get("passed", False))
            if cit_passed:
                citation_passes += 1
            if cit.get("regenerated"):
                citation_regenerated += 1

            baseline_recalls.append(base_recall)
            pool_recalls.append(pool_recall)
            reranked_recalls.append(rr_recall)

            per_question.append(
                {
                    "question_id": qid,
                    "question": query_text,
                    "expected_submission_ids": expected_ids,
                    "baseline_recall_at_10": round(base_recall, 4),
                    "candidate_pool_recall": round(pool_recall, 4),
                    "reranked_recall_at_10": round(rr_recall, 4),
                    "baseline_top10_ids": base_ids,
                    "reranked_top10_ids": reranked_ids,
                    "pool_miss": pool_recall < 1.0,
                    "citation_passed": cit_passed,
                    "citation_regenerated": bool(cit.get("regenerated", False)),
                    "unsupported_ids_initial": cit.get("initial_unsupported_ids", []),
                }
            )

        n = len(questions)
        avg_base = round(sum(baseline_recalls) / n, 4) if n else 0.0
        avg_pool = round(sum(pool_recalls) / n, 4) if n else 0.0
        avg_rr = round(sum(reranked_recalls) / n, 4) if n else 0.0
        abs_imp = round(avg_rr - avg_base, 4)
        pct_imp = round(((avg_rr - avg_base) / avg_base) * 100.0, 2) if avg_base > 0 else 0.0
        cit_pass_rate = round((citation_passes / n) * 100.0, 2) if n else 0.0

        summary = {
            "evaluated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "user_id": user_id,
            "gold_questions_count": n,
            "candidate_pool_size": candidate_pool_size,
            "top_k": top_k,
            "reranker_active": reranker_active_any,
            "reranker_status": reranker_status_sample,
            "baseline_recall_at_10": avg_base,
            "candidate_pool_recall": avg_pool,
            "reranked_recall_at_10": avg_rr,
            "absolute_improvement": abs_imp,
            "percentage_improvement": pct_imp,
            "target_recall_met": avg_rr >= 0.80,
            "citation_passed_count": citation_passes,
            "citation_regenerated_count": citation_regenerated,
            "citation_pass_rate_percent": cit_pass_rate,
            "per_question_results": per_question,
        }

        with open(output_json, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)

        with open(output_csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=[
                    "question_id",
                    "baseline_recall_at_10",
                    "candidate_pool_recall",
                    "reranked_recall_at_10",
                    "pool_miss",
                    "citation_passed",
                    "citation_regenerated",
                    "question",
                ],
            )
            writer.writeheader()
            for row in per_question:
                writer.writerow({k: row[k] for k in writer.fieldnames})

        print("\n=== RAG RETRIEVAL EVALUATION ===")
        print(f"Gold questions:         {n}")
        print(f"Candidate pool size:    {candidate_pool_size}")
        print(f"Reranker active:        {reranker_active_any} ({reranker_status_sample})")
        print(f"Baseline Recall@10:     {avg_base:.4f}")
        print(f"Candidate Pool Recall:  {avg_pool:.4f}")
        print(f"Re-ranked Recall@10:    {avg_rr:.4f}")
        print(f"Absolute improvement:   {abs_imp:+.4f}")
        print(f"Percentage improvement: {pct_imp:+.2f}%")
        print(f"Target (>= 0.80) met:   {avg_rr >= 0.80}")
        print(f"Citation Pass Rate:     {citation_passes}/{n} ({cit_pass_rate:.2f}%)")
        print(f"Saved JSON: {output_json}")
        print(f"Saved CSV:  {output_csv}\n")

        return summary
    finally:
        db.close()


if __name__ == "__main__":
    run_evaluation()
