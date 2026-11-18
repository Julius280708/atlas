"""FSRS-5 (Free Spaced Repetition Scheduler) — day-granularity implementation.

Reference: open-spaced-repetition/fsrs4anki wiki, "The Algorithm" (FSRS-5).
ATLAS schedules concepts, not flashcards, so intervals are whole days
(minimum one day). Default parameters are the published FSRS-5 defaults.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

W = [0.40255, 1.18385, 3.173, 15.69105, 7.1949, 0.5345, 1.4604, 0.0046, 1.54575, 0.1192,
     1.01925, 1.9395, 0.11, 0.29605, 2.2698, 0.2315, 2.9898, 0.51655, 0.6621]
DECAY = -0.5
FACTOR = 0.9 ** (1 / DECAY) - 1  # = 19/81, so that R(t=S) = 0.9

AGAIN, HARD, GOOD, EASY = 1, 2, 3, 4


@dataclass
class CardState:
    stability: float | None = None
    difficulty: float | None = None
    state: str = "new"          # new | review | relearning
    reps: int = 0
    lapses: int = 0


def retrievability(elapsed_days: float, stability: float) -> float:
    return (1 + FACTOR * elapsed_days / stability) ** DECAY


def interval(stability: float, desired_retention: float = 0.9, maximum: int = 365) -> int:
    ivl = stability / FACTOR * (desired_retention ** (1 / DECAY) - 1)
    return int(max(1, min(maximum, round(ivl))))


def _clamp_d(d: float) -> float:
    return min(10.0, max(1.0, d))


def init_difficulty(g: int) -> float:
    return _clamp_d(W[4] - math.exp(W[5] * (g - 1)) + 1)


def init_stability(g: int) -> float:
    return max(0.1, W[g - 1])


def next_difficulty(d: float, g: int) -> float:
    delta = -W[6] * (g - 3)
    d_prime = d + delta * (10 - d) / 9           # linear damping
    return _clamp_d(W[7] * init_difficulty(EASY) + (1 - W[7]) * d_prime)  # mean reversion


def recall_stability(d: float, s: float, r: float, g: int) -> float:
    hard_penalty = W[15] if g == HARD else 1.0
    easy_bonus = W[16] if g == EASY else 1.0
    return s * (1 + math.exp(W[8]) * (11 - d) * s ** (-W[9]) * (math.exp(W[10] * (1 - r)) - 1) * hard_penalty * easy_bonus)


def forget_stability(d: float, s: float, r: float) -> float:
    sf = W[11] * d ** (-W[12]) * ((s + 1) ** W[13] - 1) * math.exp(W[14] * (1 - r))
    return min(sf, s)


def review(card: CardState, rating: int, elapsed_days: float, desired_retention: float = 0.9) -> tuple[CardState, int]:
    """Apply a rating; returns (new state, interval in days)."""
    if rating not in (AGAIN, HARD, GOOD, EASY):
        raise ValueError("rating must be 1..4")
    if card.state == "new" or card.stability is None or card.difficulty is None:
        s = init_stability(rating)
        d = init_difficulty(rating)
        new = CardState(stability=s, difficulty=d, state="relearning" if rating == AGAIN else "review",
                        reps=1, lapses=1 if rating == AGAIN else 0)
        return new, 1 if rating == AGAIN else interval(s, desired_retention)
    r = retrievability(max(0.0, elapsed_days), card.stability)
    d = next_difficulty(card.difficulty, rating)
    if rating == AGAIN:
        s = forget_stability(card.difficulty, card.stability, r)
        return CardState(stability=max(0.1, s), difficulty=d, state="relearning", reps=card.reps + 1, lapses=card.lapses + 1), 1
    if elapsed_days < 1:
        # same-day review (short-term stability, FSRS-5)
        s = card.stability * math.exp(W[17] * (rating - 3 + W[18]))
    else:
        s = recall_stability(card.difficulty, card.stability, r, rating)
    return CardState(stability=s, difficulty=d, state="review", reps=card.reps + 1, lapses=card.lapses), interval(s, desired_retention)


def rating_from_score(score: float, confidence: int | None = None) -> int:
    """Map an assessed answer (0..1) to an FSRS rating. Low confidence on a correct
    answer is treated as 'hard' (the recall was effortful)."""
    if score < 0.45:
        return AGAIN
    if score < 0.7:
        return HARD
    if score < 0.9:
        return HARD if confidence is not None and confidence <= 2 else GOOD
    return GOOD if confidence is not None and confidence <= 2 else EASY
