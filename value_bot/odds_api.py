"""Pridobivanje kvot iz The Odds API (https://the-odds-api.com, v4)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import requests

BASE_URL = "https://api.the-odds-api.com/v4"


@dataclass
class Price:
    bookmaker: str
    price: float


@dataclass
class Event:
    id: str
    sport_key: str
    commence_time: str
    home_team: str
    away_team: str
    # markets[market_key][(outcome_name, point)] -> seznam kvot vseh stavnic
    markets: dict[str, dict[tuple[str, float | None], list[Price]]] = field(default_factory=dict)
    # za izračun poštene (de-vig) verjetnosti: market -> point -> bookmaker -> {outcome: price}
    books: dict[str, dict[float | None, dict[str, dict[str, float]]]] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.home_team} - {self.away_team}"


class OddsApiError(RuntimeError):
    pass


def fetch_odds(
    api_key: str,
    sport: str,
    regions: str = "eu",
    markets: str = "h2h,totals",
    timeout: float = 20.0,
) -> tuple[list[dict], dict[str, str]]:
    """Vrne surov JSON seznam tekem in info o porabi kvote (x-requests-remaining)."""
    resp = requests.get(
        f"{BASE_URL}/sports/{sport}/odds",
        params={
            "apiKey": api_key,
            "regions": regions,
            "markets": markets,
            "oddsFormat": "decimal",
            "dateFormat": "iso",
        },
        timeout=timeout,
    )
    if resp.status_code == 401:
        raise OddsApiError("Neveljaven ODDS_API_KEY (401).")
    if resp.status_code == 422:
        raise OddsApiError(f"Napačen parameter za šport '{sport}': {resp.text}")
    if resp.status_code == 429:
        raise OddsApiError("Presežena kvota zahtevkov na The Odds API (429).")
    resp.raise_for_status()
    usage = {
        "remaining": resp.headers.get("x-requests-remaining", "?"),
        "used": resp.headers.get("x-requests-used", "?"),
    }
    return resp.json(), usage


def load_odds_file(path: str | Path) -> list[dict]:
    """Naloži kvote iz lokalne JSON datoteke (isti format kot API) – za testiranje brez porabe kvote."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parse_events(raw: list[dict]) -> list[Event]:
    events: list[Event] = []
    for ev in raw:
        event = Event(
            id=ev["id"],
            sport_key=ev.get("sport_key", ""),
            commence_time=ev.get("commence_time", ""),
            home_team=ev["home_team"],
            away_team=ev["away_team"],
        )
        for bm in ev.get("bookmakers", []):
            bm_name = bm.get("title") or bm.get("key", "?")
            for mk in bm.get("markets", []):
                mkey = mk["key"]
                for oc in mk.get("outcomes", []):
                    point = oc.get("point")
                    price = float(oc["price"])
                    if price <= 1.0:
                        continue
                    event.markets.setdefault(mkey, {}).setdefault((oc["name"], point), []).append(
                        Price(bm_name, price)
                    )
                    group_point = abs(point) if (mkey == "totals" and point is not None) else None
                    event.books.setdefault(mkey, {}).setdefault(group_point, {}).setdefault(bm_name, {})[
                        oc["name"]
                    ] = price
        events.append(event)
    return events
