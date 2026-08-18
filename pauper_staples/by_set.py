#!/usr/bin/env python3
"""Pivot the Pauper staples data into a workbook with one tab per MTG set.

Consumed by pauper_staples.py; not meant to be run on its own.

Layout of the workbook it writes:
  Summary   - what this is, headline numbers, and an index of every set
  Cards     - every staple once, ranked, with its cheapest printing anywhere
  <SET>     - one tab per set: the staples printed in it, ranked
  Other Sets- the tail of sets below the per-tab threshold, in one table
"""

from __future__ import annotations

import csv
import os
import re
from collections import defaultdict

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

FONT = "Arial"
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
HEAD_FONT = Font(name=FONT, color="FFFFFF", bold=True, size=10)
BODY_FONT = Font(name=FONT, size=10)
TITLE_FONT = Font(name=FONT, bold=True, size=14)
LABEL_FONT = Font(name=FONT, bold=True, size=10)
USD_FMT = '"$"#,##0.00'
PCT_FMT = "0%"

SET_HEADER = [
    "Rank", "Card", "Categories", "Mana Cost", "Type", "% of Decks",
    "Avg # Played", "Rarity in Set", "Collector #", "Printings in Set",
    "USD", "USD Foil", "Cheapest Anywhere (USD)", "Cheapest Anywhere (Set)",
    "Scryfall URI",
]
OTHER_HEADER = ["Set Code", "Set Name", "Released"] + SET_HEADER
INDEX_HEADER = [
    "Set Code", "Set Name", "Set Type", "Released", "Staples in Set",
    "Printed at Common", "Cheapest Set of Staples (USD)", "Tab",
]
CARDS_HEADER = [
    "Rank", "Card", "Categories", "Mana Cost", "Type", "Colors", "MV",
    "% of Decks", "Avg # Played", "Sets With a Printing", "Sets at Common",
    "Cheapest USD (Common)", "Cheapest Common Set", "Cheapest USD (Any)",
    "Most Expensive USD", "Scryfall URI",
]


def as_price(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def as_pct(value):
    """'34%' -> 0.34 so the cell is a real number Excel can sort and format."""
    try:
        return round(float(str(value).strip().rstrip("%")) / 100.0, 4)
    except (TypeError, ValueError):
        return None


def as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def rank_staples(categories):
    """Collapse the per-category lists into one ranked list of unique cards.

    MTGGoldfish ranks each category separately, so a card can be Spells #12 and
    Cards Overall #13. '% of decks' is the same measurement across all of them,
    so it is what we rank on overall.
    """
    merged: dict[str, dict] = {}
    for label, rows in categories.values():
        for st in rows:
            entry = merged.setdefault(st.name, {
                "name": st.name,
                "mana_cost": st.mana_cost,
                "pct": as_pct(st.pct_decks),
                "avg": as_float(st.avg_played),
                "categories": [],
            })
            entry["categories"].append(f"{label} #{st.rank}")
            if not entry["mana_cost"]:
                entry["mana_cost"] = st.mana_cost
    ordered = sorted(
        merged.values(),
        key=lambda e: (-(e["pct"] or 0), -(e["avg"] or 0), e["name"]),
    )
    for i, entry in enumerate(ordered, 1):
        entry["rank"] = i
    return ordered


def cheapest_printing(printings, common_only=False):
    pool = [p for p in printings if as_price(p["usd"]) is not None]
    if common_only:
        pool = [p for p in pool if p["rarity"] == "common"] or pool
    return min(pool, key=lambda p: as_price(p["usd"])) if pool else None


def group_by_set(ranked, cards, skip_basics=True):
    """set code -> {set metadata, rows: [one row per staple in that set]}.

    Basic lands are skipped by default: nearly every set prints them, so they
    would pad out all 240-odd tabs with the same five near-free cards. They are
    still ranked on the Cards tab.
    """
    sets: dict[str, dict] = {}
    for entry in ranked:
        card = cards[entry["name"]]
        if skip_basics and card.type_line.startswith("Basic Land"):
            continue
        best_any = cheapest_printing(card.printings)
        by_set = defaultdict(list)
        for p in card.printings:
            if p["set_code"]:
                by_set[p["set_code"]].append(p)
        for code, prints in by_set.items():
            # One row per card per set: the printing you would actually buy.
            pick = cheapest_printing(prints) or prints[0]
            bucket = sets.setdefault(code, {
                "code": code,
                "name": pick["set_name"],
                "type": pick["set_type"],
                "released": pick["released_at"],
                "rows": [],
            })
            bucket["released"] = min(
                filter(None, [bucket["released"], pick["released_at"]]),
                default="",
            )
            bucket["rows"].append([
                entry["rank"], entry["name"], ", ".join(entry["categories"]),
                entry["mana_cost"], card.type_line, entry["pct"], entry["avg"],
                pick["rarity"], pick["collector_number"], len(prints),
                as_price(pick["usd"]), as_price(pick["usd_foil"]),
                as_price(best_any["usd"]) if best_any else None,
                f'{best_any["set_name"]} ({best_any["set_code"]})' if best_any else "",
                pick["scryfall_uri"],
            ])
    for bucket in sets.values():
        bucket["rows"].sort(key=lambda r: (r[0], r[1]))
    return sets


def cards_rows(ranked, cards):
    rows = []
    for entry in ranked:
        card = cards[entry["name"]]
        best_common = cheapest_printing(card.printings, common_only=True)
        best_any = cheapest_printing(card.printings)
        priced = [as_price(p["usd"]) for p in card.printings if as_price(p["usd"])]
        rows.append([
            entry["rank"], entry["name"], ", ".join(entry["categories"]),
            entry["mana_cost"], card.type_line, card.colors, card.cmc,
            entry["pct"], entry["avg"],
            len({p["set_code"] for p in card.printings}),
            len({p["set_code"] for p in card.printings if p["rarity"] == "common"}),
            as_price(best_common["usd"]) if best_common else None,
            f'{best_common["set_name"]} ({best_common["set_code"]})' if best_common else "",
            as_price(best_any["usd"]) if best_any else None,
            max(priced) if priced else None,
            card.printings[0]["scryfall_uri"] if card.printings else "",
        ])
    return rows


def index_row(bucket, tab):
    """One row of the Summary sheet's set index."""
    rarity_i = SET_HEADER.index("Rarity in Set")
    usd_i = SET_HEADER.index("USD")
    total = sum(r[usd_i] or 0 for r in bucket["rows"])
    priced = any(r[usd_i] is not None for r in bucket["rows"])
    return [
        bucket["code"], bucket["name"], bucket["type"], bucket["released"],
        len(bucket["rows"]),
        sum(1 for r in bucket["rows"] if r[rarity_i] == "common"),
        round(total, 2) if priced else None,
        tab,
    ]


def sheet_title(code, name, used):
    """Excel tab names: 31 chars, no []:*?/\\ , and unique."""
    base = re.sub(r"[\[\]:*?/\\]", " ", f"{code} {name}").strip()
    title = base[:31].strip()
    n = 2
    while title.lower() in used:
        suffix = f" ({n})"
        title = base[: 31 - len(suffix)].strip() + suffix
        n += 1
    used.add(title.lower())
    return title


def style_table(ws, header, nrows, first_row=1):
    """Header styling, column widths, number formats, freeze panes, autofilter."""
    for col, name in enumerate(header, start=1):
        cell = ws.cell(row=first_row, column=col)
        cell.fill, cell.font = HEAD_FILL, HEAD_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        letter = get_column_letter(col)
        width = max(len(str(name)) + 2, 9)
        values = [ws.cell(row=r, column=col).value
                  for r in range(first_row + 1, min(first_row + 200, first_row + nrows + 1))]
        seen = [len(str(v)) for v in values if v is not None]
        if seen:
            width = max(width, min(44, max(seen) + 2))
        ws.column_dimensions[letter].width = width
        fmt = USD_FMT if "USD" in name else (PCT_FMT if "%" in name else None)
        if fmt:
            for r in range(first_row + 1, first_row + nrows + 1):
                ws.cell(row=r, column=col).number_format = fmt
    for r in range(first_row + 1, first_row + nrows + 1):
        for col in range(1, len(header) + 1):
            ws.cell(row=r, column=col).font = BODY_FONT
    ws.freeze_panes = ws.cell(row=first_row + 1, column=1)
    ws.auto_filter.ref = (
        f"A{first_row}:{get_column_letter(len(header))}{first_row + nrows}"
    )


def write_by_set_workbook(path, categories, cards, generated_on, min_cards_per_set=3):
    ranked = rank_staples(categories)
    sets = group_by_set(ranked, cards)

    ordered_sets = sorted(
        sets.values(), key=lambda s: (-len(s["rows"]), s["released"] or "", s["code"])
    )
    tabbed = [s for s in ordered_sets if len(s["rows"]) >= min_cards_per_set]
    tail = [s for s in ordered_sets if len(s["rows"]) < min_cards_per_set]

    wb = Workbook()
    wb.remove(wb.active)
    summary = wb.create_sheet("Summary")
    cards_ws = wb.create_sheet("Cards")

    used_titles = {"summary", "cards", "other sets"}
    index_rows = []
    for bucket in tabbed:
        title = sheet_title(bucket["code"], bucket["name"], used_titles)
        ws = wb.create_sheet(title)
        ws.append(SET_HEADER)
        for row in bucket["rows"]:
            ws.append(row)
        style_table(ws, SET_HEADER, len(bucket["rows"]))
        index_rows.append(index_row(bucket, title))

    if tail:
        ws = wb.create_sheet("Other Sets")
        ws.append(OTHER_HEADER)
        tail_rows = 0
        for bucket in sorted(tail, key=lambda s: (s["name"] or "", s["code"])):
            for row in bucket["rows"]:
                ws.append([bucket["code"], bucket["name"], bucket["released"]] + row)
                tail_rows += 1
        style_table(ws, OTHER_HEADER, tail_rows)
        for bucket in sorted(tail, key=lambda s: (-len(s["rows"]), s["code"])):
            index_rows.append(index_row(bucket, "Other Sets"))

    # --- Cards sheet -----------------------------------------------------
    rows = cards_rows(ranked, cards)
    cards_ws.append(CARDS_HEADER)
    for row in rows:
        cards_ws.append(row)
    style_table(cards_ws, CARDS_HEADER, len(rows))

    # --- Summary sheet ---------------------------------------------------
    context = [
        ("Pauper Staples by Set", ""),
        ("", ""),
        ("Generated", generated_on),
        ("Staples source", "mtggoldfish.com/format-staples/pauper/ - full list, every category"),
        ("Pricing source", "Scryfall API (prices.usd / usd_foil), latest market prices"),
        ("", ""),
        ("Unique staples tracked", len(ranked)),
        ("Basic lands", "The five basics rank as staples and are on the Cards tab, but are "
                        "left off the set tabs - almost every set prints them."),
        ("Sets containing at least one staple", len(sets)),
        ("Sets with their own tab", f"{len(tabbed)} (>= {min_cards_per_set} staples)"),
        ("Remaining sets", f"{len(tail)} (listed together on the 'Other Sets' tab)"),
        ("", ""),
        ("How to read this", "Each set tab lists the staples printed in that set, ranked by "
                             "how many Pauper decks play the card. One row per card: the "
                             "cheapest printing of it in that set."),
        ("Rank", "Position among all tracked staples by % of decks played. "
                 "'Categories' shows MTGGoldfish's own per-category ranks."),
        ("Pauper legality", "Card-level, not printing-level: any printing of a legal card is "
                            "legal to play. 'Rarity in Set' shows what that set printed it at."),
        ("Prices", "Blank means Scryfall has no USD price for that printing. A few odd "
                   "printings (Summer Magic, promos) carry stale prices - sanity-check outliers."),
        ("", ""),
        ("Set index", "Every set that prints a staple is listed below - including the "
                      "ones without their own tab, which live on 'Other Sets'."),
        ("Cheapest Set of Staples", "Sum of the cheapest printing in that set of each "
                                    "staple it contains - i.e. what one copy of each "
                                    "would cost if you bought them all from that set."),
    ]
    for label, value in context:
        summary.append([label, value])
    summary["A1"].font = TITLE_FONT
    for r in range(3, len(context) + 1):
        summary.cell(row=r, column=1).font = LABEL_FONT
        summary.cell(row=r, column=2).font = BODY_FONT
        summary.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")

    header_row = len(context) + 2
    for col, name in enumerate(INDEX_HEADER, start=1):
        summary.cell(row=header_row, column=col, value=name)
    for row in index_rows:
        summary.append(row)
    style_table(summary, INDEX_HEADER, len(index_rows), first_row=header_row)
    summary.column_dimensions["A"].width = 34
    summary.column_dimensions["B"].width = 62
    summary.freeze_panes = summary.cell(row=header_row + 1, column=1)

    wb.save(path)
    return ranked, sets, len(tabbed), len(tail)


def write_by_set_csv(path, sets):
    """Flat long-format version of the same data: one row per card per set."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Set Code", "Set Name", "Set Type", "Released"] + SET_HEADER)
        for bucket in sorted(sets.values(), key=lambda s: (-len(s["rows"]), s["code"])):
            for row in bucket["rows"]:
                w.writerow([bucket["code"], bucket["name"], bucket["type"],
                            bucket["released"]] + row)
