# moj-projekt – Value bet bot

Bot prebere tvojo **analizo tekme**, iz **The Odds API** potegne **vse stave, ki jih stavnica (privzeto bet365) ponuja za tekmo**: 1X2, goli, oba dasta gol, koti, kartoni, strelci, streli in streli v okvir igralcev, asistence, polčasi, hendikepi ... **Claude** na podlagi analize oceni realno verjetnost za vsako stavo, bot pa izpiše **value bete** (stave, kjer je kvota višja od fer kvote).

## Kako deluje

1. V mapo `analize/` daš eno `.txt` ali `.md` datoteko na tekmo. V prvo vrstico napiši `Domači - Gostje`.
2. Bot prenese seznam prihajajočih tekem za izbrane lige in vsako analizo poveže s tekmo (po imenih ekip).
3. Samo za povezane tekme vpraša, katere trge ima stavnica (`/events/{id}/markets`), in prenese kvote za **vse** te trge (`/events/{id}/odds`).
4. Claude (`claude-opus-5-5`) dobi analizo in seznam vseh stav (s kvoto in tržno verjetnostjo brez marže) ter za vsako vrne svojo oceno in kratek razlog.
5. Za vsak izid bot vzame **najboljšo kvoto** med stavnicami in izračuna:
   - **EV** = verjetnost × kvota − 1 (value bet, če je EV ≥ `MIN_EDGE`, privzeto 3 %)
   - **fer kvoto** = 1 / verjetnost
   - **vložek** po četrtinskem Kellyju (največ 5 % bankrolla)
   - opozorilo, če se model od trga razlikuje za več kot 15 odstotnih točk
6. Rezultat izpiše v terminal in shrani v `porocila/` (Markdown + CSV).

## Aplikacija za Mac (najlažje)

1. Na GitHubu odpri **Releases → Value Bot (Mac)** in prenesi `ValueBot-mac.zip`. Razširi ga in premakni **Value Bot** v mapo Applications.
2. Ob prvem zagonu: desni klik na aplikacijo → **Odpri** → **Odpri** (aplikacija ni podpisana pri Applu, zato jo macOS sicer zavrne).
3. V **Nastavitvah** vpiši ključa za The Odds API in Claude API (shranita se samo na tvojem Macu).
4. Izberi dan (npr. **Jutri**) in lige, klikni **Naloži tekme**, izberi tekme in klikni **Analiziraj**.

Za vsako tekmo aplikacija pobere vse kvote stavnice, Claude na spletu zbere statistiko (FBref, Understat, Transfermarkt …), aplikacija izračuna model (Dixon-Coles, Elo, koti, streli, kartoni, igralci) in Claude ga primerja s kvotami. Rezultat je ena tabela value betov za vse tekme; izvoziš jo v CSV (mapa Prenosi).

Iz izvorne kode: `pip install -r requirements-app.txt` in `python run_app.py`.

## Jutrišnje tekme top 5 lig z Matchday Analitik

1. V [Matchday Analitik](https://claude.ai/artifact/RDbR9At5bkH8TMgUXy4qdC) (v namizni aplikaciji Claude) za vsako jutrišnjo tekmo vpiši ekipi, klikni **Poišči vse podatke** in nato **Shrani**.
2. Na nadzorni plošči v okvirju **Izvoz za value bota** izberi jutrišnji datum in klikni **Izvozi shranjene tekme za ta dan**. Dobiš `analize_YYYY-MM-DD.md` z vsemi tekmami.
3. Datoteko daj v mapo `analize/` in poženi:

```bash
python -m value_bot.main --datum jutri
```

Bot privzeto preveri top 5 lig (Premier League, La Liga, Serie A, Bundesliga, Ligue 1) in vse trge bet365. Verjetnosti modela iz izvoza Claude uporabi kot glavni vhod in jih uteži s trgom.

## Namestitev

```bash
pip install -r requirements.txt
```

```bash
cp .env.example .env
```

V `.env` vpiši:
- `ODDS_API_KEY` – ključ s [the-odds-api.com](https://the-odds-api.com) (brezplačni paket ima 500 zahtevkov na mesec)
- `ANTHROPIC_API_KEY` – ključ s [platform.claude.com](https://platform.claude.com)

`.env` je v `.gitignore`, zato se ključi ne commitajo.

## Uporaba

```bash
python -m value_bot.main
```

Z izbiro lig, stavnic in strožjim pragom:

```bash
python -m value_bot.main --sport soccer_epl,soccer_italy_serie_a --bookmakers bet365,pinnacle --min-edge 0.05
```

Test brez porabe API kvote za kvote (Claude se še vedno kliče):

```bash
python -m value_bot.main --odds-file tests/sample_odds.json
```

Pogosti ključi lig: `soccer_epl`, `soccer_spain_la_liga`, `soccer_italy_serie_a`, `soccer_germany_bundesliga`, `soccer_france_ligue_one`, `soccer_uefa_champs_league`, `basketball_nba`, `basketball_euroleague`, `icehockey_nhl`, `tennis_atp_*`. Celoten seznam: `GET https://api.the-odds-api.com/v4/sports?apiKey=...`

Samo izbrani trgi namesto vseh (varčuje s kvoto API):

```bash
python -m value_bot.main --markets h2h,totals,btts,alternate_totals_corners,player_shots_on_target
```

Vse možnosti: `python -m value_bot.main --help`

## Pomembno o kvotah in trgih

- Bot vzame **točno tiste trge, ki jih The Odds API vrne** za bet365 pri dani tekmi. Če bet365 ali kakšen trg (npr. streli igralcev) v The Odds API ni na voljo, ga bot ne more oceniti. Izpiše, koliko trgov je našel, da vidiš, kaj je pokrito.
- Vsak trg stane kvoto API: zahtevek za kvote tekme se zaračuna po številu trgov. Zato bot kvote prenaša **samo za tekme, za katere imaš analizo**. Preostanek kvote izpiše na koncu.
- Pri enostranskih trgih (npr. strelec kadarkoli, kjer je samo »Yes«) tržne verjetnosti brez marže ni mogoče izračunati, zato je v stolpcu »trg« pomišljaj.

## Testi

```bash
python -m pytest -q tests
```

## Opozorilo

Ocene verjetnosti so dobre le toliko, kolikor je dobra analiza. Spremljaj rezultate (CSV) in preveri, ali je model dolgoročno kalibriran, preden stavi večje zneske. Stavi odgovorno.
