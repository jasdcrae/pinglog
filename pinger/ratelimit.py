"""Per-key rate-limit helpers.

The pinger runs strictly sequentially in one process, so we don't need locks
or token buckets — a plain dict mapping key -> last-fired-ts is enough.
Callers own the dict (held in `State`); these helpers just read it.
"""

from __future__ import annotations

from collections.abc import Mapping


def since_last(state_dict: Mapping[str, int], key: str, ts: int) -> int:
    """Seconds since `key` was last fired, or a very large number if never."""
    last = state_dict.get(key, 0)
    if last <= 0:
        # Treat "never fired" as infinitely far in the past so rate_ok lets it through.
        return ts
    return ts - last


def rate_ok(state_dict: Mapping[str, int], key: str, ts: int, min_gap_s: int) -> bool:
    """True iff `key` has not fired within the last `min_gap_s` seconds.

    Caller is responsible for writing `ts` back into `state_dict[key]` after
    actually firing — we never mutate.
    """
    return since_last(state_dict, key, ts) >= min_gap_s
