"""CLI: python -m value_bot.main [--analize mapa] [--sport soccer_epl,...]"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import datetime
from pathlib import Path

from .odds_api import Event, OddsApiError, fetch_odds, load_odds_file, parse_events
from .matcher import match_event
from .value import ValueBet, find_value_bets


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
    ap = argparse.ArgumentParser(description="Value bet bot: analiza tekme + kvote -> value beti")
    ap.add_argument("--analize", default="analize", help="Mapa z analizami (.txt/.md), ena datoteka na tekmo")
    ap.add_argument("--sport", default=os.getenv("SPORTS", "soccer_epl"),
                    help="Ključi športov The Odds API, ločeni z vejico (npr. soccer_epl,basketball_nba)")
    ap.add_argument("--regions", default=os.getenv("ODDS_REGIONS", "eu"), help="Regije stavnic (eu, uk, us, au)")
    ap.add_argument("--min-edge", type=float, default=float(os.getenv("MIN_EDGE", "0.03")),
                    help="Minimalni EV za value bet (0.03 = 3 %%)")
    ap.add_argument("--max-odds", type=float, default=10.0, help="Ignoriraj kvote nad to vrednostjo")
    ap.add_argument("--kelly", type=float, default=float(os.getenv("KELLY_FRACTION", "0.25")),
                    help="Delež Kellyja za vložek (0.25 = četrtinski Kelly)")
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"],
                    help="Kako temeljito Claude razmišlja")
    ap.add_argument("--odds-file", help="Namesto API-ja preberi kvote iz JSON datoteke (za testiranje)")
    ap.add_argument("--izhod", default="porocila", help="Mapa za poročila (CSV + Markdown)")
    return ap.parse_args(argv)


def load_events(args: argparse.Namespace) -> list[Event]:
    if args.odds_file:
        return parse_events(load_odds_file(args.odds_file))
    api_key = os.getenv("ODDS_API_KEY")
    if not api_key:
        sys.exit("Manjka ODDS_API_KEY (nastavi ga v .env ali kot okoljsko spremenljivko).")
    raw: list[dict] = []
    for sport in [s.strip() for s in args.sport.split(",") if s.strip()]:
        try:
            data, usage = fetch_odds(api_key, sport, regions=args.regions)
        except OddsApiError as e:
            print(f"[!] {e}")
            continue
        print(f"[i] {sport}: {len(data)} tekem (preostala kvota API: {usage['remaining']})")
        raw.extend(data)
    return parse_events(raw)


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
                    "fer_kvota", "ev", "vlozek_bankroll", "opozorilo"])
        for b in all_value:
            w.writerow([b.event, b.commence_time, b.market, b.selection, f"{b.best_odds:.2f}", b.bookmaker,
                        f"{b.model_prob:.4f}", "" if b.market_prob is None else f"{b.market_prob:.4f}",
                        f"{b.fair_odds:.2f}", f"{b.edge:.4f}", f"{b.kelly_stake:.4f}", b.warning])

    md = [f"# Value beti – {datetime.now():%d.%m.%Y %H:%M}", ""]
    for r in results:
        md.append(f"## {r['event'].label}  ({r['event'].commence_time})")
        md.append(f"*Analiza:* `{r['file']}` · *zaupanje:* {r['assessment'].confidence}")
        md.append("")
        md.append(r["assessment"].summary)
        if r["assessment"].key_factors:
            md.append("")
            md += [f"- {k}" for k in r["assessment"].key_factors]
        md.append("")
        if r["value"]:
            md.append("| Stava | Kvota | Stavnica | Model | Trg | Fer kvota | EV | Vložek |")
            md.append("|---|---|---|---|---|---|---|---|")
            for b in r["value"]:
                warn = f" ⚠ {b.warning}" if b.warning else ""
                md.append(f"| {b.selection}{warn} | {b.best_odds:.2f} | {b.bookmaker} | {fmt_pct(b.model_prob)} | "
                          f"{fmt_pct(b.market_prob)} | {b.fair_odds:.2f} | {b.edge:+.1%} | {b.kelly_stake:.1%} |")
        else:
            md.append("_Ni value beta za to tekmo._")
        md.append("")
    md_path.write_text("\n".join(md), encoding="utf-8")
    return csv_path, md_path


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)

    analysis_dir = Path(args.analize)
    files = sorted(p for p in analysis_dir.glob("*") if p.suffix.lower() in {".txt", ".md"})
    if not files:
        sys.exit(f"V mapi '{analysis_dir}' ni analiz (.txt/.md).")

    events = load_events(args)
    if not events:
        sys.exit("Ni tekem s kvotami.")

    from .analyzer import Analyzer  # uvoz šele tu, da --help deluje brez paketa anthropic
    analyzer = Analyzer(effort=args.effort)

    results: list[dict] = []
    all_value: list[ValueBet] = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        event = match_event(f"{path.stem.replace('_', ' ')} {text[:600]}", events)
        if event is None:
            print(f"[!] {path.name}: ne najdem tekme v kvotah – preskakujem "
                  "(v prvo vrstico napiši 'Domači - Gostje').")
            continue
        print(f"[>] {path.name} -> {event.label} ... analiziram")
        try:
            assessment = analyzer.assess(event, text)
        except Exception as e:  # ena napaka ne ustavi ostalih tekem
            print(f"[!] {event.label}: napaka pri analizi: {e}")
            continue
        value, _ = find_value_bets(event, assessment.selections, min_edge=args.min_edge,
                                   max_odds=args.max_odds, kelly_fraction=args.kelly)
        results.append({"file": path.name, "event": event, "assessment": assessment, "value": value})
        all_value.extend(value)

        print(f"    zaupanje: {assessment.confidence} | {assessment.summary}")
        if not value:
            print("    ni value beta")
        for b in value:
            warn = f"  ⚠ {b.warning}" if b.warning else ""
            print(f"    ✅ {b.selection:<22} @ {b.best_odds:.2f} ({b.bookmaker})  model {fmt_pct(b.model_prob)} "
                  f"| trg {fmt_pct(b.market_prob)} | EV {b.edge:+.1%} | vložek {b.kelly_stake:.1%} bankrolla{warn}")

    if results:
        csv_path, md_path = write_reports(Path(args.izhod), results, all_value)
        print(f"\nSkupaj value betov: {len(all_value)}\nPoročilo: {md_path}\nCSV: {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
