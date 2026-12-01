"""Claude s spletnim iskanjem zbere podatke za tekmo (ekipe, igralci, sodnik, vreme, kontekst)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

import anthropic

from .stats_model import TEAM_DEFAULTS

MODEL = "claude-opus-5-5"

FIELDS = {
    "name": "ime kluba", "coach": "trener", "formation": 'formacija, npr. "4-3-3"', "style": "slog igre (kratko)",
    "form": 'zadnjih 5 tekem kot niz W/D/L, najnovejša zadnja (npr. "WWDLW")', "elo": "ClubElo rating",
    "xg_s": "xG na tekmo v sezoni", "xg_10": "xG na tekmo, zadnjih 10", "xg_5": "xG na tekmo, zadnjih 5",
    "xga_s": "xGA na tekmo v sezoni", "xga_10": "xGA, zadnjih 10", "xga_5": "xGA, zadnjih 5",
    "gf": "doseženi goli na tekmo", "ga": "prejeti goli na tekmo", "fh": "% golov v 1. polčasu",
    "sh_f": "streli na tekmo", "sh_a": "streli proti na tekmo", "sot_f": "streli v okvir na tekmo",
    "sot_a": "streli v okvir proti", "cor_f": "koti za na tekmo", "cor_a": "koti proti na tekmo",
    "fouls": "storjeni prekrški na tekmo", "yc": "rumeni kartoni na tekmo", "poss": "posest %", "ppda": "PPDA",
    "inj_att": "ocenjen % zmanjšanja napadalne moči zaradi poškodb/suspenzov (0-30)",
    "inj_def": "ocenjen % povečanja prejetih golov zaradi odsotnosti branilcev (0-30)",
    "rest": "dni počitka pred tekmo", "games14": "tekme v zadnjih 14 dneh", "travel": "km potovanja (domači 0)",
}

SYSTEM = """Si profesionalni nogometni podatkovni analitik. S spletnim iskanjem zbereš PRAVE, aktualne
podatke za tekmo. Uporabljaj zanesljive vire: FBref, Understat, FotMob, SofaScore, Transfermarkt,
ClubElo, WhoScored, FootyStats, uradne strani lig in vremensko napoved.
Delaj učinkovito: v vsakem koraku poišči ali odpri več strani hkrati. Vrednosti, ki jih nisi prebral
na strani, ampak si jih ocenil, OBVEZNO naštej v "ocene". Odgovarjaj v slovenščini."""


def build_prompt(home: str, away: str, league: str, day: str) -> str:
    fields = "\n".join(f"- {k}: {v}" for k, v in FIELDS.items())
    return f"""Zberi podatke za tekmo.
Domača ekipa: {home}
Gostujoča ekipa: {away}
Tekmovanje: {league}
Datum tekme: {day}
Današnji datum: {date.today().isoformat()}

Za DOMAČO ekipo uporabi statistiko njenih DOMAČIH tekem tekoče sezone, za GOSTUJOČO statistiko njenih
GOSTUJOČIH tekem. Kjer razdelitve ni, uporabi skupno povprečje in polje dodaj v "ocene".

POLJA ZA OBE EKIPI ("h" = domači, "a" = gostje; samo števila brez enot, kjer gre za števila):
{fields}

DODATNO:
"lg": {{"lg_home": povprečni goli domačih v ligi, "lg_away": povprečni goli gostov, "lg_fouls": povprečni
prekrški na tekmo v ligi, "ref_fouls", "ref_yc", "ref_pen", "ref_red": sodnikova povprečja na tekmo,
"weather": "suho"|"dez"|"veter"|"vrocina"|"sneg", "temp": °C, "wind": km/h, "pitch": "dobro"|"povprecno"|"slabo",
"derby": true/false}}
"meta": {{"venue": "stadion", "time": "ura začetka", "referee": "sodnik"}}
"players": 5-7 ključnih igralcev NA EKIPO, ki bodo verjetno igrali (napadalci, krila, ofenzivni vezisti,
agresivni branilci): [{{"team":"h"|"a","name":"Ime Priimek","pos":"ST|LW|RW|CAM|CM|DM|LB|RB|CB","type":"kratek tip",
"min": pričakovane minute, "s90": streli/90, "sotp": % strelov v okvir, "fc90": storjeni prekrški/90,
"fd90": utrpljeni prekrški/90, "goal90": goli/90 (brez penalov, razen če izvaja penale), "ast90": asistence/90}}]
"h2h": "zadnjih do 8 medsebojnih rezultatov, domači-gostje"
"notes": {{"taktika": "taktika obeh ekip", "postave": "pričakovani postavi, poškodbe, suspenzi",
"kontekst": "motivacija, pritisk, urnik, sodnik, vreme", "scouting": "moči in šibkosti, ključni dueli"}}

Na koncu odgovori z ENIM JSON objektom v bloku ```json ... ``` te oblike:
{{"h":{{...}},"a":{{...}},"lg":{{...}},"meta":{{...}},"players":[...],"h2h":"...","notes":{{...}},
"viri":[{{"vir":"FBref","url":"https://...","podatki":"kaj si vzel"}}],"manjka":["česa nisi našel"],"ocene":["h.ppda","players"]}}
Izpusti polja, za katera nimaš niti razumne ocene."""


@dataclass
class Research:
    data: dict
    sources: list[dict] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    estimated: list[str] = field(default_factory=list)


def extract_json(text: str) -> dict:
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, flags=re.S)
    candidates = blocks[::-1] or [text[text.find("{"): text.rfind("}") + 1]]
    for c in candidates:
        try:
            obj = json.loads(c)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    raise ValueError("Claude ni vrnil veljavnega JSON z rezultati iskanja.")


class Researcher:
    def __init__(self, client: anthropic.Anthropic | None = None, model: str = MODEL,
                 effort: str = "medium", max_searches: int = 20):
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.effort = effort
        self.tools = [
            {"type": "web_search_20260209", "name": "web_search", "max_uses": max_searches},
            {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": max_searches},
        ]

    def run(self, home: str, away: str, league: str, day: str,
            log: Callable[[str], None] = lambda _m: None, max_continuations: int = 6) -> Research:
        messages: list[dict] = [{"role": "user", "content": build_prompt(home, away, league, day)}]
        response = None
        for _ in range(max_continuations + 1):
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=64000,
                system=SYSTEM,
                thinking={"type": "adaptive"},
                output_config={"effort": self.effort},
                tools=self.tools,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                messages=messages,
            ) as stream:
                response = stream.get_final_message()
            for b in response.content:
                if b.type == "server_tool_use":
                    q = b.input.get("query") or b.input.get("url") or ""
                    log(f"{'išče' if b.name == 'web_search' else 'bere'}: {str(q)[:90]}")
            if response.stop_reason != "pause_turn":
                break
            # strežnik nadaljuje sam, ko mu vrnemo nedokončan odgovor (brez dodatnega sporočila)
            messages = [messages[0], {"role": "assistant", "content": response.content}]
        if response is None:
            raise RuntimeError("Ni odgovora.")
        if response.stop_reason == "refusal":
            raise RuntimeError("Claude je zavrnil iskanje za to tekmo.")
        if response.stop_reason == "pause_turn":
            raise RuntimeError("Iskanje ni končalo v dovoljenem številu korakov.")
        text = "".join(b.text for b in response.content if b.type == "text")
        data = extract_json(text)
        return Research(
            data=data,
            sources=[v for v in data.get("viri", []) if isinstance(v, dict)][:30],
            missing=[str(x) for x in data.get("manjka", [])][:20],
            estimated=[str(x) for x in data.get("ocene", [])][:60],
        )


def research_text(r: Research) -> str:
    """Človeku in Claudu berljiv povzetek zbranih podatkov."""
    d = r.data
    h, a = d.get("h", {}) or {}, d.get("a", {}) or {}
    out = ["## Ekipna statistika (domači doma / gostje v gosteh)"]
    for k in TEAM_DEFAULTS:
        if k in h or k in a:
            out.append(f"- {FIELDS.get(k, k)}: {h.get(k, '-')} / {a.get(k, '-')}")
    if d.get("players"):
        out += ["", "## Igralci"]
        for p in d["players"]:
            if isinstance(p, dict):
                out.append("- " + ", ".join(f"{k}={v}" for k, v in p.items()))
    lg, meta = d.get("lg", {}) or {}, d.get("meta", {}) or {}
    out += ["", "## Kontekst", f"- Tekma: {json.dumps(meta, ensure_ascii=False)}",
            f"- Liga, sodnik, vreme: {json.dumps(lg, ensure_ascii=False)}", f"- H2H: {d.get('h2h', '-')}"]
    for k, v in (d.get("notes", {}) or {}).items():
        out.append(f"- {k}: {v}")
    if r.estimated:
        out.append(f"- Ocenjene vrednosti (manj zanesljivo): {', '.join(r.estimated)}")
    if r.missing:
        out.append(f"- Ni najdeno: {'; '.join(r.missing)}")
    return "\n".join(out)
