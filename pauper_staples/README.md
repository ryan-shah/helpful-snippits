# Pauper Staples → priced spreadsheet

Scrapes the full Pauper staples list from
[MTGGoldfish](https://www.mtggoldfish.com/format-staples/pauper/) (every category:
Cards Overall, Creatures, Spells, Lands — 50 cards each), looks up every paper
printing of every staple on the [Scryfall API](https://scryfall.com/docs/api),
and writes CSVs plus two `.xlsx` workbooks — one organised by staples category,
one with a tab per MTG set.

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
| `--min-cards-per-set` | `3` | staples a set needs to earn its own tab (`1` = a tab for every set); the rest share an `Other Sets` tab |

Scryfall requests are paced at ~3/sec with exponential backoff on 429s, per their
API guidelines.

## Output

* `pauper_staples_<category>.csv` — one row **per card printing**: rank, % of decks,
  avg copies played, set, collector number, rarity, and USD / USD foil / USD etched.
* `pauper_staples_summary.csv` — one row **per card per category**, with the cheapest
  common printing, cheapest printing overall, and the priciest one.
* `pauper_staples.xlsx` — all of the above as one workbook (`About`, `Summary`, then a
  sheet per category), with frozen headers, autofilters and currency formatting.
* `pauper_staples_by_set.xlsx` — **a tab per MTG set**, each listing that set's staples ranked
  by how many Pauper decks play them, with the price of the cheapest printing in that set.
  Opens on a `Summary` tab (context, headline numbers, and an index of all ~233 sets) followed
  by a `Cards` tab ranking every staple once.
* `pauper_staples_by_set.csv` — the same set/card pairs in flat long form.

## Notes

* Prices are Scryfall's latest USD market prices (TCGplayer-derived); blank means no
  price on file for that printing.
* Pauper legality is card-level — any printing of a legal card is legal to play — so the
  `Common (Pauper-Legal Printing)` column flags which printings were actually printed at
  common, which is usually what you want to buy.
* Cards are ranked across categories by `% of decks`, which MTGGoldfish measures the same way
  in every category; the `Categories` column keeps its per-category ranks (`Spells #12`).
* Basic lands are ranked on the `Cards` tab but left off the set tabs — nearly every set prints
  them, so they would pad out all 233 tabs with the same five near-free cards.
* The set workbook holds computed values rather than cross-sheet formulas: it is regenerated
  end-to-end by this script, and formulas written by openpyxl carry no cached values.
* `!"Name"` searches also match double-faced cards whose *back* face shares the name
  (e.g. the Final Fantasy DFC whose back is Brainstorm); those are filtered out.
