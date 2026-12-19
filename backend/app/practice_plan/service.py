import logging
import math
import os
import statistics
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.collectors.codeforces import CodeforcesAPIError, CodeforcesCollector
from app.models.practice_plan import (
    PracticePlan,
    PracticePlanCompletion,
    PracticePlanProblem,
)
from app.models.profile import PlatformProfile
from app.models.submission import SubmissionRecord

logger = logging.getLogger(__name__)

MIN_SUBMISSIONS_REQUIRED = 50
PLAN_DURATION_DAYS = 14
DEFAULT_PROBLEMS_PER_DAY = 3
MIN_PROBLEMS_PER_DAY = 3
MAX_PROBLEMS_PER_DAY = 5
MIN_WEAK_TOPIC_RATIO = 0.70
TARGET_WEAK_TOPIC_RATIO = 0.75

# Ignored meta-tags that do not represent algorithmic topics
IGNORED_TAGS = {"*special"}

# Lightweight in-memory problemset cache (bypassed under pytest for deterministic mocking)
_PROBLEMSET_CACHE: Dict[str, Any] = {"timestamp": 0.0, "data": None}
_PROBLEMSET_CACHE_TTL_SEC = 300  # 5 minutes


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_today() -> date:
    return _utc_now().date()


def _normalize_tag(tag: str) -> str:
    return str(tag).strip().lower()


def _display_tag(tag: str) -> str:
    """Format a Codeforces tag for readable personalized reasons."""
    special = {
        "dp": "Dynamic Programming",
        "dsu": "Disjoint Set Union (DSU)",
        "dfs and similar": "DFS and Similar",
        "fft": "FFT",
        "2-sat": "2-SAT",
        "bitmasks": "Bitmasks",
    }
    norm = _normalize_tag(tag)
    return special.get(norm, norm.title())


def _normalize_problem_key(platform: str, problem_id: str) -> Tuple[str, str]:
    return (
        str(platform or "").strip().lower(),
        str(problem_id or "").strip().upper().replace(" ", ""),
    )


def _parse_iso_datetime(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _parse_numeric_rating(raw_value: Any) -> Optional[int]:
    if raw_value is None:
        return None
    try:
        val = int(float(str(raw_value).strip()))
        return val if val > 0 else None
    except Exception:
        return None


def _compute_current_day(start_date_str: str, duration_days: int = PLAN_DURATION_DAYS) -> int:
    try:
        start_dt = date.fromisoformat(start_date_str)
    except Exception:
        return 1
    delta = (_utc_today() - start_dt).days + 1
    return max(1, min(duration_days, delta))


# -----------------------------------------------------------------------------
# R2-COMPATIBLE TOPIC MASTERY & WEAK TOPIC IDENTIFICATION
# -----------------------------------------------------------------------------

# Optional external hook: if R2 Topic Mastery is implemented later, it can register
# a provider returning List[Dict[str, Any]] with keys:
#   tag, mastery_score, total_attempts, accepted_attempts, failed_attempts,
#   unique_problems, solved_problems, unresolved_problems, accuracy_percent, source
_R2_MASTERY_PROVIDER: Optional[Callable[[str, Session], Optional[List[Dict[str, Any]]]]] = None


def register_topic_mastery_provider(
    provider: Optional[Callable[[str, Session], Optional[List[Dict[str, Any]]]]]
) -> None:
    """Register an optional R2 topic mastery provider without modifying R1 internals."""
    global _R2_MASTERY_PROVIDER
    _R2_MASTERY_PROVIDER = provider


def get_user_topic_mastery(user_id: str, db: Session) -> List[Dict[str, Any]]:
    """
    Return topic mastery records sorted weakest-first.
    Automatically delegates to R2's topic mastery provider if registered and available;
    otherwise computes mastery directly from the user's synced SubmissionRecord rows.
    """
    if _R2_MASTERY_PROVIDER is not None:
        try:
            r2_scores = _R2_MASTERY_PROVIDER(user_id, db)
            if r2_scores:
                return sorted(
                    r2_scores,
                    key=lambda x: (
                        x.get("mastery_score", 100.0),
                        -x.get("unresolved_problems", 0),
                        -x.get("failed_attempts", 0),
                        -x.get("total_attempts", 0),
                    ),
                )
        except Exception as exc:
            logger.warning(f"R2 topic mastery provider failed; falling back to submission analysis: {exc}")

    subs = db.query(SubmissionRecord).filter(SubmissionRecord.user_id == user_id).all()
    if not subs:
        return []

    tag_data: Dict[str, Dict[str, Any]] = {}
    for sub in subs:
        if not sub.tags or not isinstance(sub.tags, list):
            continue
        prob_key = _normalize_problem_key(sub.platform, sub.problem_id)
        is_accepted = str(sub.verdict or "").upper() == "ACCEPTED"

        seen_in_sub = set()
        for raw_tag in sub.tags:
            tag = _normalize_tag(raw_tag)
            if not tag or tag in IGNORED_TAGS or tag in seen_in_sub:
                continue
            seen_in_sub.add(tag)

            if tag not in tag_data:
                tag_data[tag] = {
                    "total_attempts": 0,
                    "accepted_attempts": 0,
                    "failed_attempts": 0,
                    "unique_problems": set(),
                    "solved_problems": set(),
                }

            entry = tag_data[tag]
            entry["total_attempts"] += 1
            entry["unique_problems"].add(prob_key)
            if is_accepted:
                entry["accepted_attempts"] += 1
                entry["solved_problems"].add(prob_key)
            else:
                entry["failed_attempts"] += 1

    results: List[Dict[str, Any]] = []
    for tag, entry in tag_data.items():
        total = entry["total_attempts"]
        accepted = entry["accepted_attempts"]
        failed = entry["failed_attempts"]
        unique_count = len(entry["unique_problems"])
        solved_count = len(entry["solved_problems"])
        unresolved_count = max(0, unique_count - solved_count)

        acceptance_ratio = (accepted / total) if total > 0 else 0.0
        solve_ratio = (solved_count / unique_count) if unique_count > 0 else 0.0
        mastery_score = round((0.6 * solve_ratio + 0.4 * acceptance_ratio) * 100.0, 1)

        results.append(
            {
                "tag": tag,
                "mastery_score": mastery_score,
                "total_attempts": total,
                "accepted_attempts": accepted,
                "failed_attempts": failed,
                "unique_problems": unique_count,
                "solved_problems": solved_count,
                "unresolved_problems": unresolved_count,
                "accuracy_percent": round(acceptance_ratio * 100.0, 1),
                "source": "submission_history",
            }
        )

    results.sort(
        key=lambda x: (
            x["mastery_score"],
            -x["unresolved_problems"],
            -x["failed_attempts"],
            -x["total_attempts"],
        )
    )
    return results


def identify_weak_topics(user_id: str, db: Session, limit: int = 3) -> List[Dict[str, Any]]:
    """
    Identify the user's weakest topics from mastery scores.
    Prefers topics with >= 2 attempts when enough tagged topics exist so one-off
    noise does not outrank genuine weak areas.
    """
    all_topics = get_user_topic_mastery(user_id, db)
    if not all_topics:
        return []

    substantial = [t for t in all_topics if t.get("total_attempts", 0) >= 2]
    pool = substantial if len(substantial) >= limit else all_topics
    return pool[:limit]


# -----------------------------------------------------------------------------
# ELIGIBILITY
# -----------------------------------------------------------------------------

def check_eligibility(user_id: str, db: Session) -> Dict[str, Any]:
    total_subs = (
        db.query(SubmissionRecord).filter(SubmissionRecord.user_id == user_id).count()
    )
    cf_profile = (
        db.query(PlatformProfile)
        .filter(
            PlatformProfile.user_id == user_id,
            PlatformProfile.platform == "codeforces",
        )
        .first()
    )

    eligible = total_subs >= MIN_SUBMISSIONS_REQUIRED
    remaining = max(0, MIN_SUBMISSIONS_REQUIRED - total_subs)
    weak_preview = identify_weak_topics(user_id, db, limit=3) if total_subs > 0 else []

    if eligible:
        message = (
            f"Eligible! You have {total_subs} synced submissions "
            f"(minimum {MIN_SUBMISSIONS_REQUIRED} required)."
        )
    else:
        message = (
            f"You have {total_subs} synced submissions. Sync at least "
            f"{remaining} more submission{'s' if remaining != 1 else ''} "
            f"(minimum {MIN_SUBMISSIONS_REQUIRED} required) to unlock your personalized 14-day practice plan."
        )

    return {
        "eligible": eligible,
        "total_synced_submissions": total_subs,
        "minimum_required": MIN_SUBMISSIONS_REQUIRED,
        "remaining_to_unlock": remaining,
        "codeforces_connected": cf_profile is not None,
        "codeforces_handle": cf_profile.handle if cf_profile else None,
        "weak_topics_preview": weak_preview,
        "message": message,
    }


# -----------------------------------------------------------------------------
# DIFFICULTY BAND & PROBLEMSET FETCHING
# -----------------------------------------------------------------------------

def _resolve_difficulty_band(
    user_id: str,
    db: Session,
    cf_profile: Optional[PlatformProfile],
    collector: CodeforcesCollector,
) -> Dict[str, Any]:
    """
    Determine Codeforces target rating band [rating+100, rating+300].
    Falls back transparently to submission-history median rating if live CF rating is unavailable.
    """
    user_rating: Optional[int] = None
    if cf_profile and cf_profile.handle:
        try:
            user_info = collector.fetch_user_info(cf_profile.handle)
            raw_rating = user_info.get("rating")
            if isinstance(raw_rating, (int, float)) and raw_rating > 0:
                user_rating = int(raw_rating)
        except Exception as exc:
            logger.warning(
                f"Could not fetch live Codeforces rating for handle '{cf_profile.handle}': {exc}"
            )

    if user_rating is not None:
        min_rating = user_rating + 100
        max_rating = user_rating + 300
        return {
            "user_rating": user_rating,
            "estimated_rating": None,
            "min_rating": min_rating,
            "max_rating": max_rating,
            "difficulty_source": "codeforces_rating",
            "difficulty_fallback": False,
            "difficulty_note": (
                f"Problems are targeted between ratings {min_rating} and {max_rating} "
                f"(+100 to +300 above your current Codeforces rating of {user_rating})."
            ),
        }

    # Fallback: derive from user's synced Codeforces submission history
    subs = (
        db.query(SubmissionRecord)
        .filter(
            SubmissionRecord.user_id == user_id,
            SubmissionRecord.platform == "codeforces",
        )
        .all()
    )
    solved_ratings = [
        _parse_numeric_rating(s.difficulty)
        for s in subs
        if str(s.verdict or "").upper() == "ACCEPTED"
    ]
    solved_ratings = [r for r in solved_ratings if r is not None]

    if not solved_ratings:
        solved_ratings = [
            _parse_numeric_rating(s.difficulty) for s in subs
        ]
        solved_ratings = [r for r in solved_ratings if r is not None]

    if solved_ratings:
        median_val = int(round(statistics.median(solved_ratings) / 100.0) * 100)
        estimated = max(800, median_val)
        min_rating = estimated + 100
        max_rating = estimated + 300
        return {
            "user_rating": None,
            "estimated_rating": estimated,
            "min_rating": min_rating,
            "max_rating": max_rating,
            "difficulty_source": "submission_history_fallback",
            "difficulty_fallback": True,
            "difficulty_note": (
                f"Fallback active: live Codeforces rating was unavailable. Estimated level {estimated} "
                f"was derived from the median rating of your synced submissions, targeting {min_rating}–{max_rating}."
            ),
        }

    return {
        "user_rating": None,
        "estimated_rating": None,
        "min_rating": 800,
        "max_rating": 1000,
        "difficulty_source": "default_fallback",
        "difficulty_fallback": True,
        "difficulty_note": (
            "Fallback active: neither your live Codeforces rating nor rated submission history "
            "was available, so starter problems rated 800–1000 were selected."
        ),
    }


def _fetch_problemset_cached(collector: CodeforcesCollector) -> Dict[str, Any]:
    use_cache = not bool(os.getenv("PYTEST_CURRENT_TEST"))
    now = time.time()
    if (
        use_cache
        and _PROBLEMSET_CACHE["data"] is not None
        and (now - _PROBLEMSET_CACHE["timestamp"]) < _PROBLEMSET_CACHE_TTL_SEC
    ):
        return _PROBLEMSET_CACHE["data"]

    data = collector.fetch_problemset()
    if use_cache:
        _PROBLEMSET_CACHE["data"] = data
        _PROBLEMSET_CACHE["timestamp"] = now
    return data


def _build_personalized_reason(
    problem_rating: int,
    matched_topic_info: Optional[Dict[str, Any]],
    difficulty_info: Dict[str, Any],
    fallback_tags: List[str],
) -> str:
    user_rating = difficulty_info.get("user_rating")
    estimated_rating = difficulty_info.get("estimated_rating")
    min_r = difficulty_info.get("min_rating", 800)
    max_r = difficulty_info.get("max_rating", 1000)

    if user_rating is not None:
        diff = problem_rating - user_rating
        if diff > 0:
            diff_phrase = f"this {problem_rating}-rated problem is +{diff} above your current rating of {user_rating}"
        elif diff == 0:
            diff_phrase = f"this {problem_rating}-rated problem matches your current rating of {user_rating}"
        else:
            diff_phrase = f"this {problem_rating}-rated problem reinforces fundamentals near your rating of {user_rating}"
    elif estimated_rating is not None:
        diff = problem_rating - estimated_rating
        sign = f"+{diff}" if diff > 0 else f"{diff}"
        diff_phrase = (
            f"this {problem_rating}-rated problem ({sign} vs your history-estimated {estimated_rating} rating) "
            f"fits your {min_r}–{max_r} fallback band"
        )
    else:
        diff_phrase = f"this {problem_rating}-rated problem fits the {min_r}–{max_r} starter fallback band"

    if matched_topic_info:
        tag_label = _display_tag(matched_topic_info["tag"])
        accuracy = matched_topic_info.get("accuracy_percent", 0.0)
        unresolved = matched_topic_info.get("unresolved_problems", 0)
        failed = matched_topic_info.get("failed_attempts", 0)
        if unresolved > 0:
            stat_note = f"{accuracy:.0f}% accuracy, {unresolved} unresolved"
        elif failed > 0:
            stat_note = f"{accuracy:.0f}% accuracy, {failed} failed attempt{'s' if failed != 1 else ''}"
        else:
            stat_note = f"{accuracy:.0f}% accuracy"
        return (
            f"Recommended because {tag_label} is one of your weakest topics ({stat_note}), "
            f"and {diff_phrase}."
        )

    other_label = _display_tag(fallback_tags[0]) if fallback_tags else "mixed problem solving"
    return (
        f"Recommended for balanced {other_label} practice alongside your weak topics, "
        f"and {diff_phrase}."
    )


def _select_problems_for_plan(
    problemset_payload: Dict[str, Any],
    solved_keys: set,
    weak_topics: List[Dict[str, Any]],
    difficulty_info: Dict[str, Any],
    duration_days: int,
    problems_per_day: int,
) -> Tuple[List[Dict[str, Any]], float, bool]:
    """
    Select duration_days * problems_per_day unique, real, unsolved Codeforces problems.
    Ensures >= 70% match weak_topics (when weak_topics & candidates exist) and strictly
    respects [min_rating, max_rating] unless the pool is too small to fill 14 days.
    """
    result_obj = problemset_payload.get("result") or {}
    raw_problems = result_obj.get("problems") or []
    raw_stats = result_obj.get("problemStatistics") or []

    solved_count_map: Dict[str, int] = {}
    for st in raw_stats:
        cid = st.get("contestId")
        idx = st.get("index")
        if cid is not None and idx:
            solved_count_map[f"{cid}{idx}".upper()] = int(st.get("solvedCount") or 0)

    # Deduplicate and normalize real problems from API
    all_candidates: List[Dict[str, Any]] = []
    seen_ids = set()
    for p in raw_problems:
        cid = p.get("contestId")
        idx = p.get("index")
        name = p.get("name")
        rating = p.get("rating")
        tags = p.get("tags") or []
        if not cid or not idx or not name or rating is None:
            continue
        if not isinstance(rating, (int, float)) or rating <= 0:
            continue
        prob_id = f"{cid}{idx}".strip()
        key = _normalize_problem_key("codeforces", prob_id)
        if key in solved_keys or key in seen_ids:
            continue
        norm_tags = [_normalize_tag(t) for t in tags if _normalize_tag(t) not in IGNORED_TAGS]
        if not norm_tags:
            continue

        seen_ids.add(key)
        all_candidates.append(
            {
                "platform": "codeforces",
                "problem_id": prob_id,
                "contest_id": int(cid),
                "problem_index": str(idx).strip(),
                "problem_name": str(name).strip(),
                "rating": int(rating),
                "tags": norm_tags,
                "problem_url": f"https://codeforces.com/problemset/problem/{cid}/{idx}",
                "solved_count": solved_count_map.get(prob_id.upper(), 0),
            }
        )

    weak_tag_list = [t["tag"] for t in weak_topics]
    weak_tag_map = {t["tag"]: t for t in weak_topics}
    weak_tag_set = set(weak_tag_list)
    total_needed = duration_days * problems_per_day

    base_min = difficulty_info["min_rating"]
    base_max = difficulty_info["max_rating"]
    expanded_range_used = False

    def _partition(min_r: int, max_r: int):
        in_band = [c for c in all_candidates if min_r <= c["rating"] <= max_r]
        # Prefer well-known problems with higher solvedCount for better learning quality
        in_band.sort(key=lambda c: (-c["solved_count"], c["rating"], c["contest_id"] * -1))
        weak_pool = [c for c in in_band if any(t in weak_tag_set for t in c["tags"])]
        other_pool = [c for c in in_band if not any(t in weak_tag_set for t in c["tags"])]
        return weak_pool, other_pool

    cur_min, cur_max = base_min, base_max
    weak_pool, other_pool = _partition(cur_min, cur_max)

    # Widen ONLY if strict band genuinely lacks enough unsolved problems
    for step in (100, 200, 300, 400, 600):
        if len(weak_pool) + len(other_pool) >= total_needed:
            break
        expanded_range_used = True
        cur_min = max(800, base_min - step)
        cur_max = base_max + step
        weak_pool, other_pool = _partition(cur_min, cur_max)

    if len(weak_pool) + len(other_pool) < total_needed:
        raise ValueError(
            f"Not enough unsolved Codeforces problems found ({len(weak_pool) + len(other_pool)} available, "
            f"{total_needed} needed) to build a 14-day plan."
        )

    # Ensure >= 70% weak-topic coverage whenever weak candidates are available
    min_weak_needed = math.ceil(total_needed * MIN_WEAK_TOPIC_RATIO)
    target_weak = math.ceil(total_needed * TARGET_WEAK_TOPIC_RATIO)
    if weak_tag_set:
        desired_weak_count = min(len(weak_pool), max(min_weak_needed, target_weak))
    else:
        desired_weak_count = 0

    # Round-robin across the 3 weak topics for balanced representation
    buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for prob in weak_pool:
        for wt in weak_tag_list:
            if wt in prob["tags"]:
                buckets[wt].append(prob)
                break

    selected: List[Dict[str, Any]] = []
    selected_ids = set()

    # Round-robin pick from buckets
    idx_map = {wt: 0 for wt in weak_tag_list}
    while len(selected) < desired_weak_count:
        progressed = False
        for wt in weak_tag_list:
            if len(selected) >= desired_weak_count:
                break
            b_list = buckets.get(wt, [])
            while idx_map[wt] < len(b_list):
                cand = b_list[idx_map[wt]]
                idx_map[wt] += 1
                if cand["problem_id"] not in selected_ids:
                    cand_copy = dict(cand)
                    cand_copy["is_weak_topic_match"] = True
                    cand_copy["matched_weak_topic"] = wt
                    selected.append(cand_copy)
                    selected_ids.add(cand["problem_id"])
                    progressed = True
                    break
        if not progressed:
            break

    # If round-robin stopped early, grab any remaining weak_pool problems
    if len(selected) < desired_weak_count:
        for cand in weak_pool:
            if len(selected) >= desired_weak_count:
                break
            if cand["problem_id"] not in selected_ids:
                matched_wt = next((t for t in weak_tag_list if t in cand["tags"]), None)
                cand_copy = dict(cand)
                cand_copy["is_weak_topic_match"] = True
                cand_copy["matched_weak_topic"] = matched_wt
                selected.append(cand_copy)
                selected_ids.add(cand["problem_id"])

    # Fill remaining slots with variety (other_pool), then fall back to more weak_pool if needed
    for cand in other_pool:
        if len(selected) >= total_needed:
            break
        if cand["problem_id"] not in selected_ids:
            cand_copy = dict(cand)
            cand_copy["is_weak_topic_match"] = False
            cand_copy["matched_weak_topic"] = None
            selected.append(cand_copy)
            selected_ids.add(cand["problem_id"])

    if len(selected) < total_needed:
        for cand in weak_pool:
            if len(selected) >= total_needed:
                break
            if cand["problem_id"] not in selected_ids:
                matched_wt = next((t for t in weak_tag_list if t in cand["tags"]), None)
                cand_copy = dict(cand)
                cand_copy["is_weak_topic_match"] = True
                cand_copy["matched_weak_topic"] = matched_wt
                selected.append(cand_copy)
                selected_ids.add(cand["problem_id"])

    # Order gently by rating so earlier days ease into higher ratings, while interleaving weak/other
    weak_selected = sorted(
        [p for p in selected if p["is_weak_topic_match"]],
        key=lambda p: (p["rating"], p["matched_weak_topic"] or ""),
    )
    other_selected = sorted(
        [p for p in selected if not p["is_weak_topic_match"]],
        key=lambda p: p["rating"],
    )

    # Interleave into 14 days evenly so every day feels balanced
    days_buckets: List[List[Dict[str, Any]]] = [[] for _ in range(duration_days)]
    combined_stream: List[Dict[str, Any]] = []
    wi, oi = 0, 0
    while wi < len(weak_selected) or oi < len(other_selected):
        # Place ~3 weak problems for each 1 variety problem
        for _ in range(3):
            if wi < len(weak_selected):
                combined_stream.append(weak_selected[wi])
                wi += 1
        if oi < len(other_selected):
            combined_stream.append(other_selected[oi])
            oi += 1

    for pos, prob in enumerate(combined_stream):
        day_idx = pos % duration_days
        days_buckets[day_idx].append(prob)

    ordered: List[Dict[str, Any]] = []
    weak_matched_total = 0
    for day_idx, day_probs in enumerate(days_buckets):
        # Keep each day ordered cleanly by rating ascending
        day_probs.sort(key=lambda p: (p["rating"], not p["is_weak_topic_match"]))
        for order_idx, prob in enumerate(day_probs, start=1):
            prob["day_number"] = day_idx + 1
            prob["order_in_day"] = order_idx
            wt_info = weak_tag_map.get(prob["matched_weak_topic"]) if prob["matched_weak_topic"] else None
            prob["reason"] = _build_personalized_reason(
                problem_rating=prob["rating"],
                matched_topic_info=wt_info,
                difficulty_info=difficulty_info,
                fallback_tags=prob["tags"],
            )
            if prob["is_weak_topic_match"]:
                weak_matched_total += 1
            ordered.append(prob)

    weak_match_pct = round((weak_matched_total / len(ordered)) * 100.0, 1) if ordered else 0.0
    if expanded_range_used:
        difficulty_info["min_rating"] = cur_min
        difficulty_info["max_rating"] = cur_max
        difficulty_info["difficulty_fallback"] = True
        difficulty_info["difficulty_note"] = (
            (difficulty_info.get("difficulty_note") or "")
            + f" Range was expanded to {cur_min}–{cur_max} to gather enough unique unsolved problems."
        ).strip()

    return ordered, weak_match_pct, expanded_range_used


# -----------------------------------------------------------------------------
# PLAN GENERATION
# -----------------------------------------------------------------------------

def generate_practice_plan(
    user_id: str,
    db: Session,
    problems_per_day: int = DEFAULT_PROBLEMS_PER_DAY,
    collector: Optional[CodeforcesCollector] = None,
) -> Dict[str, Any]:
    """
    Generate and persist a personalized 14-day practice plan for the authenticated user.
    Raises ValueError if eligibility requirements are not met or problems are insufficient.
    Raises CodeforcesAPIError if the Codeforces problemset API cannot be reached.
    """
    if problems_per_day < MIN_PROBLEMS_PER_DAY or problems_per_day > MAX_PROBLEMS_PER_DAY:
        raise ValueError(
            f"problems_per_day must be between {MIN_PROBLEMS_PER_DAY} and {MAX_PROBLEMS_PER_DAY}."
        )

    eligibility = check_eligibility(user_id, db)
    if not eligibility["eligible"]:
        raise ValueError(eligibility["message"])

    weak_topics = identify_weak_topics(user_id, db, limit=3)

    # Identify all problems already solved (ACCEPTED) by this user
    accepted_subs = (
        db.query(SubmissionRecord.platform, SubmissionRecord.problem_id)
        .filter(
            SubmissionRecord.user_id == user_id,
            SubmissionRecord.verdict == "ACCEPTED",
        )
        .all()
    )
    solved_keys = {_normalize_problem_key(p, pid) for p, pid in accepted_subs}

    cf_profile = (
        db.query(PlatformProfile)
        .filter(
            PlatformProfile.user_id == user_id,
            PlatformProfile.platform == "codeforces",
        )
        .first()
    )
    cf_collector = collector or CodeforcesCollector()

    difficulty_info = _resolve_difficulty_band(user_id, db, cf_profile, cf_collector)
    problemset_payload = _fetch_problemset_cached(cf_collector)

    selected_problems, weak_match_pct, _ = _select_problems_for_plan(
        problemset_payload=problemset_payload,
        solved_keys=solved_keys,
        weak_topics=weak_topics,
        difficulty_info=difficulty_info,
        duration_days=PLAN_DURATION_DAYS,
        problems_per_day=problems_per_day,
    )

    # Deactivate any prior active plans for this user (preserve history without deleting!)
    db.query(PracticePlan).filter(
        PracticePlan.user_id == user_id,
        PracticePlan.is_active == True,  # noqa: E712
    ).update({"is_active": False}, synchronize_session=False)

    start_date_str = _utc_today().isoformat()
    plan = PracticePlan(
        user_id=user_id,
        is_active=True,
        duration_days=PLAN_DURATION_DAYS,
        problems_per_day=problems_per_day,
        start_date=start_date_str,
        user_rating=difficulty_info["user_rating"],
        estimated_rating=difficulty_info["estimated_rating"],
        min_rating=difficulty_info["min_rating"],
        max_rating=difficulty_info["max_rating"],
        difficulty_source=difficulty_info["difficulty_source"],
        difficulty_fallback=difficulty_info["difficulty_fallback"],
        difficulty_note=difficulty_info["difficulty_note"],
        weak_topics=weak_topics,
        weak_topic_match_pct=weak_match_pct,
        total_problems=len(selected_problems),
        completed_problems=0,
        completion_percentage=0.0,
        current_streak=0,
        longest_streak=0,
        last_completed_date=None,
    )
    db.add(plan)
    db.flush()  # Assign plan.id

    for prob in selected_problems:
        row = PracticePlanProblem(
            plan_id=plan.id,
            user_id=user_id,
            day_number=prob["day_number"],
            order_in_day=prob["order_in_day"],
            platform=prob["platform"],
            problem_id=prob["problem_id"],
            contest_id=prob["contest_id"],
            problem_index=prob["problem_index"],
            problem_name=prob["problem_name"],
            rating=prob["rating"],
            tags=prob["tags"],
            problem_url=prob["problem_url"],
            is_weak_topic_match=prob["is_weak_topic_match"],
            matched_weak_topic=prob["matched_weak_topic"],
            reason=prob["reason"],
            status="pending",
        )
        db.add(row)

    db.commit()
    db.refresh(plan)
    return _serialize_plan(plan)


# -----------------------------------------------------------------------------
# AUTOMATIC COMPLETION DETECTION & STREAK CALCULATION (IDEMPOTENT)
# -----------------------------------------------------------------------------

def _recompute_streaks_from_dates(date_strings: List[str]) -> Tuple[int, int, Optional[str]]:
    """
    Compute (current_streak, longest_streak, last_completed_date) purely from unique
    completed practice dates. Guarantees idempotency on repeated syncs.
    """
    parsed_dates = sorted({date.fromisoformat(d) for d in date_strings if d})
    if not parsed_dates:
        return 0, 0, None

    longest = 1
    run = 1
    for i in range(1, len(parsed_dates)):
        if (parsed_dates[i] - parsed_dates[i - 1]).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    last_date = parsed_dates[-1]
    today = _utc_today()

    # Current streak stays active if user practiced today or yesterday (UTC)
    if (today - last_date).days <= 1:
        current = 1
        for i in range(len(parsed_dates) - 2, -1, -1):
            if (parsed_dates[i + 1] - parsed_dates[i]).days == 1:
                current += 1
            else:
                break
    else:
        current = 0

    return current, longest, last_date.isoformat()


def sync_plan_completions_for_user(user_id: str, db: Session) -> Dict[str, Any]:
    """
    Match the user's ACCEPTED submissions against pending problems in their active
    practice plan. Strictly idempotent: repeated calls will never duplicate
    completion records or inflate streaks.
    """
    plan = (
        db.query(PracticePlan)
        .filter(
            PracticePlan.user_id == user_id,
            PracticePlan.is_active == True,  # noqa: E712
        )
        .order_by(PracticePlan.created_at.desc())
        .first()
    )
    if not plan:
        return {"newly_completed_count": 0, "completed_problem_ids": [], "plan": None}

    accepted_subs = (
        db.query(SubmissionRecord)
        .filter(
            SubmissionRecord.user_id == user_id,
            SubmissionRecord.verdict == "ACCEPTED",
        )
        .order_by(SubmissionRecord.submitted_at.asc())
        .all()
    )

    accepted_map: Dict[Tuple[str, str], SubmissionRecord] = {}
    for sub in accepted_subs:
        key = _normalize_problem_key(sub.platform, sub.problem_id)
        if key not in accepted_map:
            accepted_map[key] = sub

    existing_completion_prob_ids = {
        row[0]
        for row in db.query(PracticePlanCompletion.plan_problem_id)
        .filter(PracticePlanCompletion.plan_id == plan.id)
        .all()
    }

    pending_problems = (
        db.query(PracticePlanProblem)
        .filter(PracticePlanProblem.plan_id == plan.id)
        .all()
    )

    plan_start_date = None
    try:
        plan_start_date = date.fromisoformat(plan.start_date)
    except Exception:
        pass

    newly_completed_ids: List[str] = []
    now = _utc_now()

    for prob in pending_problems:
        if prob.status == "completed" or prob.id in existing_completion_prob_ids:
            continue

        key = _normalize_problem_key(prob.platform, prob.problem_id)
        matched_sub = accepted_map.get(key)
        if not matched_sub:
            continue

        sub_dt = _parse_iso_datetime(matched_sub.submitted_at)
        if sub_dt is not None:
            completed_at = sub_dt
            if plan_start_date and sub_dt.date() < plan_start_date:
                completed_date = now.date().isoformat()
                completed_at = now
            else:
                completed_date = sub_dt.date().isoformat()
        else:
            completed_at = now
            completed_date = now.date().isoformat()

        completion = PracticePlanCompletion(
            plan_id=plan.id,
            plan_problem_id=prob.id,
            user_id=user_id,
            platform=prob.platform,
            problem_id=prob.problem_id,
            submission_id=matched_sub.submission_id,
            completed_date=completed_date,
            completed_at=completed_at,
        )
        try:
            with db.begin_nested():
                db.add(completion)
                db.flush()
            prob.status = "completed"
            prob.completed_at = completed_at
            prob.completed_submission_id = matched_sub.submission_id
            existing_completion_prob_ids.add(prob.id)
            newly_completed_ids.append(prob.problem_id)
        except IntegrityError:
            # Already recorded concurrently — safely remain idempotent
            continue

    # Recompute aggregates purely from persisted rows (zero risk of drift/duplication)
    all_probs = (
        db.query(PracticePlanProblem)
        .filter(PracticePlanProblem.plan_id == plan.id)
        .all()
    )
    all_completions = (
        db.query(PracticePlanCompletion)
        .filter(PracticePlanCompletion.plan_id == plan.id)
        .all()
    )

    total_count = len(all_probs)
    completed_count = sum(1 for p in all_probs if p.status == "completed")
    completion_pct = round((completed_count / total_count) * 100.0, 1) if total_count > 0 else 0.0

    current_streak, longest_streak, last_date = _recompute_streaks_from_dates(
        [c.completed_date for c in all_completions]
    )

    plan.total_problems = total_count
    plan.completed_problems = completed_count
    plan.completion_percentage = completion_pct
    plan.current_streak = current_streak
    plan.longest_streak = max(longest_streak, plan.longest_streak or 0)
    plan.last_completed_date = last_date
    plan.updated_at = now

    db.commit()
    db.refresh(plan)

    return {
        "newly_completed_count": len(newly_completed_ids),
        "completed_problem_ids": newly_completed_ids,
        "plan": _serialize_plan(plan),
    }


# -----------------------------------------------------------------------------
# SERIALIZATION & QUERY HELPERS
# -----------------------------------------------------------------------------

def _serialize_plan(plan: PracticePlan) -> Dict[str, Any]:
    current_day = _compute_current_day(plan.start_date, plan.duration_days)
    try:
        start_dt = date.fromisoformat(plan.start_date)
    except Exception:
        start_dt = _utc_today()

    probs_by_day: Dict[int, List[PracticePlanProblem]] = defaultdict(list)
    for p in plan.problems:
        probs_by_day[p.day_number].append(p)

    days_list: List[Dict[str, Any]] = []
    completed_days_count = 0
    for day_num in range(1, plan.duration_days + 1):
        day_probs = sorted(probs_by_day.get(day_num, []), key=lambda x: x.order_in_day)
        day_total = len(day_probs)
        day_completed = sum(1 for x in day_probs if x.status == "completed")
        day_remaining = max(0, day_total - day_completed)
        day_done = day_total > 0 and day_completed == day_total
        if day_done:
            completed_days_count += 1
        day_date = (start_dt + timedelta(days=day_num - 1)).isoformat()
        days_list.append(
            {
                "day_number": day_num,
                "date": day_date,
                "total_problems": day_total,
                "completed_problems": day_completed,
                "remaining_problems": day_remaining,
                "is_completed": day_done,
                "is_today": day_num == current_day,
                "problems": [
                    {
                        "id": p.id,
                        "day_number": p.day_number,
                        "order_in_day": p.order_in_day,
                        "platform": p.platform,
                        "problem_id": p.problem_id,
                        "contest_id": p.contest_id,
                        "problem_index": p.problem_index,
                        "problem_name": p.problem_name,
                        "rating": p.rating,
                        "tags": p.tags or [],
                        "problem_url": p.problem_url,
                        "is_weak_topic_match": bool(p.is_weak_topic_match),
                        "matched_weak_topic": p.matched_weak_topic,
                        "reason": p.reason,
                        "status": p.status,
                        "completed_at": p.completed_at,
                        "completed_submission_id": p.completed_submission_id,
                    }
                    for p in day_probs
                ],
            }
        )

    remaining_total = max(0, plan.total_problems - plan.completed_problems)

    return {
        "id": plan.id,
        "user_id": plan.user_id,
        "is_active": plan.is_active,
        "duration_days": plan.duration_days,
        "problems_per_day": plan.problems_per_day,
        "start_date": plan.start_date,
        "current_day": current_day,
        "user_rating": plan.user_rating,
        "estimated_rating": plan.estimated_rating,
        "min_rating": plan.min_rating,
        "max_rating": plan.max_rating,
        "difficulty_source": plan.difficulty_source,
        "difficulty_fallback": bool(plan.difficulty_fallback),
        "difficulty_note": plan.difficulty_note,
        "weak_topics": plan.weak_topics or [],
        "weak_topic_match_pct": plan.weak_topic_match_pct,
        "total_problems": plan.total_problems,
        "completed_problems": plan.completed_problems,
        "remaining_problems": remaining_total,
        "completion_percentage": plan.completion_percentage,
        "completed_days": completed_days_count,
        "current_streak": plan.current_streak,
        "longest_streak": plan.longest_streak,
        "last_completed_date": plan.last_completed_date,
        "days": days_list,
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
    }


def get_active_plan_response(user_id: str, db: Session) -> Dict[str, Any]:
    eligibility = check_eligibility(user_id, db)
    plan = (
        db.query(PracticePlan)
        .filter(
            PracticePlan.user_id == user_id,
            PracticePlan.is_active == True,  # noqa: E712
        )
        .order_by(PracticePlan.created_at.desc())
        .first()
    )
    if not plan:
        return {"has_plan": False, "eligibility": eligibility, "plan": None}
    return {
        "has_plan": True,
        "eligibility": eligibility,
        "plan": _serialize_plan(plan),
    }


def get_plan_by_id_response(plan_id: str, user_id: str, db: Session) -> Optional[Dict[str, Any]]:
    plan = (
        db.query(PracticePlan)
        .filter(PracticePlan.id == plan_id, PracticePlan.user_id == user_id)
        .first()
    )
    if not plan:
        return None
    return _serialize_plan(plan)


def get_today_plan_response(user_id: str, db: Session) -> Dict[str, Any]:
    plan = (
        db.query(PracticePlan)
        .filter(
            PracticePlan.user_id == user_id,
            PracticePlan.is_active == True,  # noqa: E712
        )
        .order_by(PracticePlan.created_at.desc())
        .first()
    )
    if not plan:
        return {
            "has_plan": False,
            "current_day": None,
            "date": None,
            "total_problems": 0,
            "completed_problems": 0,
            "remaining_problems": 0,
            "problems": [],
            "pending_problems": [],
            "completed_list": [],
            "message": "You do not have an active practice plan yet. Generate one from My Practice Plan once you have at least 50 synced submissions.",
        }

    serialized = _serialize_plan(plan)
    current_day = serialized["current_day"]
    today_obj = next((d for d in serialized["days"] if d["day_number"] == current_day), None)
    if not today_obj:
        return {
            "has_plan": True,
            "current_day": current_day,
            "date": None,
            "total_problems": 0,
            "completed_problems": 0,
            "remaining_problems": 0,
            "problems": [],
            "pending_problems": [],
            "completed_list": [],
            "message": f"No problems scheduled for Day {current_day}.",
        }

    probs = today_obj["problems"]
    pending = [p for p in probs if p["status"] != "completed"]
    completed = [p for p in probs if p["status"] == "completed"]
    return {
        "has_plan": True,
        "current_day": current_day,
        "date": today_obj["date"],
        "total_problems": today_obj["total_problems"],
        "completed_problems": today_obj["completed_problems"],
        "remaining_problems": today_obj["remaining_problems"],
        "problems": probs,
        "pending_problems": pending,
        "completed_list": completed,
        "message": (
            f"Day {current_day}: {today_obj['completed_problems']}/{today_obj['total_problems']} completed, "
            f"{today_obj['remaining_problems']} pending."
        ),
    }


# -----------------------------------------------------------------------------
# RAG CHATBOT INTEGRATION HELPERS
# -----------------------------------------------------------------------------

def build_practice_plan_chat_context(user_id: str, db: Session) -> Optional[Dict[str, Any]]:
    """
    Build a concise, strictly user-scoped summary of the authenticated user's active
    14-day practice plan for grounding RAG chatbot responses.
    """
    plan = (
        db.query(PracticePlan)
        .filter(
            PracticePlan.user_id == user_id,
            PracticePlan.is_active == True,  # noqa: E712
        )
        .order_by(PracticePlan.created_at.desc())
        .first()
    )
    if not plan:
        return None

    serialized = _serialize_plan(plan)
    current_day = serialized["current_day"]
    today_obj = next((d for d in serialized["days"] if d["day_number"] == current_day), None)
    today_problems = today_obj["problems"] if today_obj else []
    pending_today = [p for p in today_problems if p["status"] != "completed"]
    completed_today = [p for p in today_problems if p["status"] == "completed"]

    all_problems = [p for d in serialized["days"] for p in d["problems"]]
    next_pending = [p for p in all_problems if p["status"] != "completed"][:5]

    return {
        "has_plan": True,
        "plan_id": serialized["id"],
        "current_day": current_day,
        "duration_days": serialized["duration_days"],
        "completion_percentage": serialized["completion_percentage"],
        "completed_problems": serialized["completed_problems"],
        "remaining_problems": serialized["remaining_problems"],
        "total_problems": serialized["total_problems"],
        "completed_days": serialized["completed_days"],
        "current_streak": serialized["current_streak"],
        "longest_streak": serialized["longest_streak"],
        "min_rating": serialized["min_rating"],
        "max_rating": serialized["max_rating"],
        "user_rating": serialized["user_rating"],
        "difficulty_fallback": serialized["difficulty_fallback"],
        "weak_topics": [_display_tag(t["tag"]) for t in serialized["weak_topics"]],
        "weak_topic_match_pct": serialized["weak_topic_match_pct"],
        "today_problems": today_problems,
        "pending_today": pending_today,
        "completed_today": completed_today,
        "next_pending_problems": next_pending,
        "all_problems": all_problems,
    }


def answer_practice_plan_query_deterministic(
    query: str,
    plan_ctx: Optional[Dict[str, Any]],
) -> str:
    """
    Generate an accurate, strictly grounded response to practice-plan questions
    directly from the user's saved database plan (used by mock LLM / fallback).
    """
    if not plan_ctx or not plan_ctx.get("has_plan"):
        return (
            "### 📅 My Practice Plan\n"
            "- You don't have an active 14-day practice plan yet.\n"
            "- Open **My Practice Plan** in the sidebar to generate one once you have at least 50 synced submissions."
        )

    q = query.lower().strip()
    cur_day = plan_ctx["current_day"]
    today_probs = plan_ctx["today_problems"]
    pending_today = plan_ctx["pending_today"]
    completed_today = plan_ctx["completed_today"]
    all_probs = plan_ctx["all_problems"]

    # 1. "Why was this problem recommended?" (match specific problem name or ID if mentioned)
    if "why" in q and ("recommend" in q or "this problem" in q or "plan" in q):
        matched_prob = None
        for p in all_probs:
            p_name = p["problem_name"].lower()
            p_id = p["problem_id"].lower()
            if p_name in q or p_id in q:
                matched_prob = p
                break
        if matched_prob is None:
            matched_prob = pending_today[0] if pending_today else (today_probs[0] if today_probs else (all_probs[0] if all_probs else None))

        if matched_prob:
            return (
                f"### 🎯 Why **{matched_prob['problem_name']}** ({matched_prob['problem_id']}) Was Recommended\n"
                f"- **Day {matched_prob['day_number']}** | Platform: `{matched_prob['platform'].title()}` | Rating: **{matched_prob['rating']}** | Tags: {', '.join(matched_prob['tags'])}\n"
                f"- **Reason:** {matched_prob['reason']}\n"
                f"- **Status:** {matched_prob['status'].title()} | Link: {matched_prob['problem_url']}"
            )

    # 2. "How much of my practice plan is completed?" / progress / streak
    if any(k in q for k in ["how much", "progress", "percent", "completed", "streak", "status"]):
        weak_str = ", ".join(plan_ctx["weak_topics"]) if plan_ctx["weak_topics"] else "N/A"
        return (
            f"### 📊 Your 14-Day Practice Plan Progress\n"
            f"- **Overall Completion:** **{plan_ctx['completion_percentage']}%** ({plan_ctx['completed_problems']} of {plan_ctx['total_problems']} problems completed, {plan_ctx['remaining_problems']} remaining)\n"
            f"- **Current Day:** Day {cur_day} of {plan_ctx['duration_days']} ({len(completed_today)}/{len(today_probs)} completed today)\n"
            f"- **Practice Streak:** {plan_ctx['current_streak']} day{'s' if plan_ctx['current_streak'] != 1 else ''} (Longest: {plan_ctx['longest_streak']})\n"
            f"- **Weak Topics Targeted:** {weak_str} ({plan_ctx['weak_topic_match_pct']}% of plan problems)\n"
            f"- **Target Rating Band:** {plan_ctx['min_rating']}–{plan_ctx['max_rating']}"
        )

    # 3. "Which problems are pending today?"
    if "pending" in q:
        if not pending_today:
            return (
                f"### ✅ Day {cur_day} Pending Problems\n"
                f"- You have completed all **{len(today_probs)}** problems scheduled for **Day {cur_day}**!\n"
                f"- Overall progress: **{plan_ctx['completion_percentage']}%** ({plan_ctx['completed_problems']}/{plan_ctx['total_problems']}) | Streak: **{plan_ctx['current_streak']}** day(s)."
            )
        lines = [
            f"{idx}. **{p['problem_name']}** ({p['problem_id']}, Rating {p['rating']}, Tags: {', '.join(p['tags'])})\n"
            f"   - {p['reason']}\n"
            f"   - Link: {p['problem_url']}"
            for idx, p in enumerate(pending_today, 1)
        ]
        return (
            f"### ⏳ Pending Problems for Today (Day {cur_day})\n"
            + "\n".join(lines)
            + f"\n\nOverall progress: **{plan_ctx['completion_percentage']}%** ({plan_ctx['completed_problems']}/{plan_ctx['total_problems']} done)."
        )

    # 4. Default for "What should I solve today?" / "What should I practice next?"
    target_list = pending_today if pending_today else plan_ctx["next_pending_problems"]
    if not target_list:
        return (
            f"### 🎉 Practice Plan Completed!\n"
            f"- You have completed all **{plan_ctx['total_problems']}** problems in your 14-day practice plan (**100%**).\n"
            f"- Generate a fresh 14-day plan from **My Practice Plan** to keep improving!"
        )

    heading = (
        f"### 📅 What to Solve Today (Day {cur_day})"
        if pending_today
        else "### 🚀 What to Practice Next"
    )
    lines = [
        f"{idx}. **{p['problem_name']}** ({p['problem_id']}, Rating {p['rating']}, Tags: {', '.join(p['tags'])}) — Day {p['day_number']}\n"
        f"   - {p['reason']}\n"
        f"   - Link: {p['problem_url']}"
        for idx, p in enumerate(target_list, 1)
    ]
    return (
        heading + "\n"
        + "\n".join(lines)
        + f"\n\nProgress: **{plan_ctx['completion_percentage']}%** ({plan_ctx['completed_problems']}/{plan_ctx['total_problems']} completed) | Current streak: **{plan_ctx['current_streak']}** day(s)."
    )
