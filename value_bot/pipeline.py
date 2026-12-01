"""Celoten postopek za eno tekmo: spletna analiza -> model -> kvote -> ocena Clauda -> value beti."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

from .analyzer import Analyzer
from .odds_api import DEFAULT_MARKETS, Event, OddsApiError, OddsClient, event_from_json
from .research import Researcher, research_text
from .stats_model import compute, model_text
from .value import find_value_bets

TZ = ZoneInfo("Europe/Ljubljana")
LEAGUES = {
    "soccer_epl": "Premier League",
    "soccer_spain_la_liga": "La Liga",
    "soccer_italy_serie_a": "Serie A",
    "soccer_germany_bundesliga": "Bundesliga",
    "soccer_france_ligue_one": "Ligue 1",
}
MARKET_NAMES = {
    "h2h": "1X2", "h2h_3_way": "1X2", "draw_no_bet": "Brez remija", "double_chance": "Dvojna možnost",
    "totals": "Goli skupaj", "alternate_totals": "Goli skupaj", "spreads": "Hendikep",
    "alternate_spreads": "Hendikep", "team_totals": "Goli ekipe", "alternate_team_totals": "Goli ekipe",
    "btts": "Oba dasta gol", "h2h_h1": "1X2 1. polčas", "totals_h1": "Goli 1. polčas", "spreads_h1": "Hendikep 1. polčas",
    "alternate_totals_corners": "Koti", "alternate_totals_cards": "Kartoni",
    "player_goal_scorer_anytime": "Strelec kadarkoli", "player_first_goal_scorer": "Prvi strelec",
    "player_last_goal_scorer": "Zadnji strelec", "player_shots": "Streli igralca",
    "player_shots_on_target": "Streli v okvir igralca", "player_assists": "Asistence igralca",
    "player_to_receive_card": "Igralec dobi karton", "player_to_receive_red_card": "Igralec dobi rdeč karton",
}


def market_name(key: str) -> str:
    return MARKET_NAMES.get(key, key)


def local_time(iso: str) -> datetime | None:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ)
    except (ValueError, AttributeError):
        return None


@dataclass
class Fixture:
    id: str
    sport_key: str
    league: str
    home: str
    away: str
    commence_time: str
    kickoff: str  # lokalni čas, npr. "02.12. 21:00"


def list_fixtures(odds: OddsClient, day, leagues: list[str]) -> tuple[list[Fixture], list[str]]:
    fixtures, errors = [], []
    for sport in leagues:
        try:
            raw = odds.list_events(sport)
        except Exception as e:  # noqa: BLE001 – napako pokažemo v aplikaciji
            errors.append(f"{LEAGUES.get(sport, sport)}: {e}")
            continue
        for ev in raw:
            t = local_time(ev.get("commence_time", ""))
            if t is None or (day is not None and t.date() != day):
                continue
            fixtures.append(Fixture(ev["id"], sport, LEAGUES.get(sport, sport), ev["home_team"], ev["away_team"],
                                    ev["commence_time"], t.strftime("%d.%m. %H:%M")))
    fixtures.sort(key=lambda f: f.commence_time)
    return fixtures, errors


@dataclass
class MatchResult:
    fixture: dict
    status: str = "ok"
    error: str = ""
    n_markets: int = 0
    n_outcomes: int = 0
    markets: list[str] = field(default_factory=list)
    confidence: str = ""
    summary: str = ""
    key_factors: list[str] = field(default_factory=list)
    model: dict = field(default_factory=dict)
    value_bets: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def analyze_fixture(
    fx: Fixture,
    odds: OddsClient,
    researcher: Researcher,
    analyzer: Analyzer,
    min_edge: float = 0.03,
    max_odds: float = 15.0,
    kelly_fraction: float = 0.25,
    markets: str = "all",
    log: Callable[[str], None] = lambda _m: None,
) -> MatchResult:
    res = MatchResult(fixture=asdict(fx))

    # 1) kvote najprej: če stavnica nima tekme, ne trošimo iskanja
    log("prenašam seznam trgov stavnice")
    if markets.strip().lower() == "all":
        try:
            keys = odds.available_markets(fx.sport_key, fx.id) or DEFAULT_MARKETS
        except OddsApiError as e:
            log(f"seznam trgov ni na voljo ({e}), uporabim osnovne")
            keys = DEFAULT_MARKETS
    else:
        keys = [m.strip() for m in markets.split(",") if m.strip()]
    log(f"prenašam kvote za {len(keys)} trgov")
    event: Event = event_from_json(odds.event_odds(fx.sport_key, fx.id, keys))
    if not event.outcomes:
        res.status, res.error = "brez_kvot", "Stavnica za to tekmo nima kvot."
        return res
    res.n_markets, res.n_outcomes = len(event.markets), len(event.outcomes)
    res.markets = [market_name(m) + f" ({m})" for m in event.markets]

    # 2) spletna analiza
    log("Claude zbira podatke na spletu")
    r = researcher.run(fx.home, fx.away, fx.league, fx.kickoff, log=log)
    res.sources, res.missing = r.sources, r.missing

    # 3) model
    d = r.data
    h, a = dict(d.get("h") or {}), dict(d.get("a") or {})
    h.setdefault("name", fx.home); a.setdefault("name", fx.away)
    model = compute(h, a, d.get("lg") or {}, d.get("players") or [])
    res.model = {"lh": model.lh, "la": model.la, "c": model.c, "best": model.best, "btts": model.btts,
                 "over25": model.over25, "vols": model.vols}

    # 4) Claude poveže model in analizo s kvotami
    log("Claude primerja model s kvotami")
    analysis = "\n\n".join([
        f"{fx.home} - {fx.away}",
        f"Tekmovanje: {fx.league} | Začetek: {fx.kickoff}",
        "Vir: aplikacija Value Bot (podatki s spleta, model Dixon-Coles + Elo, negativna binomska za volumne, model igralcev).",
        model_text(model),
        research_text(r),
    ])
    a_res = analyzer.assess(event, analysis)
    res.confidence, res.summary, res.key_factors = a_res.confidence, a_res.summary, a_res.key_factors
    value, _ = find_value_bets(event, a_res.probs, min_edge=min_edge, max_odds=max_odds, kelly_fraction=kelly_fraction)
    res.value_bets = [
        {"market": market_name(b.market), "selection": b.selection, "odds": b.best_odds, "bookmaker": b.bookmaker,
         "model_prob": b.model_prob, "market_prob": b.market_prob, "fair_odds": b.fair_odds, "edge": b.edge,
         "stake": b.kelly_stake, "note": b.note, "warning": b.warning}
        for b in value
    ]
    log(f"končano: {len(value)} value betov")
    return res
