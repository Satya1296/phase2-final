import logging
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from app.analytics.service import _canonical_topic_for_tag, _normalize_verdict, _problem_key
from app.models.github_analysis import GitHubSolutionAnalysis
from app.models.source_code import SubmissionSourceCode
from app.models.submission import SubmissionRecord

logger = logging.getLogger(__name__)

# In-memory TTL cache keyed by user_id -> (timestamp, cache_version, payload)
_APPROACH_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_APPROACH_CACHE_TTL_SEC = 600  # 10 minutes
_CACHE_VERSION_COUNTER: Dict[str, int] = defaultdict(int)


def invalidate_approach_cache(user_id: Optional[str] = None) -> None:
    """
    Invalidate cached algorithm approach analysis for a user (or all users).
    Called automatically whenever new submissions or source code are synced/uploaded.
    """
    if user_id is None:
        _APPROACH_CACHE.clear()
        return
    _APPROACH_CACHE.pop(user_id, None)
    _CACHE_VERSION_COUNTER[user_id] += 1


def get_approach_cache_version(user_id: str) -> int:
    return _CACHE_VERSION_COUNTER.get(user_id, 0)


# -----------------------------------------------------------------------------
# EXPLANATIONS & ALTERNATIVE TECHNIQUE GUIDANCE (CONTEXT-AWARE, NEVER ABSOLUTE)
# -----------------------------------------------------------------------------

APPROACH_EXPLANATIONS: Dict[str, Dict[str, Any]] = {
    "Top-down DP / Memoization": {
        "steps": [
            "Define a recursive state representing the subproblem.",
            "Handle base cases explicitly at the start of the function.",
            "Compute the recurrence by recursing on smaller states.",
            "Cache computed results in a memo table/decorator to avoid repeated work.",
        ],
        "alternative": (
            "You can also practise Bottom-up Tabulation to understand iterative state transitions "
            "and potentially reduce recursion-stack overhead on large constraints."
        ),
    },
    "Bottom-up DP / Tabulation": {
        "steps": [
            "Allocate a DP state table initialized with base values.",
            "Iterate through states in topological/dependency order.",
            "Apply transition rules from previously computed states.",
            "Read the final answer from the target DP cell.",
        ],
        "alternative": (
            "For sparse state spaces or complex transitions, Top-down Memoization can sometimes be "
            "easier to express because it only visits reachable states."
        ),
    },
    "1D DP": {
        "steps": [
            "Represent subproblem states with a single index array dp[i].",
            "Initialize base states and transition iteratively or recursively.",
        ],
        "alternative": (
            "When problems depend on two parameters (index + capacity/constraint), try extending "
            "to 2D DP tables and later space-optimizing back to 1D rolling arrays."
        ),
    },
    "2D DP": {
        "steps": [
            "Maintain a two-dimensional state table dp[i][j] for paired constraints.",
            "Compute each cell from prior row/column transitions.",
        ],
        "alternative": (
            "When each row depends only on the previous row, Space Optimization with rolling 1D "
            "arrays can cut memory usage significantly."
        ),
    },
    "Space Optimization": {
        "steps": [
            "Replace full 2D state tables with rolling prev/cur vectors.",
            "Update only the states required for the current step.",
        ],
        "alternative": (
            "Keep full 2D tables during debugging or path reconstruction before compressing state "
            "space for tight memory limits."
        ),
    },
    "State Transition Optimization": {
        "steps": [
            "Accelerate DP transitions using prefix sums, monotonic deques, or binary search.",
            "Avoid inner O(n) transition scans when an O(1) or O(log n) lookup exists.",
        ],
        "alternative": (
            "Verify the optimized transition against a simpler O(n^2) DP recurrence on small test "
            "cases to confirm equivalence."
        ),
    },
    "BFS": {
        "steps": [
            "Push start node(s) into a FIFO queue/deque and mark visited.",
            "Pop nodes level by level while tracking distances or parent pointers.",
            "Enqueue unvisited neighbors until the queue is empty.",
        ],
        "alternative": (
            "For weighted shortest paths, explore Dijkstra's algorithm; for cycle detection or "
            "subtree aggregation, DFS is often more concise."
        ),
    },
    "DFS": {
        "steps": [
            "Traverse graph/grid neighbors recursively or with an explicit stack.",
            "Maintain a visited structure to prevent revisiting nodes.",
            "Aggregate component or path results during traversal.",
        ],
        "alternative": (
            "In unweighted shortest-path problems, BFS guarantees the minimum edge count, and "
            "iterative traversal avoids deep recursion stack limits."
        ),
    },
    "Dijkstra's Algorithm": {
        "steps": [
            "Initialize distances to infinity and push (0, source) into a min-heap.",
            "Pop the smallest-distance node and skip stale heap entries.",
            "Relax outgoing edges whenever dist[u] + w < dist[v].",
        ],
        "alternative": (
            "When graphs contain negative edge weights, consider Bellman-Ford; for 0/1 weights, "
            "0-1 BFS using a deque runs in linear time."
        ),
    },
    "Disjoint Set Union (DSU)": {
        "steps": [
            "Maintain parent and size/rank arrays for connected components.",
            "Use path compression in find() and union by size/rank in unite().",
        ],
        "alternative": (
            "For dynamic edge deletions or offline queries, explore rollback DSU or Link-Cut / "
            "connectivity-based approaches."
        ),
    },
    "Topological Sorting": {
        "steps": [
            "Compute in-degrees for each directed node and seed a queue with 0-indegree nodes (or use DFS post-order).",
            "Process nodes in dependency order while decrementing neighbors' in-degrees.",
        ],
        "alternative": (
            "Combining topological order with DP unlocks Longest Path and counting paths in DAGs."
        ),
    },
    "Minimum Spanning Tree": {
        "steps": [
            "Sort edges by weight and merge components with DSU (Kruskal), or expand via min-heap (Prim).",
            "Accumulate chosen edge weights until all vertices connect.",
        ],
        "alternative": (
            "Compare Kruskal (great for sparse edge lists) with Prim (convenient for dense adjacency matrices)."
        ),
    },
    "Sorting-based Greedy": {
        "steps": [
            "Sort items by a carefully chosen key or comparator.",
            "Scan once to make locally optimal selections.",
        ],
        "alternative": (
            "When new candidates arrive dynamically during processing, a Priority Queue Greedy "
            "strategy can maintain the best option efficiently."
        ),
    },
    "Priority Queue Greedy": {
        "steps": [
            "Store candidate choices in a min-heap or max-heap.",
            "Repeatedly extract the optimal available element and update state.",
        ],
        "alternative": (
            "Check whether an exchange argument holds; if local optimal choices can conflict, "
            "Dynamic Programming may be necessary."
        ),
    },
    "Interval-based Greedy": {
        "steps": [
            "Sort intervals by end or start coordinate.",
            "Track the last selected boundary and greedily accept non-overlapping intervals.",
        ],
        "alternative": (
            "If intervals carry weights/profits, switch to weighted interval scheduling using DP + binary search."
        ),
    },
    "Two Pointers + Greedy": {
        "steps": [
            "Sort the input sequence to create monotonic order.",
            "Advance left/right pointers to pair or prune elements greedily.",
        ],
        "alternative": (
            "Consider binary search when direct pointer advancement conditions become non-trivial."
        ),
    },
    "Prefix Sum": {
        "steps": [
            "Precompute cumulative sums (often 1-indexed with leading zero).",
            "Answer range queries in O(1) via prefix[r] - prefix[l].",
        ],
        "alternative": (
            "When elements update frequently alongside range queries, explore Fenwick Trees (BIT) "
            "or Segment Trees."
        ),
    },
    "Sliding Window": {
        "steps": [
            "Expand the right boundary to include new elements into the window state.",
            "Shrink the left boundary whenever the window violates the constraint.",
        ],
        "alternative": (
            "If elements can be negative for sum constraints, Prefix Sum + Hash Map or monotonic "
            "deque handles cases where sliding window breaks monotonicity."
        ),
    },
    "Two Pointers": {
        "steps": [
            "Maintain two indices moving across the array or string.",
            "Advance pointers monotonically based on comparison or state conditions.",
        ],
        "alternative": (
            "If linear monotonicity fails, evaluate binary search or hash-map lookup for complements."
        ),
    },
    "Hashing": {
        "steps": [
            "Store frequencies, positions, or seen keys in a hash map/set.",
            "Perform average O(1) membership and count lookups during traversal.",
        ],
        "alternative": (
            "Be mindful of adversarial hash-collision tests in C++ `unordered_map` — custom splitmix64 "
            "hashes or sorting/coordinate compression can prevent worst-case blowups."
        ),
    },
    "Difference Array": {
        "steps": [
            "Mark range updates with diff[l] += val and diff[r + 1] -= val.",
            "Run a final prefix sum pass to materialize updated array values.",
        ],
        "alternative": (
            "When point queries interleave with range updates online, use a Fenwick Tree or lazy Segment Tree."
        ),
    },
    "Lower Bound / Upper Bound": {
        "steps": [
            "Ensure the search range is sorted.",
            "Use built-in lower_bound/upper_bound or bisect_left/bisect_right for boundary positions.",
        ],
        "alternative": (
            "Practise custom Binary Search on Answer predicates for optimization problems where no "
            "explicit sorted array exists."
        ),
    },
    "Binary Search on Answer": {
        "steps": [
            "Define a monotonic feasibility predicate check(mid).",
            "Binary search the answer range [low, high] and narrow based on check(mid).",
        ],
        "alternative": (
            "Double-check boundary convergence (`mid = (l+r)//2` vs `(l+r+1)//2`) to avoid infinite loops."
        ),
    },
    "Standard Binary Search": {
        "steps": [
            "Maintain search bounds [left, right] and inspect midpoint mid.",
            "Discard the half that cannot contain the target each iteration.",
        ],
        "alternative": (
            "Built-in lower_bound/upper_bound helpers can reduce off-by-one bugs on sorted arrays."
        ),
    },
    "Frequency Counting": {
        "steps": [
            "Count character occurrences using a fixed alphabet array or map/Counter.",
            "Compare or aggregate counts to validate properties like anagrams or modes.",
        ],
        "alternative": (
            "For substring uniqueness or order-sensitive matching, consider Sliding Window or Rolling Hashing."
        ),
    },
    "KMP / Pattern Matching": {
        "steps": [
            "Precompute prefix-function / LPS or Z-array over the pattern.",
            "Match against the text in linear time without backtracking the text pointer.",
        ],
        "alternative": (
            "Double rolling hashing offers quick multi-substring equality checks as a complement to KMP."
        ),
    },
    "DFS Traversal": {
        "steps": [
            "Recurse from root passing parent pointer to avoid backtracking up the tree.",
            "Compute depths, sizes, or subtree properties during entry/exit.",
        ],
        "alternative": (
            "Use BFS Traversal for level-order problems and consider iterative DFS for very deep trees."
        ),
    },
    "BFS Traversal": {
        "steps": [
            "Enqueue the tree root and process nodes level by level.",
            "Track distance/parent arrays for shortest-path or diameter tasks.",
        ],
        "alternative": (
            "Tree DP via DFS is often cleaner when aggregating values strictly from children to parents."
        ),
    },
    "Tree DP": {
        "steps": [
            "Run DFS over children first (post-order).",
            "Combine child DP states to finalize dp[u] for the current node.",
        ],
        "alternative": (
            "Explore rerooting DP when answers are required considering every node as the tree root."
        ),
    },
    "Binary Lifting": {
        "steps": [
            "Precompute up[u][k] = 2^k-th ancestor via DFS and dynamic table doubling.",
            "Lift deeper node and jump both simultaneously for O(log n) LCA queries.",
        ],
        "alternative": (
            "For static trees needing O(1) LCA queries, Euler Tour + RMQ (Sparse Table) is an alternative."
        ),
    },
    "Bit Manipulation": {
        "steps": [
            "Operate directly on binary representations using XOR, shifts, masks, or popcount.",
        ],
        "alternative": (
            "Combine bitmasks with DP (Bitmask DP) for small-n subset optimization problems."
        ),
    },
    "Number Theory / Modular Math": {
        "steps": [
            "Apply gcd/lcm, prime sieving, or binary modular exponentiation cleanly.",
        ],
        "alternative": (
            "Review modular inverses and precomputed factorials for combinatorics-heavy problems."
        ),
    },
    "Backtracking / Recursion": {
        "steps": [
            "Choose a candidate, recurse into the subproblem, and undo the choice afterward.",
        ],
        "alternative": (
            "If overlapping subproblems repeat frequently, adding Memoization or switching to DP "
            "can prevent exponential blowup."
        ),
    },
    "Direct Implementation / Simulation": {
        "steps": [
            "Translate problem rules directly using loops, conditionals, and standard containers.",
        ],
        "alternative": (
            "As problem ratings rise, look for ways to factor repeated loops into prefix sums, sorting, "
            "hashing, or graph/DP formulations."
        ),
    },
}

DEFAULT_NEXT_TECHNIQUES: Dict[str, str] = {
    "Dynamic Programming": "Bottom-up Tabulation & Space Optimization",
    "Graphs": "Dijkstra's Algorithm & Disjoint Set Union (DSU)",
    "Greedy": "Priority Queue Greedy & Interval Scheduling",
    "Arrays": "Prefix Sum, Sliding Window & Difference Arrays",
    "Binary Search": "Binary Search on Answer with monotonic predicates",
    "Strings": "KMP Prefix Function & Rolling Hashing",
    "Trees": "Tree DP & Binary Lifting for LCA",
}


# -----------------------------------------------------------------------------
# SOURCE CODE HELPERS & STRUCTURAL PATTERN DETECTION
# -----------------------------------------------------------------------------

def _has_genuine_code(code_text: Optional[str], code_source: Optional[str] = None) -> bool:
    if not code_text or not code_text.strip():
        return False
    stripped = code_text.strip()
    if stripped.startswith("// Source code not provided") or stripped == "// meta":
        return False
    if code_source == "api_metadata" and stripped.startswith("// Source code not provided"):
        return False
    return True


def _strip_comments_minimal(code: str) -> str:
    """Strip C/C++/Java/JS line & block comments and Python '#' comments to avoid false hits."""
    no_block = re.sub(r"/\*[\s\S]*?\*/", " ", code)
    no_cpp_line = re.sub(r"//[^\n]*", " ", no_block)
    # Only strip Python '#' comments when line does not look like C++ '#include' / '#define'
    lines = []
    for line in no_cpp_line.splitlines():
        s = line.lstrip()
        if s.startswith("#") and not re.match(r"^#\s*(include|define|ifdef|ifndef|endif|pragma|if|else|elif|undef)\b", s):
            lines.append("")
        else:
            lines.append(re.sub(r"\s+#.*$", "", line))
    return "\n".join(lines)


def detect_approaches_in_code(
    raw_code: str,
    topic_context: Optional[Set[str]] = None,
) -> List[Dict[str, str]]:
    """
    Inspect actual submitted source code structure and return detected techniques with
    confidence ('confirmed' or 'inferred') and concise evidence rationale.
    Never infers a technique solely from problem tags.
    """
    topic_context = topic_context or set()
    cleaned = _strip_comments_minimal(raw_code)
    low = cleaned.lower()

    detections: Dict[str, Dict[str, str]] = {}

    def add(name: str, confidence: str, evidence: str):
        # Keep highest confidence if already added
        existing = detections.get(name)
        if existing and existing["confidence"] == "confirmed":
            return
        detections[name] = {
            "approach": name,
            "confidence": confidence,
            "evidence": evidence,
        }

    # --- Helper structural checks ---
    has_sort = bool(re.search(r"\b(std::)?sort\s*\(|\barrays\.sort\s*\(|\bsorted\s*\(|\.sort\s*\(|\bqsort\s*\(", low))
    has_pq = bool(re.search(r"\bpriority_queue\b|\bheapq\b|\bminheap\b|\bmaxheap\b", low))
    has_queue = bool(re.search(r"\bqueue\s*<|\bdeque\s*<|\bcollections\.deque\b|\bdeque\s*\(|\bnew\s+arraydeque\b|\blinkedlist\b", low))
    has_stack = bool(
        re.search(r"\bstack\s*<|\bnew\s+stack\b", low)
        or (re.search(r"\b(st|stk|stack)\s*\.\s*pop\s*\(", low) and not has_queue)
    )
    has_visited = bool(re.search(r"\bvis(ited)?\s*\[|\bvis(ited)?\s*=\s*set|\bseen\b", low))
    has_adj = bool(re.search(r"\badj\s*\[|\badj\s*=|\bgraph\s*\[|\bneighbors\b|\be\[u\]|\bg\[u\]", low))
    has_hash_struct = bool(
        re.search(
            r"\bunordered_map\b|\bunordered_set\b|\bhashmap\b|\bhashset\b|\bcounter\s*\(|\bdefaultdict\b|\bdict\s*\(|\bnew\s+map\b|\bnew\s+set\b",
            low,
        )
    )
    has_for_loop = bool(re.search(r"\bfor\s*\(|\bfor\s+\w+\s+in\b", low))
    has_while_loop = bool(re.search(r"\bwhile\s*\(|\bwhile\s+", low))

    # --- 1. Dynamic Programming ---
    has_dp_var = bool(re.search(r"\b(dp|memo|cache|tab)\s*\[", low))
    has_dp_dec = bool(re.search(r"@(lru_cache|cache)\b|functools\.lru_cache|functools\.cache", low))
    has_memo_check = bool(
        re.search(
            r"(memo|dp|cache)\s*\[[^\]]+\]\s*!=\s*(-1|none|inf|false|int_max)|(memo|dp|cache)\s*\[[^\]]+\]\s*>=\s*0|if\s+[^:\n]+in\s+(memo|dp|cache)\b",
            low,
        )
    )
    has_recursive_solve = bool(
        re.search(
            r"\b(solve|dfs|rec|helper|f|calc|go)\s*\([^)]*\)\s*[\{:]",
            low,
        )
        and re.search(r"return\s+.*\b(solve|dfs|rec|helper|f|calc|go)\s*\(", low)
    )
    has_2d_dp = bool(re.search(r"\b(dp|memo|tab|f)\s*\[[^\]]+\]\s*\[[^\]]+\]", low))
    has_1d_dp = bool(re.search(r"\b(dp|memo|tab)\s*\[[^\]\[]+\](?!\s*\[)", low))
    has_rolling = bool(re.search(r"\b(prev|prev_dp|old_dp)\b", low) and re.search(r"\b(cur|curr|next_dp|new_dp)\b", low) and (has_dp_var or "dp" in topic_context))
    has_dp_opt = bool(
        has_dp_var
        and (
            re.search(r"\blower_bound\b|\bbisect_left\b|\btails\b", low)
            or (re.search(r"\bdeque\b", low) and has_for_loop)
            or re.search(r"\b(cht|convex_hull|monotonic|pref_dp)\b", low)
        )
    )

    if has_dp_dec or (has_memo_check and has_recursive_solve):
        add(
            "Top-down DP / Memoization",
            "confirmed",
            "Found recursive function paired with memoization/cache lookup.",
        )
    elif has_memo_check and has_dp_var:
        add(
            "Top-down DP / Memoization",
            "inferred",
            "Found memo/DP cache sentinel check in code.",
        )

    if has_dp_var and has_for_loop and not (has_dp_dec or (has_memo_check and has_recursive_solve)):
        add(
            "Bottom-up DP / Tabulation",
            "confirmed",
            "Found iterative loop populating a DP state table.",
        )

    if has_2d_dp:
        add("2D DP", "confirmed", "Found 2D indexed DP/memo table dp[i][j].")
    elif has_1d_dp and not has_2d_dp:
        add("1D DP", "confirmed", "Found 1D indexed DP/memo array dp[i].")

    if has_rolling:
        add(
            "Space Optimization",
            "confirmed",
            "Found rolling prev/cur DP state buffers.",
        )

    if has_dp_opt:
        add(
            "State Transition Optimization",
            "confirmed",
            "Found DP state table combined with binary search / deque transition acceleration.",
        )

    # --- 2. Graphs ---
    has_dijkstra = bool(
        has_pq
        and re.search(r"\bdist\s*\[|\bd\[", low)
        and re.search(r"dist\s*\[[^\]]+\]\s*\+|d\s*\[[^\]]+\]\s*\+", low)
    )
    if has_dijkstra:
        add(
            "Dijkstra's Algorithm",
            "confirmed",
            "Found min-heap/priority_queue with distance relaxation.",
        )

    has_dsu = bool(
        re.search(r"\bfind\s*\(", low)
        and re.search(r"\b(parent|par|p)\s*\[", low)
        and re.search(r"\b(unite|union|merge|join)\s*\(", low)
    ) or bool(re.search(r"\bstruct\s+dsu\b|\bclass\s+dsu\b|\bclass\s+unionfind\b", low))
    if has_dsu:
        add(
            "Disjoint Set Union (DSU)",
            "confirmed",
            "Found parent array with find/union component merging.",
        )

    has_mst = bool(
        (has_dsu and has_sort and re.search(r"\bedges\b|\bweight\b|\bmst\b", low))
        or re.search(r"\bkruskal\b|\bprim\b|\bmst\b", low)
    )
    if has_mst:
        add(
            "Minimum Spanning Tree",
            "confirmed",
            "Found Kruskal/Prim MST structure with sorted edges or DSU.",
        )

    has_topo = bool(
        re.search(r"\bindeg(ree)?\s*\[|\bin_deg\s*\[", low) and has_queue
    ) or bool(re.search(r"\btopo(sort|logical)?\b", low))
    if has_topo:
        add(
            "Topological Sorting",
            "confirmed",
            "Found in-degree tracking with queue (Kahn's algorithm) or topo-sort routine.",
        )

    is_tree_only = "Trees" in topic_context and "Graphs" not in topic_context
    has_bfs_pattern = bool(
        (has_queue and has_while_loop and (has_visited or has_adj or re.search(r"\bdist\s*\[|\blevel\b|\bqueue\.push\b|\bq\.append\b|\bq\.push\b", low)))
        or re.search(r"\bdef\s+bfs\s*\(|\bvoid\s+bfs\s*\(", low)
    )
    if has_bfs_pattern:
        if is_tree_only:
            add("BFS Traversal", "confirmed", "Found FIFO queue level-order traversal over tree.")
        else:
            add("BFS", "confirmed", "Found FIFO queue/deque traversal with visited or distance tracking.")

    has_dfs_pattern = bool(
        re.search(r"\bdef\s+dfs\s*\(|\bvoid\s+dfs\s*\(|\bint\s+dfs\s*\(", low)
        or (has_adj and has_visited and has_stack and has_while_loop)
    )
    if has_dfs_pattern:
        if is_tree_only:
            add("DFS Traversal", "confirmed", "Found recursive DFS traversal over tree nodes.")
        else:
            add("DFS", "confirmed", "Found DFS traversal over adjacency/grid with visited tracking.")

    # --- 3. Trees ---
    has_bin_lift = bool(
        re.search(r"\b(up|ancestor|lift)\s*\[[^\]]+\]\s*\[[^\]]+\]", low)
        and (re.search(r"1\s*<<|log", low) or re.search(r"\blca\b", low))
    )
    if has_bin_lift:
        add("Binary Lifting", "confirmed", "Found 2^k ancestor jump table (up[u][k]) for LCA queries.")

    has_tree_dp = bool(
        has_dfs_pattern
        and (has_dp_var or re.search(r"\b(sub|subtree|sz|dp_tree)\s*\[", low))
        and (has_adj or "Trees" in topic_context)
    )
    if has_tree_dp:
        add("Tree DP", "confirmed", "Found DFS combining child subtree/DP states.")

    # --- 4. Binary Search ---
    has_lb_ub = bool(re.search(r"\blower_bound\b|\bupper_bound\b|\bbisect_left\b|\bbisect_right\b|\bbisect\b", low))
    has_bsearch_loop = bool(
        re.search(r"\bmid\b|\bmiddle\b", low)
        and re.search(r"\b(left|low|lo|l)\b", low)
        and re.search(r"\b(right|high|hi|r)\b", low)
        and has_while_loop
    )
    has_predicate_bs = bool(
        has_bsearch_loop
        and re.search(r"if\s*\(\s*(check|can|ok|possible|valid|feasible|is_valid|good)\s*\(", low)
    ) or bool(
        has_bsearch_loop
        and re.search(r"if\s+(check|can|ok|possible|valid|feasible|is_valid|good)\s*\(", low)
    )
    if has_lb_ub:
        add(
            "Lower Bound / Upper Bound",
            "confirmed",
            "Used library lower_bound / upper_bound / bisect boundary lookup.",
        )
    if has_predicate_bs:
        add(
            "Binary Search on Answer",
            "confirmed",
            "Found binary search loop calling a monotonic feasibility predicate on mid.",
        )
    elif has_bsearch_loop:
        add(
            "Standard Binary Search",
            "confirmed",
            "Found explicit while-loop bisecting [left, right] via midpoint mid.",
        )

    # --- 5. Arrays / Prefix Sum / Difference Array / Two Pointers / Sliding Window ---
    has_diff_array = bool(
        re.search(r"\b(diff|delta|d)\s*\[\s*l[^\]]*\]\s*\+=", low)
        and re.search(r"\b(diff|delta|d)\s*\[\s*r[^\]]*\]\s*-=", low)
    ) or bool(re.search(r"difference\s+array", low))
    if has_diff_array:
        add(
            "Difference Array",
            "confirmed",
            "Found range-delta update pattern (diff[l] += x; diff[r+1] -= x).",
        )

    has_prefix = bool(
        re.search(r"\b(pref|prefix|psum|csum|pre)\s*\[|\bpartial_sum\b|\bitertools\.accumulate\b|\bpref\[r", low)
        or (re.search(r"\bpref(ix)?\s*=", low) and has_for_loop)
    )
    if has_prefix:
        add(
            "Prefix Sum",
            "confirmed",
            "Found prefix/cumulative sum array or partial_sum/accumulate precomputation.",
        )

    has_two_ptr = bool(
        has_while_loop
        and re.search(r"\b(left\s*<\s*right|l\s*<\s*r|i\s*<\s*j|lo\s*<\s*hi)\b", low)
        and not has_bsearch_loop
    )
    has_sliding_win = bool(
        has_for_loop
        and has_while_loop
        and re.search(r"\b(left|l)\s*(\+\+|=\s*(left|l)\s*\+\s*1|\+=\s*1)\b", low)
        and not has_bsearch_loop
    )
    if has_sliding_win:
        add(
            "Sliding Window",
            "confirmed",
            "Found expanding right loop with inner while shrinking left boundary.",
        )
    elif has_two_ptr:
        add(
            "Two Pointers",
            "confirmed",
            "Found converging dual-pointer while loop (l < r / i < j).",
        )

    # --- 6. Greedy ---
    if "Greedy" in topic_context or has_sort or has_pq:
        if has_sort and has_two_ptr:
            add(
                "Two Pointers + Greedy",
                "confirmed",
                "Combined sorting preprocessing with two-pointer scan.",
            )
        if has_sort and re.search(r"\b(end|finish|interval|last_end|prev_end)\b", low):
            add(
                "Interval-based Greedy",
                "confirmed",
                "Sorted intervals and tracked ending boundary during greedy pass.",
            )
        elif has_sort and "Greedy" in topic_context:
            add(
                "Sorting-based Greedy",
                "confirmed",
                "Sorted input before making greedy selections.",
            )
        if has_pq and not has_dijkstra and ("Greedy" in topic_context or not has_adj):
            add(
                "Priority Queue Greedy",
                "confirmed",
                "Used heap / priority_queue to dynamically select optimal candidates.",
            )

    # --- 7. Strings ---
    has_freq_cnt = bool(
        re.search(r"-\s*'a'|ord\s*\([^)]+\)\s*-\s*ord\s*\(\s*['\"]a['\"]\s*\)|\bchar_count\b|\bfreq\s*\[", low)
        or (re.search(r"\bcounter\s*\(", low) and "Strings" in topic_context)
    )
    if has_freq_cnt:
        add(
            "Frequency Counting",
            "confirmed",
            "Found character frequency array / Counter pattern.",
        )

    has_kmp = bool(
        re.search(r"\b(lps|pi|z_func|prefix_function)\s*\[|\bcompute_lps\b|\bkmp\b", low)
    )
    if has_kmp:
        add(
            "KMP / Pattern Matching",
            "confirmed",
            "Found KMP LPS / prefix-function / Z-function array.",
        )

    has_rolling_hash = bool(
        re.search(r"\b(hash1|hash2|poly_hash|pow_base|rolling_hash)\b", low)
        or (re.search(r"\bbase\b", low) and re.search(r"\bmod\b", low) and "Strings" in topic_context)
    )
    if has_rolling_hash:
        add("Hashing", "confirmed", "Found polynomial rolling string hashing.")
    elif has_hash_struct:
        add("Hashing", "confirmed", "Found hash map / set container for O(1) lookup.")

    # --- 8. Cross-cutting techniques ---
    if re.search(r"__builtin_popcount|\.bit_count\s*\(|\^|\bbitmask\b", low) and (
        "Bit Manipulation" in topic_context or "__builtin_popcount" in low or ".bit_count(" in low
    ):
        add(
            "Bit Manipulation",
            "confirmed",
            "Found bitwise operations / popcount / bitmask manipulation.",
        )

    if re.search(r"\b(__gcd|math\.gcd|gcd\s*\(|sieve|is_prime|modpow|power\s*\(|pow\s*\([^,]+,[^,]+,)", low):
        add(
            "Number Theory / Modular Math",
            "confirmed",
            "Found GCD, prime sieve, or modular exponentiation routine.",
        )

    if re.search(r"\bbacktrack\b", low) or (
        has_recursive_solve and re.search(r"\b(pop_back|\.pop\s*\()\b", low) and not has_dp_var
    ):
        add(
            "Backtracking / Recursion",
            "confirmed",
            "Found recursive choose-explore-unchoose (push/pop) backtracking.",
        )

    # Honest fallback ONLY when genuine source code exists and no specialized template matched
    if not detections:
        add(
            "Direct Implementation / Simulation",
            "inferred",
            "Genuine source code present without a specialized algorithmic template detected.",
        )

    return list(detections.values())


# -----------------------------------------------------------------------------
# MAIN ANALYSIS ENGINE (USER-ISOLATED, DEDUPLICATED, CACHED)
# -----------------------------------------------------------------------------

def _build_algorithm_confidence(
    analysed_count: int,
    top_count: int,
    top_confirmed_count: int,
) -> str:
    if analysed_count == 0:
        return "insufficient"
    if analysed_count >= 3 and top_confirmed_count >= 2:
        return "high"
    if analysed_count >= 2:
        return "medium" if top_confirmed_count >= 1 else "low"
    return "low"


def analyze_user_approaches(
    user_id: str,
    db: Session,
    refresh: bool = False,
) -> Dict[str, Any]:
    """
    Analyze actual submitted source code belonging strictly to user_id across
    all algorithms/topics. Prefers ACCEPTED submissions and deduplicates by
    (platform, problem_id). Cached per user and invalidated on sync/upload.
    """
    use_cache = (not refresh) and (not bool(os.getenv("PYTEST_CURRENT_TEST")))
    now = time.time()
    if use_cache and user_id in _APPROACH_CACHE:
        ts, payload = _APPROACH_CACHE[user_id]
        if (now - ts) < _APPROACH_CACHE_TTL_SEC:
            return payload

    subs = db.query(SubmissionRecord).filter(SubmissionRecord.user_id == user_id).all()
    src_records = db.query(SubmissionSourceCode).filter(SubmissionSourceCode.user_id == user_id).all()
    gh_analyses = (
        db.query(GitHubSolutionAnalysis)
        .filter(
            GitHubSolutionAnalysis.user_id == user_id,
            GitHubSolutionAnalysis.analysis_status == "analysed",
        )
        .all()
    )

    # Map source code records by both DB primary key id and platform submission_id
    src_map: Dict[str, str] = {}
    for sr in src_records:
        if sr.source_code and _has_genuine_code(sr.source_code):
            src_map[str(sr.submission_id)] = sr.source_code

    # Group submissions by unique (platform, problem_id) — NEVER merge across platforms
    problems_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for s in subs:
        pk = _problem_key(s.platform, s.problem_id)
        if pk not in problems_map:
            problems_map[pk] = {
                "platform": s.platform,
                "problem_id": s.problem_id,
                "problem_title": s.problem_title,
                "problem_url": s.problem_url,
                "canonical_topics": set(),
                "accepted_with_code": None,
                "accepted_any": None,
                "attempted_with_code": None,
                "is_solved": False,
            }
        entry = problems_map[pk]
        if s.tags and isinstance(s.tags, list):
            for rt in s.tags:
                ct = _canonical_topic_for_tag(rt)
                if ct:
                    entry["canonical_topics"].add(ct)

        code_text = src_map.get(str(s.id)) or src_map.get(str(s.submission_id))
        if not code_text and _has_genuine_code(s.code, s.code_source):
            code_text = s.code
        has_code = bool(code_text)

        is_acc = _normalize_verdict(s.verdict) == "ACCEPTED"
        if is_acc:
            entry["is_solved"] = True
            if has_code and entry["accepted_with_code"] is None:
                entry["accepted_with_code"] = (s, code_text)
            elif entry["accepted_any"] is None:
                entry["accepted_any"] = s
        elif has_code and entry["attempted_with_code"] is None:
            entry["attempted_with_code"] = (s, code_text)

    # Also merge precomputed GitHubSolutionAnalysis rows (from GitHub batch sync!)
    # Deduplicated by (platform, problem_id) so linked submissions never double-count.
    gh_precomputed_by_pk: Dict[Tuple[str, str], GitHubSolutionAnalysis] = {}
    for gha in gh_analyses:
        pk = _problem_key(gha.platform, gha.problem_id)
        if pk not in gh_precomputed_by_pk:
            gh_precomputed_by_pk[pk] = gha
        if pk not in problems_map:
            problems_map[pk] = {
                "platform": gha.platform,
                "problem_id": gha.problem_id,
                "problem_title": gha.problem_title,
                "problem_url": gha.problem_url,
                "canonical_topics": set(gha.detected_algorithms or []),
                "accepted_with_code": None,
                "accepted_any": None,
                "attempted_with_code": None,
                "is_solved": True,
                "from_github_sync": True,
            }
        else:
            if gha.detected_algorithms:
                problems_map[pk]["canonical_topics"].update(gha.detected_algorithms)

    total_unique_solved = sum(1 for p in problems_map.values() if p["is_solved"])
    total_solved_with_code = sum(
        1
        for pk, p in problems_map.items()
        if p["accepted_with_code"] is not None or pk in gh_precomputed_by_pk
    )
    total_solved_without_code = max(0, total_unique_solved - total_solved_with_code)

    # Track per-algorithm analysis using ONLY accepted unique problems with genuine source code
    algo_buckets: Dict[str, Dict[str, Any]] = {}

    def ensure_bucket(topic_name: str):
        if topic_name not in algo_buckets:
            algo_buckets[topic_name] = {
                "algorithm": topic_name,
                "total_unique_solved": 0,
                "analysed_problems_count": 0,
                "missing_code_count": 0,
                "approach_counts": defaultdict(int),
                "approach_confirmed_counts": defaultdict(int),
                "approach_inferred_counts": defaultdict(int),
                "approach_examples": defaultdict(list),
                "multi_approach_problems": 0,
            }
        return algo_buckets[topic_name]

    for pk, entry in problems_map.items():
        if not entry["is_solved"]:
            continue
        topics = entry["canonical_topics"] or {"Unclassified"}
        for topic in topics:
            ensure_bucket(topic)["total_unique_solved"] += 1

        gh_row = gh_precomputed_by_pk.get(pk)
        if entry["accepted_with_code"] is not None:
            sub_obj, code_text = entry["accepted_with_code"]
            detected = detect_approaches_in_code(code_text, topic_context=topics)
            example_meta = {
                "submission_id": sub_obj.submission_id,
                "platform": sub_obj.platform,
                "problem_id": sub_obj.problem_id,
                "problem_title": sub_obj.problem_title,
                "problem_url": sub_obj.problem_url,
                "submission_url": sub_obj.submission_url or sub_obj.problem_url,
                "language": sub_obj.language,
            }
        elif gh_row is not None and (gh_row.detected_approaches or []):
            # Use precomputed GitHub sync analysis directly (zero fresh code re-analysis!)
            detected = gh_row.detected_approaches or []
            example_meta = {
                "submission_id": gh_row.linked_submission_id or gh_row.id,
                "platform": gh_row.platform,
                "problem_id": gh_row.problem_id,
                "problem_title": gh_row.problem_title,
                "problem_url": gh_row.problem_url,
                "submission_url": gh_row.problem_url,
                "language": gh_row.language,
            }
        else:
            for topic in topics:
                ensure_bucket(topic)["missing_code_count"] += 1
            continue

        if not detected:
            continue

        for topic in topics:
            bucket = ensure_bucket(topic)
            bucket["analysed_problems_count"] += 1
            if len(detected) > 1:
                bucket["multi_approach_problems"] += 1

            for det in detected:
                name = det["approach"]
                conf = det["confidence"]
                bucket["approach_counts"][name] += 1
                if conf == "confirmed":
                    bucket["approach_confirmed_counts"][name] += 1
                else:
                    bucket["approach_inferred_counts"][name] += 1

                if len(bucket["approach_examples"][name]) < 5:
                    bucket["approach_examples"][name].append(
                        {
                            **example_meta,
                            "confidence": conf,
                            "evidence": det["evidence"],
                        }
                    )

    algorithms_output: List[Dict[str, Any]] = []
    coding_habits: List[Dict[str, str]] = []
    improvement_suggestions: List[Dict[str, str]] = []
    insufficient_algorithms: List[str] = []

    for topic, b in algo_buckets.items():
        analysed = b["analysed_problems_count"]
        if analysed == 0:
            if topic != "Unclassified":
                insufficient_algorithms.append(topic)
            algorithms_output.append(
                {
                    "algorithm": topic,
                    "total_unique_solved": b["total_unique_solved"],
                    "analysed_problems_count": 0,
                    "missing_code_count": b["missing_code_count"],
                    "has_sufficient_evidence": False,
                    "confidence_level": "insufficient",
                    "most_used_approach": None,
                    "most_used_count": 0,
                    "most_used_percentage": 0.0,
                    "approaches": [],
                    "other_approaches": [],
                    "typical_pattern_steps": [],
                    "explanation": (
                        f"Insufficient source-code evidence for {topic}: "
                        f"{b['missing_code_count']} solved problem(s) lack attached source code."
                    ),
                    "example_submissions": [],
                    "suggestion": (
                        f"Attach or sync source code for your solved {topic} problems to unlock "
                        f"personalized approach pattern detection."
                    ),
                    "multi_approach_problems": 0,
                }
            )
            continue

        # Prefer primary paradigms over dimensional tags (e.g. 1D DP / 2D DP) on ties
        secondary_tags = {"1D DP", "2D DP", "Direct Implementation / Simulation"}
        ranked = sorted(
            b["approach_counts"].items(),
            key=lambda kv: (
                -kv[1],
                -b["approach_confirmed_counts"][kv[0]],
                1 if kv[0] in secondary_tags else 0,
                kv[0],
            ),
        )
        approaches_list = []
        for app_name, count in ranked:
            pct = round((count / analysed) * 100.0, 1)
            conf_cnt = b["approach_confirmed_counts"][app_name]
            inf_cnt = b["approach_inferred_counts"][app_name]
            approaches_list.append(
                {
                    "approach": app_name,
                    "count": count,
                    "percentage": pct,
                    "confirmed_count": conf_cnt,
                    "inferred_count": inf_cnt,
                    "confidence": "confirmed" if conf_cnt >= inf_cnt and conf_cnt > 0 else "inferred",
                    "examples": b["approach_examples"][app_name],
                }
            )

        top_name, top_count = ranked[0]
        top_pct = round((top_count / analysed) * 100.0, 1)
        top_confirmed = b["approach_confirmed_counts"][top_name]
        confidence_level = _build_algorithm_confidence(analysed, top_count, top_confirmed)
        other_approaches = [item["approach"] for item in approaches_list[1:]]
        meta_info = APPROACH_EXPLANATIONS.get(top_name, {})
        steps = meta_info.get("steps", [])

        # Avoid calling a single-problem sighting a "preferred" or "frequent" habit!
        if analysed >= 2 and top_count >= 2:
            explanation = (
                f"Detected '{top_name}' in {top_count} out of {analysed} analysed unique solved "
                f"{topic} problems ({top_pct}%)."
            )
            if topic != "Unclassified" and top_name != "Direct Implementation / Simulation":
                coding_habits.append(
                    {
                        "algorithm": topic,
                        "observation": f"You frequently use {top_name} for {topic} problems.",
                        "evidence": f"{top_count}/{analysed} analysed problems ({top_pct}%, {confidence_level} confidence).",
                    }
                )
        else:
            explanation = (
                f"'{top_name}' was observed in {top_count} out of {analysed} analysed unique solved "
                f"{topic} problem(s). More source-coded solves are needed to confirm a consistent habit."
            )

        alt_suggestion = meta_info.get("alternative") or (
            f"Consider practising {DEFAULT_NEXT_TECHNIQUES[topic]} to broaden your {topic} toolkit."
            if topic in DEFAULT_NEXT_TECHNIQUES
            else f"Sync more {topic} solutions to identify alternative techniques suited to your style."
        )
        if topic != "Unclassified":
            improvement_suggestions.append(
                {
                    "algorithm": topic,
                    "current_approach": top_name,
                    "suggestion": alt_suggestion,
                }
            )

        algorithms_output.append(
            {
                "algorithm": topic,
                "total_unique_solved": b["total_unique_solved"],
                "analysed_problems_count": analysed,
                "missing_code_count": b["missing_code_count"],
                "has_sufficient_evidence": confidence_level in {"high", "medium"},
                "confidence_level": confidence_level,
                "most_used_approach": top_name,
                "most_used_count": top_count,
                "most_used_percentage": top_pct,
                "approaches": approaches_list,
                "other_approaches": other_approaches,
                "typical_pattern_steps": steps,
                "explanation": explanation,
                "example_submissions": b["approach_examples"][top_name],
                "suggestion": alt_suggestion,
                "multi_approach_problems": b["multi_approach_problems"],
            }
        )

    algorithms_output.sort(
        key=lambda x: (
            1 if x["algorithm"] == "Unclassified" else 0,
            -x["analysed_problems_count"],
            -x["total_unique_solved"],
            x["algorithm"],
        )
    )

    # Extra comparative habit observation (e.g., BFS vs DFS in Graphs)
    graphs_entry = next((a for a in algorithms_output if a["algorithm"] == "Graphs"), None)
    if graphs_entry and graphs_entry["analysed_problems_count"] >= 2:
        g_counts = {ap["approach"]: ap["count"] for ap in graphs_entry["approaches"]}
        bfs_c = g_counts.get("BFS", 0)
        dfs_c = g_counts.get("DFS", 0)
        if bfs_c >= 2 and bfs_c > dfs_c:
            coding_habits.append(
                {
                    "algorithm": "Graphs",
                    "observation": "You prefer BFS over DFS in the graph problems you solved.",
                    "evidence": f"BFS: {bfs_c} problem(s) vs DFS: {dfs_c} problem(s).",
                }
            )
        elif dfs_c >= 2 and dfs_c > bfs_c:
            coding_habits.append(
                {
                    "algorithm": "Graphs",
                    "observation": "You prefer DFS over BFS in the graph problems you solved.",
                    "evidence": f"DFS: {dfs_c} problem(s) vs BFS: {bfs_c} problem(s).",
                }
            )
        if not any(k in g_counts for k in ("Dijkstra's Algorithm", "Minimum Spanning Tree", "Topological Sorting")):
            coding_habits.append(
                {
                    "algorithm": "Graphs",
                    "observation": "You have not yet demonstrated a clear pattern for advanced graph algorithms.",
                    "evidence": "No Dijkstra, MST, or Topological Sorting implementations detected in analysed source code.",
                }
            )

    result = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total_unique_solved": total_unique_solved,
        "total_solved_with_source_code": total_solved_with_code,
        "total_solved_without_source_code": total_solved_without_code,
        "has_source_code": total_solved_with_code > 0,
        "cache_version": get_approach_cache_version(user_id),
        "algorithms": algorithms_output,
        "coding_habits": coding_habits,
        "improvement_suggestions": improvement_suggestions,
        "insufficient_evidence_algorithms": insufficient_algorithms,
        "notice": (
            "Approaches are detected strictly from the authenticated user's submitted source code "
            "(preferring ACCEPTED solutions, deduplicated per platform & problem ID). "
            "Metadata-only submissions without source code are never guessed."
            if total_solved_with_code > 0
            else (
                "No submitted source code is attached to your accepted solutions yet. "
                "Upload source code, connect a GitHub repository, or use authenticated Codeforces API "
                "syncing to unlock personalized algorithm approach pattern detection."
            )
        ),
    }

    if use_cache:
        _APPROACH_CACHE[user_id] = (now, result)
    return result


def get_algorithm_approach_detail(
    user_id: str,
    algorithm: str,
    db: Session,
    refresh: bool = False,
) -> Optional[Dict[str, Any]]:
    summary = analyze_user_approaches(user_id=user_id, db=db, refresh=refresh)
    target = algorithm.strip().lower()
    for item in summary["algorithms"]:
        if item["algorithm"].strip().lower() == target:
            return item
    return None


def get_approach_examples(
    user_id: str,
    algorithm: str,
    approach: Optional[str],
    db: Session,
    refresh: bool = False,
) -> Optional[Dict[str, Any]]:
    detail = get_algorithm_approach_detail(user_id=user_id, algorithm=algorithm, db=db, refresh=refresh)
    if not detail:
        return None
    if not approach:
        return {
            "algorithm": detail["algorithm"],
            "approach": detail["most_used_approach"],
            "examples": detail["example_submissions"],
        }
    target_app = approach.strip().lower()
    for ap in detail["approaches"]:
        if ap["approach"].strip().lower() == target_app or target_app in ap["approach"].strip().lower():
            return {
                "algorithm": detail["algorithm"],
                "approach": ap["approach"],
                "examples": ap["examples"],
            }
    return {
        "algorithm": detail["algorithm"],
        "approach": approach,
        "examples": [],
    }
