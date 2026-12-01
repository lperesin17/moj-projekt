"""Statistični model tekme (prenos modela iz Matchday Analitik v Python).

Dixon-Coles za gole, Elo, kompozit 65/35, negativna binomska za kote, strele, strele v okvir,
prekrške in kartone ter Poissonov model igralcev. Vhod so podatki, ki jih zbere research.py.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

TEAM_DEFAULTS = {
    "name": "", "coach": "", "formation": "", "style": "", "form": "", "elo": 1500,
    "xg_s": 1.35, "xg_10": 1.35, "xg_5": 1.35, "xga_s": 1.35, "xga_10": 1.35, "xga_5": 1.35,
    "gf": 1.35, "ga": 1.35, "fh": 44, "sh_f": 12.5, "sh_a": 12.5, "sot_f": 4.3, "sot_a": 4.3,
    "cor_f": 5.0, "cor_a": 5.0, "fouls": 11.5, "yc": 2.0, "poss": 50, "ppda": 11.0,
    "inj_att": 0, "inj_def": 0, "rest": 6, "games14": 3, "travel": 0,
}
LEAGUE_DEFAULTS = {
    "lg_home": 1.50, "lg_away": 1.20, "lg_fouls": 23.0, "w_s": 0.5, "w_10": 0.3, "w_5": 0.2,
    "xgw": 0.75, "rho": -0.08, "hfa": 65, "ref_fouls": 23.0, "ref_yc": 4.2, "ref_pen": 0.28,
    "ref_red": 0.1, "weather": "suho", "temp": 12, "wind": 10, "pitch": "dobro", "derby": False,
}
WEATHER = {
    "suho": (1.0, 1.0, 1.0), "dez": (0.96, 1.06, 1.02), "veter": (0.94, 1.02, 1.04),
    "vrocina": (0.95, 0.96, 0.98), "sneg": (0.9, 1.08, 1.03),
}
PITCH = {"dobro": 1.0, "povprecno": 0.98, "slabo": 0.95}


def _num(v, default):
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def clean_team(raw: dict | None) -> dict:
    raw = raw or {}
    out = {}
    for k, d in TEAM_DEFAULTS.items():
        out[k] = str(raw.get(k, d) or d) if isinstance(d, str) else _num(raw.get(k), d)
    return out


def clean_league(raw: dict | None) -> dict:
    raw = raw or {}
    out = {}
    for k, d in LEAGUE_DEFAULTS.items():
        v = raw.get(k, d)
        if isinstance(d, bool):
            out[k] = v is True or str(v).lower() == "true"
        elif isinstance(d, str):
            out[k] = str(v) if str(v) in (WEATHER if k == "weather" else PITCH) else d
        else:
            out[k] = _num(v, d)
    return out


# ---------- porazdelitve ----------

def pois(k: int, lam: float) -> float:
    lam = max(lam, 1e-9)
    return math.exp(-lam + k * math.log(lam) - math.lgamma(k + 1))


def pmf(mu: float, r: float | None, n: int = 60) -> list[float]:
    """Poisson (r=None) ali negativna binomska z razpršenostjo r."""
    mu = max(mu, 1e-6)
    if not r:
        return [pois(k, mu) for k in range(n)]
    return [math.exp(math.lgamma(k + r) - math.lgamma(k + 1) - math.lgamma(r)
                     + r * math.log(r / (r + mu)) + k * math.log(mu / (r + mu))) for k in range(n)]


def over(dist: list[float], line: float) -> float:
    return sum(dist[math.floor(line) + 1:])


def more(a: list[float], b: list[float]) -> tuple[float, float]:
    pa = pb = 0.0
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            if i > j:
                pa += x * y
            elif j > i:
                pb += x * y
    return pa, pb


def lines(mu: float) -> list[float]:
    b = math.floor(mu)
    return [x for x in (b - 0.5, b + 0.5) if x > 0]


def form_pts(s: str) -> float:
    p = n = 0
    for c in str(s).upper():
        if c in "WZ":
            p += 3; n += 1
        elif c in "DR":
            p += 1; n += 1
        elif c in "LP":
            n += 1
    return p / (3 * n) if n else 0.5


@dataclass
class Market:
    cat: str
    name: str
    p: float

    @property
    def fair(self) -> float:
        return 1 / self.p if self.p > 0 else float("inf")


@dataclass
class ModelResult:
    home: str
    away: str
    lh: float
    la: float
    c: tuple[float, float, float]
    dc: tuple[float, float, float]
    elo: tuple[float, float, float]
    best: tuple[int, int, float]
    btts: float
    over25: float
    vols: dict[str, float]
    halves: tuple[float, float]
    markets: list[Market] = field(default_factory=list)
    players: list[dict] = field(default_factory=list)


def compute(h_raw: dict, a_raw: dict, lg_raw: dict, players: list[dict] | None = None) -> ModelResult:
    h, a, L = clean_team(h_raw), clean_team(a_raw), clean_league(lg_raw)
    wg, wf, wc = WEATHER[L["weather"]]
    wg *= PITCH[L["pitch"]]
    wsum = (L["w_s"] + L["w_10"] + L["w_5"]) or 1

    def blend(t, k):
        return (L["w_s"] * t[k + "_s"] + L["w_10"] * t[k + "_10"] + L["w_5"] * t[k + "_5"]) / wsum

    def fatigue(t):
        f = 1.0
        if t["rest"] <= 3: f -= 0.03
        if t["games14"] >= 4: f -= 0.02
        if t["travel"] > 800: f -= 0.02
        elif t["travel"] > 300: f -= 0.01
        return f

    hx, hxa, ax, axa = blend(h, "xg"), blend(h, "xga"), blend(a, "xg"), blend(a, "xga")
    lh_xg, la_xg = hx * axa / L["lg_home"], ax * hxa / L["lg_away"]
    lh_g, la_g = h["gf"] * a["ga"] / L["lg_home"], a["gf"] * h["ga"] / L["lg_away"]
    fh, fa = fatigue(h), fatigue(a)
    lh = (L["xgw"] * lh_xg + (1 - L["xgw"]) * lh_g) * (1 - h["inj_att"] / 100) * (1 + a["inj_def"] / 100) * wg * fh * (2 - fa)
    la = (L["xgw"] * la_xg + (1 - L["xgw"]) * la_g) * (1 - a["inj_att"] / 100) * (1 + h["inj_def"] / 100) * wg * fa * (2 - fh)
    lh, la = max(lh, 0.05), max(la, 0.05)

    # Dixon-Coles
    N, rho = 11, L["rho"]
    m = [[0.0] * N for _ in range(N)]
    tot = 0.0
    for i in range(N):
        for j in range(N):
            p = pois(i, lh) * pois(j, la)
            if i == 0 and j == 0: p *= 1 - lh * la * rho
            elif i == 0 and j == 1: p *= 1 + lh * rho
            elif i == 1 and j == 0: p *= 1 + la * rho
            elif i == 1 and j == 1: p *= 1 - rho
            m[i][j] = max(p, 0.0)
            tot += m[i][j]
    pH = pD = pA = btts = 0.0
    tot_goals = [0.0] * (2 * N)
    best = (0, 0, 0.0)
    for i in range(N):
        for j in range(N):
            p = m[i][j] / tot
            m[i][j] = p
            if i > j: pH += p
            elif i == j: pD += p
            else: pA += p
            if i and j: btts += p
            tot_goals[i + j] += p
            if p > best[2]: best = (i, j, p)
    hG = [sum(r) for r in m]
    aG = [sum(m[i][j] for i in range(N)) for j in range(N)]

    # Elo
    dr = h["elo"] + L["hfa"] - a["elo"]
    we = 1 / (1 + 10 ** (-dr / 400))
    eD = max(0.12, 0.29 - abs(dr) * 0.00035)
    eH, eA = max(0.02, we - eD / 2), max(0.02, 1 - we - eD / 2)
    s = eH + eD + eA
    eH, eD, eA = eH / s, eD / s, eA / s
    c = (0.65 * pH + 0.35 * eH, 0.65 * pD + 0.35 * eD, 0.65 * pA + 0.35 * eA)

    # polčasa
    l1h, l1a = lh * h["fh"] / 100, la * a["fh"] / 100
    l2h, l2a = lh - l1h, la - l1a
    h1, h2 = pmf(l1h + l1a, None, 15), pmf(l2h + l2a, None, 15)

    # volumni
    gap = c[0] - c[2]
    chase = 1.15
    corH = (h["cor_f"] + a["cor_a"]) / 2 * wc * (1 - 0.08 * gap * chase)
    corA = (a["cor_f"] + h["cor_a"]) / 2 * wc * (1 + 0.08 * gap * chase)
    shH = (h["sh_f"] + a["sh_a"]) / 2 * fh * (1 - 0.06 * gap)
    shA = (a["sh_f"] + h["sh_a"]) / 2 * fa * (1 + 0.06 * gap)
    sotH = (h["sot_f"] + a["sot_a"]) / 2 * fh * (1 - h["inj_att"] / 100)
    sotA = (a["sot_f"] + h["sot_a"]) / 2 * fa * (1 - a["inj_att"] / 100)
    foul_base = (h["fouls"] + a["fouls"]) or 1
    foul_tot = (0.6 * foul_base + 0.4 * L["ref_fouls"]) * wf * (1.08 if L["derby"] else 1)
    fH, fA = foul_tot * h["fouls"] / foul_base, foul_tot * a["fouls"] / foul_base
    yc_tot = (0.5 * (h["yc"] + a["yc"]) + 0.5 * L["ref_yc"]) * (1.12 if L["derby"] else 1) * (1.03 if wf > 1 else 1)
    D = {
        "corH": pmf(corH, 12), "corA": pmf(corA, 12), "cor": pmf(corH + corA, 14),
        "shH": pmf(shH, 14), "shA": pmf(shA, 14), "sh": pmf(shH + shA, 18),
        "sotH": pmf(sotH, 20), "sotA": pmf(sotA, 20), "sot": pmf(sotH + sotA, 24),
        "fouls": pmf(foul_tot, 25), "yc": pmf(yc_tot, 15),
    }

    H, A = h["name"] or "Domači", a["name"] or "Gostje"
    mk: list[Market] = []

    def add(cat, name, p):
        if 0.001 < p < 0.999:
            mk.append(Market(cat, name, p))

    add("1X2", f"Zmaga {H}", c[0]); add("1X2", "Remi", c[1]); add("1X2", f"Zmaga {A}", c[2])
    add("1X2", f"{H} ali remi (1X)", c[0] + c[1]); add("1X2", f"{A} ali remi (X2)", c[2] + c[1])
    add("1X2", f"{H} ali {A} (12)", c[0] + c[2])
    for l in (0.5, 1.5, 2.5, 3.5, 4.5):
        o = over(tot_goals, l)
        add("Goli", f"Over {l} golov", o); add("Goli", f"Under {l} golov", 1 - o)
    add("BTTS", "Oba dasta gol – da", btts); add("BTTS", "Oba dasta gol – ne", 1 - btts)
    for name, g in ((H, hG), (A, aG)):
        for l in (0.5, 1.5, 2.5):
            o = over(g, l)
            add("Ekipni goli", f"{name} over {l} golov", o); add("Ekipni goli", f"{name} under {l} golov", 1 - o)
    o1 = 1 - math.exp(-(l1h + l1a))
    add("Polčasi", "1. polčas over 0.5 golov", o1)
    add("Polčasi", "1. polčas over 1.5 golov", over(h1, 1.5))
    add("Polčasi", "2. polčas over 1.5 golov", over(h2, 1.5))
    m2, m1 = more(h2, h1)
    add("Polčasi", "Polčas z več goli: 2. polčas", m2)
    add("Polčasi", f"{H} zadene v 1. polčasu", 1 - math.exp(-l1h))
    add("Polčasi", f"{A} zadene v 1. polčasu", 1 - math.exp(-l1a))

    def cnt(cat, label, dist, mu, extra=1.0):
        for l in sorted(set(lines(mu) + [math.floor(mu) + 1.5] + ([math.floor(mu) - 1.5] if mu > 3 else []))):
            if l <= 0:
                continue
            o = over(dist, l)
            add(cat, f"{label} over {l}", o); add(cat, f"{label} under {l}", 1 - o)

    cnt("Koti", "Koti skupaj", D["cor"], corH + corA)
    cnt("Koti", f"Koti {H}", D["corH"], corH)
    cnt("Koti", f"Koti {A}", D["corA"], corA)
    ch, ca = more(D["corH"], D["corA"])
    add("Koti", f"Več kotov: {H}", ch); add("Koti", f"Več kotov: {A}", ca)
    cnt("Streli", "Streli skupaj", D["sh"], shH + shA)
    cnt("Streli", f"Streli {H}", D["shH"], shH)
    cnt("Streli", f"Streli {A}", D["shA"], shA)
    cnt("Streli v okvir", "Streli v okvir skupaj", D["sot"], sotH + sotA)
    cnt("Streli v okvir", f"Streli v okvir {H}", D["sotH"], sotH)
    cnt("Streli v okvir", f"Streli v okvir {A}", D["sotA"], sotA)
    cnt("Prekrški", "Prekrški skupaj", D["fouls"], foul_tot)
    cnt("Kartoni", "Rumeni kartoni skupaj", D["yc"], yc_tot)

    # igralci
    ref_f = L["ref_fouls"] / (L["lg_fouls"] or 23)
    team_sh = {"h": (h["sh_f"] or 1, shH), "a": (a["sh_f"] or 1, shA)}
    out_players = []
    for raw in (players or [])[:20]:
        if not isinstance(raw, dict):
            continue
        team = raw.get("team")
        if team not in ("h", "a") or not raw.get("name"):
            continue
        p = {
            "team": team, "name": str(raw["name"])[:40], "pos": str(raw.get("pos", ""))[:6],
            "type": str(raw.get("type", ""))[:60],
            "min": min(max(_num(raw.get("min"), 80), 1), 95), "s90": min(max(_num(raw.get("s90"), 1), 0), 8),
            "sotp": min(max(_num(raw.get("sotp"), 33), 0), 100), "fc90": min(max(_num(raw.get("fc90"), 1), 0), 6),
            "fd90": min(max(_num(raw.get("fd90"), 1), 0), 6), "goal90": min(max(_num(raw.get("goal90"), 0), 0), 1.5),
            "ast90": min(max(_num(raw.get("ast90"), 0), 0), 1.0),
        }
        avg, exp = team_sh[team]
        ls = p["s90"] * p["min"] / 90 * exp / avg
        lsot = ls * p["sotp"] / 100
        lfc = p["fc90"] * p["min"] / 90 * math.sqrt(ref_f) * wf
        lfd = p["fd90"] * p["min"] / 90 * math.sqrt(ref_f) * wf
        team_l = lh if team == "h" else la
        team_xg = (hx if team == "h" else ax) or 1
        lg_ = p["goal90"] * p["min"] / 90 * team_l / team_xg
        la_ = p["ast90"] * p["min"] / 90 * team_l / team_xg
        p.update(ls=ls, lsot=lsot)
        n = p["name"]
        add("Igralci", f"{n} 1+ strel", 1 - math.exp(-ls))
        add("Igralci", f"{n} 2+ strela", 1 - math.exp(-ls) * (1 + ls))
        add("Igralci", f"{n} 3+ strele", 1 - math.exp(-ls) * (1 + ls + ls * ls / 2))
        add("Igralci", f"{n} 1+ strel v okvir", 1 - math.exp(-lsot))
        add("Igralci", f"{n} 2+ strela v okvir", 1 - math.exp(-lsot) * (1 + lsot))
        add("Igralci", f"{n} 1+ storjen prekršek", 1 - math.exp(-lfc))
        add("Igralci", f"{n} 1+ utrpljen prekršek", 1 - math.exp(-lfd))
        if lg_ > 0:
            add("Igralci", f"{n} zadene kadarkoli", 1 - math.exp(-lg_))
        if la_ > 0:
            add("Igralci", f"{n} poda za gol", 1 - math.exp(-la_))
        out_players.append(p)

    return ModelResult(
        home=H, away=A, lh=lh, la=la, c=c, dc=(pH, pD, pA), elo=(eH, eD, eA), best=best, btts=btts,
        over25=over(tot_goals, 2.5),
        vols={"corH": corH, "corA": corA, "shH": shH, "shA": shA, "sotH": sotH, "sotA": sotA,
              "fH": fH, "fA": fA, "yc": yc_tot},
        halves=(l1h + l1a, l2h + l2a), markets=mk, players=out_players,
    )


def model_text(r: ModelResult) -> str:
    """Besedilni povzetek modela za Claude (ista oblika kot izvoz iz Matchday Analitik)."""
    P = lambda x: f"{x * 100:.1f}%"
    v = r.vols
    out = [
        "## Model",
        f"Pričakovani goli (lambda): {r.home} {r.lh:.2f}, {r.away} {r.la:.2f}, skupaj {r.lh + r.la:.2f}",
        f"1X2 kompozit: {P(r.c[0])} / {P(r.c[1])} / {P(r.c[2])} | Dixon-Coles {P(r.dc[0])} / {P(r.dc[1])} / {P(r.dc[2])} | Elo {P(r.elo[0])} / {P(r.elo[1])} / {P(r.elo[2])}",
        f"Najverjetnejši rezultat: {r.best[0]}-{r.best[1]} ({P(r.best[2])}), BTTS {P(r.btts)}, Over 2.5 {P(r.over25)}",
        f"Pričakovano: koti {v['corH']:.1f} : {v['corA']:.1f}, streli {v['shH']:.1f} : {v['shA']:.1f}, "
        f"streli v okvir {v['sotH']:.1f} : {v['sotA']:.1f}, prekrški {v['fH']:.1f} : {v['fA']:.1f}, rumeni skupaj {v['yc']:.1f}",
        f"Goli po polčasih: 1. polčas {r.halves[0]:.2f}, 2. polčas {r.halves[1]:.2f}",
        "",
        "## Verjetnosti modela po trgih",
    ]
    out += [f"- [{m.cat}] {m.name}: {P(m.p)} (fer kvota {m.fair:.2f})" for m in r.markets]
    return "\n".join(out)
