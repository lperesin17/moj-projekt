import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from value_bot.analyzer import Analyzer
from value_bot.matcher import match_event
from value_bot.odds_api import load_odds_file, parse_events
from value_bot.value import expected_value, fair_market_prob, find_value_bets, kelly

HERE = Path(__file__).parent


@pytest.fixture
def events():
    return parse_events(load_odds_file(HERE / "sample_odds.json"))


def test_ev_and_kelly():
    assert expected_value(0.5, 2.2) == pytest.approx(0.1)
    assert kelly(0.5, 2.2) == pytest.approx(0.1 / 1.2)
    assert kelly(0.3, 2.0) == 0.0


def test_fair_prob_sums_to_one(events):
    ev = events[0]
    total = sum(fair_market_prob(ev, "h2h", o, None) for o in ("Liverpool", "Arsenal", "Draw"))
    assert total == pytest.approx(1.0)
    assert fair_market_prob(ev, "totals", "Over", 2.5) + fair_market_prob(ev, "totals", "Under", 2.5) == pytest.approx(1.0)


def test_matcher(events):
    assert match_event("primer liverpool arsenal Liverpool - Arsenal", events).id == "ev1"
    assert match_event("Chelsea vs Everton analiza", events).id == "ev2"
    assert match_event("Real Madrid - Barcelona", events) is None


class FakeClient:
    """Posnema client.beta.messages.create brez klica API-ja."""
    def __init__(self, payload):
        self.payload = payload
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))
        self.last_kwargs = None

    def _create(self, **kwargs):
        self.last_kwargs = kwargs
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=json.dumps(self.payload))])


def test_pipeline_finds_value(events):
    payload = {"home_win": 0.52, "draw": 0.25, "away_win": 0.23,
               "totals": [{"line": 2.5, "over_prob": 0.62}],
               "confidence": "srednja", "key_factors": ["poškodbe Arsenala"], "summary": "test"}
    client = FakeClient(payload)
    a = Analyzer(client=client).assess(events[0], "Liverpool - Arsenal ...")
    value, all_bets = find_value_bets(events[0], a.selections, min_edge=0.03)
    picks = {b.selection: b for b in value}
    # Liverpool 0.52 * 2.20 = 1.144 -> +14.4 % ; Over 2.5 0.62 * 1.85 = 1.147
    assert picks["Liverpool"].best_odds == 2.20 and picks["Liverpool"].bookmaker == "Pinnacle"
    assert picks["Liverpool"].edge == pytest.approx(0.144)
    assert picks["Over 2.5"].best_odds == 1.85
    assert "Arsenal" not in picks and "Under 2.5" not in picks
    assert client.last_kwargs["model"] == "claude-opus-5-5"
    assert client.last_kwargs["output_config"]["format"]["type"] == "json_schema"
