"""Matematika value betov: poštena tržna verjetnost, EV, Kelly."""

from __future__ import annotations

from dataclasses import dataclass

from .odds_api import Event


@dataclass
class Selection:
    market: str          # "h2h" ali "totals"
    outcome: str         # ime ekipe / "Draw" / "Over" / "Under"
    point: float | None  # linija za totals (npr. 2.5)
    model_prob: float    # verjetnost iz analize (Claude)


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


def fair_market_prob(event: Event, market: str, outcome: str, point: float | None) -> float | None:
    """Povprečna verjetnost brez marže (normalizirane implicitne verjetnosti) čez vse stavnice."""
    group_point = abs(point) if (market == "totals" and point is not None) else None
    per_book = event.books.get(market, {}).get(group_point, {})
    probs: list[float] = []
    for prices in per_book.values():
        if outcome not in prices or len(prices) < 2:
            continue
        overround = sum(1.0 / p for p in prices.values())
        probs.append((1.0 / prices[outcome]) / overround)
    return sum(probs) / len(probs) if probs else None


def find_value_bets(
    event: Event,
    selections: list[Selection],
    min_edge: float = 0.03,
    max_odds: float = 10.0,
    kelly_fraction: float = 0.25,
    max_stake: float = 0.05,
    divergence_warn: float = 0.15,
) -> tuple[list[ValueBet], list[ValueBet]]:
    """Vrne (value_beti, vse_ocenjene_stave) za eno tekmo."""
    all_bets: list[ValueBet] = []
    for sel in selections:
        if not (0.0 < sel.model_prob < 1.0):
            continue
        prices = event.markets.get(sel.market, {}).get((sel.outcome, sel.point))
        if not prices:
            continue
        best = max(prices, key=lambda p: p.price)
        mprob = fair_market_prob(event, sel.market, sel.outcome, sel.point)
        edge = expected_value(sel.model_prob, best.price)
        stake = min(max_stake, kelly(sel.model_prob, best.price) * kelly_fraction)
        warning = ""
        if mprob is not None and abs(sel.model_prob - mprob) >= divergence_warn:
            warning = "velik odmik od trga – preveri analizo"
        label = sel.outcome if sel.point is None else f"{sel.outcome} {sel.point:g}"
        all_bets.append(
            ValueBet(
                event=event.label,
                commence_time=event.commence_time,
                market=sel.market,
                selection=label,
                best_odds=best.price,
                bookmaker=best.bookmaker,
                model_prob=sel.model_prob,
                market_prob=mprob,
                edge=edge,
                kelly_stake=stake,
                warning=warning,
            )
        )
    value = [b for b in all_bets if b.edge >= min_edge and b.best_odds <= max_odds]
    value.sort(key=lambda b: b.edge, reverse=True)
    return value, all_bets
