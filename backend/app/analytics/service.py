import logging
import os
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from app.collectors.codeforces import CodeforcesCollector
from app.models.practice_plan import PracticePlan
from app.models.profile import PlatformProfile
from app.models.submission import SubmissionRecord
from app.models.user import User

logger = logging.getLogger(__name__)

# Optional live Codeforces rating cache (bypassed under pytest for determinism)
_CF_INFO_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CF_INFO_CACHE_TTL_SEC = 300  # 5 minutes

# Meta-tags that do not represent algorithmic topics
IGNORED_TAGS = {"*special"}

# Canonical topic grouping mapping lowercase platform tags -> readable category
TAG_TO_CANONICAL_TOPIC: Dict[str, str] = {
    "dp": "Dynamic Programming",
    "dynamic programming": "Dynamic Programming",
    "memoization": "Dynamic Programming",
    "greedy": "Greedy",
    "graphs": "Graphs",
    "graph": "Graphs",
    "shortest paths": "Graphs",
    "flows": "Graphs",
    "graph matchings": "Graphs",
    "dsu": "Graphs",
    "disjoint set": "Graphs",
    "2-sat": "Graphs",
    "dfs and similar": "Graphs",
    "bfs": "Graphs",
    "dfs": "Graphs",
    "trees": "Trees",
    "tree": "Trees",
    "binary search": "Binary Search",
    "ternary search": "Binary Search",
    "two pointers": "Two Pointers",
    "sliding window": "Two Pointers",
    "sortings": "Sorting",
    "sorting": "Sorting",
    "searching": "Searching",
    "search": "Searching",
    "math": "Mathematics",
    "mathematics": "Mathematics",
    "combinatorics": "Mathematics",
    "probabilities": "Mathematics",
    "geometry": "Mathematics",
    "matrices": "Mathematics",
    "number theory": "Number Theory",
    "chinese remainder theorem": "Number Theory",
    "strings": "Strings",
    "string": "Strings",
    "string suffix structures": "Strings",
    "arrays": "Arrays",
    "array": "Arrays",
    "hashing": "Hashing",
    "hash table": "Hashing",
    "hash": "Hashing",
    "bitmasks": "Bit Manipulation",
    "bit manipulation": "Bit Manipulation",
    "data structures": "Data Structures",
    "segment tree": "Data Structures",
    "fenwick tree": "Data Structures",
    "stack": "Data Structures",
    "queue": "Data Structures",
    "heap": "Data Structures",
    "backtracking": "Backtracking",
    "recursion": "Backtracking",
    "implementation": "Implementation",
    "brute force": "Implementation",
    "constructive algorithms": "Implementation",
    "simulation": "Implementation",
    "divide and conquer": "Divide and Conquer",
    "games": "Games",
    "interactive": "Interactive",
    "expression parsing": "Expression Parsing",
}

CODEFORCES_BANDS_SPEC = [
    ("Below 1000", 0, 999),
    ("1000–1199", 1000, 1199),
    ("1200–1399", 1200, 1399),
    ("1400–1599", 1400, 1599),
    ("1600–1799", 1600, 1799),
    ("1800–1999", 1800, 1999),
    ("2000 and above", 2000, None),
]

PLATFORM_DISPLAY = {
    "codeforces": "Codeforces",
    "leetcode": "LeetCode",
    "codechef": "CodeChef",
    "atcoder": "AtCoder",
}

VERDICT_LABELS = {
    "ACCEPTED": "Accepted",
    "WRONG_ANSWER": "Wrong Answer",
    "TIME_LIMIT_EXCEEDED": "Time Limit Exceeded",
    "RUNTIME_ERROR": "Runtime Error",
    "COMPILATION_ERROR": "Compilation Error",
    "MEMORY_LIMIT_EXCEEDED": "Memory Limit Exceeded",
    "OTHER": "Other",
}


def _problem_key(platform: str, problem_id: str) -> Tuple[str, str]:
    """Platform-scoped unique problem identifier so IDs across platforms never merge."""
    return (
        str(platform or "").strip().lower(),
        str(problem_id or "").strip().upper(),
    )


def _normalize_verdict(verdict: Optional[str]) -> str:
    v = str(verdict or "OTHER").strip().upper()
    if v in {"OK", "AC", "ACCEPTED"}:
        return "ACCEPTED"
    if v in {"WA", "WRONG_ANSWER", "WRONG ANSWER"}:
        return "WRONG_ANSWER"
    if v in {"TLE", "TIME_LIMIT_EXCEEDED", "TIME LIMIT EXCEEDED"}:
        return "TIME_LIMIT_EXCEEDED"
    if v in {"RTE", "RE", "RUNTIME_ERROR", "RUNTIME ERROR"}:
        return "RUNTIME_ERROR"
    if v in {"CE", "CTE", "COMPILATION_ERROR", "COMPILE ERROR"}:
        return "COMPILATION_ERROR"
    if v in {"MLE", "MEMORY_LIMIT_EXCEEDED", "MEMORY LIMIT EXCEEDED"}:
        return "MEMORY_LIMIT_EXCEEDED"
    return "OTHER"


def _parse_numeric_rating(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    try:
        val = int(float(str(raw).strip()))
        return val if val > 0 else None
    except Exception:
        return None


def _rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round((numerator / denominator) * 100.0, 1)


def parse_submission_timestamp(raw_ts: Optional[str]) -> Optional[datetime]:
    """
    Safely parse platform timestamps into UTC datetime objects.
    Supports ISO-8601 (Codeforces, LeetCode) and CodeChef format ('08:42 PM 16/09/26').
    Returns None if missing or unparseable instead of fabricating a timestamp.
    """
    if not raw_ts:
        return None
    text = str(raw_ts).strip()
    if not text:
        return None

    # ISO-8601
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass

    # Platform-specific common formats (including CodeChef: '08:42 PM 16/09/26')
    formats = [
        "%I:%M %p %d/%m/%y",
        "%I:%M %p %d/%m/%Y",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%y %H:%M:%S",
        "%d/%m/%Y",
        "%d/%m/%y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except Exception:
            continue

    # Numeric Unix epoch fallback
    try:
        epoch = float(text)
        if epoch > 1_000_000_000:
            return datetime.fromtimestamp(epoch, tz=timezone.utc)
    except Exception:
        pass

    return None


def _canonical_topic_for_tag(raw_tag: str) -> Optional[str]:
    norm = str(raw_tag or "").strip().lower()
    if not norm or norm in IGNORED_TAGS:
        return None
    if norm in TAG_TO_CANONICAL_TOPIC:
        return TAG_TO_CANONICAL_TOPIC[norm]
    return norm.title()


def _fetch_cf_rating_info(
    cf_handle: Optional[str],
    fetch_live_rating: bool = True,
) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    """Fetch Codeforces rating & rank safely with caching; gracefully returns None if unavailable."""
    if not cf_handle:
        return None, None, "No Codeforces profile connected."
    if not fetch_live_rating:
        return None, None, "Live rating fetch disabled for this call."

    key = cf_handle.strip().lower()
    use_cache = not bool(os.getenv("PYTEST_CURRENT_TEST"))
    now = time.time()
    if use_cache and key in _CF_INFO_CACHE:
        ts, info = _CF_INFO_CACHE[key]
        if (now - ts) < _CF_INFO_CACHE_TTL_SEC:
            rating = info.get("rating")
            rank = info.get("rank")
            if isinstance(rating, (int, float)) and rating > 0:
                return int(rating), str(rank) if rank else None, None
            return None, str(rank) if rank else None, "Codeforces account is currently unrated."

    try:
        info = CodeforcesCollector(timeout=6.0).fetch_user_info(cf_handle)
        if use_cache:
            _CF_INFO_CACHE[key] = (now, info)
        rating = info.get("rating")
        rank = info.get("rank")
        if isinstance(rating, (int, float)) and rating > 0:
            return int(rating), str(rank) if rank else None, None
        return None, str(rank) if rank else None, "Codeforces account is currently unrated."
    except Exception as exc:
        logger.warning(f"Could not fetch live Codeforces rating for '{cf_handle}': {exc}")
        return None, None, "Live Codeforces rating temporarily unavailable."


def _compute_streaks(dates_set: Set[date]) -> Tuple[int, int]:
    """Compute (current_streak, longest_streak) from unique UTC submission dates."""
    if not dates_set:
        return 0, 0
    sorted_dates = sorted(dates_set)
    longest = 1
    run = 1
    for i in range(1, len(sorted_dates)):
        if (sorted_dates[i] - sorted_dates[i - 1]).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    today = datetime.now(timezone.utc).date()
    last = sorted_dates[-1]
    if (today - last).days <= 1:
        current = 1
        for i in range(len(sorted_dates) - 2, -1, -1):
            if (sorted_dates[i + 1] - sorted_dates[i]).days == 1:
                current += 1
            else:
                break
    else:
        current = 0
    return current, longest


def _load_user_context(user_id: str, db: Session):
    user = db.query(User).filter(User.id == user_id).first()
    subs = db.query(SubmissionRecord).filter(SubmissionRecord.user_id == user_id).all()
    profiles = (
        db.query(PlatformProfile)
        .filter(
            PlatformProfile.user_id == user_id,
            PlatformProfile.platform.in_(["codeforces", "leetcode", "codechef", "atcoder"]),
        )
        .all()
    )
    active_plan = (
        db.query(PracticePlan)
        .filter(PracticePlan.user_id == user_id, PracticePlan.is_active == True)  # noqa: E712
        .order_by(PracticePlan.created_at.desc())
        .first()
    )
    return user, subs, profiles, active_plan


# -----------------------------------------------------------------------------
# SECTION BUILDERS (ALL OPERATE ON IN-MEMORY FILTERED RECORDS FOR user_id)
# -----------------------------------------------------------------------------

def _build_overview(
    user: Optional[User],
    subs: List[SubmissionRecord],
    profiles: List[PlatformProfile],
    cf_rating: Optional[int],
    cf_rank: Optional[str],
    cf_note: Optional[str],
) -> Dict[str, Any]:
    total = len(subs)
    attempted_keys: Set[Tuple[str, str]] = set()
    solved_keys: Set[Tuple[str, str]] = set()

    verdict_counts: Dict[str, int] = defaultdict(int)
    for s in subs:
        key = _problem_key(s.platform, s.problem_id)
        attempted_keys.add(key)
        v = _normalize_verdict(s.verdict)
        verdict_counts[v] += 1
        if v == "ACCEPTED":
            solved_keys.add(key)

    accepted = verdict_counts["ACCEPTED"]
    connected = [{"platform": p.platform, "handle": p.handle} for p in profiles]

    return {
        "username": user.username if user else "Unknown",
        "has_data": total > 0,
        "total_submissions": total,
        "unique_problems_attempted": len(attempted_keys),
        "unique_problems_solved": len(solved_keys),
        "accepted_submissions": accepted,
        "wrong_answers": verdict_counts["WRONG_ANSWER"],
        "time_limit_exceeded": verdict_counts["TIME_LIMIT_EXCEEDED"],
        "runtime_errors": verdict_counts["RUNTIME_ERROR"],
        "compilation_errors": verdict_counts["COMPILATION_ERROR"],
        "other_verdicts": verdict_counts["OTHER"] + verdict_counts["MEMORY_LIMIT_EXCEEDED"],
        "acceptance_rate": _rate(accepted, total),
        "connected_platforms_count": len(connected),
        "connected_platforms": connected,
        "codeforces_rating": cf_rating,
        "codeforces_rank": cf_rank,
        "codeforces_rating_note": cf_note,
    }


def _build_platforms(
    subs: List[SubmissionRecord],
    profiles: List[PlatformProfile],
    cf_rating: Optional[int],
    cf_rank: Optional[str],
) -> Dict[str, Any]:
    profile_map = {p.platform.lower(): p for p in profiles}
    subs_by_plat: Dict[str, List[SubmissionRecord]] = defaultdict(list)
    for s in subs:
        subs_by_plat[str(s.platform or "").strip().lower()].append(s)

    items: List[Dict[str, Any]] = []
    for plat in ["codeforces", "leetcode", "codechef", "atcoder"]:
        plat_subs = subs_by_plat.get(plat, [])
        prof = profile_map.get(plat)
        total = len(plat_subs)
        attempted_keys: Set[Tuple[str, str]] = set()
        solved_keys: Set[Tuple[str, str]] = set()
        vcounts: Dict[str, int] = defaultdict(int)
        latest_dt: Optional[datetime] = None

        for s in plat_subs:
            pk = _problem_key(s.platform, s.problem_id)
            attempted_keys.add(pk)
            v = _normalize_verdict(s.verdict)
            vcounts[v] += 1
            if v == "ACCEPTED":
                solved_keys.add(pk)
            dt = parse_submission_timestamp(s.submitted_at)
            if dt and (latest_dt is None or dt > latest_dt):
                latest_dt = dt

        rating_label = None
        rating_value = None
        note = None
        if plat == "codeforces":
            if cf_rating is not None:
                rating_label = "CF Rating"
                rating_value = f"{cf_rating}" + (f" ({cf_rank.title()})" if cf_rank else "")
            else:
                note = "Codeforces rating unavailable (unrated or API unreachable)."
        elif plat == "leetcode":
            note = "Contest rating is not stored by the current metadata sync."
        elif plat == "codechef":
            note = "CodeChef star rating is not stored by the current metadata sync."
        elif plat == "atcoder":
            note = "AtCoder rating and problem difficulty are not stored by the Kenkoooo public submission metadata sync."

        items.append(
            {
                "platform": plat,
                "display_name": PLATFORM_DISPLAY[plat],
                "connected": prof is not None,
                "handle": prof.handle if prof else None,
                "total_submissions": total,
                "unique_problems_attempted": len(attempted_keys),
                "unique_problems_solved": len(solved_keys),
                "accepted_submissions": vcounts["ACCEPTED"],
                "wrong_answers": vcounts["WRONG_ANSWER"],
                "time_limit_exceeded": vcounts["TIME_LIMIT_EXCEEDED"],
                "runtime_errors": vcounts["RUNTIME_ERROR"],
                "acceptance_rate": _rate(vcounts["ACCEPTED"], total),
                "platform_rating_label": rating_label,
                "platform_rating_value": rating_value,
                "most_recent_submission_date": latest_dt.strftime("%Y-%m-%d") if latest_dt else None,
                "note": note,
            }
        )

    return {
        "platforms": items,
        "comparison_note": (
            "Platform ratings and difficulty scales are independent and not directly equivalent. "
            "Unique problem counts are strictly scoped per platform."
        ),
    }


def _build_topics(subs: List[SubmissionRecord]) -> Dict[str, Any]:
    # Aggregate tags across all submissions belonging to each unique problem key
    prob_meta: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for s in subs:
        pk = _problem_key(s.platform, s.problem_id)
        if pk not in prob_meta:
            prob_meta[pk] = {
                "canonical_topics": set(),
                "raw_tags": set(),
                "total_subs": 0,
                "accepted_subs": 0,
                "failed_subs": 0,
                "solved": False,
            }
        entry = prob_meta[pk]
        entry["total_subs"] += 1
        v = _normalize_verdict(s.verdict)
        if v == "ACCEPTED":
            entry["accepted_subs"] += 1
            entry["solved"] = True
        else:
            entry["failed_subs"] += 1

        if s.tags and isinstance(s.tags, list):
            for rt in s.tags:
                ct = _canonical_topic_for_tag(rt)
                if ct:
                    entry["canonical_topics"].add(ct)
                    entry["raw_tags"].add(str(rt).strip().lower())

    topic_stats: Dict[str, Dict[str, Any]] = {}
    classified_solved = 0
    unclassified_solved = 0
    unclassified_attempted = 0
    has_topic_metadata = False

    for pk, meta in prob_meta.items():
        topics = meta["canonical_topics"]
        if not topics:
            topics = {"Unclassified"}
            unclassified_attempted += 1
            if meta["solved"]:
                unclassified_solved += 1
        else:
            has_topic_metadata = True
            if meta["solved"]:
                classified_solved += 1

        for topic in topics:
            if topic not in topic_stats:
                topic_stats[topic] = {
                    "topic": topic,
                    "solved_keys": set(),
                    "attempted_keys": set(),
                    "accepted_submissions": 0,
                    "total_submissions": 0,
                    "failed_submissions": 0,
                    "raw_tags": set(),
                }
            ts = topic_stats[topic]
            ts["attempted_keys"].add(pk)
            if meta["solved"]:
                ts["solved_keys"].add(pk)
            ts["accepted_submissions"] += meta["accepted_subs"]
            ts["total_submissions"] += meta["total_subs"]
            ts["failed_submissions"] += meta["failed_subs"]
            if topic != "Unclassified":
                for rt in meta["raw_tags"]:
                    if _canonical_topic_for_tag(rt) == topic:
                        ts["raw_tags"].add(rt)

    serialized_topics: List[Dict[str, Any]] = []
    for topic, ts in topic_stats.items():
        total_s = ts["total_submissions"]
        acc_s = ts["accepted_submissions"]
        serialized_topics.append(
            {
                "topic": topic,
                "unique_problems_solved": len(ts["solved_keys"]),
                "unique_problems_attempted": len(ts["attempted_keys"]),
                "accepted_submissions": acc_s,
                "total_submissions": total_s,
                "failed_submissions": ts["failed_submissions"],
                "acceptance_rate": _rate(acc_s, total_s),
                "raw_tags": sorted(ts["raw_tags"]),
            }
        )

    # Keep Unclassified at the end for cleaner visual ranking
    serialized_topics.sort(
        key=lambda x: (
            1 if x["topic"] == "Unclassified" else 0,
            -x["unique_problems_solved"],
            -x["unique_problems_attempted"],
            x["topic"],
        )
    )

    real_topics = [t for t in serialized_topics if t["topic"] != "Unclassified"]
    strongest = sorted(
        [t for t in real_topics if t["unique_problems_solved"] > 0],
        key=lambda x: (-x["unique_problems_solved"], -x["acceptance_rate"], -x["total_submissions"]),
    )[:5]

    improvement_candidates = [
        t
        for t in real_topics
        if t["failed_submissions"] > 0 or t["unique_problems_attempted"] > t["unique_problems_solved"]
    ]
    improvement = sorted(
        improvement_candidates,
        key=lambda x: (
            x["unique_problems_solved"] / max(1, x["unique_problems_attempted"]),
            x["acceptance_rate"],
            -x["failed_submissions"],
            -x["total_submissions"],
        ),
    )[:5]

    return {
        "topics": serialized_topics,
        "strongest_topics": strongest,
        "improvement_topics": improvement,
        "unclassified_solved": unclassified_solved,
        "unclassified_attempted": unclassified_attempted,
        "classified_solved_count": classified_solved,
        "has_topic_metadata": has_topic_metadata,
        "overlap_note": (
            "A problem tagged with multiple algorithms is counted once under each relevant category "
            "(never double-counted within the same category), so category sums can exceed total unique problems. "
            "Problems without platform tag metadata appear under 'Unclassified'."
        ),
    }


def _build_difficulty(subs: List[SubmissionRecord]) -> Dict[str, Any]:
    # Deduplicate per (platform, problem_id)
    cf_probs: Dict[str, Dict[str, Any]] = {}
    other_probs: Dict[str, Dict[str, Dict[str, Any]]] = {
        "leetcode": {},
        "codechef": {},
        "atcoder": {},
    }

    for s in subs:
        plat = str(s.platform or "").strip().lower()
        pid = str(s.problem_id or "").strip().upper()
        is_acc = _normalize_verdict(s.verdict) == "ACCEPTED"

        if plat == "codeforces":
            if pid not in cf_probs:
                cf_probs[pid] = {"rating": None, "solved": False}
            r = _parse_numeric_rating(s.difficulty)
            if r is not None:
                cf_probs[pid]["rating"] = r
            if is_acc:
                cf_probs[pid]["solved"] = True
        elif plat in other_probs:
            if pid not in other_probs[plat]:
                other_probs[plat][pid] = {"label": None, "solved": False}
            if s.difficulty and str(s.difficulty).strip():
                other_probs[plat][pid]["label"] = str(s.difficulty).strip()
            if is_acc:
                other_probs[plat][pid]["solved"] = True

    band_counts = {
        name: {"solved": 0, "attempted": 0, "min": min_r, "max": max_r}
        for name, min_r, max_r in CODEFORCES_BANDS_SPEC
    }
    rated_solved_ratings: List[int] = []
    unrated_solved = 0

    for info in cf_probs.values():
        rating = info["rating"]
        solved = info["solved"]
        if rating is None:
            if solved:
                unrated_solved += 1
            continue
        for name, min_r, max_r in CODEFORCES_BANDS_SPEC:
            if rating >= min_r and (max_r is None or rating <= max_r):
                band_counts[name]["attempted"] += 1
                if solved:
                    band_counts[name]["solved"] += 1
                    rated_solved_ratings.append(rating)
                break

    cf_bands = [
        {
            "band": name,
            "min_rating": band_counts[name]["min"],
            "max_rating": band_counts[name]["max"],
            "unique_problems_solved": band_counts[name]["solved"],
            "unique_problems_attempted": band_counts[name]["attempted"],
        }
        for name, _, _ in CODEFORCES_BANDS_SPEC
    ]

    highest = max(rated_solved_ratings) if rated_solved_ratings else None
    avg_rating = (
        round(sum(rated_solved_ratings) / len(rated_solved_ratings), 1)
        if rated_solved_ratings
        else None
    )

    other_platform_items: List[Dict[str, Any]] = []
    for plat in ["leetcode", "codechef", "atcoder"]:
        label_counts: Dict[str, int] = defaultdict(int)
        unavail_solved = 0
        for info in other_probs[plat].values():
            if not info["solved"]:
                continue
            if info["label"]:
                label_counts[info["label"]] += 1
            else:
                unavail_solved += 1

        if label_counts:
            note = f"Displays native {PLATFORM_DISPLAY[plat]} difficulty labels separately from Codeforces ratings."
        elif unavail_solved > 0:
            note = (
                f"Difficulty labels are not provided by the current {PLATFORM_DISPLAY[plat]} "
                f"public submission sync ({unavail_solved} solved problem(s) without difficulty metadata)."
            )
        else:
            note = f"No solved {PLATFORM_DISPLAY[plat]} problems synced yet."

        other_platform_items.append(
            {
                "platform": plat,
                "display_name": PLATFORM_DISPLAY[plat],
                "labels": dict(label_counts),
                "unavailable_solved_count": unavail_solved,
                "note": note,
            }
        )

    return {
        "codeforces_bands": cf_bands,
        "codeforces_rated_solved_count": len(rated_solved_ratings),
        "codeforces_unrated_solved_count": unrated_solved,
        "codeforces_highest_rating_solved": highest,
        "codeforces_average_rating_solved": avg_rating,
        "other_platforms": other_platform_items,
        "rating_separation_note": (
            "Codeforces numeric ratings are grouped separately and never combined with "
            "LeetCode, CodeChef, or AtCoder difficulty labels."
        ),
    }


def _build_activity(
    subs: List[SubmissionRecord],
    active_plan: Optional[PracticePlan],
) -> Dict[str, Any]:
    total = len(subs)
    verdict_counts: Dict[str, int] = defaultdict(int)
    daily_total: Dict[date, int] = defaultdict(int)
    daily_acc: Dict[date, int] = defaultdict(int)
    daily_solved_keys: Dict[date, Set[Tuple[str, str]]] = defaultdict(set)

    weekly_total: Dict[date, int] = defaultdict(int)
    weekly_acc: Dict[date, int] = defaultdict(int)
    weekly_solved_keys: Dict[date, Set[Tuple[str, str]]] = defaultdict(set)

    monthly_total: Dict[str, int] = defaultdict(int)
    monthly_acc: Dict[str, int] = defaultdict(int)
    monthly_solved_keys: Dict[str, Set[Tuple[str, str]]] = defaultdict(set)

    weekday_counts: Dict[str, int] = defaultdict(int)
    active_dates: Set[date] = set()
    unparsed_ts = 0

    for s in subs:
        v = _normalize_verdict(s.verdict)
        verdict_counts[v] += 1
        is_acc = v == "ACCEPTED"
        pk = _problem_key(s.platform, s.problem_id)

        dt = parse_submission_timestamp(s.submitted_at)
        if dt is None:
            unparsed_ts += 1
            continue

        d = dt.date()
        active_dates.add(d)
        daily_total[d] += 1
        weekday_counts[d.strftime("%A")] += 1
        if is_acc:
            daily_acc[d] += 1
            daily_solved_keys[d].add(pk)

        week_start = d - timedelta(days=d.weekday())
        weekly_total[week_start] += 1
        if is_acc:
            weekly_acc[week_start] += 1
            weekly_solved_keys[week_start].add(pk)

        month_key = d.strftime("%Y-%m")
        monthly_total[month_key] += 1
        if is_acc:
            monthly_acc[month_key] += 1
            monthly_solved_keys[month_key].add(pk)

    ordered_verdicts = [
        "ACCEPTED",
        "WRONG_ANSWER",
        "TIME_LIMIT_EXCEEDED",
        "RUNTIME_ERROR",
        "COMPILATION_ERROR",
        "MEMORY_LIMIT_EXCEEDED",
        "OTHER",
    ]
    verdict_dist = [
        {
            "verdict": v,
            "label": VERDICT_LABELS[v],
            "count": verdict_counts[v],
            "percentage": _rate(verdict_counts[v], total),
        }
        for v in ordered_verdicts
        if verdict_counts[v] > 0
    ]

    accepted_count = verdict_counts["ACCEPTED"]
    non_accepted_count = max(0, total - accepted_count)

    # Last 30 active dates sorted ascending (shows real activity without empty blanks)
    recent_dates = sorted(active_dates)[-30:]
    daily_list = [
        {
            "date": d.isoformat(),
            "total": daily_total[d],
            "accepted": daily_acc[d],
            "unique_solved": len(daily_solved_keys[d]),
        }
        for d in recent_dates
    ]

    recent_weeks = sorted(weekly_total.keys())[-12:]
    weekly_list = [
        {
            "week_label": f"W {ws.strftime('%b %d')}",
            "week_start": ws.isoformat(),
            "total": weekly_total[ws],
            "accepted": weekly_acc[ws],
            "unique_solved": len(weekly_solved_keys[ws]),
        }
        for ws in recent_weeks
    ]

    all_months = sorted(monthly_total.keys())[-12:]
    monthly_list: List[Dict[str, Any]] = []
    for mk in all_months:
        label = datetime.strptime(mk, "%Y-%m").strftime("%b %Y")
        m_tot = monthly_total[mk]
        m_acc = monthly_acc[mk]
        monthly_list.append(
            {
                "month": mk,
                "label": label,
                "total": m_tot,
                "accepted": m_acc,
                "acceptance_rate": _rate(m_acc, m_tot),
                "unique_solved": len(monthly_solved_keys[mk]),
            }
        )

    most_active_day = None
    if daily_total:
        top_day = max(daily_total.items(), key=lambda item: (item[1], item[0]))[0]
        most_active_day = {
            "date": top_day.isoformat(),
            "weekday": top_day.strftime("%A"),
            "count": daily_total[top_day],
        }

    most_active_weekday = None
    if weekday_counts:
        top_wd = max(weekday_counts.items(), key=lambda item: item[1])
        most_active_weekday = {"weekday": top_wd[0], "count": top_wd[1]}

    current_streak, longest_streak = _compute_streaks(active_dates)

    recent_trend = None
    if len(monthly_list) >= 2:
        prev_m = monthly_list[-2]
        cur_m = monthly_list[-1]
        delta = round(cur_m["acceptance_rate"] - prev_m["acceptance_rate"], 1)
        direction = "improved" if delta > 0 else ("declined" if delta < 0 else "stable")
        recent_trend = {
            "current_month_label": cur_m["label"],
            "current_month_total": cur_m["total"],
            "current_month_acceptance_rate": cur_m["acceptance_rate"],
            "previous_month_label": prev_m["label"],
            "previous_month_total": prev_m["total"],
            "previous_month_acceptance_rate": prev_m["acceptance_rate"],
            "acceptance_rate_delta": delta,
            "direction": direction,
        }

    return {
        "verdict_distribution": verdict_dist,
        "accepted_vs_non_accepted": {
            "accepted": accepted_count,
            "non_accepted": non_accepted_count,
            "accepted_percentage": _rate(accepted_count, total),
            "non_accepted_percentage": _rate(non_accepted_count, total),
        },
        "daily_activity": daily_list,
        "weekly_activity": weekly_list,
        "monthly_activity": monthly_list,
        "most_active_day": most_active_day,
        "most_active_weekday": most_active_weekday,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "current_plan_streak": active_plan.current_streak if active_plan else None,
        "longest_plan_streak": active_plan.longest_streak if active_plan else None,
        "active_days_count": len(active_dates),
        "unparsed_timestamps_count": unparsed_ts,
        "recent_trend": recent_trend,
    }


def _build_insights(
    overview: Dict[str, Any],
    platforms: Dict[str, Any],
    topics: Dict[str, Any],
    difficulty: Dict[str, Any],
    activity: Dict[str, Any],
) -> Dict[str, Any]:
    total = overview["total_submissions"]
    if total == 0:
        return {
            "has_sufficient_data": False,
            "insufficient_data_message": (
                "No submissions synced yet. Connect a coding platform and sync your submissions "
                "to unlock personalized performance insights."
            ),
            "insights": [],
            "strongest_topics": [],
            "improvement_topics": [],
            "suggestions": [
                "Connect Codeforces, LeetCode, or CodeChef from the Dashboard and sync your submissions."
            ],
        }

    insights: List[Dict[str, str]] = []
    suggestions: List[str] = []

    strong_list = [t["topic"] for t in topics["strongest_topics"][:3]]
    improve_list = [t["topic"] for t in topics["improvement_topics"][:3]]

    # 1. Most practised real topic
    real_topics = [t for t in topics["topics"] if t["topic"] != "Unclassified"]
    if real_topics:
        top_practised = max(real_topics, key=lambda x: (x["total_submissions"], x["unique_problems_solved"]))
        insights.append(
            {
                "category": "Topic Focus",
                "title": f"{top_practised['topic']} is your most practised topic",
                "detail": (
                    f"You have {top_practised['total_submissions']} submissions and "
                    f"{top_practised['unique_problems_solved']} unique solved problems in "
                    f"{top_practised['topic']} ({top_practised['acceptance_rate']}% acceptance rate)."
                ),
            }
        )

    # 2. Topic needing improvement
    if topics["improvement_topics"]:
        weakest = topics["improvement_topics"][0]
        insights.append(
            {
                "category": "Needs Focus",
                "title": f"More practice recommended in {weakest['topic']}",
                "detail": (
                    f"You attempted {weakest['unique_problems_attempted']} unique problem(s) and solved "
                    f"{weakest['unique_problems_solved']}, with {weakest['failed_submissions']} non-accepted "
                    f"attempt(s) ({weakest['acceptance_rate']}% acceptance rate)."
                ),
            }
        )
        suggestions.append(
            f"Prioritize targeted practice on {weakest['topic']} (currently {weakest['acceptance_rate']}% acceptance rate) "
            f"and review failed submissions for edge-case patterns."
        )

    # 3. Acceptance rate trend between latest two active months
    trend = activity.get("recent_trend")
    if trend and trend["previous_month_total"] >= 3 and trend["current_month_total"] >= 3:
        delta = trend["acceptance_rate_delta"]
        if delta > 0:
            insights.append(
                {
                    "category": "Progress Trend",
                    "title": "Your acceptance rate has improved",
                    "detail": (
                        f"Acceptance rate rose by +{delta}% from {trend['previous_month_acceptance_rate']}% "
                        f"in {trend['previous_month_label']} to {trend['current_month_acceptance_rate']}% "
                        f"in {trend['current_month_label']}."
                    ),
                }
            )
        elif delta < 0:
            insights.append(
                {
                    "category": "Progress Trend",
                    "title": "Acceptance rate dipped in the most recent active month",
                    "detail": (
                        f"Acceptance rate moved from {trend['previous_month_acceptance_rate']}% in "
                        f"{trend['previous_month_label']} to {trend['current_month_acceptance_rate']}% in "
                        f"{trend['current_month_label']} ({delta}%)."
                    ),
                }
            )
            suggestions.append(
                "Slow down on edge-case verification and dry-run sample tests before submitting to raise your acceptance rate."
            )

    # 4. Codeforces rating ceiling
    if difficulty["codeforces_highest_rating_solved"] is not None:
        highest = difficulty["codeforces_highest_rating_solved"]
        avg_r = difficulty["codeforces_average_rating_solved"]
        insights.append(
            {
                "category": "Difficulty Ceiling",
                "title": f"Highest rated Codeforces problem solved: {highest}",
                "detail": (
                    f"Across {difficulty['codeforces_rated_solved_count']} rated Codeforces solves, "
                    f"your average solved rating is {avg_r}."
                ),
            }
        )
        if avg_r is not None:
            next_band = int(round((avg_r + 200) / 100.0) * 100)
            suggestions.append(
                f"To grow steadily on Codeforces, solve problems around rating {next_band}–{next_band + 100}."
            )

    # 5. Most active platform
    active_plats = [p for p in platforms["platforms"] if p["total_submissions"] > 0]
    if active_plats:
        top_p = max(active_plats, key=lambda p: p["unique_problems_solved"])
        insights.append(
            {
                "category": "Platform Activity",
                "title": f"{top_p['display_name']} leads your solved problem count",
                "detail": (
                    f"You solved {top_p['unique_problems_solved']} unique problems on "
                    f"{top_p['display_name']} ({top_p['acceptance_rate']}% acceptance rate)."
                ),
            }
        )

    # 6. Consistency / streak
    if activity["longest_streak"] >= 2:
        insights.append(
            {
                "category": "Consistency",
                "title": f"Longest submission streak: {activity['longest_streak']} day(s)",
                "detail": (
                    f"You coded on {activity['active_days_count']} distinct day(s)."
                    + (
                        f" Most active day was {activity['most_active_day']['date']} "
                        f"({activity['most_active_day']['count']} submissions)."
                        if activity["most_active_day"]
                        else ""
                    )
                ),
            }
        )

    # 7. Unclassified metadata transparency
    if topics["unclassified_solved"] > 0:
        insights.append(
            {
                "category": "Data Coverage",
                "title": f"{topics['unclassified_solved']} solved problem(s) lack topic metadata",
                "detail": (
                    "LeetCode and CodeChef public submission endpoints do not include problem tags, "
                    "so those solves are grouped honestly under 'Unclassified'."
                ),
            }
        )

    if not suggestions:
        suggestions.append(
            "Keep syncing regularly and use My Practice Plan to target your weakest tagged topics."
        )
    if overview["wrong_answers"] > 0 and overview["acceptance_rate"] < 70.0:
        suggestions.append(
            f"You have {overview['wrong_answers']} Wrong Answer submission(s); reviewing corner cases "
            f"(empty inputs, overflow, boundary indices) can significantly boost accuracy."
        )

    return {
        "has_sufficient_data": True,
        "insufficient_data_message": None,
        "insights": insights,
        "strongest_topics": strong_list,
        "improvement_topics": improve_list,
        "suggestions": suggestions[:4],
    }


# -----------------------------------------------------------------------------
# PUBLIC API SERVICE FUNCTIONS
# -----------------------------------------------------------------------------

def get_overview_analytics(
    user_id: str,
    db: Session,
    fetch_live_rating: bool = True,
) -> Dict[str, Any]:
    user, subs, profiles, _ = _load_user_context(user_id, db)
    cf_prof = next((p for p in profiles if p.platform == "codeforces"), None)
    cf_rating, cf_rank, cf_note = _fetch_cf_rating_info(
        cf_prof.handle if cf_prof else None, fetch_live_rating=fetch_live_rating
    )
    return _build_overview(user, subs, profiles, cf_rating, cf_rank, cf_note)


def get_platform_analytics(
    user_id: str,
    db: Session,
    fetch_live_rating: bool = True,
) -> Dict[str, Any]:
    _, subs, profiles, _ = _load_user_context(user_id, db)
    cf_prof = next((p for p in profiles if p.platform == "codeforces"), None)
    cf_rating, cf_rank, _ = _fetch_cf_rating_info(
        cf_prof.handle if cf_prof else None, fetch_live_rating=fetch_live_rating
    )
    return _build_platforms(subs, profiles, cf_rating, cf_rank)


def get_topic_analytics(user_id: str, db: Session) -> Dict[str, Any]:
    _, subs, _, _ = _load_user_context(user_id, db)
    return _build_topics(subs)


def get_difficulty_analytics(user_id: str, db: Session) -> Dict[str, Any]:
    _, subs, _, _ = _load_user_context(user_id, db)
    return _build_difficulty(subs)


def get_activity_analytics(user_id: str, db: Session) -> Dict[str, Any]:
    _, subs, _, active_plan = _load_user_context(user_id, db)
    return _build_activity(subs, active_plan)


def get_insights_analytics(
    user_id: str,
    db: Session,
    fetch_live_rating: bool = True,
) -> Dict[str, Any]:
    full = compute_full_analytics(user_id, db, fetch_live_rating=fetch_live_rating)
    return full["insights"]


def compute_full_analytics(
    user_id: str,
    db: Session,
    fetch_live_rating: bool = True,
) -> Dict[str, Any]:
    """Compute the complete analytics report in a single DB pass."""
    user, subs, profiles, active_plan = _load_user_context(user_id, db)
    cf_prof = next((p for p in profiles if p.platform == "codeforces"), None)
    cf_rating, cf_rank, cf_note = _fetch_cf_rating_info(
        cf_prof.handle if cf_prof else None, fetch_live_rating=fetch_live_rating
    )

    overview = _build_overview(user, subs, profiles, cf_rating, cf_rank, cf_note)
    platforms = _build_platforms(subs, profiles, cf_rating, cf_rank)
    topics = _build_topics(subs)
    difficulty = _build_difficulty(subs)
    activity = _build_activity(subs, active_plan)
    insights = _build_insights(overview, platforms, topics, difficulty, activity)

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "overview": overview,
        "platforms": platforms,
        "topics": topics,
        "difficulty": difficulty,
        "activity": activity,
        "insights": insights,
    }
