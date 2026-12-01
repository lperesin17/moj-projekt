import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from value_bot import odds_api
from value_bot.analyzer import Analyzer, build_catalog
from value_bot.matcher import match_event
from value_bot.odds_api import OddsClient, OutcomeKey, load_odds_file
from value_bot.value import expected_value, fair_market_prob, find_value_bets, kelly

HERE = Path(__file__).parent


@pytest.fixture
def events():
    return load_odds_file(HERE / "sample_odds.json")


def test_ev_and_kelly():
    assert expected_value(0.5, 2.2) == pytest.approx(0.1)
    assert kelly(0.5, 2.2) == pytest.approx(0.1 / 1.2)
    assert kelly(0.3, 2.0) == 0.0


def test_all_markets_parsed(events):
    ev = events[0]
    assert set(ev.markets) == {"h2h", "totals", "btts", "alternate_totals_corners",
                               "player_shots_on_target", "player_goal_scorer_anytime"}
    assert OutcomeKey("player_shots_on_target", "Over", "Mohamed Salah", 1.5).label == "Mohamed Salah Over 1.5"


def test_fair_prob(events):
    ev = events[0]
    h2h = sum(fair_market_prob(ev, OutcomeKey("h2h", o, None, None)) for o in ("Liverpool", "Arsenal", "Draw"))
    assert h2h == pytest.approx(1.0)
    sot = [fair_market_prob(ev, OutcomeKey("player_shots_on_target", n, "Mohamed Salah", 1.5)) for n in ("Over", "Under")]
    assert sum(sot) == pytest.approx(1.0)
    # enostranski trg (samo 'Yes') -> marže ni mogoče odstraniti
    assert fair_market_prob(ev, OutcomeKey("player_goal_scorer_anytime", "Yes", "Mohamed Salah", None)) is None


def test_matcher(events):
    assert match_event("primer liverpool arsenal Liverpool - Arsenal", events).id == "ev1"
    assert match_event("Chelsea vs Everton analiza", events).id == "ev2"
    assert match_event("Real Madrid - Barcelona", events) is None


class FakeStream:
    def __init__(self, text):
        self.text = text

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=self.text)])


class FakeClient:
    """Posnema client.beta.messages.stream brez klica API-ja; vrne oceno glede na label stave."""
    def __init__(self, probs_by_label):
        self.probs_by_label = probs_by_label
        self.kwargs = None
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.kwargs = kwargs
        content = kwargs["messages"][0]["content"]
        estimates = []
        for line in content.splitlines():
            parts = [p.strip() for p in line.split("|")]
            if len(parts) == 4 and parts[0].startswith("s") and parts[1] in self.probs_by_label:
                estimates.append({"id": parts[0], "prob": self.probs_by_label[parts[1]], "note": "test"})
        return FakeStream(json.dumps({"estimates": estimates, "confidence": "srednja",
                                      "key_factors": [], "summary": "test"}))


def test_pipeline_all_markets(events):
    client = FakeClient({
        "Liverpool": 0.52, "Draw": 0.25, "Arsenal": 0.23,
        "Over 10.5": 0.60, "Under 10.5": 0.40,
        "Mohamed Salah Over 1.5": 0.55, "Mohamed Salah Under 1.5": 0.45,
        "Mohamed Salah Yes": 0.47, "Bukayo Saka Yes": 0.25,
    })
    ev = events[0]
    ids, catalog = build_catalog(ev)
    assert len(ids) == len(ev.outcomes) == 13
    a = Analyzer(client=client).assess(ev, "Liverpool - Arsenal ...")
    value, _ = find_value_bets(ev, a.probs, min_edge=0.03)
    picks = {(b.market, b.selection): b for b in value}
    assert picks[("h2h", "Liverpool")].edge == pytest.approx(0.144)
    assert picks[("alternate_totals_corners", "Over 10.5")].edge == pytest.approx(0.14)
    assert picks[("player_goal_scorer_anytime", "Mohamed Salah Yes")].edge == pytest.approx(0.128)
    assert ("player_shots_on_target", "Mohamed Salah Over 1.5") not in picks  # 0.55*1.70 = 0.935
    assert ("player_goal_scorer_anytime", "Bukayo Saka Yes") not in picks     # 0.25*3.40 = 0.85
    assert client.kwargs["model"] == "claude-opus-5-5"
    assert client.kwargs["output_config"]["format"]["type"] == "json_schema"


def test_odds_client_fetches_all_markets(monkeypatch):
    calls = []

    def fake_get(url, params, timeout):
        calls.append((url, dict(params)))
        if url.endswith("/markets"):
            body = {"bookmakers": [{"key": "bet365", "markets": [{"key": f"m{i}"} for i in range(13)]}]}
        else:
            body = {"id": "ev1", "home_team": "A", "away_team": "B",
                    "bookmakers": [{"key": "bet365", "title": "Bet365", "markets": []}]}
        return SimpleNamespace(status_code=200, headers={"x-requests-remaining": "99"},
                               json=lambda: body, raise_for_status=lambda: None, text="")

    monkeypatch.setattr(odds_api.requests, "get", fake_get)
    c = OddsClient("KEY", bookmakers="bet365")
    markets = c.available_markets("soccer_epl", "ev1")
    assert len(markets) == 13
    c.event_odds("soccer_epl", "ev1", markets, chunk=10)
    odds_calls = [p for u, p in calls if u.endswith("/odds")]
    assert len(odds_calls) == 2  # 13 trgov v dveh kosih
    assert all(p["bookmakers"] == "bet365" and "regions" not in p for p in odds_calls)
    assert c.remaining == "99"


def test_matchday_export_split_and_day_filter(tmp_path):
    from datetime import date
    from value_bot.main import on_day, parse_day, read_analyses, header_of
    (tmp_path / "analize_2026-12-06.md").write_text(
        "=== TEKMA ===\nLiverpool - Arsenal\n## Model\n- [Koti] Koti skupaj over 9.5: 61.0%\n\n"
        "=== TEKMA ===\nChelsea - Everton\n## Model\n- [1X2] Zmaga Chelsea: 66.0%\n", encoding="utf-8")
    (tmp_path / "rocna.txt").write_text("Liverpool - Arsenal\nmoja analiza", encoding="utf-8")
    items = read_analyses(tmp_path)
    assert len(items) == 3
    evs = load_odds_file(HERE / "sample_odds.json")
    matched = [match_event(header_of(p, t), evs).id for p, t in items]
    assert matched == ["ev1", "ev2", "ev1"]
    assert parse_day("") is None and parse_day("2026-12-06") == date(2026, 12, 6)
    assert on_day(evs[0], date(2026, 12, 6)) and not on_day(evs[0], date(2026, 12, 7))
