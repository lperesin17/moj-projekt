"""Lokalni strežnik aplikacije Value Bot (samo 127.0.0.1, zaščiten z naključnim žetonom)."""

from __future__ import annotations

import csv
import io
import json
import os
import secrets
import sys
import threading
import time
import traceback
from dataclasses import asdict
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from value_bot.pipeline import LEAGUES, TZ, Fixture, analyze_fixture, list_fixtures
from value_bot.odds_api import OddsClient

APP_NAME = "ValueBot"


def resource_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)  # PyInstaller
    return Path(base) / "app" if base else Path(__file__).parent


def data_dir() -> Path:
    if sys.platform == "darwin":
        d = Path.home() / "Library" / "Application Support" / APP_NAME
    elif os.name == "nt":
        d = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
    else:
        d = Path.home() / ".valuebot"
    d.mkdir(parents=True, exist_ok=True)
    return d


DEFAULT_SETTINGS = {
    "odds_api_key": "", "anthropic_api_key": "", "bookmakers": "bet365", "regions": "uk,eu",
    "leagues": list(LEAGUES), "min_edge": 0.03, "max_odds": 15.0, "kelly": 0.25, "bankroll": 1000.0,
    "markets": "all", "effort": "high",
}


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.cfg_path = root / "config.json"
        self.results_dir = root / "rezultati"
        self.results_dir.mkdir(exist_ok=True)
        self.lock = threading.Lock()

    def settings(self) -> dict:
        s = dict(DEFAULT_SETTINGS)
        try:
            s.update(json.loads(self.cfg_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
        return s

    def save_settings(self, patch: dict) -> dict:
        with self.lock:
            s = self.settings()
            for k, v in patch.items():
                if k not in DEFAULT_SETTINGS:
                    continue
                if k.endswith("_api_key"):
                    v = str(v).strip()
                    if not v:
                        continue  # prazno polje = ključ ostane
                elif k == "leagues":
                    v = [x for x in v if x in LEAGUES] or list(LEAGUES)
                elif isinstance(DEFAULT_SETTINGS[k], float):
                    try:
                        v = float(v)
                    except (TypeError, ValueError):
                        continue
                else:
                    v = str(v).strip()
                s[k] = v
            self.cfg_path.write_text(json.dumps(s, indent=2), encoding="utf-8")
            try:
                os.chmod(self.cfg_path, 0o600)
            except OSError:
                pass
            return s

    def public_settings(self) -> dict:
        s = self.settings()
        for k in ("odds_api_key", "anthropic_api_key"):
            v = s[k]
            s[k] = ("••••" + v[-4:]) if v else ""
        return s

    def save_results(self, job: dict) -> None:
        name = datetime.now(TZ).strftime("%Y-%m-%d_%H%M") + ".json"
        (self.results_dir / name).write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")

    def last_results(self) -> dict | None:
        files = sorted(self.results_dir.glob("*.json"))
        if not files:
            return None
        try:
            return json.loads(files[-1].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None


class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"running": False, "log": [], "results": [], "done": 0, "total": 0,
                      "current": "", "started": "", "finished": ""}
        self.stop = threading.Event()

    def snapshot(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.state))

    def log(self, msg: str) -> None:
        with self.lock:
            self.state["log"].append(f"{datetime.now(TZ):%H:%M:%S} {msg}")
            self.state["log"] = self.state["log"][-400:]


def make_clients(s: dict):
    import anthropic
    from value_bot.analyzer import Analyzer
    from value_bot.research import Researcher

    client = anthropic.Anthropic(api_key=s["anthropic_api_key"], max_retries=4)
    odds = OddsClient(s["odds_api_key"], regions=s["regions"], bookmakers=s["bookmakers"])
    return odds, Researcher(client=client, effort="medium"), Analyzer(client=client, effort=s["effort"])


def run_job(job: Job, store: Store, fixtures: list[Fixture]) -> None:
    s = store.settings()
    try:
        odds, researcher, analyzer = make_clients(s)
    except Exception as e:  # noqa: BLE001
        job.log(f"Napaka pri zagonu: {e}")
        with job.lock:
            job.state["running"] = False
        return
    for fx in fixtures:
        if job.stop.is_set():
            job.log("Ustavljeno.")
            break
        label = f"{fx.home} - {fx.away}"
        with job.lock:
            job.state["current"] = label
        job.log(f"▶ {label} ({fx.league}, {fx.kickoff})")
        try:
            res = analyze_fixture(fx, odds, researcher, analyzer, min_edge=s["min_edge"], max_odds=s["max_odds"],
                                  kelly_fraction=s["kelly"], markets=s["markets"],
                                  log=lambda m, l=label: job.log(f"  {m}"))
            out = asdict(res)
        except Exception as e:  # noqa: BLE001 – ena tekma ne ustavi ostalih
            job.log(f"  ✕ napaka: {e}")
            traceback.print_exc()
            out = {"fixture": asdict(fx), "status": "napaka", "error": str(e), "value_bets": []}
        with job.lock:
            job.state["results"].append(out)
            job.state["done"] += 1
    job.log(f"Preostala kvota The Odds API: {odds.remaining}")
    with job.lock:
        job.state["running"] = False
        job.state["current"] = ""
        job.state["finished"] = datetime.now(TZ).isoformat(timespec="seconds")
        snap = json.loads(json.dumps(job.state))
    store.save_results(snap)


def results_csv(state: dict, bankroll: float) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["tekma", "liga", "zacetek", "trg", "stava", "kvota", "stavnica", "model_p", "trg_p",
                "fer_kvota", "ev", "vlozek_%", "vlozek_eur", "razlog", "opozorilo"])
    for r in state.get("results", []):
        fx = r["fixture"]
        for b in r.get("value_bets", []):
            w.writerow([f"{fx['home']} - {fx['away']}", fx["league"], fx["kickoff"], b["market"], b["selection"],
                        f"{b['odds']:.2f}", b["bookmaker"], f"{b['model_prob']:.4f}",
                        "" if b["market_prob"] is None else f"{b['market_prob']:.4f}", f"{b['fair_odds']:.2f}",
                        f"{b['edge']:.4f}", f"{b['stake'] * 100:.2f}", f"{b['stake'] * bankroll:.2f}",
                        b["note"], b["warning"]])
    return buf.getvalue()


def make_handler(store: Store, job: Job, token: str, port_ref: dict):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # tiho
            pass

        # --- pomožne ---
        def _ok_host(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _authed(self) -> bool:
            return self._ok_host() and secrets.compare_digest(self.headers.get("X-Token", ""), token)

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                return {}
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                return {}

        # --- GET ---
        def do_GET(self):
            u = urlparse(self.path)
            if not self._ok_host():
                return self._send(403, b"forbidden", "text/plain")
            if u.path in ("/", "/index.html"):
                html = (resource_dir() / "static" / "index.html").read_text(encoding="utf-8")
                return self._send(200, html.replace("__TOKEN__", token).encode(), "text/html; charset=utf-8",
                                  {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"})
            if u.path == "/api/health":
                return self._json({"ok": True})
            if not self._authed():
                return self._json({"error": "unauthorized"}, 401)
            q = parse_qs(u.query)
            if u.path == "/api/settings":
                return self._json(store.public_settings())
            if u.path == "/api/fixtures":
                s = store.settings()
                if not s["odds_api_key"]:
                    return self._json({"error": "Najprej v nastavitvah vpiši ključ za The Odds API."}, 400)
                day_s = (q.get("day") or [""])[0]
                try:
                    day = date.fromisoformat(day_s) if day_s else datetime.now(TZ).date() + timedelta(days=1)
                except ValueError:
                    return self._json({"error": "Napačen datum."}, 400)
                leagues = [x for x in (q.get("leagues") or [",".join(s["leagues"])])[0].split(",") if x in LEAGUES]
                odds = OddsClient(s["odds_api_key"], regions=s["regions"], bookmakers=s["bookmakers"])
                fx, errors = list_fixtures(odds, day, leagues or list(LEAGUES))
                return self._json({"day": day.isoformat(), "fixtures": [asdict(f) for f in fx], "errors": errors})
            if u.path == "/api/job":
                snap = job.snapshot()
                if not snap["results"] and not snap["running"]:
                    snap = store.last_results() or snap
                    snap["running"] = False
                return self._json(snap)
            if u.path == "/api/export.csv":
                snap = job.snapshot()
                if not snap["results"]:
                    snap = store.last_results() or snap
                body = results_csv(snap, store.settings()["bankroll"]).encode("utf-8-sig")
                return self._send(200, body, "text/csv; charset=utf-8",
                                  {"Content-Disposition": f'attachment; filename="value_beti_{date.today()}.csv"'})
            return self._json({"error": "not found"}, 404)

        # --- POST ---
        def do_POST(self):
            if not self._authed():
                return self._json({"error": "unauthorized"}, 401)
            u = urlparse(self.path)
            body = self._body()
            if u.path == "/api/settings":
                store.save_settings(body)
                return self._json(store.public_settings())
            if u.path == "/api/run":
                s = store.settings()
                if not s["odds_api_key"] or not s["anthropic_api_key"]:
                    return self._json({"error": "V nastavitvah vpiši oba ključa."}, 400)
                with job.lock:
                    if job.state["running"]:
                        return self._json({"error": "Analiza že teče."}, 409)
                fixtures = []
                for f in body.get("fixtures", [])[:40]:
                    try:
                        fixtures.append(Fixture(**{k: str(f[k]) for k in Fixture.__dataclass_fields__}))
                    except (KeyError, TypeError):
                        continue
                if not fixtures:
                    return self._json({"error": "Izberi vsaj eno tekmo."}, 400)
                job.stop.clear()
                with job.lock:
                    job.state = {"running": True, "log": [], "results": [], "done": 0, "total": len(fixtures),
                                 "current": "", "started": datetime.now(TZ).isoformat(timespec="seconds"), "finished": ""}
                threading.Thread(target=run_job, args=(job, store, fixtures), daemon=True).start()
                return self._json({"ok": True})
            if u.path == "/api/export-save":
                snap = job.snapshot()
                if not snap["results"]:
                    snap = store.last_results() or snap
                downloads = Path.home() / "Downloads"
                folder = downloads if downloads.is_dir() else store.root
                path = folder / f"value_beti_{datetime.now(TZ):%Y-%m-%d_%H%M}.csv"
                path.write_text(results_csv(snap, store.settings()["bankroll"]), encoding="utf-8-sig")
                return self._json({"ok": True, "path": str(path)})
            if u.path == "/api/stop":
                job.stop.set()
                job.log("Ustavljam po trenutni tekmi …")
                return self._json({"ok": True})
            return self._json({"error": "not found"}, 404)

    return Handler


def start_server(port: int = 0, root: Path | None = None) -> tuple[ThreadingHTTPServer, str]:
    store = Store(root or data_dir())
    job = Job()
    token = secrets.token_urlsafe(24)
    port_ref: dict = {}
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(store, job, token, port_ref))
    port_ref["port"] = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/"
