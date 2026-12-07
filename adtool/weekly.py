"""Week-by-week view of a campaign. Finds when cost per meeting (and each funnel stage) started to get worse,
which stage moved, and what that may mean. Code only; no AI.

A dip is a run of weeks where a metric is at least DIP_RATIO worse than the same campaign's own earlier weeks.
The earlier weeks are the weeks before the run starts, so the dip cannot pull its own baseline down. A dip is
reported only when it is also unlikely to be chance (see find_dip) and rests on enough events.
Only mature weeks are used.
"""
import math

from analysis import LOW_VOLUME, metrics
from analysis import _week_order as week_order
from funnel import STAGES, diagnose, fmt, weakest
from recommend import _options

DIP_RATIO = 1.25         # worse than the campaign's earlier weeks by this much, a tool choice
MIN_BASELINE_WEEKS = 3   # weeks needed before a dip can be called
MIN_RUN = 2              # shortest dip, in weeks, for rates and cost per meeting
RUN_PLAIN = 3            # weeks in a row for cost per click and volumes
SOLID_Z = 3.5            # strict on purpose: many start and end weeks are tried, so a lower bar finds chance dips

DIP_METRICS = (
    [{"key": "cost_per_meeting", "label": "Cost per qualified meeting", "num": "spend_inr",
      "den": "qualified_meetings", "higher": False, "kind": "cost"}]
    + [{**s, "kind": "cost" if s["key"] == "cpc" else "rate"} for s in STAGES]
    + [{"key": "impressions", "label": "Weekly impressions", "higher": True, "kind": "volume"},
       {"key": "spend_inr", "label": "Weekly spend", "higher": True, "kind": "volume"}])
BY_KEY = {m["key"]: m for m in DIP_METRICS}

# What to look at first, by stage, when something changed
CHECK_FIRST = {
    "ctr": "new or edited ads, audience or placement changes",
    "cpc": "bid strategy or budget changes, new competitors in the auction",
    "click_to_lead": "landing page or form changes, page speed, tracking of form fills",
    "crm_share": "the form-to-CRM connection, lead routing and duplicate rules",
    "lead_to_meeting": "lead quality, sales follow-up speed, and any change in lead source mix",
    "impressions": "budget cuts, paused ads or ad sets, ad disapprovals, a narrower audience, lower bids",
    "spend_inr": "budget cuts, paused ads or ad sets, ad disapprovals, a narrower audience, lower bids",
}


def _sum(weeks, key):
    return sum(w[key] for w in weeks)


def _value(weeks, m):
    """The metric over these weeks: pooled rate or cost, or the average weekly volume."""
    if not weeks:
        return None
    if m["kind"] == "volume":
        return _sum(weeks, m["key"]) / len(weeks)
    num, den = _sum(weeks, m["num"]), _sum(weeks, m["den"])
    if den == 0:
        return math.inf if (num > 0 and not m["higher"]) else None
    return num / den


def _worse(value, base, higher):
    """How many times worse than the baseline (1.0 = same, above 1 = worse). None when it cannot be told."""
    if value is None or base is None:
        return None
    if higher:
        if base <= 0:
            return None
        return math.inf if value <= 0 else base / value
    if value == math.inf:
        return math.inf
    return value / base if base > 0 else None


def _z(m, before, during):
    """How many standard errors worse the dip weeks are than the earlier weeks (rates and cost per meeting).

    Positive means worse. None when it cannot be worked out.
    """
    if m["key"] == "cost_per_meeting":
        # Meetings should arrive in proportion to spend. Fewer than that share is worse.
        n = _sum(before, "qualified_meetings") + _sum(during, "qualified_meetings")
        s0, s1 = _sum(before, "spend_inr"), _sum(during, "spend_inr")
        share = s1 / (s0 + s1) if s0 + s1 else 0
        if n == 0 or not 0 < share < 1:
            return None
        return (n * share - _sum(during, "qualified_meetings")) / math.sqrt(n * share * (1 - share))
    x0, n0 = _sum(before, m["num"]), _sum(before, m["den"])
    x1, n1 = _sum(during, m["num"]), _sum(during, m["den"])
    if not n0 or not n1:
        return None
    pooled = (x0 + x1) / (n0 + n1)
    spread = math.sqrt(pooled * (1 - pooled) * (1 / n0 + 1 / n1))
    return (x0 / n0 - x1 / n1) / spread if spread else None


def _thin(m, before, run):
    """True when there are too few events to trust. Needs LOW_VOLUME events in the earlier weeks, and enough
    opportunities in the dip weeks that LOW_VOLUME events would be expected if nothing had changed."""
    base = _value(before, m)
    if m["key"] == "cost_per_meeting":
        have, expected = _sum(before, "qualified_meetings"), (_sum(run, "spend_inr") / base if base else 0)
    elif m["key"] == "cpc":
        have, expected = _sum(before, "clicks"), _sum(run, "clicks")
    elif m["kind"] == "volume":
        return False
    else:
        have, expected = _sum(before, m["num"]), (_sum(run, m["den"]) * base if base else 0)
    return have < LOW_VOLUME or expected < LOW_VOLUME


def _pattern(m, weeks, i, j):
    """'gradual' when it was already slipping before the dip, or keeps getting worse through it; else 'step'.
    A guess from the numbers, so the text says "looks"."""
    run = weeks[i:j]
    if i > 3:
        pre = weeks[i - 3:i]
        drift = _worse(_value(pre, m), _value(weeks[:i - 3], m), m["higher"])
        if drift is not None and drift >= 1.10:
            return "gradual"
    if len(run) >= 6:
        half = len(run) // 2
        if (_worse(_value(run[half:], m), _value(run[:half], m), m["higher"]) or 0) >= 1.20:
            return "gradual"
    return "step"


def _dip(m, weeks, i, j, z):
    before, run = weeks[:i], weeks[i:j]
    base, during = _value(before, m), _value(run, m)
    thin = _thin(m, before, run)
    return {"key": m["key"], "label": m["label"], "start": weeks[i]["week"], "end": weeks[j - 1]["week"],
            "continuing": j == len(weeks), "weeks_in_dip": j - i, "before": base, "during": during,
            "worse_by": _worse(during, base, m["higher"]), "pattern": _pattern(m, weeks, i, j), "z": z,
            "solid": z is None or z >= SOLID_Z, "thin": thin, "tested": z is not None,
            "reported": (z is None or z >= SOLID_Z) and not thin}


def find_dip(weeks, m):
    """The most convincing run of weeks that is worse than the weeks before it, or None.

    Rates and cost per meeting: every start and end week is tried, and the run that is least likely to be chance
    wins. It must be DIP_RATIO worse overall. Cost per click and volumes have no chance test, so a run counts when
    every week in it is DIP_RATIO worse than the weeks before it, for RUN_PLAIN weeks in a row.
    """
    n = len(weeks)
    if n < MIN_BASELINE_WEEKS + MIN_RUN:
        return None
    if m["key"] in ("cost_per_meeting",) or m["kind"] == "rate":
        best = None
        for i in range(MIN_BASELINE_WEEKS, n - MIN_RUN + 1):
            base = _value(weeks[:i], m)
            for j in range(i + MIN_RUN, n + 1):
                w = _worse(_value(weeks[i:j], m), base, m["higher"])
                z = _z(m, weeks[:i], weeks[i:j])
                if w is None or w < DIP_RATIO or z is None:
                    continue
                if best is None or z > best[0] + 1e-9:
                    best = (z, i, j)
        return _dip(m, weeks, best[1], best[2], best[0]) if best else None
    for i in range(MIN_BASELINE_WEEKS, n - RUN_PLAIN + 1):
        base = _value(weeks[:i], m)
        j = i
        while j < n and (_worse(_value([weeks[j]], m), base, m["higher"]) or 0) >= DIP_RATIO:
            j += 1
        if j - i >= RUN_PLAIN:
            return _dip(m, weeks, i, j, None)
    return None


def mature_weeks(result, segment):
    """One metrics dict per mature week for a campaign, in week order."""
    rows = [r for r in result["rows"] if r["maturity"] == "mature" and r["platform"] == segment["platform"]
            and r["audience"] == segment["audience"]]
    rows.sort(key=lambda r: week_order(r["week"]))
    return [{**metrics([r]), "week": r["week"]} for r in rows]


def show(key, value):
    if value is None:
        return "n/a"
    if key == "cost_per_meeting":
        return "no meetings" if value == math.inf else f"₹{value:,.0f}"
    if key in ("impressions", "spend_inr"):
        return f"{value:,.0f}" if key == "impressions" else f"₹{value:,.0f}"
    return fmt(key, value)


def _times(x):
    return "far worse" if x is None or x == math.inf or x > 99 else f"{x:.1f}x worse"


def dip_text(d):
    """One sentence about a dip."""
    way = "in one step" if d["pattern"] == "step" else "gradually"
    span = "and has not recovered" if d["continuing"] else f"until {d['end']}, then recovered"
    if d["key"] in ("impressions", "spend_inr"):
        return (f"{d['label']} fell {way} from {d['start']}: {show(d['key'], d['before'])} before, "
                f"{show(d['key'], d['during'])} since, {span}.")
    return (f"{d['label']} got worse {way} from {d['start']}: {show(d['key'], d['before'])} before, "
            f"{show(d['key'], d['during'])} since ({_times(d['worse_by'])}), {span}.")


def platform_weeks(result, platform=None):
    """One metrics dict per mature week, pooled over a platform's campaigns (or all campaigns), in week order."""
    by_week = {}
    for r in result["rows"]:
        if r["maturity"] == "mature" and (platform is None or r["platform"] == platform):
            by_week.setdefault(r["week"], []).append(r)
    return [{**metrics(rows), "week": w} for w, rows in sorted(by_week.items(), key=lambda kv: week_order(kv[0]))]


def analyse_weeks(result, segment, weeks=None, scope="campaign"):
    """Everything the week-by-week check finds for one campaign.

    Pass `weeks` (from platform_weeks) to check a platform or the whole account; `segment` is then None
    and `scope` names what is checked ("platform" or "account")."""
    weeks = mature_weeks(result, segment) if weeks is None else weeks
    need = MIN_BASELINE_WEEKS + MIN_RUN
    out = {"weeks": weeks, "enough": len(weeks) >= need, "dips": {}, "headline": None, "causes": [],
           "delivery": [], "standing": [], "sentence": ""}
    if not out["enough"]:
        out["sentence"] = (f"Only {len(weeks)} mature week(s) for this {scope}. A week-by-week check needs at "
                           f"least {need}.")
        return out
    dips = {m["key"]: find_dip(weeks, m) for m in DIP_METRICS}
    out["dips"] = dips
    head = dips["cost_per_meeting"]
    out["headline"] = head if head and head["reported"] else None
    out["causes"] = sorted((dips[s["key"]] for s in STAGES if dips[s["key"]] and dips[s["key"]]["reported"]),
                           key=lambda d: -(d["worse_by"] if d["worse_by"] != math.inf else 1e9))
    out["delivery"] = [dips[k] for k in ("impressions", "spend_inr") if dips[k] and dips[k]["reported"]]
    dipped = {d["key"] for d in out["causes"]}
    out["standing"] = ([f["label"] for f in diagnose(result, segment) if f["weak"] and f["key"] not in dipped]
                       if segment else [])
    parts = []
    if out["headline"]:
        parts.append(dip_text(out["headline"]))
    elif head and not out["standing"]:
        parts.append("Cost per meeting was worse in some weeks, but there are too few meetings to tell that "
                     "from chance.")
    parts += [dip_text(d) for d in out["causes"][:2]]
    parts += [dip_text(d) for d in out["delivery"][:1]]
    if out["standing"]:
        parts.append(f"{', '.join(out['standing'])} {'was' if len(out['standing']) == 1 else 'were'} weak against "
                     "peers with no week where it clearly got worse. That points to the set-up (audience, offer, "
                     "form or tracking) more than to a recent change.")
    if not parts:
        parts.append(f"No week-on-week dip: no metric was {DIP_RATIO - 1:.0%} or more worse than the {scope}'s "
                     "earlier weeks for several weeks in a row.")
    out["sentence"] = " ".join(parts)
    return out


def reasons(result, segment, timing=None, per_stage=2):
    """Possible reasons for each weak stage, with the test that would check each. Timing, when found, comes first.

    The data shows which stage is weak and when it moved. It cannot show why, so these are hypotheses.
    """
    timing = timing or analyse_weeks(result, segment)
    out = []
    for f in weakest(diagnose(result, segment)):
        if not f["weak"]:
            continue
        dip = timing["dips"].get(f["key"]) if timing["dips"] else None
        if dip and dip["reported"]:
            if dip["pattern"] == "step":
                what = (f"It dropped in one step in {dip['start']}, so something probably changed that week. "
                        f"Check {CHECK_FIRST[f['key']]} around then.")
            else:
                what = (f"It worsened gradually, first clearly in {dip['start']}. That fits fatigue, a saturating "
                        f"audience or rising competition. Also check {CHECK_FIRST[f['key']]}.")
            out.append({"stage": f["label"], "key": f["key"], "reason": what, "test": "Check the change history first",
                        "variable": None, "from_timing": True})
        for o in _options(f["key"], segment)[:per_stage]:
            out.append({"stage": f["label"], "key": f["key"], "reason": o["reason"], "test": o["title"],
                        "variable": o["variable"], "from_timing": False})
    for d in timing["delivery"][:1]:
        out.append({"stage": "Delivery", "key": d["key"], "from_timing": True, "variable": None,
                    "reason": f"Weekly impressions or spend fell from {d['start']}. Check {CHECK_FIRST[d['key']]}.",
                    "test": "Check budget and ad status first"})
    return out


SHORT = {"ctr": "CTR", "cpc": "Cost/click", "click_to_lead": "Click→lead", "crm_share": "Platform→CRM",
         "lead_to_meeting": "Lead→meeting", "cost_per_meeting": "Cost/meeting", "impressions": "Impressions",
         "spend_inr": "Spend"}


def short_reason(result, segment, timing=None):
    """A short line for the Campaign results table: the weak stage, since when, and the first possible reason."""
    timing = timing or analyse_weeks(result, segment)
    weak = [f for f in weakest(diagnose(result, segment)) if f["weak"]]
    if weak:
        f = weak[0]
        options = _options(f["key"], segment)
        dip = timing["dips"].get(f["key"]) if timing["dips"] else None
        since = f", since {dip['start']}" if dip and dip["reported"] else ""
        first = options[0]["reason"] if options else ""
        return f"{SHORT[f['key']]} {_times(f['worse_by'])}{since}. {first}"
    if timing["headline"] or timing["causes"]:
        d = timing["headline"] or timing["causes"][0]
        return f"{SHORT.get(d['key'], d['label'])} dip from {d['start']} ({_times(d['worse_by'])})"
    if timing["delivery"]:
        return f"{SHORT[timing['delivery'][0]['key']]} fell from {timing['delivery'][0]['start']}"
    return ""


def needs_a_look(result, segment, timing=None):
    timing = timing or analyse_weeks(result, segment)
    return bool([f for f in diagnose(result, segment) if f["weak"]] or timing["headline"] or timing["causes"]
                or timing["delivery"])


# ---- series for the charts ----

CHART_METRICS = [
    # key in metrics(), label, kind, group
    ("impressions", "Impressions", "count", "top"), ("clicks", "Clicks", "count", "top"),
    ("ctr", "Click-through rate", "pct", "top"), ("cpc", "Cost per click (₹)", "inr", "top"),
    ("spend_inr", "Spend (₹)", "count", "top"),
    ("click_to_lead", "Click to platform lead", "pct", "lead"),
    ("crm_to_platform", "Platform lead to CRM lead", "pct", "lead"),
    ("lead_to_meeting", "CRM lead to qualified meeting", "pct", "lead"),
    ("cost_per_crm_lead", "Cost per CRM lead (₹)", "inr", "lead"),
    ("qualified_meetings", "Qualified meetings", "count", "lead"),
    ("cost_per_qualified_meeting", "Cost per qualified meeting (₹)", "inr", "lead"),
]
VOLUMES = {"impressions", "clicks", "spend_inr", "qualified_meetings"}


def usable_rows(result, include_immature, weeks=None):
    """Rows for the charts. `weeks` (a set of week names) limits them to a week range."""
    wanted = {"mature", "immature"} if include_immature else {"mature"}
    return [r for r in result["rows"] if r["maturity"] in wanted and (weeks is None or r["week"] in weeks)]


def chart_rows(result, segments, include_immature=False, weeks=None):
    """Long list of {week, series, kind, <metrics>} for the selected campaigns plus average lines.

    Average lines: all campaigns, and the platform's campaigns when the selection is on one platform. For counts
    and spend the average is per campaign, so it can sit on the same axis as a single campaign.
    """
    rows = usable_rows(result, include_immature, weeks)
    names = {s["name"] for s in segments}
    platforms = {s["platform"] for s in segments}
    order = sorted({r["week"] for r in rows}, key=week_order)
    out = []

    def add(series, kind, group):
        by_week = {}
        for r in group:
            by_week.setdefault(r["week"], []).append(r)
        for week in order:
            if week not in by_week:
                continue
            m = metrics(by_week[week])
            if kind != "campaign":
                for k in VOLUMES:
                    m[k] = m[k] / len(by_week[week])
            out.append({"week": week, "series": series, "kind": kind, **m})

    for name in sorted(names):
        add(name, "campaign", [r for r in rows if f"{r['platform']} {r['audience']}" == name])
    add("All campaigns (average)", "account average", rows)
    if len(platforms) == 1:
        platform = next(iter(platforms))
        add(f"{platform} campaigns (average)", "platform average", [r for r in rows if r["platform"] == platform])
    return out, order


# which dip belongs to each chart
DIP_KEY = {"impressions": "impressions", "spend_inr": "spend_inr", "ctr": "ctr", "cpc": "cpc",
           "click_to_lead": "click_to_lead", "crm_to_platform": "crm_share", "lead_to_meeting": "lead_to_meeting",
           "cost_per_qualified_meeting": "cost_per_meeting"}


def campaign_weeks(result, segment, include_immature=False, weeks=None):
    """Week-by-week metrics for one campaign. Immature weeks are included only when asked, and marked.
    `weeks` (a set of week names) limits them to a week range."""
    rows = [r for r in usable_rows(result, include_immature, weeks) if r["platform"] == segment["platform"]
            and r["audience"] == segment["audience"]]
    rows.sort(key=lambda r: week_order(r["week"]))
    return [{**metrics([r]), "week": r["week"], "maturity": r["maturity"]} for r in rows]


def in_dip(week, dip):
    return bool(dip) and week_order(dip["start"]) <= week_order(week) <= week_order(dip["end"])


def main_dip(timing):
    """The dip to mark on a campaign's weekly table: cost per meeting if it dipped, else the biggest stage dip."""
    return timing["headline"] or (timing["causes"][0] if timing["causes"] else None) or (
        timing["delivery"][0] if timing["delivery"] else None)
