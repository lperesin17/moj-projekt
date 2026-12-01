"""CLI: python -m value_bot.main [--analize mapa] [--sport soccer_epl,...]"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import datetime
from pathlib import Path

from .matcher import match_event
from .odds_api import DEFAULT_MARKETS, Event, OddsApiError, OddsClient, event_from_json, load_odds_file
from .value import ValueBet, find_value_bets

# Lepša imena trgov za poročilo (neznani trgi se izpišejo s ključem).
MARKET_NAMES = {
    "h2h": "1X2", "h2h_3_way": "1X2", "draw_no_bet": "Brez remija", "double_chance": "Dvojna možnost",
    "totals": "Goli skupaj", "alternate_totals": "Goli skupaj (alt.)", "spreads": "Hendikep",
    "alternate_spreads": "Hendikep (alt.)", "team_totals": "Goli ekipe", "alternate_team_totals": "Goli ekipe (alt.)",
    "btts": "Oba dasta gol", "h2h_h1": "1X2 1. polčas", "totals_h1": "Goli 1. polčas", "spreads_h1": "Hendikep 1. polčas",
    "alternate_totals_corners": "Koti", "alternate_totals_cards": "Kartoni",
    "player_goal_scorer_anytime": "Strelec kadarkoli", "player_first_goal_scorer": "Prvi strelec",
    "player_last_goal_scorer": "Zadnji strelec", "player_shots": "Streli igralca",
    "player_shots_on_target": "Streli v okvir igralca", "player_assists": "Asistence igralca",
    "player_to_receive_card": "Igralec dobi karton", "player_to_receive_red_card": "Igralec dobi rdeč karton",
}


def market_name(key: str) -> str:
    return MARKET_NAMES.get(key, key)


def load_dotenv(path: str = ".env") -> None:
    """Minimalen .env nalagalnik (brez dodatnih odvisnosti)."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Value bet bot: analiza tekme + vse kvote stavnice -> value beti")
    ap.add_argument("--analize", default="analize", help="Mapa z analizami (.txt/.md), ena datoteka na tekmo")
    ap.add_argument("--sport", default=os.getenv("SPORTS", "soccer_epl"),
                    help="Ključi športov The Odds API, ločeni z vejico (npr. soccer_epl,soccer_italy_serie_a)")
    ap.add_argument("--bookmakers", default=os.getenv("BOOKMAKERS", "bet365"),
                    help="Stavnice (ključi The Odds API, ločeni z vejico). Prazno = vse iz --regions")
    ap.add_argument("--regions", default=os.getenv("ODDS_REGIONS", "uk,eu"), help="Regije, če --bookmakers ni podan")
    ap.add_argument("--markets", default=os.getenv("MARKETS", "all"),
                    help="'all' = vsi trgi, ki jih stavnica ponuja za tekmo; ali seznam ključev, ločenih z vejico")
    ap.add_argument("--min-edge", type=float, default=float(os.getenv("MIN_EDGE", "0.03")),
                    help="Minimalni EV za value bet (0.03 = 3 %%)")
    ap.add_argument("--max-odds", type=float, default=float(os.getenv("MAX_ODDS", "15")),
                    help="Ignoriraj kvote nad to vrednostjo")
    ap.add_argument("--kelly", type=float, default=float(os.getenv("KELLY_FRACTION", "0.25")),
                    help="Delež Kellyja za vložek (0.25 = četrtinski Kelly)")
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"],
                    help="Kako temeljito Claude razmišlja")
    ap.add_argument("--odds-file", help="Namesto API-ja preberi kvote iz JSON datoteke (za testiranje)")
    ap.add_argument("--izhod", default="porocila", help="Mapa za poročila (CSV + Markdown)")
    return ap.parse_args(argv)


def read_analyses(folder: Path) -> list[tuple[Path, str]]:
    files = sorted(p for p in folder.glob("*") if p.suffix.lower() in {".txt", ".md"})
    return [(p, p.read_text(encoding="utf-8")) for p in files]


def header_of(path: Path, text: str) -> str:
    return f"{path.stem.replace('_', ' ')} {text[:600]}"


def matched_events(args: argparse.Namespace, analyses: list[tuple[Path, str]]) -> list[tuple[Path, str, Event]]:
    """Za vsako analizo poišče tekmo in prenese kvote za VSE trge te tekme."""
    if args.odds_file:
        events = load_odds_file(args.odds_file)
        out = []
        for path, text in analyses:
            ev = match_event(header_of(path, text), events)
            if ev is None:
                print(f"[!] {path.name}: ne najdem tekme – preskakujem (v prvo vrstico napiši 'Domači - Gostje').")
            else:
                out.append((path, text, ev))
        return out

    api_key = os.getenv("ODDS_API_KEY")
    if not api_key:
        sys.exit("Manjka ODDS_API_KEY (nastavi ga v .env ali kot okoljsko spremenljivko).")
    client = OddsClient(api_key, regions=args.regions, bookmakers=args.bookmakers)

    # 1) seznam tekem po vseh športih
    candidates: list[Event] = []
    for sport in [s.strip() for s in args.sport.split(",") if s.strip()]:
        try:
            evs = [event_from_json(e) for e in client.list_events(sport)]
        except OddsApiError as e:
            print(f"[!] {sport}: {e}")
            continue
        print(f"[i] {sport}: {len(evs)} prihajajočih tekem")
        candidates.extend(evs)

    # 2) poveži analize s tekmami, 3) prenesi vse trge samo za te tekme (varčuje s kvoto API)
    out = []
    for path, text in analyses:
        ev = match_event(header_of(path, text), candidates)
        if ev is None:
            print(f"[!] {path.name}: ne najdem tekme – preskakujem (v prvo vrstico napiši 'Domači - Gostje').")
            continue
        if args.markets.strip().lower() == "all":
            try:
                markets = client.available_markets(ev.sport_key, ev.id)
            except OddsApiError as e:
                print(f"    [!] seznam trgov ni na voljo ({e}), uporabim osnovne")
                markets = []
            markets = markets or DEFAULT_MARKETS
        else:
            markets = [m.strip() for m in args.markets.split(",") if m.strip()]
        print(f"[i] {ev.label}: {len(markets)} trgov ({', '.join(markets)})")
        try:
            data = client.event_odds(ev.sport_key, ev.id, markets)
        except OddsApiError as e:
            print(f"[!] {ev.label}: {e}")
            continue
        full = event_from_json(data)
        if not full.outcomes:
            print(f"[!] {ev.label}: stavnica ({args.bookmakers or args.regions}) nima kvot za to tekmo.")
            continue
        out.append((path, text, full))
    print(f"[i] Preostala kvota The Odds API: {client.remaining}")
    return out


def fmt_pct(x: float | None) -> str:
    return "-" if x is None else f"{x:.1%}"


def write_reports(out_dir: Path, results: list[dict], all_value: list[ValueBet]) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    csv_path = out_dir / f"value_bets_{stamp}.csv"
    md_path = out_dir / f"value_bets_{stamp}.md"

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["tekma", "zacetek", "trg", "stava", "kvota", "stavnica", "model_p", "trg_p",
                    "fer_kvota", "ev", "vlozek_bankroll", "razlog", "opozorilo"])
        for b in all_value:
            w.writerow([b.event, b.commence_time, market_name(b.market), b.selection, f"{b.best_odds:.2f}",
                        b.bookmaker, f"{b.model_prob:.4f}", "" if b.market_prob is None else f"{b.market_prob:.4f}",
                        f"{b.fair_odds:.2f}", f"{b.edge:.4f}", f"{b.kelly_stake:.4f}", b.note, b.warning])

    md = [f"# Value beti – {datetime.now():%d.%m.%Y %H:%M}", ""]
    for r in results:
        a = r["assessment"]
        md.append(f"## {r['event'].label}  ({r['event'].commence_time})")
        md.append(f"*Analiza:* `{r['file']}` · *zaupanje:* {a.confidence} · "
                  f"*ocenjenih stav:* {r['n_rated']} v {len(r['event'].markets)} trgih")
        md.append("")
        md.append(a.summary)
        if a.key_factors:
            md.append("")
            md += [f"- {k}" for k in a.key_factors]
        md.append("")
        if r["value"]:
            md.append("| Trg | Stava | Kvota | Stavnica | Model | Trg | Fer kvota | EV | Vložek | Razlog |")
            md.append("|---|---|---|---|---|---|---|---|---|---|")
            for b in r["value"]:
                warn = f" ⚠ {b.warning}" if b.warning else ""
                md.append(f"| {market_name(b.market)} | {b.selection}{warn} | {b.best_odds:.2f} | {b.bookmaker} | "
                          f"{fmt_pct(b.model_prob)} | {fmt_pct(b.market_prob)} | {b.fair_odds:.2f} | "
                          f"{b.edge:+.1%} | {b.kelly_stake:.1%} | {b.note} |")
        else:
            md.append("_Ni value beta za to tekmo._")
        md.append("")
    md_path.write_text("\n".join(md), encoding="utf-8")
    return csv_path, md_path


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)

    analyses = read_analyses(Path(args.analize))
    if not analyses:
        sys.exit(f"V mapi '{args.analize}' ni analiz (.txt/.md).")

    matches = matched_events(args, analyses)
    if not matches:
        sys.exit("Nobene analize ni bilo mogoče povezati s tekmo s kvotami.")

    from .analyzer import Analyzer  # uvoz šele tu, da --help deluje brez paketa anthropic
    analyzer = Analyzer(effort=args.effort)

    results: list[dict] = []
    all_value: list[ValueBet] = []
    for path, text, event in matches:
        print(f"[>] {path.name} -> {event.label}: {len(event.outcomes)} stav v {len(event.markets)} trgih ... analiziram")
        try:
            assessment = analyzer.assess(event, text)
        except Exception as e:  # ena napaka ne ustavi ostalih tekem
            print(f"[!] {event.label}: napaka pri analizi: {e}")
            continue
        value, rated = find_value_bets(event, assessment.probs, min_edge=args.min_edge,
                                       max_odds=args.max_odds, kelly_fraction=args.kelly)
        results.append({"file": path.name, "event": event, "assessment": assessment,
                        "value": value, "n_rated": len(rated)})
        all_value.extend(value)

        print(f"    zaupanje: {assessment.confidence} | {assessment.summary}")
        if not value:
            print("    ni value beta")
        for b in value:
            warn = f"  ⚠ {b.warning}" if b.warning else ""
            print(f"    ✅ [{market_name(b.market)}] {b.selection} @ {b.best_odds:.2f} ({b.bookmaker}) | "
                  f"model {fmt_pct(b.model_prob)} | trg {fmt_pct(b.market_prob)} | EV {b.edge:+.1%} | "
                  f"vložek {b.kelly_stake:.1%}{warn}")
            if b.note:
                print(f"       ↳ {b.note}")

    if results:
        csv_path, md_path = write_reports(Path(args.izhod), results, all_value)
        print(f"\nSkupaj value betov: {len(all_value)}\nPoročilo: {md_path}\nCSV: {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
