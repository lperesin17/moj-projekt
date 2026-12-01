import json
import urllib.error
import urllib.request

import pytest

from app.server import Store, results_csv, start_server
from value_bot.research import extract_json
from value_bot.stats_model import compute


def test_model_is_consistent():
    r = compute({"name": "A", "xg_s": 2.0, "xga_s": 0.9, "elo": 1800}, {"name": "B", "xg_s": 1.0, "xga_s": 1.6, "elo": 1600},
                {}, [{"team": "h", "name": "Napadalec", "s90": 3.0, "sotp": 40, "goal90": 0.5}])
    assert sum(r.c) == pytest.approx(1.0)
    assert r.c[0] > r.c[2]  # boljša domača ekipa je favorit
    p = {m.name: m.p for m in r.markets}
    assert p["Over 2.5 golov"] + p["Under 2.5 golov"] == pytest.approx(1.0)
    assert p["Over 1.5 golov"] > p["Over 2.5 golov"] > p["Over 3.5 golov"]
    assert p["Napadalec 1+ strel"] > p["Napadalec 2+ strela"] > p["Napadalec 3+ strele"]
    assert any(m.cat == "Koti" for m in r.markets) and any(m.cat == "Kartoni" for m in r.markets)


def test_model_survives_bad_input():
    r = compute({"xg_s": "n/a", "elo": None}, {}, {"weather": "toča"}, [{"team": "x"}, "bad"])
    assert 0 < r.lh < 5 and sum(r.c) == pytest.approx(1.0)


def test_extract_json_takes_last_block():
    t = 'nekaj\n```json\n{"a":1}\n```\nše\n```json\n{"h":{"name":"X"}}\n```'
    assert extract_json(t) == {"h": {"name": "X"}}


def test_settings_keys_masked_and_kept(tmp_path):
    st = Store(tmp_path)
    st.save_settings({"odds_api_key": "abcdef1234", "anthropic_api_key": "sk-xyz9999", "min_edge": "0.05"})
    st.save_settings({"odds_api_key": "", "bankroll": "500"})  # prazno = ključ ostane
    s = st.settings()
    assert s["odds_api_key"] == "abcdef1234" and s["min_edge"] == 0.05 and s["bankroll"] == 500
    pub = st.public_settings()
    assert pub["odds_api_key"] == "••••1234" and "sk-xyz" not in json.dumps(pub)


def test_server_requires_token(tmp_path):
    httpd, url = start_server(root=tmp_path)
    try:
        html = urllib.request.urlopen(url).read().decode()
        assert "Value Bot" in html and "__TOKEN__" not in html
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url + "api/settings")
        assert e.value.code == 401
        token = html.split('const TOKEN="')[1].split('"')[0]
        req = urllib.request.Request(url + "api/settings", headers={"X-Token": token})
        assert json.loads(urllib.request.urlopen(req).read())["bookmakers"] == "bet365"
    finally:
        httpd.shutdown()


def test_results_csv():
    state = {"results": [{"fixture": {"home": "A", "away": "B", "league": "L", "kickoff": "02.12. 21:00"},
                          "value_bets": [{"market": "Koti", "selection": "Over 9.5", "odds": 1.9, "bookmaker": "Bet365",
                                          "model_prob": 0.6, "market_prob": 0.5, "fair_odds": 1.67, "edge": 0.14,
                                          "stake": 0.03, "note": "x", "warning": ""}]}]}
    out = results_csv(state, 1000)
    assert "Over 9.5" in out and "30.00" in out
