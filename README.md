# moj-projekt – Value bet bot

Bot prebere tvojo **analizo tekme**, iz **The Odds API** potegne kvote vseh stavnic, **Claude** na podlagi analize oceni realne verjetnosti izidov, bot pa za vsako tekmo izpiše **value bete** (stave, kjer je kvota višja od fer kvote).

## Kako deluje

1. V mapo `analize/` daš eno `.txt` ali `.md` datoteko na tekmo. V prvo vrstico napiši `Domači - Gostje`.
2. Bot prenese kvote (trga 1X2 in Over/Under) za izbrane lige.
3. Vsako analizo poveže s tekmo (po imenih ekip).
4. Claude (`claude-opus-5-5`) dobi analizo in tržne verjetnosti brez marže ter vrne svojo oceno verjetnosti.
5. Za vsak izid bot vzame **najboljšo kvoto** med stavnicami in izračuna:
   - **EV** = verjetnost × kvota − 1 (value bet, če je EV ≥ `MIN_EDGE`, privzeto 3 %)
   - **fer kvoto** = 1 / verjetnost
   - **vložek** po četrtinskem Kellyju (največ 5 % bankrolla)
   - opozorilo, če se model od trga razlikuje za več kot 15 odstotnih točk
6. Rezultat izpiše v terminal in shrani v `porocila/` (Markdown + CSV).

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

Z izbiro lig in strožjim pragom:

```bash
python -m value_bot.main --sport soccer_epl,soccer_italy_serie_a --min-edge 0.05
```

Test brez porabe API kvote za kvote (Claude se še vedno kliče):

```bash
python -m value_bot.main --odds-file tests/sample_odds.json
```

Pogosti ključi lig: `soccer_epl`, `soccer_spain_la_liga`, `soccer_italy_serie_a`, `soccer_germany_bundesliga`, `soccer_france_ligue_one`, `soccer_uefa_champs_league`, `basketball_nba`, `basketball_euroleague`, `icehockey_nhl`, `tennis_atp_*`. Celoten seznam: `GET https://api.the-odds-api.com/v4/sports?apiKey=...`

Vse možnosti: `python -m value_bot.main --help`

## Testi

```bash
python -m pytest -q tests
```

## Opozorilo

Ocene verjetnosti so dobre le toliko, kolikor je dobra analiza. Spremljaj rezultate (CSV) in preveri, ali je model dolgoročno kalibriran, preden stavi večje zneske. Stavi odgovorno.
