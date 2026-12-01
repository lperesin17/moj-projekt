"""Pridobivanje kvot iz The Odds API (https://the-odds-api.com, v4).

Za vsako tekmo bot najprej vpraša, katere trge ima izbrana stavnica (npr. bet365),
nato pa prenese kvote za VSE te trge (1X2, goli, koti, kartoni, strelci, streli,
streli v okvir, polčasi, hendikepi ...). Vsak izid je shranjen splošno:
(trg, izid, opis/igralec, linija), tako da bot podpira tudi trge, ki jih ne pozna vnaprej.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import requests

BASE_URL = "https://api.the-odds-api.com/v4"

# Rezervni seznam, če iskanje trgov ne vrne ničesar (vsaj osnovni trgi).
DEFAULT_MARKETS = ["h2h", "totals", "spreads"]


class OddsApiError(RuntimeError):
    pass


@dataclass(frozen=True)
class OutcomeKey:
    market: str               # npr. "h2h", "alternate_totals_corners", "player_shots_on_target"
    name: str                 # npr. "Liverpool", "Draw", "Over", "Yes"
    description: str | None   # npr. ime igralca pri igralskih stavah
    point: float | None       # linija, npr. 2.5

    @property
    def label(self) -> str:
        parts = [self.description] if self.description else []
        parts.append(self.name)
        if self.point is not None:
            parts.append(f"{self.point:g}")
        return " ".join(parts)

    @property
    def group(self) -> tuple:
        """Izidi iste skupine se med seboj izključujejo (za izračun marže)."""
        p = abs(self.point) if self.point is not None else None
        return (self.market, self.description, p)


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
    outcomes: dict[OutcomeKey, list[Price]] = field(default_factory=dict)
    # skupina -> stavnica -> {OutcomeKey: kvota}
    books: dict[tuple, dict[str, dict[OutcomeKey, float]]] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.home_team} - {self.away_team}"

    @property
    def markets(self) -> list[str]:
        return sorted({k.market for k in self.outcomes})

    def add_bookmakers(self, bookmakers: list[dict]) -> None:
        for bm in bookmakers:
            bm_name = bm.get("title") or bm.get("key", "?")
            for mk in bm.get("markets", []):
                for oc in mk.get("outcomes", []):
                    price = float(oc.get("price", 0))
                    if price <= 1.0:
                        continue
                    point = oc.get("point")
                    key = OutcomeKey(mk["key"], str(oc["name"]), oc.get("description"),
                                     float(point) if point is not None else None)
                    self.outcomes.setdefault(key, []).append(Price(bm_name, price))
                    self.books.setdefault(key.group, {}).setdefault(bm_name, {})[key] = price


class OddsClient:
    def __init__(self, api_key: str, regions: str = "eu", bookmakers: str = "", timeout: float = 30.0):
        self.api_key = api_key
        self.regions = regions
        self.bookmakers = bookmakers
        self.timeout = timeout
        self.remaining = "?"

    def _get(self, path: str, **params) -> object:
        params["apiKey"] = self.api_key
        if self.bookmakers:
            params["bookmakers"] = self.bookmakers  # ima prednost pred regions
        else:
            params["regions"] = self.regions
        resp = requests.get(f"{BASE_URL}{path}", params=params, timeout=self.timeout)
        self.remaining = resp.headers.get("x-requests-remaining", self.remaining)
        if resp.status_code == 401:
            raise OddsApiError("Neveljaven ODDS_API_KEY (401).")
        if resp.status_code == 422:
            raise OddsApiError(f"Napačen parameter ({path}): {resp.text}")
        if resp.status_code == 429:
            raise OddsApiError("Presežena kvota zahtevkov na The Odds API (429).")
        resp.raise_for_status()
        return resp.json()

    def list_events(self, sport: str) -> list[dict]:
        """Seznam prihajajočih tekem (brez kvot)."""
        resp = requests.get(f"{BASE_URL}/sports/{sport}/events",
                            params={"apiKey": self.api_key, "dateFormat": "iso"}, timeout=self.timeout)
        if resp.status_code == 401:
            raise OddsApiError("Neveljaven ODDS_API_KEY (401).")
        if resp.status_code == 422:
            raise OddsApiError(f"Neznan šport '{sport}': {resp.text}")
        resp.raise_for_status()
        return resp.json()

    def available_markets(self, sport: str, event_id: str) -> list[str]:
        """Ključi trgov, ki jih izbrane stavnice trenutno ponujajo za to tekmo."""
        data = self._get(f"/sports/{sport}/events/{event_id}/markets")
        keys = {m["key"] for bm in data.get("bookmakers", []) for m in bm.get("markets", [])}
        return sorted(keys)

    def event_odds(self, sport: str, event_id: str, markets: list[str], chunk: int = 10) -> dict:
        """Kvote za vse podane trge (v kosih, da URL ni predolg)."""
        merged: dict | None = None
        for i in range(0, len(markets), chunk):
            part = markets[i:i + chunk]
            try:
                data = self._get(f"/sports/{sport}/events/{event_id}/odds", markets=",".join(part),
                                 oddsFormat="decimal", dateFormat="iso")
            except OddsApiError as e:
                print(f"    [!] trgi {','.join(part)}: {e}")
                continue
            if merged is None:
                merged = data
            else:
                merged.setdefault("bookmakers", []).extend(data.get("bookmakers", []))
        if merged is None:
            raise OddsApiError(f"Za tekmo {event_id} ni bilo mogoče prenesti kvot.")
        return merged


def event_from_json(ev: dict) -> Event:
    event = Event(id=ev["id"], sport_key=ev.get("sport_key", ""), commence_time=ev.get("commence_time", ""),
                  home_team=ev["home_team"], away_team=ev["away_team"])
    event.add_bookmakers(ev.get("bookmakers", []))
    return event


def load_odds_file(path: str | Path) -> list[Event]:
    """Naloži kvote iz lokalne JSON datoteke (seznam tekem v obliki API-ja) – za testiranje brez porabe kvote."""
    return [event_from_json(ev) for ev in json.loads(Path(path).read_text(encoding="utf-8"))]
