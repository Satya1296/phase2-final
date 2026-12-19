import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from app.analytics.service import (
    IGNORED_TAGS,
    _canonical_topic_for_tag,
    _normalize_verdict,
    _parse_numeric_rating,
    _problem_key,
    parse_submission_timestamp,
)
from app.models.github_analysis import GitHubSolutionAnalysis
from app.models.submission import SubmissionRecord
from app.models.topic_mastery import TopicMasterySnapshot, UserTopicMastery

# -----------------------------------------------------------------------------
# R2 TOPIC MASTERY FORMULA CONSTANTS (r2-v1.0)
# -----------------------------------------------------------------------------

FORMULA_VERSION = "r2-v1.0"
WEIGHT_ACCEPTANCE = 0.35
WEIGHT_ATTEMPTS = 0.25
WEIGHT_DIFFICULTY = 0.20
WEIGHT_RECENCY = 0.20
DEFAULT_DIFFICULTY_FALLBACK = 50.0
RECENCY_DECAY_DAYS = 65.0  # Half-life ≈ 45 days (65 * ln(2) ≈ 45.05)

FORMULA_DESCRIPTION = (
    "Mastery (0-100) = 0.35 * AcceptancePerformance "
    "+ 0.25 * AttemptsEfficiency "
    "+ 0.20 * DifficultyLevel "
    "+ 0.20 * RecencyDecay"
)

FACTOR_EXPLANATIONS = {
    "acceptance_score": (
        "35% weight. Combines unique problem solve rate (60%) and submission acceptance ratio (40%) "
        "using deduplicated platform submissions carrying this tag."
    ),
    "attempts_efficiency_score": (
        "25% weight. Rewards solving problems in fewer attempts before first ACCEPTED "
        "(1 try = 100, 2 = 85, 3 = 70, 4 = 55, 5 = 40, 6+ = min 15; unsolved = 0). "
        "Averaged per unique problem so duplicate submissions cannot distort the score."
    ),
    "difficulty_score": (
        "20% weight. Normalized strictly within each platform's scale (Codeforces 600-2200 -> 20-100; "
        "LeetCode Easy/Medium/Hard -> 35/65/92; CodeChef 800-2400 -> 20-100). "
        "Uses a documented neutral fallback (50.0) when difficulty metadata is unavailable."
    ),
    "recency_score": (
        "20% weight. Exponential time decay exp(-days_ago / 65) with ~45-day half-life. "
        "Recent accepted solves contribute full weight (100 * decay); recent failed attempts contribute 40 * decay."
    ),
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _clamp(val: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, float(val)))


def _display_tag(tag: str) -> str:
    special = {
        "dp": "Dynamic Programming",
        "dsu": "Disjoint Set Union (DSU)",
        "dfs and similar": "DFS and Similar",
        "fft": "FFT",
        "2-sat": "2-SAT",
        "bitmasks": "Bitmasks",
    }
    norm = str(tag).strip().lower()
    return special.get(norm, norm.title())


def _mastery_level(score: float) -> str:
    if score >= 80.0:
        return "Strong"
    if score >= 60.0:
        return "Good"
    if score >= 40.0:
        return "Developing"
    return "Beginner"


def _confidence_level(unique_problems: int, total_attempts: int) -> str:
    if unique_problems >= 5 and total_attempts >= 6:
        return "High"
    if unique_problems >= 2 and total_attempts >= 3:
        return "Medium"
    return "Low"


def normalize_difficulty_within_platform(platform: str, raw_difficulty: Optional[str]) -> Optional[float]:
    """
    Normalize difficulty to [0, 100] strictly within the problem's own platform scale.
    Never treats ratings from different platforms as directly equivalent.
    Returns None if difficulty metadata is absent or unparseable.
    """
    if raw_difficulty is None:
        return None
    text = str(raw_difficulty).strip().lower()
    if not text:
        return None
    plat = str(platform or "").strip().lower()

    if plat == "codeforces":
        rating = _parse_numeric_rating(text)
        if rating is None:
            return None
        return round(_clamp(((rating - 600.0) / 1600.0) * 100.0, lo=20.0, hi=100.0), 1)

    if plat == "leetcode":
        mapping = {"easy": 35.0, "medium": 65.0, "hard": 92.0}
        if text in mapping:
            return mapping[text]
        return None

    if plat == "codechef":
        rating = _parse_numeric_rating(text)
        if rating is None:
            return None
        return round(_clamp(((rating - 800.0) / 1600.0) * 100.0, lo=20.0, hi=100.0), 1)

    return None


def _attempts_efficiency_for_problem(attempts_before_ac: Optional[int]) -> float:
    if attempts_before_ac is None:
        return 0.0
    if attempts_before_ac <= 1:
        return 100.0
    return max(15.0, 100.0 - (attempts_before_ac - 1) * 15.0)


def _compute_recency_for_problem(
    latest_dt: Optional[datetime],
    is_solved_on_latest: bool,
    reference_now: datetime,
) -> float:
    if latest_dt is None:
        return 0.0
    days_ago = max(0.0, (reference_now - latest_dt).total_seconds() / 86400.0)
    decay = math.exp(-days_ago / RECENCY_DECAY_DAYS)
    base = 100.0 if is_solved_on_latest else 40.0
    return _clamp(base * decay)


def compute_topic_mastery_records(
    user_id: str,
    db: Session,
    reference_now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """
    Compute personalized R2 Topic Mastery records (0-100) for every tag present in the
    authenticated user's real platform submissions.
    GitHub-only analyses are counted separately as `github_only_solutions` and are NEVER
    treated as platform submissions.
    """
    ref_now = reference_now or _utc_now()
    subs = db.query(SubmissionRecord).filter(SubmissionRecord.user_id == user_id).all()
    gh_rows = (
        db.query(GitHubSolutionAnalysis)
        .filter(
            GitHubSolutionAnalysis.user_id == user_id,
            GitHubSolutionAnalysis.analysis_status == "analysed",
        )
        .all()
    )

    # Deduplicate submissions strictly by (platform, problem_id, submission_id)
    seen_sub_keys: Set[Tuple[str, str, str]] = set()
    unique_subs: List[SubmissionRecord] = []
    platform_problem_keys: Set[Tuple[str, str]] = set()

    for s in subs:
        sub_key = (
            str(s.platform or "").lower().strip(),
            str(s.problem_id or "").upper().strip(),
            str(s.submission_id or s.id).strip(),
        )
        if sub_key in seen_sub_keys:
            continue
        seen_sub_keys.add(sub_key)
        unique_subs.append(s)
        platform_problem_keys.add(_problem_key(s.platform, s.problem_id))

    # Track GitHub-only solutions separately per canonical topic (never counted as platform submissions!)
    gh_only_by_tag: Dict[str, Set[str]] = defaultdict(set)
    for row in gh_rows:
        pk_tuple = _problem_key(row.platform, row.problem_id)
        if pk_tuple in platform_problem_keys:
            continue  # Already represented by a real platform submission
        for algo in (row.detected_algorithms or []):
            gh_only_by_tag[str(algo).strip().lower()].add(row.problem_key)

    # Organize attempts by (tag -> problem_key -> list of normalized attempt dicts)
    tag_problems: Dict[str, Dict[Tuple[str, str], List[Dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )

    for s in unique_subs:
        if not s.tags or not isinstance(s.tags, list):
            continue
        pk = _problem_key(s.platform, s.problem_id)
        verdict = _normalize_verdict(s.verdict)
        is_acc = verdict == "ACCEPTED"
        dt = parse_submission_timestamp(s.submitted_at)
        norm_diff = normalize_difficulty_within_platform(s.platform, s.difficulty)

        seen_tags_in_sub: Set[str] = set()
        for raw_tag in s.tags:
            tag = str(raw_tag or "").strip().lower()
            if not tag or tag in IGNORED_TAGS or tag in seen_tags_in_sub:
                continue
            seen_tags_in_sub.add(tag)
            tag_problems[tag][pk].append(
                {
                    "is_acc": is_acc,
                    "dt": dt,
                    "norm_diff": norm_diff,
                    "platform": s.platform,
                    "raw_diff": s.difficulty,
                }
            )

    results: List[Dict[str, Any]] = []
    for tag, probs_map in tag_problems.items():
        unique_count = len(probs_map)
        accepted_probs = 0
        total_attempts = 0
        accepted_attempts = 0
        failed_attempts = 0

        attempts_before_ac_list: List[int] = []
        eff_scores: List[float] = []
        diff_scores: List[float] = []
        recency_scores: List[float] = []
        latest_overall_dt: Optional[datetime] = None

        for pk, attempts in probs_map.items():
            # Sort chronologically (oldest first; None timestamps sorted first)
            attempts.sort(
                key=lambda a: (
                    0 if a["dt"] is None else 1,
                    a["dt"] or datetime.min.replace(tzinfo=timezone.utc),
                )
            )
            prob_solved = False
            first_ac_idx: Optional[int] = None
            prob_diff_vals: List[float] = []

            for idx, a in enumerate(attempts, start=1):
                total_attempts += 1
                if a["is_acc"]:
                    accepted_attempts += 1
                    if not prob_solved:
                        prob_solved = True
                        first_ac_idx = idx
                else:
                    failed_attempts += 1

                if a["norm_diff"] is not None:
                    prob_diff_vals.append(a["norm_diff"])

                if a["dt"] is not None and (latest_overall_dt is None or a["dt"] > latest_overall_dt):
                    latest_overall_dt = a["dt"]

            if prob_solved:
                accepted_probs += 1
                if first_ac_idx is not None:
                    attempts_before_ac_list.append(first_ac_idx)
                eff_scores.append(_attempts_efficiency_for_problem(first_ac_idx))
                if prob_diff_vals:
                    diff_scores.append(max(prob_diff_vals))
            else:
                eff_scores.append(0.0)

            dated_attempts = [a for a in attempts if a["dt"] is not None]
            if dated_attempts:
                latest_att = dated_attempts[-1]
                # If the problem is solved and most recent accepted exists, check recency
                latest_ac_dts = [a["dt"] for a in dated_attempts if a["is_acc"]]
                if latest_ac_dts and (not latest_att["is_acc"]):
                    # Blend latest solve and recent failure honestly
                    r_ac = _compute_recency_for_problem(max(latest_ac_dts), True, ref_now)
                    r_fail = _compute_recency_for_problem(latest_att["dt"], False, ref_now)
                    recency_scores.append(0.6 * r_ac + 0.4 * r_fail)
                else:
                    recency_scores.append(
                        _compute_recency_for_problem(latest_att["dt"], latest_att["is_acc"], ref_now)
                    )
            else:
                recency_scores.append(0.0)

        unresolved_probs = max(0, unique_count - accepted_probs)

        # Factor 1: Acceptance Performance (35%)
        solve_ratio = (accepted_probs / unique_count) if unique_count > 0 else 0.0
        acc_ratio = (accepted_attempts / total_attempts) if total_attempts > 0 else 0.0
        acceptance_score = round(_clamp((0.60 * solve_ratio + 0.40 * acc_ratio) * 100.0), 1)

        # Factor 2: Attempts Efficiency (25%)
        attempts_efficiency_score = round(
            _clamp(sum(eff_scores) / len(eff_scores)) if eff_scores else 0.0, 1
        )
        avg_attempts_ac = (
            round(sum(attempts_before_ac_list) / len(attempts_before_ac_list), 2)
            if attempts_before_ac_list
            else None
        )

        # Factor 3: Difficulty Level (20%)
        if diff_scores:
            difficulty_available = True
            difficulty_score = round(_clamp(sum(diff_scores) / len(diff_scores)), 1)
            difficulty_note = (
                f"Computed from {len(diff_scores)} solved problem(s) with platform-normalized difficulty metadata."
            )
        else:
            difficulty_available = False
            difficulty_score = DEFAULT_DIFFICULTY_FALLBACK
            difficulty_note = (
                "Difficulty metadata unavailable for solved problems in this tag; "
                f"neutral fallback score ({DEFAULT_DIFFICULTY_FALLBACK}) applied."
            )

        # Factor 4: Recency Decay (20%)
        recency_score = round(
            _clamp(sum(recency_scores) / len(recency_scores)) if recency_scores else 0.0, 1
        )

        mastery_score = round(
            _clamp(
                WEIGHT_ACCEPTANCE * acceptance_score
                + WEIGHT_ATTEMPTS * attempts_efficiency_score
                + WEIGHT_DIFFICULTY * difficulty_score
                + WEIGHT_RECENCY * recency_score
            ),
            1,
        )
        level = _mastery_level(mastery_score)
        conf = _confidence_level(unique_count, total_attempts)
        last_date = latest_overall_dt.date().isoformat() if latest_overall_dt else None

        # Separate GitHub-only solutions count (strictly informational, not added to platform submissions!)
        canon_name = (_canonical_topic_for_tag(tag) or tag).lower()
        gh_only_cnt = len(gh_only_by_tag.get(tag, set()) | gh_only_by_tag.get(canon_name, set()))

        explanation = (
            f"{_display_tag(tag)} mastery is {mastery_score}/100 ({level}): "
            f"Acceptance {acceptance_score} (×0.35), "
            f"Attempts Efficiency {attempts_efficiency_score} (×0.25), "
            f"Difficulty {difficulty_score} (×0.20"
            + ("" if difficulty_available else ", fallback")
            + f"), Recency {recency_score} (×0.20). "
            f"Based on {accepted_probs}/{unique_count} unique solved problems ({total_attempts} platform attempts)."
        )

        results.append(
            {
                "tag": tag,
                "display_name": _display_tag(tag),
                "mastery_score": mastery_score,
                "mastery_level": level,
                "acceptance_score": acceptance_score,
                "attempts_efficiency_score": attempts_efficiency_score,
                "difficulty_score": difficulty_score,
                "difficulty_available": difficulty_available,
                "difficulty_note": difficulty_note,
                "recency_score": recency_score,
                "unique_problems": unique_count,
                "accepted_problems": accepted_probs,
                "unresolved_problems": unresolved_probs,
                "total_attempts": total_attempts,
                "accepted_attempts": accepted_attempts,
                "failed_attempts": failed_attempts,
                "avg_attempts_before_ac": avg_attempts_ac,
                "github_only_solutions": gh_only_cnt,
                "confidence_level": conf,
                "last_activity_date": last_date,
                "explanation": explanation,
                "formula_version": FORMULA_VERSION,
            }
        )

    results.sort(key=lambda x: (-x["mastery_score"], -x["unique_problems"], x["tag"]))
    return results


def recompute_and_persist_topic_mastery(user_id: str, db: Session) -> List[Dict[str, Any]]:
    """
    Recompute R2 Topic Mastery scores for user_id, persist them in user_topic_masteries,
    and record a daily snapshot in topic_mastery_snapshots for trend tracking.
    """
    computed = compute_topic_mastery_records(user_id=user_id, db=db)
    now = _utc_now()
    today_str = now.date().isoformat()

    db.query(UserTopicMastery).filter(UserTopicMastery.user_id == user_id).delete(
        synchronize_session=False
    )

    for item in computed:
        db.add(
            UserTopicMastery(
                user_id=user_id,
                tag=item["tag"],
                display_name=item["display_name"],
                mastery_score=item["mastery_score"],
                mastery_level=item["mastery_level"],
                acceptance_score=item["acceptance_score"],
                attempts_efficiency_score=item["attempts_efficiency_score"],
                difficulty_score=item["difficulty_score"],
                difficulty_available=item["difficulty_available"],
                difficulty_note=item["difficulty_note"],
                recency_score=item["recency_score"],
                unique_problems=item["unique_problems"],
                accepted_problems=item["accepted_problems"],
                unresolved_problems=item["unresolved_problems"],
                total_attempts=item["total_attempts"],
                accepted_attempts=item["accepted_attempts"],
                failed_attempts=item["failed_attempts"],
                avg_attempts_before_ac=item["avg_attempts_before_ac"],
                github_only_solutions=item["github_only_solutions"],
                confidence_level=item["confidence_level"],
                last_activity_date=item["last_activity_date"],
                explanation=item["explanation"],
                formula_version=FORMULA_VERSION,
                updated_at=now,
            )
        )

        # Upsert daily snapshot for historical mastery tracking
        existing_snap = (
            db.query(TopicMasterySnapshot)
            .filter(
                TopicMasterySnapshot.user_id == user_id,
                TopicMasterySnapshot.tag == item["tag"],
                TopicMasterySnapshot.snapshot_date == today_str,
            )
            .first()
        )
        if existing_snap:
            existing_snap.mastery_score = item["mastery_score"]
        else:
            db.add(
                TopicMasterySnapshot(
                    user_id=user_id,
                    tag=item["tag"],
                    snapshot_date=today_str,
                    mastery_score=item["mastery_score"],
                )
            )

    db.commit()
    return computed


def get_topic_mastery_response(
    user_id: str,
    db: Session,
    recompute: bool = False,
) -> Dict[str, Any]:
    rows = (
        db.query(UserTopicMastery)
        .filter(UserTopicMastery.user_id == user_id)
        .order_by(UserTopicMastery.mastery_score.desc(), UserTopicMastery.unique_problems.desc())
        .all()
    )

    if recompute or not rows:
        # Compute if missing or explicitly requested
        has_subs = (
            db.query(SubmissionRecord.id)
            .filter(SubmissionRecord.user_id == user_id)
            .first()
            is not None
        )
        if has_subs or recompute:
            recompute_and_persist_topic_mastery(user_id=user_id, db=db)
            rows = (
                db.query(UserTopicMastery)
                .filter(UserTopicMastery.user_id == user_id)
                .order_by(UserTopicMastery.mastery_score.desc(), UserTopicMastery.unique_problems.desc())
                .all()
            )

    # Fetch historical snapshots per tag
    snaps = (
        db.query(TopicMasterySnapshot)
        .filter(TopicMasterySnapshot.user_id == user_id)
        .order_by(TopicMasterySnapshot.snapshot_date.asc())
        .all()
    )
    history_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for sn in snaps:
        history_map[sn.tag].append(
            {"date": sn.snapshot_date, "mastery_score": sn.mastery_score}
        )

    topics = [
        {
            "tag": r.tag,
            "display_name": r.display_name,
            "mastery_score": r.mastery_score,
            "mastery_level": r.mastery_level,
            "acceptance_score": r.acceptance_score,
            "attempts_efficiency_score": r.attempts_efficiency_score,
            "difficulty_score": r.difficulty_score,
            "difficulty_available": bool(r.difficulty_available),
            "difficulty_note": r.difficulty_note,
            "recency_score": r.recency_score,
            "unique_problems": r.unique_problems,
            "accepted_problems": r.accepted_problems,
            "unresolved_problems": r.unresolved_problems,
            "total_attempts": r.total_attempts,
            "accepted_attempts": r.accepted_attempts,
            "failed_attempts": r.failed_attempts,
            "avg_attempts_before_ac": r.avg_attempts_before_ac,
            "github_only_solutions": r.github_only_solutions,
            "confidence_level": r.confidence_level,
            "last_activity_date": r.last_activity_date,
            "explanation": r.explanation,
            "formula_version": r.formula_version,
            "history": history_map.get(r.tag, []),
        }
        for r in rows
    ]

    strongest = [t for t in topics if t["mastery_score"] >= 60.0][:5]
    if not strongest and topics:
        strongest = topics[:3]
    weakest = sorted(topics, key=lambda x: (x["mastery_score"], -x["unresolved_problems"], -x["total_attempts"]))[:5]
    needs_practice = [t for t in weakest if t["mastery_score"] < 60.0][:5]

    return {
        "formula_version": FORMULA_VERSION,
        "formula_description": FORMULA_DESCRIPTION,
        "weights": {
            "acceptance_performance": WEIGHT_ACCEPTANCE,
            "attempts_efficiency": WEIGHT_ATTEMPTS,
            "difficulty_level": WEIGHT_DIFFICULTY,
            "recency_decay": WEIGHT_RECENCY,
        },
        "factor_explanations": FACTOR_EXPLANATIONS,
        "level_thresholds": {
            "Beginner": "0-39",
            "Developing": "40-59",
            "Good": "60-79",
            "Strong": "80-100",
        },
        "total_topics": len(topics),
        "has_data": len(topics) > 0,
        "topics": topics,
        "strongest_topics": strongest,
        "weakest_topics": weakest,
        "needs_practice_topics": needs_practice,
    }


def get_single_topic_mastery(
    user_id: str,
    tag: str,
    db: Session,
) -> Optional[Dict[str, Any]]:
    data = get_topic_mastery_response(user_id=user_id, db=db)
    target = str(tag or "").strip().lower()
    for t in data["topics"]:
        if t["tag"].lower() == target or t["display_name"].lower() == target:
            return t
    return None


def r2_mastery_provider_for_r1(user_id: str, db: Session) -> Optional[List[Dict[str, Any]]]:
    """
    R1 Practice Plan integration provider returning R2 Topic Mastery scores formatted
    to match R1's WeakTopicInfo schema.
    """
    resp = get_topic_mastery_response(user_id=user_id, db=db)
    topics = resp.get("topics") or []
    if not topics:
        return None
    return [
        {
            "tag": t["tag"],
            "mastery_score": t["mastery_score"],
            "total_attempts": t["total_attempts"],
            "accepted_attempts": t["accepted_attempts"],
            "failed_attempts": t["failed_attempts"],
            "unique_problems": t["unique_problems"],
            "solved_problems": t["accepted_problems"],
            "unresolved_problems": t["unresolved_problems"],
            "accuracy_percent": round(
                (t["accepted_attempts"] / t["total_attempts"]) * 100.0, 1
            )
            if t["total_attempts"] > 0
            else 0.0,
            "source": "r2_topic_mastery",
        }
        for t in topics
    ]
