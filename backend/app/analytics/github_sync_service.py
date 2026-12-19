import hashlib
import logging
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from app.analytics.approach_analyzer import (
    _build_algorithm_confidence,
    _has_genuine_code,
    detect_approaches_in_code,
    invalidate_approach_cache,
)
from app.analytics.service import _canonical_topic_for_tag, _normalize_verdict, _problem_key
from app.collectors.github import (
    GitHubAPIError,
    GitHubCollector,
    _extract_numeric_id,
    _is_reliable_match,
    extract_problem_info_from_path,
)
from app.db import SessionLocal
from app.models.github_analysis import (
    GitHubSolutionAnalysis,
    GitHubSyncStatus,
    UserAlgorithmStats,
)
from app.models.profile import PlatformProfile
from app.models.source_code import SubmissionSourceCode
from app.models.submission import SubmissionRecord

logger = logging.getLogger(__name__)

# Map code-confirmed approaches to their canonical algorithm category (used when tags are absent)
APPROACH_TO_ALGORITHM: Dict[str, str] = {
    "Top-down DP / Memoization": "Dynamic Programming",
    "Bottom-up DP / Tabulation": "Dynamic Programming",
    "1D DP": "Dynamic Programming",
    "2D DP": "Dynamic Programming",
    "Space Optimization": "Dynamic Programming",
    "State Transition Optimization": "Dynamic Programming",
    "BFS": "Graphs",
    "DFS": "Graphs",
    "Dijkstra's Algorithm": "Graphs",
    "Disjoint Set Union (DSU)": "Graphs",
    "Topological Sorting": "Graphs",
    "Minimum Spanning Tree": "Graphs",
    "Sorting-based Greedy": "Greedy",
    "Priority Queue Greedy": "Greedy",
    "Interval-based Greedy": "Greedy",
    "Two Pointers + Greedy": "Greedy",
    "Prefix Sum": "Arrays",
    "Sliding Window": "Arrays",
    "Two Pointers": "Two Pointers",
    "Difference Array": "Arrays",
    "Lower Bound / Upper Bound": "Binary Search",
    "Binary Search on Answer": "Binary Search",
    "Standard Binary Search": "Binary Search",
    "Frequency Counting": "Strings",
    "KMP / Pattern Matching": "Strings",
    "DFS Traversal": "Trees",
    "BFS Traversal": "Trees",
    "Tree DP": "Trees",
    "Binary Lifting": "Trees",
    "Hashing": "Hashing",
    "Bit Manipulation": "Bit Manipulation",
    "Number Theory / Modular Math": "Number Theory",
    "Backtracking / Recursion": "Backtracking",
    "Direct Implementation / Simulation": "Implementation",
}

SECONDARY_APPROACH_TAGS = {"1D DP", "2D DP", "Direct Implementation / Simulation"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def _stable_problem_key_str(platform: str, problem_id: str) -> str:
    plat, pid = _problem_key(platform, problem_id)
    return f"{plat}:{pid}"


def _derive_canonical_problem_info(file_path: str) -> Tuple[str, str, str]:
    """
    Extract stable (platform, problem_id, problem_title) from a GitHub solution path.
    Uses parent folder name if the filename itself is generic (e.g. 'solution.cpp').
    """
    norm_path = file_path.replace("\\", "/")
    plat, pid, title = extract_problem_info_from_path(norm_path)
    stem_lower = Path(norm_path).stem.lower()
    if stem_lower in {"solution", "main", "code", "sol"}:
        parts = norm_path.split("/")
        if len(parts) >= 2:
            parent = parts[-2]
            _, parent_pid, parent_title = extract_problem_info_from_path(f"{parent}.cpp")
            if parent_pid:
                pid = parent_pid
                title = parent_title
    return plat, pid, title


def _find_matching_submission(
    file_path: str,
    platform: str,
    problem_id: str,
    user_subs: List[SubmissionRecord],
) -> Optional[SubmissionRecord]:
    """Reliably match a GitHub file to an existing SubmissionRecord belonging strictly to the user."""
    parts = file_path.replace("\\", "/").split("/")
    filename = parts[-1]
    parent = parts[-2] if len(parts) > 1 else ""

    for sub in user_subs:
        sub_plat = str(sub.platform or "").lower()
        if platform != "github" and sub_plat != platform:
            continue

        clean_slug = (sub.problem_id or "").strip().lower()
        clean_slug = re.sub(r"^lc_", "", clean_slug)
        clean_slug = re.sub(r"_\d+$", "", clean_slug).replace("_", "-").strip("-")
        clean_title = (sub.problem_title or "").strip()
        norm_title_slug = re.sub(r"[^a-z0-9]+", "-", clean_title.lower()).strip("-")
        alnum_title = re.sub(r"[^a-z0-9]", "", clean_title.lower())
        num_id = _extract_numeric_id(sub.problem_id)

        # Direct Codeforces problem_id match (e.g. 1900A)
        if sub_plat == "codeforces" and problem_id.upper() == (sub.problem_id or "").upper():
            return sub

        if (parent and _is_reliable_match(parent, clean_slug, norm_title_slug, alnum_title, num_id)) or _is_reliable_match(
            filename, clean_slug, norm_title_slug, alnum_title, num_id
        ):
            return sub

    return None


def _derive_algorithms_from_analysis(
    detected_approaches: List[Dict[str, str]],
    linked_tags: Set[str],
) -> List[str]:
    """Combine confirmed code-detected algorithms with linked real submission tags."""
    algos: Set[str] = set(linked_tags)
    for det in detected_approaches:
        name = det["approach"]
        conf = det.get("confidence", "inferred")
        mapped = APPROACH_TO_ALGORITHM.get(name)
        if mapped:
            # Avoid adding weak 'Implementation' if specific algorithms were already confirmed
            if mapped == "Implementation" and conf == "inferred" and len(algos) > 0:
                continue
            algos.add(mapped)
    return sorted(algos)


def _rank_approaches(
    counts: Dict[str, int],
    confirmed_counts: Dict[str, int],
) -> List[Tuple[str, int]]:
    return sorted(
        counts.items(),
        key=lambda kv: (
            -kv[1],
            -confirmed_counts.get(kv[0], 0),
            1 if kv[0] in SECONDARY_APPROACH_TAGS else 0,
            kv[0],
        ),
    )


def recompute_user_algorithm_stats(user_id: str, db: Session) -> Dict[str, Any]:
    """
    Recompute and persist precomputed UserAlgorithmStats strictly for user_id.
    Deduplicates by unique problem_key across BOTH synced GitHub solutions and
    accepted submissions with genuine source code.
    NEVER called when opening an individual question!
    """
    gh_rows = (
        db.query(GitHubSolutionAnalysis)
        .filter(
            GitHubSolutionAnalysis.user_id == user_id,
            GitHubSolutionAnalysis.analysis_status == "analysed",
        )
        .all()
    )
    subs = db.query(SubmissionRecord).filter(SubmissionRecord.user_id == user_id).all()
    src_records = db.query(SubmissionSourceCode).filter(SubmissionSourceCode.user_id == user_id).all()
    src_map = {
        str(sr.submission_id): sr.source_code
        for sr in src_records
        if sr.source_code and _has_genuine_code(sr.source_code)
    }

    # Per-algorithm deduplicated tracking
    algo_data: Dict[str, Dict[str, Any]] = {}

    def ensure_algo(name: str):
        if name not in algo_data:
            algo_data[name] = {
                "all_problem_keys": set(),
                "gh_problem_keys": set(),
                "sub_problem_keys": set(),
                "approach_counts": defaultdict(int),
                "approach_confirmed": defaultdict(int),
                "approach_inferred": defaultdict(int),
                "approach_problem_seen": defaultdict(set),  # prevent duplicate approach count for same problem
                "examples": [],
                "example_keys": set(),
            }
        return algo_data[name]

    # 1. Include all analysed GitHub solution files (deduplicated by problem_key)
    gh_problem_keys_all: Set[str] = set()
    for row in gh_rows:
        pk = row.problem_key
        gh_problem_keys_all.add(pk)
        algos = row.detected_algorithms or []
        approaches = row.detected_approaches or []
        if not algos:
            continue

        for algo in algos:
            entry = ensure_algo(algo)
            entry["all_problem_keys"].add(pk)
            entry["gh_problem_keys"].add(pk)

            for ap in approaches:
                ap_name = ap.get("approach")
                if not ap_name:
                    continue
                if pk in entry["approach_problem_seen"][ap_name]:
                    continue
                entry["approach_problem_seen"][ap_name].add(pk)
                entry["approach_counts"][ap_name] += 1
                if ap.get("confidence") == "confirmed":
                    entry["approach_confirmed"][ap_name] += 1
                else:
                    entry["approach_inferred"][ap_name] += 1

            if pk not in entry["example_keys"] and len(entry["examples"]) < 5:
                entry["example_keys"].add(pk)
                entry["examples"].append(
                    {
                        "problem_id": row.problem_id,
                        "problem_title": row.problem_title,
                        "platform": row.platform,
                        "url": row.problem_url,
                        "language": row.language,
                        "primary_approach": row.primary_approach,
                        "source": "github_sync",
                    }
                )

    # 2. Include ACCEPTED submissions that have genuine source code (deduplicated by problem_key)
    seen_sub_probs: Set[str] = set()
    for s in subs:
        if _normalize_verdict(s.verdict) != "ACCEPTED":
            continue
        pk = _stable_problem_key_str(s.platform, s.problem_id)
        if pk in seen_sub_probs:
            continue
        code_text = src_map.get(str(s.id)) or src_map.get(str(s.submission_id))
        if not code_text and _has_genuine_code(s.code, s.code_source):
            code_text = s.code
        if not code_text:
            continue

        seen_sub_probs.add(pk)
        linked_tags = set()
        if s.tags and isinstance(s.tags, list):
            for rt in s.tags:
                ct = _canonical_topic_for_tag(rt)
                if ct:
                    linked_tags.add(ct)

        detected = detect_approaches_in_code(code_text, topic_context=linked_tags)
        algos = _derive_algorithms_from_analysis(detected, linked_tags)
        if not algos:
            continue

        for algo in algos:
            entry = ensure_algo(algo)
            entry["all_problem_keys"].add(pk)
            entry["sub_problem_keys"].add(pk)

            # Avoid duplicating approach counts if already counted via linked GitHub analysis
            for det in detected:
                ap_name = det["approach"]
                if pk in entry["approach_problem_seen"][ap_name]:
                    continue
                entry["approach_problem_seen"][ap_name].add(pk)
                entry["approach_counts"][ap_name] += 1
                if det.get("confidence") == "confirmed":
                    entry["approach_confirmed"][ap_name] += 1
                else:
                    entry["approach_inferred"][ap_name] += 1

            if pk not in entry["example_keys"] and len(entry["examples"]) < 5:
                entry["example_keys"].add(pk)
                entry["examples"].append(
                    {
                        "problem_id": s.problem_id,
                        "problem_title": s.problem_title,
                        "platform": s.platform,
                        "url": s.submission_url or s.problem_url,
                        "language": s.language,
                        "primary_approach": detected[0]["approach"] if detected else None,
                        "source": "submission",
                    }
                )

    # Atomically replace UserAlgorithmStats rows for this user
    db.query(UserAlgorithmStats).filter(UserAlgorithmStats.user_id == user_id).delete(
        synchronize_session=False
    )

    now = _utc_now()
    created_count = 0
    for algo, entry in algo_data.items():
        total_unique = len(entry["all_problem_keys"])
        if total_unique == 0:
            continue
        ranked = _rank_approaches(entry["approach_counts"], entry["approach_confirmed"])
        top_name = ranked[0][0] if ranked else None
        top_count = ranked[0][1] if ranked else 0
        top_pct = round((top_count / total_unique) * 100.0, 1) if total_unique > 0 else 0.0
        top_conf = entry["approach_confirmed"].get(top_name, 0) if top_name else 0
        conf_level = _build_algorithm_confidence(total_unique, top_count, top_conf)

        breakdown = [
            {
                "approach": name,
                "count": cnt,
                "percentage": round((cnt / total_unique) * 100.0, 1),
                "confirmed_count": entry["approach_confirmed"].get(name, 0),
                "inferred_count": entry["approach_inferred"].get(name, 0),
            }
            for name, cnt in ranked
        ]

        stat_row = UserAlgorithmStats(
            user_id=user_id,
            algorithm=algo,
            unique_solutions_count=total_unique,
            github_solutions_count=len(entry["gh_problem_keys"]),
            submission_solved_count=len(entry["sub_problem_keys"]),
            most_used_approach=top_name,
            most_used_count=top_count,
            most_used_percentage=top_pct,
            approaches_breakdown=breakdown,
            confidence_level=conf_level,
            example_problems=entry["examples"],
            updated_at=now,
        )
        db.add(stat_row)
        created_count += 1

    db.commit()
    invalidate_approach_cache(user_id)
    return {
        "algorithms_count": created_count,
        "unique_github_problems": len(gh_problem_keys_all),
    }


def _get_or_create_sync_status(user_id: str, repo_full_name: str, db: Session) -> GitHubSyncStatus:
    st = db.query(GitHubSyncStatus).filter(GitHubSyncStatus.user_id == user_id).first()
    if not st:
        st = GitHubSyncStatus(user_id=user_id, repo_full_name=repo_full_name)
        db.add(st)
        db.flush()
    else:
        st.repo_full_name = repo_full_name
    return st


def sync_github_repository_solutions(
    user_id: str,
    db: Session,
    collector: Optional[GitHubCollector] = None,
) -> Dict[str, Any]:
    """
    Incrementally fetch, analyse, and persist ALL eligible solution files from the
    user's connected GitHub repository, then precompute UserAlgorithmStats.
    Strictly idempotent: unchanged files are skipped and repeated syncs never duplicate counts.
    Never creates fake SubmissionRecord rows.
    """
    profile = (
        db.query(PlatformProfile)
        .filter(
            PlatformProfile.user_id == user_id,
            PlatformProfile.platform == "github",
        )
        .first()
    )
    if not profile:
        raise ValueError("Please connect a GitHub repository before syncing.")

    repo_handle = profile.handle
    token = profile.api_key
    gh_collector = collector or GitHubCollector(access_token=token)

    sync_status = _get_or_create_sync_status(user_id, repo_handle, db)
    sync_status.state = "syncing"
    sync_status.files_discovered = 0
    sync_status.files_analysed = 0
    sync_status.files_updated = 0
    sync_status.files_skipped = 0
    sync_status.files_failed = 0
    sync_status.progress_percent = 0.0
    sync_status.current_file = None
    sync_status.message = f"Scanning repository '{repo_handle}'..."
    db.commit()

    try:
        tree_info = gh_collector.list_repository_solution_files(repo_handle, token=token)
    except Exception as exc:
        sync_status.state = "failed"
        sync_status.message = f"Failed to scan repository '{repo_handle}': {exc}"
        sync_status.updated_at = _utc_now()
        db.commit()
        raise

    owner = tree_info["owner"]
    repo = tree_info["repo"]
    full_name = tree_info["full_name"]
    branch = tree_info["branch"]
    discovered_files = tree_info["files"]
    total_files = len(discovered_files)

    sync_status.repo_full_name = full_name
    sync_status.files_discovered = total_files
    sync_status.message = f"Discovered {total_files} eligible solution file(s). Analysing..."
    db.commit()

    # Load existing records for incremental comparison & stale-file cleanup
    existing_rows = (
        db.query(GitHubSolutionAnalysis)
        .filter(
            GitHubSolutionAnalysis.user_id == user_id,
            GitHubSolutionAnalysis.repo_full_name == full_name,
        )
        .all()
    )
    existing_by_path = {r.file_path: r for r in existing_rows}
    discovered_paths = {f["path"] for f in discovered_files}

    # Remove analyses for files deleted from the repository
    deleted_paths = set(existing_by_path.keys()) - discovered_paths
    if deleted_paths:
        db.query(GitHubSolutionAnalysis).filter(
            GitHubSolutionAnalysis.user_id == user_id,
            GitHubSolutionAnalysis.repo_full_name == full_name,
            GitHubSolutionAnalysis.file_path.in_(list(deleted_paths)),
        ).delete(synchronize_session=False)
        db.commit()

    user_subs = db.query(SubmissionRecord).filter(SubmissionRecord.user_id == user_id).all()

    analysed_count = 0
    updated_count = 0
    skipped_count = 0
    failed_count = 0
    now = _utc_now()

    for idx, f_meta in enumerate(discovered_files, start=1):
        file_path = f_meta["path"]
        file_sha = f_meta.get("sha")
        file_url = f_meta["url"]
        language = f_meta["language"]

        sync_status.current_file = file_path
        sync_status.progress_percent = round(((idx - 1) / max(1, total_files)) * 100.0, 1)

        existing = existing_by_path.get(file_path)

        # Skip unchanged files immediately when Git blob SHA matches
        if (
            existing is not None
            and file_sha
            and existing.file_sha == file_sha
            and existing.analysis_status == "analysed"
        ):
            skipped_count += 1
            sync_status.files_skipped = skipped_count
            continue

        is_update = existing is not None
        try:
            content = gh_collector.fetch_file_content(
                owner=owner,
                repo=repo,
                branch=branch,
                file_path=file_path,
                token=token,
            )
            if not content or not content.strip():
                raise ValueError("File is empty or unreadable.")

            c_hash = _sha256_text(content)
            # Secondary idempotency check via content hash (if SHA changed/missing but content identical)
            if (
                existing is not None
                and existing.content_hash == c_hash
                and existing.analysis_status == "analysed"
            ):
                if file_sha and existing.file_sha != file_sha:
                    existing.file_sha = file_sha
                skipped_count += 1
                sync_status.files_skipped = skipped_count
                continue

            platform, problem_id, problem_title = _derive_canonical_problem_info(file_path)
            matched_sub = _find_matching_submission(file_path, platform, problem_id, user_subs)

            linked_tags: Set[str] = set()
            linked_sub_id: Optional[str] = None
            if matched_sub:
                linked_sub_id = matched_sub.id
                platform = matched_sub.platform
                problem_id = matched_sub.problem_id
                problem_title = matched_sub.problem_title
                if matched_sub.tags and isinstance(matched_sub.tags, list):
                    for rt in matched_sub.tags:
                        ct = _canonical_topic_for_tag(rt)
                        if ct:
                            linked_tags.add(ct)

            problem_key = _stable_problem_key_str(platform, problem_id)
            detected = detect_approaches_in_code(content, topic_context=linked_tags)
            algos = _derive_algorithms_from_analysis(detected, linked_tags)
            # Sort primary paradigms before secondary tags
            ranked_det = sorted(
                detected,
                key=lambda d: (
                    0 if d["confidence"] == "confirmed" else 1,
                    1 if d["approach"] in SECONDARY_APPROACH_TAGS else 0,
                    d["approach"],
                ),
            )
            primary_approach = ranked_det[0]["approach"] if ranked_det else None

            if existing:
                existing.problem_key = problem_key
                existing.file_sha = file_sha
                existing.content_hash = c_hash
                existing.platform = platform
                existing.problem_id = problem_id
                existing.problem_title = problem_title
                existing.problem_url = file_url
                existing.linked_submission_id = linked_sub_id
                existing.language = language
                existing.source_code = content
                existing.detected_algorithms = algos
                existing.detected_approaches = detected
                existing.primary_approach = primary_approach
                existing.analysis_status = "analysed"
                existing.error_message = None
                existing.synced_at = now
                updated_count += 1
            else:
                new_row = GitHubSolutionAnalysis(
                    user_id=user_id,
                    repo_full_name=full_name,
                    file_path=file_path,
                    problem_key=problem_key,
                    file_sha=file_sha,
                    content_hash=c_hash,
                    platform=platform,
                    problem_id=problem_id,
                    problem_title=problem_title,
                    problem_url=file_url,
                    linked_submission_id=linked_sub_id,
                    language=language,
                    source_code=content,
                    detected_algorithms=algos,
                    detected_approaches=detected,
                    primary_approach=primary_approach,
                    analysis_status="analysed",
                    error_message=None,
                    synced_at=now,
                )
                db.add(new_row)
                existing_by_path[file_path] = new_row

            # Cache genuine code on matched metadata-only submission so viewing it is instant & read-only
            if matched_sub and not matched_sub.has_source_code:
                src_rec = (
                    db.query(SubmissionSourceCode)
                    .filter(
                        SubmissionSourceCode.user_id == user_id,
                        SubmissionSourceCode.submission_id == matched_sub.id,
                    )
                    .first()
                )
                if src_rec:
                    src_rec.source_code = content
                    src_rec.language = language
                    src_rec.filename = Path(file_path).name
                else:
                    db.add(
                        SubmissionSourceCode(
                            user_id=user_id,
                            submission_id=matched_sub.id,
                            language=language,
                            source_code=content,
                            filename=Path(file_path).name,
                        )
                    )
                matched_sub.code = content
                matched_sub.code_source = "github_lookup"
                matched_sub.notes = f"GitHub: {file_url}"

            analysed_count += 1
            sync_status.files_analysed = analysed_count
            sync_status.files_updated = updated_count

        except Exception as exc:
            logger.warning(f"GitHub sync failed for '{file_path}': {exc}")
            platform, problem_id, problem_title = _derive_canonical_problem_info(file_path)
            problem_key = _stable_problem_key_str(platform, problem_id)
            if existing:
                existing.file_sha = file_sha
                existing.analysis_status = "failed"
                existing.error_message = str(exc)[:500]
                existing.synced_at = now
            else:
                db.add(
                    GitHubSolutionAnalysis(
                        user_id=user_id,
                        repo_full_name=full_name,
                        file_path=file_path,
                        problem_key=problem_key,
                        file_sha=file_sha,
                        content_hash=None,
                        platform=platform,
                        problem_id=problem_id,
                        problem_title=problem_title,
                        problem_url=file_url,
                        linked_submission_id=None,
                        language=language,
                        source_code=None,
                        detected_algorithms=[],
                        detected_approaches=[],
                        primary_approach=None,
                        analysis_status="failed",
                        error_message=str(exc)[:500],
                        synced_at=now,
                    )
                )
            failed_count += 1
            sync_status.files_failed = failed_count

        if idx % 10 == 0:
            db.commit()

    db.commit()

    # Recompute precomputed algorithm stats atomically!
    recomp = recompute_user_algorithm_stats(user_id=user_id, db=db)
    try:
        from app.analytics.topic_mastery import recompute_and_persist_topic_mastery
        recompute_and_persist_topic_mastery(user_id=user_id, db=db)
    except Exception as exc:
        logger.warning(f"Topic mastery refresh after GitHub sync failed: {exc}")

    sync_status.state = "completed"
    sync_status.files_discovered = total_files
    sync_status.files_analysed = analysed_count
    sync_status.files_updated = updated_count
    sync_status.files_skipped = skipped_count
    sync_status.files_failed = failed_count
    sync_status.unique_problems_count = recomp["unique_github_problems"]
    sync_status.progress_percent = 100.0
    sync_status.current_file = None
    sync_status.last_synced_at = _utc_now()
    sync_status.message = (
        f"GitHub sync complete: {total_files} discovered, {analysed_count} analysed "
        f"({updated_count} updated), {skipped_count} skipped (unchanged), {failed_count} failed. "
        f"Precomputed {recomp['algorithms_count']} algorithm categories."
    )
    db.commit()
    db.refresh(sync_status)

    return get_github_sync_status_response(user_id=user_id, db=db)


def run_github_sync_background(user_id: str) -> None:
    """FastAPI BackgroundTasks entrypoint with its own database session."""
    db = SessionLocal()
    try:
        sync_github_repository_solutions(user_id=user_id, db=db)
    except Exception as exc:
        logger.error(f"Background GitHub sync failed for user '{user_id}': {exc}")
    finally:
        db.close()


def get_github_sync_status_response(user_id: str, db: Session) -> Dict[str, Any]:
    st = db.query(GitHubSyncStatus).filter(GitHubSyncStatus.user_id == user_id).first()
    algos = (
        db.query(UserAlgorithmStats)
        .filter(UserAlgorithmStats.user_id == user_id)
        .order_by(UserAlgorithmStats.unique_solutions_count.desc(), UserAlgorithmStats.algorithm.asc())
        .all()
    )
    failed_rows = (
        db.query(GitHubSolutionAnalysis)
        .filter(
            GitHubSolutionAnalysis.user_id == user_id,
            GitHubSolutionAnalysis.analysis_status.in_(["failed", "pending"]),
        )
        .all()
    )

    return {
        "repo_full_name": st.repo_full_name if st else "",
        "state": st.state if st else "idle",
        "files_discovered": st.files_discovered if st else 0,
        "files_analysed": st.files_analysed if st else 0,
        "files_updated": st.files_updated if st else 0,
        "files_skipped": st.files_skipped if st else 0,
        "files_failed": st.files_failed if st else 0,
        "unique_problems_count": st.unique_problems_count if st else 0,
        "progress_percent": st.progress_percent if st else 0.0,
        "current_file": st.current_file if st else None,
        "message": st.message if st else "No GitHub sync has been run yet.",
        "last_synced_at": st.last_synced_at.isoformat() if st and st.last_synced_at else None,
        "precomputed_algorithms_count": len(algos),
        "precomputed_algorithms": [
            {
                "algorithm": a.algorithm,
                "unique_solutions_count": a.unique_solutions_count,
                "github_solutions_count": a.github_solutions_count,
                "submission_solved_count": a.submission_solved_count,
                "most_used_approach": a.most_used_approach,
                "most_used_count": a.most_used_count,
                "most_used_percentage": a.most_used_percentage,
                "confidence_level": a.confidence_level,
                "approaches_breakdown": a.approaches_breakdown or [],
                "example_problems": a.example_problems or [],
            }
            for a in algos
        ],
        "failed_or_pending_files": [
            {
                "file_path": r.file_path,
                "status": r.analysis_status,
                "error_message": r.error_message,
            }
            for r in failed_rows
        ],
    }


def get_precomputed_algorithm_stats(user_id: str, db: Session) -> List[Dict[str, Any]]:
    """Read precomputed algorithm counts straight from DB (zero fresh analysis!)."""
    rows = (
        db.query(UserAlgorithmStats)
        .filter(UserAlgorithmStats.user_id == user_id)
        .order_by(UserAlgorithmStats.unique_solutions_count.desc(), UserAlgorithmStats.algorithm.asc())
        .all()
    )
    return [
        {
            "algorithm": r.algorithm,
            "unique_solutions_count": r.unique_solutions_count,
            "github_solutions_count": r.github_solutions_count,
            "submission_solved_count": r.submission_solved_count,
            "most_used_approach": r.most_used_approach,
            "most_used_count": r.most_used_count,
            "most_used_percentage": r.most_used_percentage,
            "confidence_level": r.confidence_level,
            "approaches_breakdown": r.approaches_breakdown or [],
            "example_problems": r.example_problems or [],
        }
        for r in rows
    ]


def get_synced_github_solutions(
    user_id: str,
    db: Session,
    status_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    q = db.query(GitHubSolutionAnalysis).filter(GitHubSolutionAnalysis.user_id == user_id)
    if status_filter:
        q = q.filter(GitHubSolutionAnalysis.analysis_status == status_filter.lower().strip())
    rows = q.order_by(GitHubSolutionAnalysis.updated_at.desc()).all()
    return [
        {
            "id": r.id,
            "repo_full_name": r.repo_full_name,
            "file_path": r.file_path,
            "problem_key": r.problem_key,
            "platform": r.platform,
            "problem_id": r.problem_id,
            "problem_title": r.problem_title,
            "problem_url": r.problem_url,
            "language": r.language,
            "detected_algorithms": r.detected_algorithms or [],
            "detected_approaches": r.detected_approaches or [],
            "primary_approach": r.primary_approach,
            "analysis_status": r.analysis_status,
            "error_message": r.error_message,
            "linked_submission_id": r.linked_submission_id,
            "synced_at": r.synced_at.isoformat() if r.synced_at else None,
        }
        for r in rows
    ]


def cleanup_user_github_analyses(user_id: str, db: Session) -> None:
    """Clean up GitHub analyses on disconnect and recompute UserAlgorithmStats cleanly."""
    db.query(GitHubSolutionAnalysis).filter(GitHubSolutionAnalysis.user_id == user_id).delete(
        synchronize_session=False
    )
    db.query(GitHubSyncStatus).filter(GitHubSyncStatus.user_id == user_id).delete(
        synchronize_session=False
    )
    db.commit()
    recompute_user_algorithm_stats(user_id=user_id, db=db)
