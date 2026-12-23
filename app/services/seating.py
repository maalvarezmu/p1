"""Seat tier assignment based on view quality.

Pure functions: given auditorium dimensions, score each seat by how good
its view is and split seats into price tiers.
"""

from dataclasses import dataclass

from app.models import SeatTier

# the vertical "sweet spot": best row sits ~65% of the way back
SWEET_SPOT = 0.7
# how much each axis contributes to the final score
VERTICAL_WEIGHT = 0.75
HORIZONTAL_WEIGHT = 0.25
# fraction of seats assigned to each tier
PREMIUM_FRACTION = 0.15
STANDARD_FRACTION = 0.35

@dataclass(frozen=True)
class SeatPosition:
    row_index: int      # 0-based, 0 = closest to the screen
    col_index: int      # 0-based, 0 = leftmost
    row_label: str      # "A", "B", ... (display)
    seat_number: int    # 1-based within the row (display)
    score: float        # view-quality score in [0, 1]
    tier: SeatTier


def _row_label(row_index: int) -> str:
    """Map 0 -> A, 1 -> B, ... 25 -> Z, 26 -> AA, 27 -> AB, ..."""
    label = ""
    n = row_index
    while True:
        label = chr(ord("A") + (n % 26)) + label
        n = n // 26 - 1
        if n < 0:
            break
    return label


def _vertical_score(row_index: int, rows: int) -> float:
    """1.0 at the sweet spot, decaying toward the front and the back."""
    if rows == 1:
        return 1.0
    # position of this row from 0 (front) to 1 (back)
    pos = row_index / (rows - 1)
    # distance to the sweet spot, normalized so the farthest end maps to ~1
    max_dist = max(SWEET_SPOT, 1 - SWEET_SPOT)
    dist = abs(pos - SWEET_SPOT) / max_dist
    return 1.0 - dist

def _horizontal_score(col_index: int, columns: int) -> float:
    """1.0 at the center column, decaying toward the edges."""
    if columns == 1:
        return 1.0
    center = (columns - 1) / 2
    dist = abs(col_index - center) / center
    return 1.0 - dist

def assign_seats(rows: int, columns: int) -> list[SeatPosition]:
    """Score every seat and split them into tiers by score ranking."""
    scored: list[SeatPosition] = []
    for r in range(rows):
        for c in range(columns):
            v = _vertical_score(r, rows)
            h = _horizontal_score(c, columns)
            score = VERTICAL_WEIGHT * v + HORIZONTAL_WEIGHT * h
            scored.append(
                SeatPosition(
                    row_index=r,
                    col_index=c,
                    row_label=_row_label(r),
                    seat_number=c + 1,
                    score=score,
                    tier=SeatTier.economy,  # placeholder, set below
                )
            )

    total = len(scored)
    premium_cut = round(total * PREMIUM_FRACTION)
    standard_cut = round(total * (PREMIUM_FRACTION + STANDARD_FRACTION))

    # rank seats by score
    order = sorted(
        range(total),
        key=lambda i: (-scored[i].score, scored[i].row_index, scored[i].col_index),
    )

    result = list(scored)
    for rank, idx in enumerate(order):
        if rank < premium_cut:
            tier = SeatTier.premium
        elif rank < standard_cut:
            tier = SeatTier.standard
        else:
            tier = SeatTier.economy

        sp = result[idx]
        result[idx] = SeatPosition(
            row_index=sp.row_index,
            col_index=sp.col_index,
            row_label=sp.row_label,
            seat_number=sp.seat_number,
            score=sp.score,
            tier=tier,
        )

    return result
