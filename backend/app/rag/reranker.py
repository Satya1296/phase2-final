import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from app.config import ENABLE_RERANKER, RERANKER_MODEL_NAME, RERANKER_TOP_K

logger = logging.getLogger(__name__)

# Process-level cached singleton so the cross-encoder loads at most ONCE
_CACHED_CROSS_ENCODER = None
_CACHED_MODEL_NAME: Optional[str] = None
_LOAD_ERROR: Optional[str] = None


def reset_reranker_cache() -> None:
    """Reset cached cross-encoder state (primarily for tests)."""
    global _CACHED_CROSS_ENCODER, _CACHED_MODEL_NAME, _LOAD_ERROR
    _CACHED_CROSS_ENCODER = None
    _CACHED_MODEL_NAME = None
    _LOAD_ERROR = None


def get_cross_encoder(model_name: Optional[str] = None):
    """
    Lazily load and cache sentence_transformers.CrossEncoder.
    Returns (model_or_None, status_string). Never silently hides fallback!
    """
    global _CACHED_CROSS_ENCODER, _CACHED_MODEL_NAME, _LOAD_ERROR

    if not ENABLE_RERANKER:
        return None, "disabled_by_config"

    target = model_name or os.getenv("RERANKER_MODEL_NAME") or RERANKER_MODEL_NAME
    if _CACHED_CROSS_ENCODER is not None and _CACHED_MODEL_NAME == target:
        return _CACHED_CROSS_ENCODER, f"active:{target}"
    if _LOAD_ERROR is not None and _CACHED_MODEL_NAME == target:
        return None, f"fallback_baseline:{_LOAD_ERROR}"

    try:
        from sentence_transformers import CrossEncoder

        logger.info(f"[Reranker] Loading CrossEncoder model '{target}'...")
        model = CrossEncoder(target)
        _CACHED_CROSS_ENCODER = model
        _CACHED_MODEL_NAME = target
        _LOAD_ERROR = None
        logger.info(f"[Reranker] CrossEncoder model '{target}' loaded and cached.")
        return model, f"active:{target}"
    except Exception as exc:
        _CACHED_MODEL_NAME = target
        _LOAD_ERROR = f"{type(exc).__name__}: {exc}"
        logger.warning(
            f"[Reranker] Could not load '{target}' ({_LOAD_ERROR}). Falling back explicitly to baseline retrieval."
        )
        return None, f"fallback_baseline:{_LOAD_ERROR}"


def _candidate_to_passage(item: Dict[str, Any]) -> str:
    """Build a concise, high-signal text passage from a candidate submission for cross-encoder scoring."""
    title = item.get("problem_title") or ""
    prob_id = item.get("problem_id") or ""
    platform = item.get("platform") or ""
    verdict = item.get("verdict") or ""
    lang = item.get("language") or ""
    tags = item.get("tags") or []
    tags_str = ", ".join(str(t) for t in tags) if isinstance(tags, list) and tags else ""
    doc_text = item.get("document_text") or ""

    header_parts = [
        f"Problem: {title} ({prob_id})" if prob_id else f"Problem: {title}",
        f"Platform: {platform}" if platform else "",
        f"Tags: {tags_str}" if tags_str else "",
        f"Verdict: {verdict}" if verdict else "",
        f"Language: {lang}" if lang else "",
    ]
    header = " | ".join(p for p in header_parts if p)

    # Keep total passage compact for ms-marco-MiniLM-L-6-v2 (512 token window)
    snippet = doc_text[:900].strip()
    return f"{header}\n{snippet}".strip() if snippet else header


def rerank_candidates(
    query: str,
    candidates: List[Dict[str, Any]],
    top_k: int = RERANKER_TOP_K,
    model_override=None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Re-rank retrieved candidate submissions with cross-encoder/ms-marco-MiniLM-L-6-v2.
    Returns (top_k_results, reranker_meta).
    `reranker_meta["reranker_active"]` is True ONLY when cross-encoder scoring actually ran.
    """
    if not candidates:
        return [], {
            "reranker_active": False,
            "reranker_model": RERANKER_MODEL_NAME,
            "reranker_status": "skipped_empty_candidates",
            "candidate_pool_size": 0,
        }

    if model_override is not None:
        model = model_override
        status_str = f"active:{getattr(model_override, 'name', 'custom_cross_encoder')}"
    else:
        model, status_str = get_cross_encoder()

    if model is None:
        return candidates[:top_k], {
            "reranker_active": False,
            "reranker_model": RERANKER_MODEL_NAME,
            "reranker_status": status_str,
            "candidate_pool_size": len(candidates),
        }

    pairs = [(query, _candidate_to_passage(c)) for c in candidates]
    try:
        scores = model.predict(pairs)
    except Exception as exc:
        logger.warning(f"[Reranker] Prediction failed ({exc}). Falling back to baseline order.")
        return candidates[:top_k], {
            "reranker_active": False,
            "reranker_model": RERANKER_MODEL_NAME,
            "reranker_status": f"fallback_baseline:predict_error:{exc}",
            "candidate_pool_size": len(candidates),
        }

    scored_items: List[Dict[str, Any]] = []
    for item, raw_score in zip(candidates, scores):
        copy_item = dict(item)
        ce_score = float(raw_score)
        copy_item["rerank_score"] = round(ce_score, 4)
        scored_items.append(copy_item)

    scored_items.sort(
        key=lambda x: (
            x.get("rerank_score", float("-inf")),
            x.get("similarity_score", 0.0),
        ),
        reverse=True,
    )

    return scored_items[:top_k], {
        "reranker_active": True,
        "reranker_model": _CACHED_MODEL_NAME or RERANKER_MODEL_NAME,
        "reranker_status": status_str,
        "candidate_pool_size": len(candidates),
    }
