#!/usr/bin/env python3
"""Build a priced spreadsheet of Pauper staples.

Pipeline:
  1. Scrape the full staples list for every category on MTGGoldfish
     (https://www.mtggoldfish.com/format-staples/pauper/).
  2. Look up every printing of every staple on the Scryfall API.
  3. Write one CSV per category (a row per card printing, priced in USD),
     a card-level summary CSV, and two .xlsx workbooks: one organised by
     staples category, one with a tab per MTG set.

Usage:
    python3 pauper_staples.py [--outdir out] [--cache-dir .cache] [--refresh]
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import date

import requests

import by_set

GOLDFISH_BASE = "https://www.mtggoldfish.com"
STAPLES_URL = f"{GOLDFISH_BASE}/format-staples/pauper"
SCRYFALL_SEARCH = "https://api.scryfall.com/cards/search"

# Categories are discovered from the landing page; this is the fallback order.
DEFAULT_CATEGORIES = [
    ("all", "Cards Overall"),
    ("creatures", "Creatures"),
    ("spells", "Spells"),
    ("lands", "Lands"),
]

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
SCRYFALL_UA = "pauper-staples-pricing/1.0 (personal spreadsheet build)"
SCRYFALL_DELAY = 0.35  # Scryfall asks for 50-100ms; go slower to dodge burst limits.


# --------------------------------------------------------------------------
# MTGGoldfish scraping
# --------------------------------------------------------------------------

@dataclass
class Staple:
    rank: int
    name: str
    printing_hint: str  # set code MTGGoldfish quotes the price from
    mana_cost: str
    pct_decks: str
    avg_played: str
    category: str


ROW_SPLIT_RE = re.compile(r"<tr>(.*?)</tr>", re.S)
RANK_RE = re.compile(r"<td class='text-end'>(\d+)</td>")
CARD_ID_ATTR_RE = re.compile(r'data-card-id="([^"]+)"')
COST_RE = re.compile(r"<td class='responsive-column'>(.*?)</td>", re.S)
TEXT_END_RE = re.compile(r"<td class='text-end'>([^<]*)</td>")
MANA_SYMBOL_RE = re.compile(r"ms ms-([a-z0-9]+) ms-cost")
# "Counterspell <borderless> [MH2]" / "Mountain <253> [THB]" / "Cast into the Fire [LTR] (F)"
CARD_ID_RE = re.compile(
    r"^(?P<name>.*?)(?:\s*<(?P<variant>[^>]*)>)?\s*(?:\[(?P<set>[^\]]*)\])?"
    r"(?:\s*\((?P<finish>[^)]*)\))?\s*$"
)


def fetch(session: requests.Session, url: str, cache_dir: str, refresh: bool) -> str:
    """GET a page, caching the body on disk so re-runs are cheap."""
    os.makedirs(cache_dir, exist_ok=True)
    key = re.sub(r"[^A-Za-z0-9]+", "_", url).strip("_")[-120:]
    path = os.path.join(cache_dir, key + ".html")
    if not refresh and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    resp = session.get(url, headers={"User-Agent": BROWSER_UA}, timeout=60)
    resp.raise_for_status()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(resp.text)
    return resp.text


def discover_categories(landing_html: str) -> list[tuple[str, str]]:
    """Pull the /full/<category> links off the landing page."""
    slugs = re.findall(r'href="/format-staples/pauper/full/([a-z_]+)"', landing_html)
    seen, out = set(), []
    labels = dict(DEFAULT_CATEGORIES)
    for slug in slugs:
        if slug in seen:
            continue
        seen.add(slug)
        out.append((slug, labels.get(slug, slug.replace("_", " ").title())))
    # Keep the familiar ordering, then anything new the site adds later.
    order = {slug: i for i, (slug, _) in enumerate(DEFAULT_CATEGORIES)}
    out.sort(key=lambda sl: (order.get(sl[0], 99), sl[0]))
    return out or DEFAULT_CATEGORIES


def parse_mana_cost(fragment: str) -> str:
    """Turn MTGGoldfish's <i class='ms ms-2'> icon soup into {2}{R} style text."""
    symbols = MANA_SYMBOL_RE.findall(fragment)
    return "".join("{%s}" % s.upper().replace("-", "/") for s in symbols)


def parse_card_id(card_id: str) -> tuple[str, str]:
    """Split MTGGoldfish's "Name <variant> [SET] (F)" id into (name, printing hint)."""
    m = CARD_ID_RE.match(card_id)
    if not m:
        return card_id.strip(), ""
    name = (m.group("name") or "").strip()
    hint = " ".join(
        bit for bit in (
            f"[{m.group('set')}]" if m.group("set") else "",
            f"<{m.group('variant')}>" if m.group("variant") else "",
            f"({m.group('finish')})" if m.group("finish") else "",
        ) if bit
    )
    return name, hint


def parse_category(page_html: str, category: str) -> list[Staple]:
    """Parse a staples table. The lands table omits the mana-cost column."""
    staples: list[Staple] = []
    body = page_html[page_html.find("table-staples"):]
    body = body[: body.find("</table>")]
    for chunk in ROW_SPLIT_RE.findall(body):
        card_id_m = CARD_ID_ATTR_RE.search(chunk)
        rank_m = RANK_RE.search(chunk)
        if not card_id_m or not rank_m:
            continue
        numbers = [html.unescape(v).strip() for v in TEXT_END_RE.findall(chunk)]
        cost_m = COST_RE.search(chunk)
        name, hint = parse_card_id(html.unescape(card_id_m.group(1)))
        staples.append(
            Staple(
                rank=int(rank_m.group(1)),
                name=name,
                printing_hint=hint,
                mana_cost=parse_mana_cost(cost_m.group(1)) if cost_m else "",
                pct_decks=numbers[-2] if len(numbers) >= 3 else "",
                avg_played=numbers[-1] if len(numbers) >= 3 else "",
                category=category,
            )
        )
    return staples


def scrape_staples(session, cache_dir, refresh):
    landing = fetch(session, STAPLES_URL + "/", cache_dir, refresh)
    categories = discover_categories(landing)
    result: dict[str, tuple[str, list[Staple]]] = {}
    for slug, label in categories:
        page = fetch(session, f"{STAPLES_URL}/full/{slug}", cache_dir, refresh)
        rows = parse_category(page, label)
        if not rows:
            print(f"  !! no rows parsed for category {slug}", file=sys.stderr)
        result[slug] = (label, rows)
        print(f"  {label:<14} {len(rows)} cards")
    return result


# --------------------------------------------------------------------------
# Scryfall lookups
# --------------------------------------------------------------------------

@dataclass
class CardData:
    name: str
    type_line: str = ""
    colors: str = ""
    cmc: str = ""
    pauper_legal: str = ""
    rarities: str = ""
    printings: list[dict] = field(default_factory=list)
    error: str = ""


def scryfall_get(session, url, attempts=6):
    """GET with Scryfall's requested pacing, backing off when rate limited."""
    delay = 5.0
    for attempt in range(attempts):
        resp = session.get(
            url,
            headers={"User-Agent": SCRYFALL_UA, "Accept": "application/json"},
            timeout=60,
        )
        time.sleep(SCRYFALL_DELAY)
        if resp.status_code not in (429, 500, 502, 503, 504):
            return resp
        if attempt == attempts - 1:
            return resp
        time.sleep(delay)
        delay *= 2
    return resp


def scryfall_prints(session, name, cache_dir, refresh) -> CardData:
    os.makedirs(cache_dir, exist_ok=True)
    key = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
    path = os.path.join(cache_dir, f"scryfall_{key}.json")
    if not refresh and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            payload = json.load(fh)
    else:
        query = f'!"{name}" game:paper'
        params = {"q": query, "unique": "prints", "order": "released", "dir": "desc"}
        cards, url = [], f"{SCRYFALL_SEARCH}?{urllib.parse.urlencode(params)}"
        payload = {"data": cards, "error": ""}
        while url:
            resp = scryfall_get(session, url)
            if resp.status_code == 404:
                payload["error"] = "not found on Scryfall"
                break
            if not resp.ok:
                payload["error"] = f"Scryfall HTTP {resp.status_code}"
                break
            body = resp.json()
            cards.extend(body.get("data", []))
            url = body.get("next_page")
        if payload["error"] != "not found on Scryfall" and not payload["error"]:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
        elif payload["error"] == "not found on Scryfall":
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)  # a genuine miss is worth caching

    card = CardData(name=name, error=payload.get("error", ""))
    rarities = []
    # `!"Name"` also matches double-faced cards whose *back* face has that name
    # (e.g. the Final Fantasy DFC whose back is Brainstorm) - drop those.
    matches = [c for c in payload.get("data", [])
               if (c.get("name") or "").split(" // ")[0].strip().lower() == name.lower()]
    if payload.get("data") and not matches:
        matches = payload["data"]
    for c in matches:
        if not card.type_line:
            card.type_line = c.get("type_line", "")
            card.colors = "".join(c.get("colors") or []) or "C"
            card.cmc = c.get("cmc", "")
            card.pauper_legal = (c.get("legalities") or {}).get("pauper", "")
        prices = c.get("prices") or {}
        rarities.append(c.get("rarity", ""))
        card.printings.append(
            {
                "set_code": (c.get("set") or "").upper(),
                "set_name": c.get("set_name", ""),
                "set_type": c.get("set_type", ""),
                "released_at": c.get("released_at", ""),
                "collector_number": c.get("collector_number", ""),
                "rarity": c.get("rarity", ""),
                "promo": "yes" if c.get("promo") else "",
                "usd": prices.get("usd"),
                "usd_foil": prices.get("usd_foil"),
                "usd_etched": prices.get("usd_etched"),
                "scryfall_uri": c.get("scryfall_uri", ""),
            }
        )
    card.rarities = ", ".join(sorted(set(r for r in rarities if r)))
    return card


def trim_basic_lands(card, limit):
    """Basic lands have 700+ printings; keep only the cheapest handful."""
    if limit <= 0 or not card.type_line.startswith("Basic Land"):
        return card.printings
    priced = [p for p in card.printings if as_price(p["usd"]) is not None]
    unpriced = [p for p in card.printings if as_price(p["usd"]) is None]
    keep = sorted(priced, key=lambda p: as_price(p["usd"]))[:limit] or unpriced[:limit]
    return sorted(keep, key=lambda p: p["released_at"], reverse=True)


def as_price(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def cheapest(printings, common_only=True):
    """Cheapest non-foil printing, preferring commons (what you actually play)."""
    pool = [p for p in printings if as_price(p["usd"]) is not None]
    if common_only:
        commons = [p for p in pool if p["rarity"] == "common"]
        pool = commons or pool
    if not pool:
        return None
    return min(pool, key=lambda p: as_price(p["usd"]))


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------

PRINTING_HEADER = [
    "Rank", "Card", "Mana Cost", "Type", "% of Decks", "Avg # Played",
    "Pauper Legal", "Set Code", "Set Name", "Set Type", "Released",
    "Collector #", "Rarity", "Common (Pauper-Legal Printing)", "Promo",
    "USD", "USD Foil", "USD Etched", "Scryfall URI",
]

SUMMARY_HEADER = [
    "Category", "Rank", "Card", "Mana Cost", "Type", "Colors", "MV",
    "% of Decks", "Avg # Played", "Pauper Legal", "Printings",
    "Common Printings", "Cheapest Common Set", "Cheapest USD (Common)",
    "Cheapest USD (Any Printing)", "Most Expensive USD", "Scryfall URI",
]


def printing_rows(staples, cards):
    rows = []
    for st in staples:
        card = cards[st.name]
        if not card.printings:
            rows.append([
                st.rank, st.name, st.mana_cost, "", st.pct_decks, st.avg_played,
                card.error or "unknown", "", "", "", "", "", "", "", "",
                None, None, None, "",
            ])
            continue
        for p in card.printings:
            rows.append([
                st.rank, st.name, st.mana_cost, card.type_line, st.pct_decks,
                st.avg_played, card.pauper_legal, p["set_code"], p["set_name"],
                p["set_type"], p["released_at"], p["collector_number"],
                p["rarity"], "yes" if p["rarity"] == "common" else "",
                p["promo"], as_price(p["usd"]), as_price(p["usd_foil"]),
                as_price(p["usd_etched"]), p["scryfall_uri"],
            ])
    return rows


def summary_rows(label, staples, cards):
    rows = []
    for st in staples:
        card = cards[st.name]
        commons = [p for p in card.printings if p["rarity"] == "common"]
        best_common = cheapest(card.printings, common_only=True)
        best_any = cheapest(card.printings, common_only=False)
        priced = [as_price(p["usd"]) for p in card.printings if as_price(p["usd"])]
        rows.append([
            label, st.rank, st.name, st.mana_cost, card.type_line, card.colors,
            card.cmc, st.pct_decks, st.avg_played, card.pauper_legal or card.error,
            len(card.printings), len(commons),
            f'{best_common["set_name"]} ({best_common["set_code"]})' if best_common else "",
            as_price(best_common["usd"]) if best_common else None,
            as_price(best_any["usd"]) if best_any else None,
            max(priced) if priced else None,
            card.printings[0]["scryfall_uri"] if card.printings else "",
        ])
    return rows


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    print(f"  wrote {path} ({len(rows)} rows)")


def write_xlsx(path, sheets, generated_on):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor="1F3864")
    head_font = Font(color="FFFFFF", bold=True)

    for title, (header, rows) in sheets.items():
        ws = wb.create_sheet(title[:31])
        ws.append(header)
        for row in rows:
            ws.append(row)
        for col, name in enumerate(header, start=1):
            cell = ws.cell(row=1, column=col)
            cell.fill, cell.font = head_fill, head_font
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            width = max(len(str(name)) + 2, 10)
            sample = [r[col - 1] for r in rows[:400] if len(r) >= col]
            if sample:
                width = max(width, min(42, max(len(str(v or "")) for v in sample) + 2))
            ws.column_dimensions[get_column_letter(col)].width = width
            if "USD" in name:
                for r in range(2, ws.max_row + 1):
                    ws.cell(row=r, column=col).number_format = '"$"#,##0.00'
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(header))}{ws.max_row}"

    notes = wb.create_sheet("About")
    for line in [
        ["Pauper Staples with USD Pricing"],
        [],
        ["Generated", generated_on],
        ["Staples source", STAPLES_URL + "/ (full list for every category)"],
        ["Pricing source", "Scryfall API (prices.usd / usd_foil / usd_etched)"],
        [],
        ["Sheet", "Contents"],
        ["Summary", "One row per staple per category, with cheapest printing"],
        ["<Category>", "One row per printing of each staple in that category"],
        [],
        ["Notes"],
        ["Prices are Scryfall's latest USD (TCGplayer-derived) market prices; blank means no price on file."],
        ["'Common (Pauper-Legal Printing)' flags printings actually printed at common."],
        ["Pauper legality is card-level: any printing of a legal card is legal to play."],
        ["Basic lands are trimmed to their cheapest printings; rerun with --basic-land-printings 0 for all of them."],
    ]:
        notes.append(line)
    notes["A1"].font = Font(bold=True, size=14)
    notes.column_dimensions["A"].width = 34
    notes.column_dimensions["B"].width = 96
    wb.move_sheet(notes, offset=-len(wb.sheetnames) + 1)
    wb.save(path)
    print(f"  wrote {path} ({len(sheets) + 1} sheets)")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--outdir", default="out")
    ap.add_argument("--cache-dir", default=".cache")
    ap.add_argument("--refresh", action="store_true", help="ignore cached responses")
    ap.add_argument("--basic-land-printings", type=int, default=15,
                    help="cheapest N printings to keep for basic lands (0 = all)")
    ap.add_argument("--min-cards-per-set", type=int, default=3,
                    help="a set needs this many staples to get its own tab "
                         "(1 = a tab for every set; the rest share 'Other Sets')")
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    session = requests.Session()

    print("Scraping MTGGoldfish pauper staples...")
    categories = scrape_staples(session, args.cache_dir, args.refresh)

    names = sorted({s.name for _, rows in categories.values() for s in rows})
    print(f"Looking up {len(names)} unique cards on Scryfall...")
    cards: dict[str, CardData] = {}
    for i, name in enumerate(names, 1):
        cards[name] = scryfall_prints(session, name, args.cache_dir, args.refresh)
        if cards[name].error:
            print(f"  !! {name}: {cards[name].error}", file=sys.stderr)
        cards[name].printings = trim_basic_lands(cards[name], args.basic_land_printings)
        if i % 25 == 0 or i == len(names):
            print(f"  {i}/{len(names)}")

    print("Writing output...")
    sheets: dict[str, tuple[list[str], list[list]]] = {}
    all_summary: list[list] = []
    for slug, (label, rows) in categories.items():
        prints = printing_rows(rows, cards)
        write_csv(os.path.join(args.outdir, f"pauper_staples_{slug}.csv"),
                  PRINTING_HEADER, prints)
        sheets[label] = (PRINTING_HEADER, prints)
        all_summary.extend(summary_rows(label, rows, cards))

    write_csv(os.path.join(args.outdir, "pauper_staples_summary.csv"),
              SUMMARY_HEADER, all_summary)
    sheets = {"Summary": (SUMMARY_HEADER, all_summary), **sheets}
    generated_on = date.today().isoformat()
    write_xlsx(os.path.join(args.outdir, "pauper_staples.xlsx"), sheets, generated_on)

    by_set_path = os.path.join(args.outdir, "pauper_staples_by_set.xlsx")
    ranked, sets, tabbed, tail = by_set.write_by_set_workbook(
        by_set_path, categories, cards, generated_on, args.min_cards_per_set)
    by_set.write_by_set_csv(
        os.path.join(args.outdir, "pauper_staples_by_set.csv"), sets)
    print(f"  wrote {by_set_path} ({len(ranked)} staples across {len(sets)} sets; "
          f"{tabbed} set tabs, {tail} sets on 'Other Sets')")
    print("  wrote " + os.path.join(args.outdir, "pauper_staples_by_set.csv"))


if __name__ == "__main__":
    main()
