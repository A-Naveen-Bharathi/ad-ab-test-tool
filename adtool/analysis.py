"""Load, check and measure ad results. All the maths is here; no AI."""
import csv
import io
import math
import re

REQUIRED = ["week", "platform", "audience", "impressions", "clicks", "spend_inr",
            "platform_leads", "crm_leads", "qualified_meetings", "maturity"]
COUNTS = ["impressions", "clicks", "platform_leads", "crm_leads", "qualified_meetings"]
NUMBERS = COUNTS + ["spend_inr"]
MATURITY = ["mature", "immature", "no_delivery"]

HIGH_COST_MULTIPLE = 1.5   # flag if cost per qualified meeting > 1.5 x overall average
CRM_GAP_RATIO = 0.80       # flag if CRM leads < 80% of platform leads
LOW_VOLUME = 5             # fewer qualified meetings than this = "low volume"
MAX_VALUE = 1e12           # anything larger in a cell is treated as a typo


class DataError(Exception):
    """A problem that stops the analysis. The message is shown to the user."""


def ratio(a, b):
    return a / b if b else None


def _clean(text):
    return " ".join(str(text or "").split())


def _number(text, whole):
    s = str(text or "").strip().replace("₹", "").replace(",", "").replace(" ", "")
    if s == "":
        raise ValueError("is blank")
    try:
        v = float(s)
    except ValueError:
        raise ValueError(f"is not a number ('{_clean(text)[:20]}')") from None
    if not math.isfinite(v):
        raise ValueError("is not a finite number")
    if v < 0:
        raise ValueError("is negative")
    if v > MAX_VALUE:
        raise ValueError("is too large")
    if whole:
        if v != int(v):
            raise ValueError("must be a whole number")
        return int(v)
    return v


def _week_order(week):
    m = re.search(r"\d+", week)
    return (int(m.group()) if m else math.inf, week)


def load_csv(data):
    """data: bytes or str. Returns (good_rows, bad_rows, suspect_rows)."""
    if isinstance(data, bytes):
        try:
            data = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise DataError("The file is not UTF-8 text. Save it as 'CSV UTF-8' and upload again.") from None
    data = data.lstrip("﻿")
    if not data.strip():
        raise DataError("The file is empty.")
    first = data.splitlines()[0]
    delimiter = max([",", ";", "\t"], key=first.count)
    reader = csv.reader(io.StringIO(data, newline=""), delimiter=delimiter)
    try:
        table = list(reader)
    except csv.Error as e:
        raise DataError(f"The file could not be read as CSV: {e}") from e

    header = [_clean(h).lower().replace(" ", "_") for h in table[0]]
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise DataError("Missing column(s): " + ", ".join(missing))
    repeated = [c for c in REQUIRED if header.count(c) > 1]
    if repeated:
        raise DataError("Column(s) appear more than once: " + ", ".join(repeated))
    index = {c: header.index(c) for c in REQUIRED}

    rows, bad, suspect = [], [], []
    seen, names, duplicates = {}, {}, []
    for line, values in enumerate(table[1:], start=2):
        if not any(v.strip() for v in values):
            continue
        raw = {c: values[i] if i < len(values) else "" for c, i in index.items()}
        problems = []
        if len(values) > len(header) and any(v.strip() for v in values[len(header):]):
            problems.append("has more values than columns (check for unquoted commas)")
        week = _clean(raw["week"]).upper()
        platform = _clean(raw["platform"])
        audience = _clean(raw["audience"])
        maturity = _clean(raw["maturity"]).lower().replace(" ", "_").replace("-", "_")
        for name, value in [("week", week), ("platform", platform), ("audience", audience)]:
            if not value:
                problems.append(f"{name} is blank")
        if maturity not in MATURITY:
            problems.append(f"maturity must be one of {', '.join(MATURITY)}")

        # Same spelling for the same name, whatever the capitals
        platform = names.setdefault(("p", platform.lower()), platform)
        audience = names.setdefault(("a", audience.lower()), audience)
        if week and platform and audience:
            key = (week, platform, audience)
            if key in seen:
                duplicates.append(f"rows {seen[key]} and {line} ({week}, {platform}, {audience})")
            seen[key] = line

        row = {"line": line, "week": week, "platform": platform,
               "audience": audience, "maturity": maturity}
        for column in NUMBERS:
            try:
                row[column] = _number(raw[column], column in COUNTS)
            except ValueError as e:
                problems.append(f"{column} {e}")
        if problems:
            bad.append({"row": line, "problem": "; ".join(problems)})
            continue

        odd = []
        if row["clicks"] > row["impressions"]:
            odd.append("more clicks than impressions")
        if row["qualified_meetings"] > row["crm_leads"]:
            odd.append("more qualified meetings than CRM leads")
        if row["crm_leads"] > row["platform_leads"]:
            odd.append("more CRM leads than platform leads")
        if maturity == "no_delivery" and any(row[c] for c in NUMBERS):
            odd.append("marked no_delivery but has numbers")
        if odd:
            suspect.append({"row": line, "problem": "; ".join(odd)})
        rows.append(row)

    if duplicates:
        raise DataError("Duplicate week + platform + audience, which would double count: "
                        + "; ".join(duplicates[:10])
                        + (f" (and {len(duplicates) - 10} more)" if len(duplicates) > 10 else ""))
    if not rows and not bad:
        raise DataError("The file has a header but no data rows.")
    return rows, bad, suspect


def metrics(rows):
    t = {c: sum(r[c] for r in rows) for c in NUMBERS}
    t["cost_per_qualified_meeting"] = ratio(t["spend_inr"], t["qualified_meetings"])
    t["ctr"] = ratio(t["clicks"], t["impressions"])
    t["cpc"] = ratio(t["spend_inr"], t["clicks"])
    t["cpm"] = ratio(t["spend_inr"] * 1000, t["impressions"])
    t["click_to_lead"] = ratio(t["platform_leads"], t["clicks"])
    t["cost_per_platform_lead"] = ratio(t["spend_inr"], t["platform_leads"])
    t["cost_per_crm_lead"] = ratio(t["spend_inr"], t["crm_leads"])
    t["lead_to_meeting"] = ratio(t["qualified_meetings"], t["crm_leads"])
    t["crm_to_platform"] = ratio(t["crm_leads"], t["platform_leads"])
    return t


def analyse(data):
    rows, bad, suspect = load_csv(data)
    mature = [r for r in rows if r["maturity"] == "mature"]
    if not mature:
        raise DataError("There are no valid rows marked 'mature', so nothing can be calculated."
                        + (f" {len(bad)} row(s) were invalid; first: row {bad[0]['row']}: "
                           f"{bad[0]['problem']}" if bad else ""))

    groups = {}
    for r in mature:
        groups.setdefault((r["platform"], r["audience"]), []).append(r)

    total = metrics(mature)
    benchmark = total["cost_per_qualified_meeting"]

    segments, flags = [], []
    for (platform, audience), group in groups.items():
        s = metrics(group)
        s.update(platform=platform, audience=audience, name=f"{platform} {audience}",
                 weeks=len({r["week"] for r in group}))
        cpqm = s["cost_per_qualified_meeting"]
        s["excess_spend"] = (s["spend_inr"] - s["qualified_meetings"] * benchmark
                             if benchmark else None)
        found = []
        if cpqm and benchmark and cpqm > HIGH_COST_MULTIPLE * benchmark:
            found.append(("high_cost", f"Cost per qualified meeting is {cpqm / benchmark:.1f}x "
                                       f"the overall average (₹{benchmark:,.0f})"))
        if s["spend_inr"] > 0 and s["qualified_meetings"] == 0:
            found.append(("no_meetings", f"Spent ₹{s['spend_inr']:,.0f} with no qualified meetings"))
        if s["crm_to_platform"] is not None and s["crm_to_platform"] < CRM_GAP_RATIO:
            found.append(("crm_gap", f"CRM has only {s['crm_to_platform']:.0%} of platform leads"))
        s["flags"] = [code for code, _ in found]
        s["low_volume"] = s["qualified_meetings"] < LOW_VOLUME
        for code, text in found:
            flags.append({"segment": s["name"], "type": code, "detail": text})
        segments.append(s)
    segments.sort(key=lambda s: (-s["spend_inr"], s["name"]))

    weeks = sorted({r["week"] for r in rows}, key=_week_order)
    present = {(r["week"], r["platform"], r["audience"]) for r in rows}
    all_segments = sorted({(r["platform"], r["audience"]) for r in rows})
    # Invalid rows are listed separately, so do not also call them missing
    gaps = []
    for r in rows:
        if r["maturity"] != "mature":
            gaps.append({"week": r["week"], "segment": f"{r['platform']} {r['audience']}",
                         "gap": r["maturity"]})
    missing_count = len(weeks) * len(all_segments) - len(present)
    if missing_count:
        for week in weeks:
            if len(gaps) >= 500:
                break
            for p, a in all_segments:
                if (week, p, a) not in present and len(gaps) < 500:
                    gaps.append({"week": week, "segment": f"{p} {a}",
                                 "gap": "no valid row" if bad else "no row"})
    gaps.sort(key=lambda g: (_week_order(g["week"]), g["segment"]))

    return {
        "rows_read": len(rows) + len(bad),
        "rows_used": len(mature),
        "weeks_in_file": weeks,
        "weeks_used": sorted({r["week"] for r in mature}, key=_week_order),
        "excluded": {m: sum(1 for r in rows if r["maturity"] == m) for m in MATURITY[1:]},
        "bad_rows": bad,
        "suspect_rows": suspect,
        "missing_count": missing_count,
        "gaps": gaps,
        "segments": segments,
        "total": total,
        "flags": flags,
        "rows": rows,   # every valid row, for the week-by-week view
    }
