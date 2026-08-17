# Pauper Staples → priced spreadsheet

Scrapes the full Pauper staples list from
[MTGGoldfish](https://www.mtggoldfish.com/format-staples/pauper/) (every category:
Cards Overall, Creatures, Spells, Lands — 50 cards each), looks up every paper
printing of every staple on the [Scryfall API](https://scryfall.com/docs/api),
and writes CSVs plus a combined `.xlsx`.

## Run

```bash
pip install requests openpyxl
python3 pauper_staples.py --outdir out
```

Options:

| flag | default | meaning |
| --- | --- | --- |
| `--outdir` | `out` | where the CSVs / xlsx land |
| `--cache-dir` | `.cache` | on-disk cache of HTML + Scryfall JSON |
| `--refresh` | off | ignore the cache and re-fetch everything (use this for fresh prices) |
| `--basic-land-printings` | `15` | cheapest N printings kept per basic land (`0` = all ~790) |

Scryfall requests are paced at ~3/sec with exponential backoff on 429s, per their
API guidelines.

## Output

* `pauper_staples_<category>.csv` — one row **per card printing**: rank, % of decks,
  avg copies played, set, collector number, rarity, and USD / USD foil / USD etched.
* `pauper_staples_summary.csv` — one row **per card per category**, with the cheapest
  common printing, cheapest printing overall, and the priciest one.
* `pauper_staples.xlsx` — all of the above as one workbook (`About`, `Summary`, then a
  sheet per category), with frozen headers, autofilters and currency formatting.

## Notes

* Prices are Scryfall's latest USD market prices (TCGplayer-derived); blank means no
  price on file for that printing.
* Pauper legality is card-level — any printing of a legal card is legal to play — so the
  `Common (Pauper-Legal Printing)` column flags which printings were actually printed at
  common, which is usually what you want to buy.
* `!"Name"` searches also match double-faced cards whose *back* face shares the name
  (e.g. the Final Fantasy DFC whose back is Brainstorm); those are filtered out.
