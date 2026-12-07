"""What the AI summary is told. Code sorts every campaign into scale / watch / act, finds platform-level and
account-level dips, and lists the actions that fit each weak stage. The AI only words it.

Every threshold here is a tool choice, not a rule from the brief.
"""
import math

from analysis import metrics
from funnel import diagnose
from report import all_timings, statuses
from weekly import DIP_RATIO, analyse_weeks, dip_text, platform_weeks

MAX_PER_BUCKET = 3        # campaigns listed per bucket per platform; the rest are counted
MAX_WEEKS_SENT = 12       # most recent weeks sent for each platform
MAX_PLATFORMS = 4         # biggest platforms by spend; the payload would grow without a limit
SCALE_MAX_RATIO = 0.8     # to scale: cost per meeting at most this share of the platform's
CUT_MULTIPLE = 3.0        # at this many times the platform's cost per meeting, advise a cut
BUDGET_MULTIPLE = 2.0     # at this many times, advise a lower budget until it is fixed

# What fits each weak stage. Words only; the code never invents a percentage.
STAGE_ACTIONS = {
    "ctr": "Improve click-through rate: test new ads or creative, tighten the audience.",
    "cpc": "Reduce cost per click: review bids, match types and placements.",
    "click_to_lead": "Fix the step after the click: check the landing page and the form.",
    "crm_share": "Fix lead tracking: check that platform leads reach the CRM.",
    "lead_to_meeting": "Improve lead quality: tighten targeting or the qualification rule.",
}
NO_MEETINGS_ACTION = "Pause or cut this campaign until the cause is found: it spent money and booked no meeting."
CUT_ACTION = "Cut this campaign unless a fix is under way: cost per meeting is far above the platform's."
BUDGET_ACTION = "Reduce the budget until the weak stage is fixed."
DELIVERY_ACTION = "Check budget limits, campaign status and approvals: delivery fell."
SCALE_HOW = "Raise the budget in steps and check cost per qualified meeting after each step."


def _money(v):
    return "no meetings" if v is None or v == math.inf else f"₹{v:,.0f}"


def _times(v):
    return f"{v:.1f} times"


def _share(part, whole):
    return f"{part / whole:.0%}" if whole else "n/a"


def heading(platform):
    """'Google' becomes 'Google Ads'; a name that already ends in 'ads' is left alone."""
    name = platform.strip()
    return name if name.lower().endswith("ads") else f"{name} Ads"


def _platform_names(result):
    """Platforms present, biggest spend first."""
    spend = {}
    for s in result["segments"]:
        spend[s["platform"]] = spend.get(s["platform"], 0) + s["spend_inr"]
    return sorted(spend, key=lambda p: (-spend[p], p))[:MAX_PLATFORMS]


def weekly_series(weeks):
    """The most recent weeks as short rows, and the weeks that cost clearly more than usual."""
    rows = [f"{w['week']}: {_money(w['cost_per_qualified_meeting'])} per meeting, {w['qualified_meetings']} meetings"
            for w in weeks]
    usual = metrics_cost(weeks)
    high = []
    for w in weeks:
        cost = w["cost_per_qualified_meeting"]
        if usual and (cost is None or cost == math.inf or cost >= DIP_RATIO * usual):
            high.append(f"{w['week']}: {_money(cost)} against {_money(usual)} on average, "
                        f"{w['qualified_meetings']} qualified meetings")
    return rows[-MAX_WEEKS_SENT:], high


def metrics_cost(weeks):
    spend = sum(w["spend_inr"] for w in weeks)
    meetings = sum(w["qualified_meetings"] for w in weeks)
    return spend / meetings if meetings else None


def overall_view(result):
    """The account and each platform: the numbers, week by week, and any dip."""
    def view(label, weeks, scope, row):
        series, high = weekly_series(weeks)
        check = analyse_weeks(result, None, weeks=weeks, scope=scope)
        item = {"name": label, "spend": _money(row["spend_inr"]),
                "qualified_meetings": row["qualified_meetings"],
                "cost_per_qualified_meeting": _money(row["cost_per_qualified_meeting"]),
                "cost_per_meeting_by_week": series,
                "dip_found": check["sentence"] if check["enough"] else None,
                "weeks_clearly_above_usual_cost": high[:4]}
        if not check["enough"]:
            item["dip_found"] = "Too few mature weeks to check for a dip."
        return item

    account = view("All platforms", platform_weeks(result), "account", result["total"])
    platforms = []
    average = result["total"]["cost_per_qualified_meeting"]
    for name in _platform_names(result):
        rows = [s for s in result["segments"] if s["platform"] == name]
        row = metrics_of(rows)
        item = view(name, platform_weeks(result, name), "platform", row)
        cost = row["cost_per_qualified_meeting"]
        if cost and average:
            item["against_account_average"] = f"{_times(cost / average)} the account average"
        item["share_of_spend"] = _share(row["spend_inr"], result["total"]["spend_inr"])
        platforms.append(item)
    return {"account": account, "platforms": platforms}


def metrics_of(segments):
    """Pooled numbers for a list of campaigns (their totals add up)."""
    return metrics([{c: s[c] for c in ("impressions", "clicks", "spend_inr", "platform_leads", "crm_leads",
                                         "qualified_meetings")} for s in segments])


def _weak(result, s):
    return [f for f in diagnose(result, s) if f["weak"]]


def _dips(timing):
    """Every reported dip for a campaign: the headline, the stage causes and the delivery dips."""
    found = ([timing["headline"]] if timing["headline"] else []) + timing["causes"] + timing["delivery"]
    return [d for d in found if d]


def classify(result, s, status, timing, platform_cost):
    """'act', 'scale', 'watch' or None (steady, nothing to say) for one campaign."""
    dips = _dips(timing)
    weak = _weak(result, s)
    headline = timing["headline"]
    if status == "problem" or (headline and headline["continuing"]):
        return "act"
    cheap = s["cost_per_qualified_meeting"] <= SCALE_MAX_RATIO * platform_cost
    if status == "good" and not weak and not dips and cheap:
        return "scale"
    if weak or dips or status == "check" or s["low_volume"]:
        return "watch"
    return None


def _item(result, s, bucket, timing, platform_cost):
    cost = s["cost_per_qualified_meeting"]
    weak = _weak(result, s)
    item = {"campaign": s["name"][:80], "spend": _money(s["spend_inr"]),
            "qualified_meetings": s["qualified_meetings"], "mature_weeks": s["weeks"],
            "cost_per_qualified_meeting": _money(cost)}
    if cost and platform_cost:
        item["against_platform_average"] = f"{_times(cost / platform_cost)} the platform average"
    if weak:
        item["weak_stages"] = [f"{f['label']}: {f['worse_by']:.1f} times worse than the platform"
                               if f["worse_by"] != math.inf else f"{f['label']}: far worse than the platform"
                               for f in weak[:2]]
    dips = _dips(timing)
    if dips:
        item["week_by_week"] = dip_text(dips[0])
    if bucket == "watch":
        why = []
        if s["low_volume"]:
            why.append(f"only {s['qualified_meetings']} qualified meetings, so the cost is uncertain")
        if "crm_gap" in s["flags"]:
            why.append("the CRM has far fewer leads than the platform reports")
        if cost and platform_cost and cost <= platform_cost and (weak or dips):
            why.append("cost per meeting is fine so far, but a stage or a week is slipping")
        if why:
            item["why_watch"] = why
    if bucket == "act":
        item["extra_spend_against_average"] = _money(max(s["excess_spend"] or 0, 0))
        actions = []
        if s["spend_inr"] > 0 and s["qualified_meetings"] == 0:
            actions.append(NO_MEETINGS_ACTION)
        elif cost and platform_cost and cost >= CUT_MULTIPLE * platform_cost:
            actions.append(CUT_ACTION)
        elif cost and platform_cost and cost >= BUDGET_MULTIPLE * platform_cost:
            actions.append(BUDGET_ACTION)
        actions += [STAGE_ACTIONS[f["key"]] for f in weak if f["key"] in STAGE_ACTIONS][:2]
        if timing["delivery"]:
            actions.append(DELIVERY_ACTION)
        item["allowed_actions"] = actions or ["Review this campaign: its cost per meeting is above average."]
    return item


def campaign_buckets(result):
    """For each platform: campaigns to scale, watch and act on, with counts and the platform's heading."""
    timings = all_timings(result)
    status = statuses(result)
    out = []
    for name in _platform_names(result):
        segments = [s for s in result["segments"] if s["platform"] == name]
        pooled = metrics_of(segments)
        platform_cost = pooled["cost_per_qualified_meeting"] or 0
        groups = {"act": [], "scale": [], "watch": []}
        steady = 0
        for s in segments:
            bucket = classify(result, s, status[s["name"]], timings[s["name"]], platform_cost)
            if bucket:
                groups[bucket].append(s)
            else:
                steady += 1
        groups["act"].sort(key=lambda s: -(s["excess_spend"] or 0))
        groups["scale"].sort(key=lambda s: s["cost_per_qualified_meeting"])
        groups["watch"].sort(key=lambda s: -s["spend_inr"])
        entry = {"heading": heading(name), "campaigns_on_platform": len(segments),
                 "campaigns_with_nothing_to_report": steady, "how_to_scale": SCALE_HOW}
        for bucket, key in (("scale", "campaigns_to_scale"), ("watch", "campaigns_to_watch_closely"),
                            ("act", "campaigns_needing_immediate_action")):
            chosen = groups[bucket]
            entry[key] = [_item(result, s, bucket, timings[s["name"]], platform_cost)
                          for s in chosen[:MAX_PER_BUCKET]]
            if len(chosen) > MAX_PER_BUCKET:
                entry[f"{key}_not_listed"] = len(chosen) - MAX_PER_BUCKET
        out.append(entry)
    return out
