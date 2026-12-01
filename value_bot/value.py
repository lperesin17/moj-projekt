"""Matematika value betov: poštena tržna verjetnost, EV, Kelly."""

from __future__ import annotations

from dataclasses import dataclass

from .odds_api import Event, OutcomeKey


@dataclass
class ValueBet:
    event: str
    commence_time: str
    market: str
    selection: str
    best_odds: float
    bookmaker: str
    model_prob: float
    market_prob: float | None
    edge: float           # EV na 1 enoto vložka: p * kvota - 1
    kelly_stake: float    # priporočen delež bankrolla
    note: str = ""
    warning: str = ""

    @property
    def fair_odds(self) -> float:
        return 1.0 / self.model_prob if self.model_prob > 0 else float("inf")


def expected_value(prob: float, odds: float) -> float:
    return prob * odds - 1.0


def kelly(prob: float, odds: float) -> float:
    """Polni Kelly delež; 0 če ni pozitivnega EV."""
    b = odds - 1.0
    if b <= 0:
        return 0.0
    return max(0.0, (prob * odds - 1.0) / b)


def fair_market_prob(event: Event, key: OutcomeKey) -> float | None:
    """Verjetnost brez marže (povprečje čez stavnice).

    Deluje za trge, kjer so vsi izidi skupine podani (1X2, Over/Under, Da/Ne ...).
    Pri enostranskih trgih (npr. 'strelec kadarkoli' samo z 'Yes') vrne None.
    """
    probs: list[float] = []
    for prices in event.books.get(key.group, {}).values():
        if key not in prices or len(prices) < 2:
            continue
        overround = sum(1.0 / p for p in prices.values())
        if overround < 1.0:  # ni popolna skupina izidov – ne moremo odstraniti marže
            continue
        probs.append((1.0 / prices[key]) / overround)
    return sum(probs) / len(probs) if probs else None


def find_value_bets(
    event: Event,
    probs: dict[OutcomeKey, tuple[float, str]],
    min_edge: float = 0.03,
    max_odds: float = 10.0,
    kelly_fraction: float = 0.25,
    max_stake: float = 0.05,
    divergence_warn: float = 0.15,
) -> tuple[list[ValueBet], list[ValueBet]]:
    """probs: OutcomeKey -> (verjetnost modela, opomba). Vrne (value_beti, vse_ocenjene_stave)."""
    all_bets: list[ValueBet] = []
    for key, (p, note) in probs.items():
        if not (0.0 < p < 1.0):
            continue
        prices = event.outcomes.get(key)
        if not prices:
            continue
        best = max(prices, key=lambda x: x.price)
        mprob = fair_market_prob(event, key)
        warning = ""
        if mprob is not None and abs(p - mprob) >= divergence_warn:
            warning = "velik odmik od trga – preveri analizo"
        all_bets.append(ValueBet(
            event=event.label, commence_time=event.commence_time, market=key.market, selection=key.label,
            best_odds=best.price, bookmaker=best.bookmaker, model_prob=p, market_prob=mprob,
            edge=expected_value(p, best.price),
            kelly_stake=min(max_stake, kelly(p, best.price) * kelly_fraction),
            note=note, warning=warning,
        ))
    value = [b for b in all_bets if b.edge >= min_edge and b.best_odds <= max_odds]
    value.sort(key=lambda b: b.edge, reverse=True)
    return value, all_bets
