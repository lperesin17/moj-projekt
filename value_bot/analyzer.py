"""Claude prebere analizo tekme in vrne lastno oceno verjetnosti izidov."""

from __future__ import annotations

import json
from dataclasses import dataclass

import anthropic

from .odds_api import Event
from .value import Selection, fair_market_prob

MODEL = "claude-opus-5-5"

SYSTEM_PROMPT = """Si izkušen športni analitik in kvantitativni stavničar.
Dobil boš analizo tekme (napisal jo je uporabnik) in pregled trenutnih kvot.
Tvoja naloga: na podlagi analize oceni realne verjetnosti izidov.

Pravila:
- Tržne (brez marže) verjetnosti so dobra izhodiščna točka, ker so trgi učinkoviti.
  Od njih se oddalji samo toliko, kolikor to upravičujejo konkretna dejstva iz analize
  (poškodbe, postave, motivacija, forma, utrujenost, vreme, taktika ...).
- Če analiza o nekem trgu ne pove ničesar novega, ostani blizu tržne verjetnosti.
- Bodi kalibriran: 0.60 pomeni, da se tak izid zgodi v 60 % podobnih primerov.
- Verjetnosti za 1X2 se morajo sešteti v 1.0. Če remi ni možen (npr. košarka, tenis), daj draw = 0.
- Za vsako linijo skupnih golov/točk, ki je na voljo, oceni verjetnost za Over.
- Odgovarjaj v slovenščini."""

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "home_win": {"type": "number", "description": "Verjetnost zmage domačih (0-1)"},
        "draw": {"type": "number", "description": "Verjetnost remija (0-1), 0 če ni možen"},
        "away_win": {"type": "number", "description": "Verjetnost zmage gostov (0-1)"},
        "totals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "line": {"type": "number"},
                    "over_prob": {"type": "number"},
                },
                "required": ["line", "over_prob"],
                "additionalProperties": False,
            },
        },
        "confidence": {"type": "string", "enum": ["nizka", "srednja", "visoka"]},
        "key_factors": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string", "description": "Kratka utemeljitev (2-4 stavki)"},
    },
    "required": ["home_win", "draw", "away_win", "totals", "confidence", "key_factors", "summary"],
    "additionalProperties": False,
}


@dataclass
class MatchAssessment:
    selections: list[Selection]
    confidence: str
    key_factors: list[str]
    summary: str


def _market_overview(event: Event) -> str:
    lines = [f"Tekma: {event.home_team} (doma) - {event.away_team} (gostje)", f"Začetek: {event.commence_time}"]
    h2h = event.markets.get("h2h", {})
    if h2h:
        lines.append("\n1X2 (najboljša kvota / tržna verjetnost brez marže):")
        for (name, _), prices in h2h.items():
            best = max(p.price for p in prices)
            mp = fair_market_prob(event, "h2h", name, None)
            lines.append(f"  {name}: {best:.2f} / {mp:.1%}" if mp else f"  {name}: {best:.2f}")
    totals = event.markets.get("totals", {})
    if totals:
        lines.append("\nSkupni goli/točke (Over/Under):")
        for (name, point), prices in sorted(totals.items(), key=lambda kv: (kv[0][1] or 0, kv[0][0])):
            best = max(p.price for p in prices)
            mp = fair_market_prob(event, "totals", name, point)
            lines.append(f"  {name} {point:g}: {best:.2f} / {mp:.1%}" if mp else f"  {name} {point:g}: {best:.2f}")
    return "\n".join(lines)


class Analyzer:
    def __init__(self, client: anthropic.Anthropic | None = None, model: str = MODEL, effort: str = "high"):
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.effort = effort

    def assess(self, event: Event, analysis_text: str) -> MatchAssessment:
        user_msg = (
            f"<kvote>\n{_market_overview(event)}\n</kvote>\n\n"
            f"<analiza>\n{analysis_text}\n</analiza>\n\n"
            "Oceni verjetnosti izidov za to tekmo."
        )
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            thinking={"type": "adaptive"},
            output_config={
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA},
            },
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": user_msg}],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError(f"Model je zavrnil zahtevo za {event.label}.")
        if response.stop_reason == "max_tokens":
            raise RuntimeError(f"Odgovor za {event.label} je bil odrezan (max_tokens).")
        text = "".join(b.text for b in response.content if b.type == "text")
        data = json.loads(text)
        return self._to_assessment(event, data)

    @staticmethod
    def _to_assessment(event: Event, data: dict) -> MatchAssessment:
        home, draw, away = (max(0.0, float(data[k])) for k in ("home_win", "draw", "away_win"))
        total = home + draw + away
        if total <= 0:
            raise ValueError("Neveljavne verjetnosti 1X2.")
        home, draw, away = home / total, draw / total, away / total  # normaliziraj na 1.0

        sels = [
            Selection("h2h", event.home_team, None, home),
            Selection("h2h", event.away_team, None, away),
        ]
        if draw > 0:
            sels.append(Selection("h2h", "Draw", None, draw))
        for t in data.get("totals", []):
            p_over = min(max(float(t["over_prob"]), 0.0), 1.0)
            line = float(t["line"])
            sels.append(Selection("totals", "Over", line, p_over))
            sels.append(Selection("totals", "Under", line, 1.0 - p_over))
        return MatchAssessment(
            selections=sels,
            confidence=data.get("confidence", "?"),
            key_factors=list(data.get("key_factors", [])),
            summary=data.get("summary", ""),
        )
