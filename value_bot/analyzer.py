"""Claude prebere analizo tekme in za VSAKO ponujeno stavo oceni realno verjetnost."""

from __future__ import annotations

import json
from dataclasses import dataclass

import anthropic

from .odds_api import Event, OutcomeKey
from .value import fair_market_prob

MODEL = "claude-opus-5-5"

SYSTEM_PROMPT = """Si izkušen športni analitik in kvantitativni stavničar.
Dobil boš analizo tekme (napisal jo je uporabnik) in seznam VSEH stav, ki jih stavnica ponuja
za to tekmo: izid, goli, koti, kartoni, strelci, streli, streli v okvir, asistence, polčasi, hendikepi ...
Vsaka stava ima ID, najboljšo kvoto in (kjer je izračunljiva) tržno verjetnost brez marže.

Naloga: za vsako stavo oceni realno verjetnost, da se zgodi.

Pravila:
- Tržne verjetnosti so dobra izhodiščna točka, ker so trgi učinkoviti. Od njih se oddalji
  samo toliko, kolikor upravičujejo konkretna dejstva iz analize (poškodbe, postave, forma,
  motivacija, utrujenost, slog igre, sodnik, vreme, statistika igralcev ...).
- Analiza lahko vsebuje verjetnosti iz statističnega modela (npr. izvoz iz Matchday Analitik:
  Dixon-Coles, Elo, modeli kotov, strelov, prekrškov in igralcev). Uporabi jih kot pomemben vhod,
  a jih ne prepiši slepo: preprosti modeli so pogosto preveč samozavestni in ne poznajo postav,
  zato jih uteži s tržno verjetnostjo. Del podatkov je lahko označen kot ocena – tem manj zaupaj.
  Model lahko trg opiše drugače (npr. "koti over 9.5" proti "alternate_totals_corners Over 9.5"),
  povezuj po pomenu; za linije, ki jih model nima, interpoliraj iz sosednjih linij.
- Kjer tržne verjetnosti ni (enostranski trgi, npr. strelec kadarkoli), izhajaj iz implicitne
  verjetnosti kvote (1/kvota) zmanjšane za tipično maržo (~5-10 %, pri igralskih stavah tudi več).
- Pri igralskih stavah upoštevaj, ali bo igralec sploh igral in koliko minut.
- Bodi dosleden: izidi iste skupine (npr. 1/X/2 ali Over/Under iste linije) se morajo sešteti v ~1,
  višja linija Over mora imeti manjšo verjetnost kot nižja.
- Bodi kalibriran: 0.60 pomeni, da se to zgodi v 60 % podobnih primerov.
- Vrni oceno za vsak ID. Kjer analiza ne pove ničesar relevantnega, vrni tržno (fer) verjetnost
  in pusti opombo prazno. Opombo napiši samo, kjer analiza dejansko vpliva na oceno.
- Odgovarjaj v slovenščini."""

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "estimates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "prob": {"type": "number", "description": "Verjetnost 0-1"},
                    "note": {"type": "string", "description": "Kratek razlog, prazno če ni vpliva analize"},
                },
                "required": ["id", "prob", "note"],
                "additionalProperties": False,
            },
        },
        "confidence": {"type": "string", "enum": ["nizka", "srednja", "visoka"]},
        "key_factors": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string", "description": "Kratka utemeljitev (2-4 stavki)"},
    },
    "required": ["estimates", "confidence", "key_factors", "summary"],
    "additionalProperties": False,
}


@dataclass
class MatchAssessment:
    probs: dict[OutcomeKey, tuple[float, str]]
    confidence: str
    key_factors: list[str]
    summary: str


def build_catalog(event: Event) -> tuple[dict[str, OutcomeKey], str]:
    """Oštevilči vse stave in jih pripravi kot pregleden seznam za model, urejen po trgih."""
    ids: dict[str, OutcomeKey] = {}
    lines: list[str] = []
    current_market = None
    keys = sorted(event.outcomes, key=lambda k: (k.market, k.description or "", k.point or 0.0, k.name))
    for i, key in enumerate(keys, 1):
        if key.market != current_market:
            current_market = key.market
            lines.append(f"\n[{key.market}]")
        sid = f"s{i}"
        ids[sid] = key
        best = max(p.price for p in event.outcomes[key])
        mp = fair_market_prob(event, key)
        mp_txt = f"{mp:.1%}" if mp is not None else "-"
        lines.append(f"{sid} | {key.label} | kvota {best:.2f} | trg {mp_txt}")
    return ids, "\n".join(lines)


class Analyzer:
    def __init__(self, client: anthropic.Anthropic | None = None, model: str = MODEL, effort: str = "high"):
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.effort = effort

    def assess(self, event: Event, analysis_text: str) -> MatchAssessment:
        ids, catalog = build_catalog(event)
        user_msg = (
            f"Tekma: {event.home_team} (doma) - {event.away_team} (gostje), začetek {event.commence_time}\n\n"
            f"<analiza>\n{analysis_text}\n</analiza>\n\n"
            f"<stave>\nID | stava | najboljša kvota | tržna verjetnost brez marže{catalog}\n</stave>\n\n"
            f"Oceni verjetnost za vseh {len(ids)} stav."
        )
        # streaming: pri veliko trgih je odgovor dolg
        with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=64000,
            system=SYSTEM_PROMPT,
            thinking={"type": "adaptive"},
            output_config={
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA},
            },
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": user_msg}],
        ) as stream:
            response = stream.get_final_message()
        if response.stop_reason == "refusal":
            raise RuntimeError(f"Model je zavrnil zahtevo za {event.label}.")
        if response.stop_reason == "max_tokens":
            raise RuntimeError(f"Odgovor za {event.label} je bil odrezan (max_tokens).")
        text = "".join(b.text for b in response.content if b.type == "text")
        return self.to_assessment(ids, json.loads(text))

    @staticmethod
    def to_assessment(ids: dict[str, OutcomeKey], data: dict) -> MatchAssessment:
        probs: dict[OutcomeKey, tuple[float, str]] = {}
        for est in data.get("estimates", []):
            key = ids.get(str(est.get("id")))
            if key is None:
                continue
            p = min(max(float(est["prob"]), 0.0), 1.0)
            probs[key] = (p, est.get("note", "") or "")
        return MatchAssessment(
            probs=probs,
            confidence=data.get("confidence", "?"),
            key_factors=list(data.get("key_factors", [])),
            summary=data.get("summary", ""),
        )
