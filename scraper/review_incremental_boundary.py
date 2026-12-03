"""Local observation continuity and strict committed-boundary preview."""
import re

HASH = re.compile(r"[0-9a-f]{64}")
MIN_OVERLAP = 30
RECOVERY_TAIL = 10
RECOVERY_WINDOW = MIN_OVERLAP + RECOVERY_TAIL
DAILY_MIN_OVERLAP = 20
DAILY_MIN_LINKED_TAIL = 5
MAX_WINDOW = 10000  # Same hard bound as the live Maps scan.


def valid_sequence(values):
    return (isinstance(values, list) and len(values) <= MAX_WINDOW
            and all(isinstance(v, str) and HASH.fullmatch(v) for v in values)
            and len(set(values)) == len(values))


def observed_frontier_prefix(head, observed):
    """New IDs through a fully reobserved local head; None means no overlap.

    A Maps review can move within the newest feed between sessions (observed
    while investigating run 141). Require ALL 30 prior IDs, not one anchor or a known-ID count.
    Inspect the entire prefix through the last prior ID, including interleaved
    new IDs. This is local observation continuity, never a committed DB boundary
    or evidence of newest sorting. Callers must independently verify sorting
    and resolve every returned ID before accepting/advancing the daily frontier.
    """
    if not valid_sequence(head) or len(head)!=MIN_OVERLAP or not valid_sequence(observed):
        return None
    prior=set(head)
    if not prior.issubset(observed):
        return None
    end=max(i for i,h in enumerate(observed) if h in prior)+1
    return [h for h in observed[:end] if h not in prior]


def observed_frontier_reached(head, observed):
    return observed_frontier_prefix(head, observed) is not None


def daily_overlap(head, observed, linked):
    """A stable Newest prefix can bridge absent prior IDs without a second frontier.

    Require broad overlap with the previous observation and current, persisted
    source links deep in that same window. The full observed prefix through
    the last match is eligible for candidate auditing, including interleaved IDs.
    """
    if not valid_sequence(head) or len(head) < MIN_OVERLAP or not valid_sequence(observed):
        return None
    head = head[:MIN_OVERLAP]
    prior = set(head)
    positions = [i for i, source in enumerate(observed) if source in prior]
    linked_tail = len(set(head[-RECOVERY_TAIL:]).intersection(observed, linked))
    if len(observed) < MIN_OVERLAP or len(positions) < DAILY_MIN_OVERLAP or linked_tail < DAILY_MIN_LINKED_TAIL:
        return None
    end = positions[-1] + 1
    return dict(end=end, matched=len(positions), linked_tail=linked_tail,
                candidates=[source for source in observed[:end] if source not in prior])


def observed_frontier_summary(head, observed, *, daily_boundary=None):
    """Aggregate overlap diagnostics only; no source IDs or review content."""
    if not valid_sequence(head) or len(head)!=MIN_OVERLAP or not valid_sequence(observed):
        return dict(status='INVALID_OR_MISSING_FRONTIER', matched=0, required=MIN_OVERLAP)
    positions={h:i for i,h in enumerate(observed)}
    matched=[h for h in head if h in positions]
    prefix=observed_frontier_prefix(head,observed)
    ordered=(prefix is not None and observed[positions[head[0]]:positions[head[0]]+MIN_OVERLAP]==head)
    if daily_boundary is not None:
        return dict(status='VERIFIED_RECENT_OVERLAP', matched=daily_boundary['matched'],
                    required=DAILY_MIN_OVERLAP, linked_tail=daily_boundary['linked_tail'],
                    required_linked_tail=DAILY_MIN_LINKED_TAIL, observed_through=daily_boundary['end'],
                    new_prefix=len(daily_boundary['candidates']))
    return dict(status='COMPLETE_ORDERED_OVERLAP' if ordered else
                'COMPLETE_REORDERED_OVERLAP' if prefix is not None else 'INCOMPLETE_OVERLAP',
                matched=len(matched),required=MIN_OVERLAP,
                observed_through=max((positions[h] for h in matched),default=-1)+1,
                new_prefix=len(prefix) if prefix is not None else None)


def preview_boundary(store_id, baseline, observed, known, *, newest_verified=False,
                     registry_verified=False, context_verified=False):
    """Require an exact ordered overlap with the previous committed head.

    Verification flags are caller assertions, not evidence acquired here.
    Known IDs must come from a verified same-store registry. No review
    content, source IDs or candidate payloads are returned in the report.
    """
    def result(status, **extra):
        return dict(status=status, stop_authorized=False, write_approved=False,
                    full_coverage_verified=False, database_writes=False, **extra)
    if not all(x is True for x in (newest_verified, registry_verified, context_verified)):
        return result("INCREMENTAL_EVIDENCE_UNVERIFIED")
    if (not isinstance(store_id, str) or not store_id or not isinstance(baseline, dict)
            or baseline.get("store_id") != store_id or baseline.get("committed") is not True
            or baseline.get("newest_verified") is not True):
        return result("INCREMENTAL_BASELINE_REQUIRED")
    prior = baseline.get("head")
    if not valid_sequence(prior) or len(prior) < MIN_OVERLAP:
        return result("INCREMENTAL_BASELINE_INVALID")
    if not valid_sequence(observed):
        return result("INCREMENTAL_OBSERVATION_INVALID")
    if (not isinstance(known, (set, frozenset)) or len(known) > 100000
            or any(not isinstance(v, str) or not HASH.fullmatch(v) for v in known)
            or not set(prior).issubset(known)):
        return result("INCREMENTAL_REGISTRY_INVALID")
    if prior[0] not in observed:
        return result("INCREMENTAL_ANCHOR_NOT_OBSERVED", observed=len(observed))
    index = observed.index(prior[0])
    prefix, tail = observed[:index], observed[index:]
    # A previous partial run can already have committed part of the prefix.
    # Its receipt does not replace the last complete boundary.
    if set(prefix).intersection(prior):
        return result("INCREMENTAL_ORDER_CONFLICT")
    common = min(len(tail), len(prior))
    if tail[:common] != prior[:common] or any(h not in known for h in tail):
        return result("INCREMENTAL_ORDER_CONFLICT")
    if common < MIN_OVERLAP:
        return result("INCREMENTAL_OVERLAP_INSUFFICIENT", overlap=common)
    return result("INCREMENTAL_BOUNDARY_CANDIDATE", observed=len(observed),
                  unlinked_prefix=len(prefix), ordered_overlap=common,
                  historical_coverage_verified=False)


def self_test():
    prior = [f"{i:064x}" for i in range(1, 41)]
    fresh = [f"{i:064x}" for i in range(101, 104)]
    baseline = dict(store_id="S", head=prior, committed=True, newest_verified=True)
    flags = dict(newest_verified=True, registry_verified=True, context_verified=True)
    known = set(prior)
    def check(obs, base=baseline, registry=known, **overrides):
        report = preview_boundary("S", base, obs, registry, **dict(flags, **overrides))
        assert not report["stop_authorized"] and not report["write_approved"]
        return report
    p = check(fresh + prior[:30])
    assert p["status"] == "INCREMENTAL_BOUNDARY_CANDIDATE" and p["unlinked_prefix"] == 3
    assert check(prior[:30])["unlinked_prefix"] == 0
    assert check(fresh + prior[:29])["status"] == "INCREMENTAL_OVERLAP_INSUFFICIENT"
    assert check(fresh)["status"] == "INCREMENTAL_ANCHOR_NOT_OBSERVED"
    assert check(fresh + prior[:10] + [fresh[0]])["status"] == "INCREMENTAL_OBSERVATION_INVALID"
    assert check(fresh + prior[:10] + prior[11:31])["status"] == "INCREMENTAL_ORDER_CONFLICT"
    assert check([prior[-1]] + prior[:30])["status"] == "INCREMENTAL_ORDER_CONFLICT"
    assert check(fresh + prior + ["f"*64])["status"] == "INCREMENTAL_ORDER_CONFLICT"
    assert check(prior[:30], dict(baseline, store_id="T"))["status"] == "INCREMENTAL_BASELINE_REQUIRED"
    assert check(prior[:30], dict(baseline, committed=False))["status"] == "INCREMENTAL_BASELINE_REQUIRED"
    assert check(prior[:30], dict(baseline, head=prior[:20]))["status"] == "INCREMENTAL_BASELINE_INVALID"
    assert check(prior[:30], registry=set(prior[:-1]))["status"] == "INCREMENTAL_REGISTRY_INVALID"
    for flag in flags:
        assert check(prior[:30], **{flag:False})["status"] == "INCREMENTAL_EVIDENCE_UNVERIFIED"
    print("INCREMENTAL_BOUNDARY_SELF_TEST_PASS")


if __name__ == "__main__":
    self_test()
