import re
from typing import Any, Dict, List, Set, Tuple

# Patterns that specifically target submission / problem identifiers (NOT ordinary ratings/counts/complexities)
_SUBMISSION_REF_PATTERNS = [
    re.compile(r"\bsubmission(?:\s+id)?\s*[:#=`\"'\-]*\s*([A-Za-z0-9_]{3,})", re.IGNORECASE),
    re.compile(r"\bsub(?:mission)?_id\s*[:=]\s*['\"`]?([A-Za-z0-9_\-]{3,})['\"`]?", re.IGNORECASE),
    re.compile(r"\bsub\s*#\s*([A-Za-z0-9_\-]{3,})", re.IGNORECASE),
    re.compile(r"\b(lc_\d{5,}|gh_[A-Za-z0-9_\-]{3,})\b", re.IGNORECASE),
]

_PROBLEM_REF_PATTERNS = [
    re.compile(r"\bproblem(?:\s+id)?\s*[:#=`\"']*\s*((?:CF|LC|CC)[\-_\s]?\d+[A-Za-z0-9]*)\b", re.IGNORECASE),
    re.compile(r"\bproblem(?:\s+id)?\s*[:#=`\"']*\s*(\d{2,4}[A-Za-z]\d?)\b", re.IGNORECASE),
    re.compile(r"\b((?:CF|LC|CC)-\d+[A-Za-z0-9]*)\b", re.IGNORECASE),
    re.compile(r"\b(\d{3,4}[A-Z]\d?)\b"),  # Codeforces-style IDs e.g. 2254C1, 1900A, 158A (uppercase letter required!)
]

# Non-ID tokens that must NEVER trigger false positives
_IGNORED_WORDS = {
    "id", "ids", "was", "were", "is", "are", "for", "and", "the", "that", "this",
    "with", "from", "your", "history", "data", "code", "used", "using", "not",
    "found", "unavailable", "available", "metadata", "only", "record", "records",
    "accepted", "wrong", "failed", "list", "show", "none", "null", "n/a", "unknown",
    "details", "link", "links", "count", "counts", "rate", "score", "title", "titles",
}


def _normalize_id(val: str) -> str:
    return str(val or "").strip().lower().strip(".,;:()[]`\"'")


def _normalize_problem_id_variants(raw_id: str) -> Set[str]:
    """Generate clean matching variants (e.g. 'CF-1001' -> {'cf-1001', 'cf1001', '1001'})."""
    low = _normalize_id(raw_id)
    if not low:
        return set()
    variants = {low, low.replace("-", "").replace("_", "")}
    m = re.match(r"^(?:cf|lc|cc)[\-_]?(.+)$", low)
    if m:
        variants.add(m.group(1))
    return variants


def collect_allowed_citations(retrieved_items: List[Dict[str, Any]]) -> Dict[str, Set[str]]:
    """Build sets of allowed submission IDs and problem IDs strictly from retrieved RAG context."""
    allowed_subs: Set[str] = set()
    allowed_probs: Set[str] = set()

    for item in (retrieved_items or []):
        sid = str(item.get("submission_id") or "").strip()
        if sid and sid.lower() not in _IGNORED_WORDS:
            allowed_subs.update(_normalize_problem_id_variants(sid))
            # Also accept trailing numeric segment if prefixed like usr_xxx_12345
            m_tail = re.search(r"(\d{4,})$", sid)
            if m_tail:
                allowed_subs.add(m_tail.group(1))

        pid = str(item.get("problem_id") or "").strip()
        if pid and pid.lower() not in _IGNORED_WORDS:
            allowed_probs.update(_normalize_problem_id_variants(pid))

    return {
        "submission_ids": allowed_subs,
        "problem_ids": allowed_probs,
    }


def extract_referenced_ids(answer_text: str) -> Dict[str, List[str]]:
    """
    Extract explicit submission and problem identifier references from an LLM answer.
    Carefully avoids ordinary numeric values such as ratings (1200), counts (5 problems),
    years (2026), percentages (75%), and complexities (O(n), O(log n)).
    """
    if not answer_text:
        return {"submission_ids": [], "problem_ids": []}

    found_subs: List[str] = []
    seen_subs: Set[str] = set()
    for pat in _SUBMISSION_REF_PATTERNS:
        for match in pat.finditer(answer_text):
            raw = match.group(1).strip().strip(".,;:()[]`\"'")
            norm = _normalize_id(raw)
            if not norm or norm in _IGNORED_WORDS:
                continue
            # Ignore pure plain small words or units (must contain a digit or underscore prefix)
            if not any(ch.isdigit() for ch in norm) and "_" not in norm:
                continue
            # Ignore complexity/percentage/year false positives
            if norm.isdigit() and len(norm) <= 3:
                continue
            if norm not in seen_subs:
                seen_subs.add(norm)
                found_subs.append(raw)

    found_probs: List[str] = []
    seen_probs: Set[str] = set()
    for pat in _PROBLEM_REF_PATTERNS:
        for match in pat.finditer(answer_text):
            raw = match.group(1).strip().strip(".,;:()[]`\"'")
            norm = _normalize_id(raw)
            if not norm or norm in _IGNORED_WORDS:
                continue
            # Skip already-captured submission IDs (e.g. 'lc_12345')
            if norm in seen_subs:
                continue
            # Skip common units like '1000ms', '256MB', '1024KB', '32bit', '64bit', '128MB'
            if re.match(r"^\d+(?:ms|mb|kb|gb|px|s|d|x|k|m|b)$", norm):
                continue
            if norm not in seen_probs:
                seen_probs.add(norm)
                found_probs.append(raw)

    return {
        "submission_ids": found_subs,
        "problem_ids": found_probs,
    }


def verify_citations(
    answer_text: str,
    retrieved_items: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Verify that every submission ID and problem ID mentioned in `answer_text`
    appears in `retrieved_items`.
    Returns structured validation report.
    """
    allowed = collect_allowed_citations(retrieved_items)
    referenced = extract_referenced_ids(answer_text)

    unsupported_subs: List[str] = []
    verified_subs: List[str] = []
    for raw_sid in referenced["submission_ids"]:
        variants = _normalize_problem_id_variants(raw_sid)
        if variants & allowed["submission_ids"]:
            verified_subs.append(raw_sid)
        else:
            unsupported_subs.append(raw_sid)

    unsupported_probs: List[str] = []
    verified_probs: List[str] = []
    for raw_pid in referenced["problem_ids"]:
        variants = _normalize_problem_id_variants(raw_pid)
        if (variants & allowed["problem_ids"]) or (variants & allowed["submission_ids"]):
            verified_probs.append(raw_pid)
        else:
            unsupported_probs.append(raw_pid)

    unsupported_all = unsupported_subs + unsupported_probs
    passed = len(unsupported_all) == 0

    return {
        "passed": passed,
        "verified_submission_ids": verified_subs,
        "verified_problem_ids": verified_probs,
        "unsupported_submission_ids": unsupported_subs,
        "unsupported_problem_ids": unsupported_probs,
        "unsupported_ids": unsupported_all,
        "allowed_submission_count": len({str(i.get("submission_id")) for i in retrieved_items if i.get("submission_id")}),
    }


def strip_unsupported_references(
    answer_text: str,
    unsupported_ids: List[str],
) -> str:
    """Remove lines containing unverified submission/problem identifiers when safe fallback is needed."""
    if not unsupported_ids or not answer_text:
        return answer_text
    kept_lines: List[str] = []
    lowered_bad = [u.lower() for u in unsupported_ids]
    for line in answer_text.splitlines():
        line_low = line.lower()
        if any(bad in line_low for bad in lowered_bad):
            continue
        kept_lines.append(line)
    return "\n".join(kept_lines).strip()


def build_safe_citation_fallback(
    retrieved_items: List[Dict[str, Any]],
    unsupported_ids: List[str],
) -> str:
    """Return a strictly grounded, safe answer when repeated citation validation fails."""
    if not retrieved_items:
        return (
            "I could not verify any matching submissions in your retrieved context to answer "
            "this question safely without fabricating references."
        )

    lines = [
        "### 💡 Verified Context Only",
        "Some referenced identifiers could not be verified against your retrieved submissions, "
        "so only verified matches from your history are listed below:",
    ]
    for item in retrieved_items[:5]:
        title = item.get("problem_title") or "Unknown Problem"
        pid = item.get("problem_id") or "N/A"
        sid = item.get("submission_id") or "N/A"
        plat = str(item.get("platform") or "platform").title()
        verdict = item.get("verdict") or "N/A"
        lines.append(f"- **{title}** (Problem `{pid}`, Submission `{sid}`, {plat}, Verdict: {verdict})")

    lines.append("")
    lines.append("### In One Line")
    lines.append(
        "Unverified identifiers were withheld; only submissions confirmed in your retrieved context are shown above."
    )
    return "\n".join(lines)
