"""Poveže datoteko z analizo s tekmo iz kvot (po imenih ekip)."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from .odds_api import Event

_STOPWORDS = {"fc", "cf", "afc", "sc", "ac", "fk", "nk", "sk", "club", "the", "de", "united", "city"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _team_score(team: str, words: list[str]) -> float:
    """Kako dobro se ime ekipe pojavi v besedilu (0-1)."""
    tokens = [t for t in normalize(team).split() if t not in _STOPWORDS] or normalize(team).split()
    if not tokens:
        return 0.0
    scores = []
    for tok in tokens:
        best = max((SequenceMatcher(None, tok, w).ratio() for w in words), default=0.0)
        scores.append(best)
    # dovolj je, da se ujema najbolj značilen del imena (npr. "Liverpool", "Inter")
    return max(scores)


def match_event(header_text: str, events: list[Event], threshold: float = 0.8) -> Event | None:
    """Poišče tekmo, katere obe ekipi se pojavita v glavi analize (ime datoteke + začetek besedila)."""
    words = normalize(header_text).split()
    best_event, best_score = None, 0.0
    for ev in events:
        score = min(_team_score(ev.home_team, words), _team_score(ev.away_team, words))
        if score > best_score:
            best_event, best_score = ev, score
    return best_event if best_score >= threshold else None
