"""Builds dummy_all_reasons.csv and DUMMY_DATA_KEY.md: a large made-up data set in which every campaign
has a known cause of poor results (or is healthy), so you can check the tool finds the right stage and week.

    python3 make_dummy_data.py

The numbers are random but repeatable (fixed seed). Nothing here is real campaign data.
Google is paid per click (CPC is the fixed price); LinkedIn and Meta are paid per impression (CPM is fixed).
"""
import csv
import random
from pathlib import Path

from simulate import _binomial

WEEKS = 24
LAST_IMMATURE = 2     # the last weeks are not yet mature: their meetings are still arriving
SEED = 2026


# ---- how a number changes over the weeks (factor on its normal value) ----
def step(at, factor):
    return lambda w: factor if w >= at else 1.0


def slide(start, factor):
    """Falls (or rises) steadily from `start` to `factor` in the last week."""
    return lambda w: 1.0 if w < start else 1 + (factor - 1) * (w - start + 1) / (WEEKS - start + 1)


def window(first, last, factor):
    return lambda w: factor if first <= w <= last else 1.0


def always(factor):
    return lambda w: factor


BASE = {   # normal values for a healthy campaign
    "Google": {"price": 48, "ctr": 0.045, "c2l": 0.065, "crm": 0.85, "l2m": 0.20, "spend": 24000},
    "LinkedIn": {"price": 1500, "ctr": 0.012, "c2l": 0.10, "crm": 0.86, "l2m": 0.30, "spend": 22000},
    "Meta": {"price": 260, "ctr": 0.012, "c2l": 0.045, "crm": 0.82, "l2m": 0.16, "spend": 20000},
}

# platform, audience, changes to the normal values, what is wrong, where the tool should find it
# "changes": base overrides (plain numbers) or week functions on ctr, price, c2l, crm, l2m, spend
PLANTED = [
    ("Google", "Search_Broad_Researchers", {"l2m": always(0.40), "spend": 38000},
     "Broad keywords bring researchers, not buyers. Weak from week 1.", "CRM lead to meeting, all weeks, no dip"),
    ("Google", "Search_Competitor_Terms", {"price": step(13, 1.7), "spend": 36000},
     "Cost per click jumps 70% in week 13 (new competitors or a bid change).",
     "Cost per click, dip from W13 (step)"),
    ("Google", "Search_Generic_AdFatigue", {"ctr": slide(9, 0.45), "spend": 36000},
     "Click-through rate slides from week 9 as the ads wear out.", "CTR, gradual dip from about W11"),
    ("Google", "Display_Remarketing_PageChange", {"c2l": step(15, 0.40), "spend": 34000},
     "Landing page changed in week 15 and the click-to-lead rate fell.", "Click to lead, dip from W15 (step)"),
    ("Google", "Display_Prospecting_WeakAds", {"ctr": 0.006, "spend": 30000},
     "Ads are weak: click-through rate is very low from week 1.", "CTR, all weeks. Cost per click is still normal"),
    ("Google", "YouTube_Awareness_LowIntent", {"ctr": 0.012, "c2l": 0.02, "spend": 32000},
     "Awareness traffic with little intent: clicks rarely become leads.", "Click to lead, all weeks"),
    ("Google", "PMax_Leads_CRMBreak", {"crm": step(10, 0.45), "spend": 38000},
     "Form to CRM link broke in week 10: half of the platform leads never reach the CRM.",
     "Platform lead to CRM lead, dip from W10 (step)"),
    ("Google", "Search_BudgetCut_Delivery", {"spend": step(17, 0.35)},
     "Budget cut in week 17: impressions and spend fall by about two thirds.",
     "Weekly impressions and spend, from W17"),
    ("Google", "Search_LeadQuality_Drift", {"l2m": slide(8, 0.40), "spend": 70000},
     "Lead quality slips slowly from week 8 (lead mix changed).", "CRM lead to meeting, gradual dip"),
    ("Google", "Search_Tracking_Outage", {"crm": window(18, 20, 0.0), "spend": 34000},
     "CRM tracking was down in weeks 18 to 20 and then fixed.", "Platform lead to CRM lead, dip W18 to W20, recovered"),
    ("Google", "Search_Mobile_FormIssue", {"c2l": 0.026, "spend": 30000},
     "The form works badly on phones: click-to-lead is low from week 1.", "Click to lead, all weeks"),
    ("Google", "Search_Auction_Squeeze", {"price": slide(6, 1.8), "spend": 34000},
     "Cost per click creeps up from week 6 as competition grows.", "Cost per click, gradual dip"),
    ("Google", "Search_Tiny_Test", {"spend": 2500},
     "Very small budget: too few events to judge. Should be marked thin.", "Thin data warnings, no confident dip"),
    ("Google", "Search_Paused_W10_W12", {"spend": 26000},
     "Switched off in weeks 10 to 12 (no delivery), then back to normal.", "Gap in Data checks, no dip"),
    ("Google", "Search_Two_Problems", {"ctr": step(11, 0.60), "l2m": step(14, 0.45), "spend": 70000},
     "Click-through rate falls in week 11, then lead to meeting falls in week 14.",
     "CTR dip from W11 and lead to meeting dip from W14"),
    ("Google", "Search_Brand_Star", {"ctr": 0.09, "c2l": 0.12, "l2m": 0.34, "spend": 22000},
     "Brand search: much better than the rest. Should show as doing well.", "Doing well, no weak stage"),
    ("LinkedIn", "JobTitle_Broad_Fatigue", {"ctr": slide(6, 0.45), "spend": 36000},
     "Audience is worn out: click-through rate slides from week 6.", "CTR, gradual dip"),
    ("LinkedIn", "LeadGenForm_SpamLeads", {"c2l": 0.26, "crm": 0.42, "spend": 30000},
     "Easy form brings many junk leads that the CRM rejects.", "Platform lead to CRM lead, all weeks"),
    ("LinkedIn", "Retargeting_SalesFollowup", {"l2m": step(12, 0.45), "spend": 36000},
     "Sales follow-up slowed in week 12, so fewer leads became meetings.", "CRM lead to meeting, dip from W12 (step)"),
    ("LinkedIn", "ThoughtLeadership_NoIntent", {"ctr": 0.019, "l2m": 0.40 * 0.30, "spend": 34000},
     "Content readers, not buyers: lots of clicks, few meetings.", "CRM lead to meeting, all weeks"),
    ("LinkedIn", "Students_WrongSeniority", {"l2m": 0.30 * 0.30, "crm": 0.55, "spend": 32000},
     "Wrong seniority targeted: weak at the CRM and at meetings.",
     "Platform lead to CRM lead and lead to meeting, all weeks"),
    ("LinkedIn", "ABM_Named_Accounts_HighCPM", {"price": 2900, "spend": 40000},
     "A very small named-account list makes impressions expensive, so clicks are expensive.",
     "Cost per click, all weeks"),
    ("LinkedIn", "Video_Ads_LowCTR", {"ctr": 0.0045, "spend": 34000},
     "Video ads get few clicks.", "CTR, all weeks"),
    ("LinkedIn", "Webinar_LongForm_PageChange", {"c2l": step(16, 0.50), "spend": 34000},
     "A longer registration form went live in week 16.", "Click to lead, dip from W16 (step)"),
    ("Meta", "Broad_Interest_Curiosity", {"c2l": 0.016, "spend": 30000},
     "Curious clicks that do not become leads.", "Click to lead, all weeks"),
    ("Meta", "Lookalike_5pct_Dilution", {"l2m": slide(7, 0.40), "spend": 34000},
     "A wide lookalike drifts from the best customers: lead quality slides from week 7.",
     "CRM lead to meeting, gradual dip"),
    ("Meta", "Retargeting_CreativeSwap", {"ctr": step(16, 0.50), "spend": 32000},
     "New creative in week 16 got half the clicks.", "CTR, dip from W16 (step)"),
    ("Meta", "Video_Views_AccidentalClicks", {"ctr": 0.032, "c2l": 0.007, "l2m": 0.08, "spend": 30000},
     "Video placement brings accidental clicks.", "Click to lead, all weeks"),
    ("Meta", "AdvantagePlus_LeadQuality", {"l2m": step(11, 0.40), "spend": 34000},
     "Lead quality fell from week 11 after the audience was opened up.", "CRM lead to meeting, dip from W11 (step)"),
    ("Meta", "IG_Stories_CRMSync", {"crm": step(19, 0.45), "spend": 30000},
     "CRM sync broke in week 19 and is still broken: a late dip that is still running.",
     "Platform lead to CRM lead, dip from W19, not recovered"),
    ("Meta", "Lookalike_1pct_Healthy", {"spend": 28000}, "Healthy control.", "No weak stage"),
    ("Meta", "Prospecting_CreativeBlip", {"ctr": window(12, 14, 0.45), "spend": 30000},
     "A weak creative ran in weeks 12 to 14, then was replaced.", "CTR, dip W12 to W14, recovered"),
]
PAUSED = {"Search_Paused_W10_W12": (10, 12)}

FILL = {"Google": 34, "LinkedIn": 32, "Meta": 22}   # healthy campaigns that set the platform average
FILL_NAMES = {"Google": "Search_{}_{:02d}", "LinkedIn": "{}_{:02d}", "Meta": "{}_{:02d}"}
FILL_KINDS = {"Google": ["Core", "Product", "Region", "Feature", "Intent"],
              "LinkedIn": ["ABM_List", "JobTitle", "Industry", "Retarget"],
              "Meta": ["Lookalike", "Interest", "Retarget", "Broad_Video"]}


def week_rows(rng, platform, audience, spec):
    base = {**BASE[platform], **{k: v for k, v in spec.items() if not callable(v)}}
    shape = {k: v for k, v in spec.items() if callable(v)}
    rows = []
    for w in range(1, WEEKS + 1):
        immature = w > WEEKS - LAST_IMMATURE
        f = {k: shape[k](w) if k in shape else 1.0 for k in ("ctr", "price", "c2l", "crm", "l2m", "spend")}
        paused = audience in PAUSED and PAUSED[audience][0] <= w <= PAUSED[audience][1]
        if paused:
            rows.append((w, platform, audience, 0, 0, 0, 0, 0, 0, "no_delivery"))
            continue
        spend = base["spend"] * f["spend"] * rng.gauss(1, 0.04)
        price = base["price"] * f["price"] * rng.gauss(1, 0.04)
        ctr = min(0.5, base["ctr"] * f["ctr"])
        if platform == "Google":
            impressions = round(spend / price / ctr)
        else:
            impressions = round(spend / price * 1000)
        clicks = _binomial(rng, impressions, ctr)
        leads = _binomial(rng, clicks, min(1, base["c2l"] * f["c2l"]))
        crm_rate, l2m_rate = base["crm"] * f["crm"], base["l2m"] * f["l2m"]
        if immature:   # leads still arriving in the CRM, meetings still being booked
            crm_rate, l2m_rate = crm_rate * 0.8, l2m_rate * 0.45
        crm = _binomial(rng, leads, min(1, crm_rate))
        meetings = _binomial(rng, crm, min(1, l2m_rate))
        rows.append((w, platform, audience, impressions, clicks, round(spend), leads, crm, meetings,
                     "immature" if immature else "mature"))
    return rows


def build():
    rng = random.Random(SEED)  # noqa: S311  # nosec B311
    campaigns = [(p, a, spec) for p, a, spec, _, _ in PLANTED]
    for platform, count in FILL.items():
        kinds = FILL_KINDS[platform]
        for n in range(1, count + 1):
            kind = kinds[(n - 1) % len(kinds)]
            spec = {"spend": rng.choice([12000, 16000, 20000, 26000, 32000]),
                    "ctr": BASE[platform]["ctr"] * rng.uniform(0.85, 1.15),
                    "price": BASE[platform]["price"] * rng.uniform(0.88, 1.12),
                    "c2l": BASE[platform]["c2l"] * rng.uniform(0.85, 1.15),
                    "crm": min(0.97, BASE[platform]["crm"] * rng.uniform(0.94, 1.08)),
                    "l2m": BASE[platform]["l2m"] * rng.uniform(0.85, 1.2)}
            campaigns.append((platform, FILL_NAMES[platform].format(kind, n), spec))
    rows = []
    for platform, audience, spec in campaigns:
        rows += week_rows(rng, platform, audience, spec)
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    return rows


PLATFORM_DIP = {"platform": "LinkedIn", "first": 17, "last": 20, "keep": 0.5}


def platform_dip(rows):
    """The same file, except that every LinkedIn campaign gets far fewer leads and meetings in W17 to W20
    (as if a shared form or tracking tag broke). Used to check the platform-wide week-by-week view."""
    d, out = PLATFORM_DIP, []
    for w, platform, audience, imp, clicks, spend, leads, crm, meetings, maturity in rows:
        if platform == d["platform"] and d["first"] <= w <= d["last"]:
            leads, crm, meetings = (round(v * d["keep"]) for v in (leads, crm, meetings))
        out.append((w, platform, audience, imp, clicks, spend, leads, crm, meetings, maturity))
    return out


def write_csv(path, data):
    with open(path, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["week", "platform", "audience", "impressions", "clicks", "spend_inr", "platform_leads",
                      "crm_leads", "qualified_meetings", "maturity"])
        for w, *rest in sorted(data, key=lambda r: (r[0], r[1], r[2])):
            out.writerow([f"W{w}", *rest])


def key_text(rows):
    lines = ["# Dummy data key", "",
             "`dummy_all_reasons.csv` is made up. 24 weeks (W1 to W24; W23 and W24 are marked immature, so they are "
             "left out of the analysis). Each campaign below was built with one known problem. Use this list to "
             "check what the tool finds. All other campaigns are healthy fill with random variation, which sets the "
             "platform average. Google is paid per click; LinkedIn and Meta are paid per impression.", "",
             f"Rows: {len(rows):,}. Campaigns: {len({(r[1], r[2]) for r in rows})}. Rebuild: "
             "`python3 make_dummy_data.py` (same seed gives the same file).", "",
             "| Platform | Campaign | What was planted | Where the tool should find it |", "|---|---|---|---|"]
    for platform, audience, _, what, where in PLANTED:
        lines.append(f"| {platform} | {audience} | {what} | {where} |")
    lines += ["", "The tool's step or gradual label is a guess, so it can differ from what was planted. A small effect "
              "on a small budget cannot be told from chance, and the tool leaves it out rather than guess.", "",
              "Random variation is built in, so a healthy campaign can occasionally show a small dip by chance. "
              "The tool only reports a dip when it is at least 25% worse for two weeks in a row, unlikely to be "
              "chance, and based on at least 5 events.", "",
              "`dummy_platform_dip.csv` is the same file, except that every LinkedIn campaign has half the leads "
              "and meetings in W17 to W20 (as if a shared form or tracking tag broke). It is for checking the "
              "platform-wide view: the AI summary should say LinkedIn as a whole got worse from W17, not just "
              "single campaigns."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    data = build()
    here = Path(__file__).parent
    write_csv(here / "dummy_all_reasons.csv", data)
    write_csv(here / "dummy_platform_dip.csv", platform_dip(data))
    (here / "DUMMY_DATA_KEY.md").write_text(key_text(data))
    print(f"{len(data):,} rows")
