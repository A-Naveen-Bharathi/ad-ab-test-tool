"""Build the text report used by the web page download and the command line."""
from analysis import LOW_VOLUME, metrics
from funnel import WEAK_RATIO, diagnose, fmt, inference, lead_table, reach_table, root_cause
from recommend import candidates, safety_stop, variable_warning
from simulate import simulate, what_if
from weekly import analyse_weeks, needs_a_look, reasons, short_reason

# Assumed % change in the chosen stage: (small, large). For cost per click, negative means cheaper clicks.
DEFAULT_EFFECTS = {"ctr": (10, 50), "cpc": (-10, -40), "click_to_lead": (10, 50), "crm_share": (10, 30),
                   "lead_to_meeting": (10, 200)}
SCENARIO_NAMES = ("Small assumed effect", "Large assumed effect")
BROKEN_LABEL = "Broken variant (no CRM leads)"


def scenarios(lever):
    """[(label, effect)] for a stage."""
    return list(zip(SCENARIO_NAMES, DEFAULT_EFFECTS[lever], strict=True))


def inr(v):
    return "not calculable" if v is None else f"{v:,.0f}"


def pct(v):
    return "n/a" if v is None else f"{v:.0%}"


def pct1(v):
    return "n/a" if v is None else f"{v:.1%}"


def statuses(result):
    """Campaign name -> "problem" (cost), "check" (other flag), "good" or "ok"."""
    cost_problem = {s["name"] for s in candidates(result)}
    average = result["total"]["cost_per_qualified_meeting"]

    def status(s):
        if s["name"] in cost_problem:
            return "problem"
        if s["flags"]:
            return "check"
        cost = s["cost_per_qualified_meeting"]
        if cost and average and cost < average and not s["low_volume"]:
            return "good"
        return "ok"

    return {s["name"]: status(s) for s in result["segments"]}


def note(s, total):
    """One short line about a campaign, for the Notes column."""
    cost, average = s["cost_per_qualified_meeting"], total["cost_per_qualified_meeting"]
    parts = []
    if "high_cost" in s["flags"]:
        parts.append(f"Cost {cost / average:.1f}x average")
    if "no_meetings" in s["flags"]:
        parts.append("No qualified meetings")
    if "crm_gap" in s["flags"]:
        parts.append(f"CRM has {pct(s['crm_to_platform'])} of leads")
    if s["low_volume"] and "no_meetings" not in s["flags"]:
        parts.append(f"Under {LOW_VOLUME} meetings")
    if not parts and cost and average:
        gap = cost / average - 1
        parts.append("At average cost" if abs(gap) < 0.005 else
                     f"Cost {abs(gap):.0%} {'above' if gap > 0 else 'below'} average")
    return "; ".join(parts)


def summary(result):
    """(what worked, what needs attention): lists of (campaign name, sentence), most important first."""
    status, total = statuses(result), result["total"]
    good = sorted((s for s in result["segments"] if status[s["name"]] == "good"),
                  key=lambda s: s["cost_per_qualified_meeting"])
    worked = [(s["name"], f"₹{s['cost_per_qualified_meeting']:,.0f} per qualified meeting, "
                          f"{1 - s['cost_per_qualified_meeting'] / total['cost_per_qualified_meeting']:.0%} "
                          f"below average ({s['qualified_meetings']:,} meetings)") for s in good]
    checks = [s for s in result["segments"] if status[s["name"]] == "check"]
    attention = [(s["name"], note(s, total)) for s in candidates(result) + checks]
    return worked, attention


def all_timings(result):
    """Campaign name -> week-by-week findings, worked out once."""
    return {s["name"]: analyse_weeks(result, s) for s in result["segments"]}


def segment_table(result, timings=None):
    timings = timings or all_timings(result)

    def row(name, s, text, why=""):
        return {"Campaign": name, "Spend (₹)": inr(s["spend_inr"]), "CTR": pct1(s["ctr"]),
                "CRM leads": f"{s['crm_leads']:,}",
                "Qualified meetings": f"{s['qualified_meetings']:,}",
                "Cost per qualified meeting (₹)": inr(s["cost_per_qualified_meeting"]),
                "Lead to meeting": pct(s["lead_to_meeting"]),
                "CRM / platform leads": pct(s["crm_to_platform"]), "Notes": text, "Possible reason": why}
    out = [row(s["name"], s, note(s, result["total"]), short_reason(result, s, timings[s["name"]]))
           for s in result["segments"]]
    out.append(row("TOTAL", result["total"], ""))
    return out


GAP_LABELS = {"no_delivery": "No delivery", "immature": "Not yet mature",
              "no row": "No row in the file", "no valid row": "No valid row"}


def gap_table(result):
    return [{"Week": g["week"], "Campaign": g["segment"], "Gap": GAP_LABELS.get(g["gap"], g["gap"])}
            for g in result["gaps"]]


def arm_table(sim):
    return [{"Arm": a["arm"], "Status": a["status"], "Spend (₹)": inr(a["spend_inr"]),
             "Meetings": str(a["qualified_meetings"]),
             "Cost/meeting (₹)": inr(a["cost_per_qualified_meeting"])}
            for a in sim["arms"]]


def arm_funnel(sim):
    """Simulated funnel counts per arm."""
    def cpc(a):
        return "n/a" if a["cpc"] is None else f"{a['cpc']:,.1f}"

    return [{"Arm": a["arm"], "Impressions": f"{a['impressions']:,}", "Clicks": f"{a['clicks']:,}",
             "CTR": pct1(a["ctr"]), "Cost per click (₹)": cpc(a), "Platform leads": f"{a['platform_leads']:,}",
             "CRM leads": f"{a['crm_leads']:,}", "Cost per CRM lead (₹)": inr(a["cost_per_crm_lead"])}
            for a in sim["arms"]]


def stop_lines(sim):
    """Why each arm stopped, one line per arm."""
    return [f"{a['arm']}: {a['stop_reason']}." for a in sim["arms"]]


def funnel_note(sim):
    price = ("Assumed: impressions cost the same, so a higher click-through rate makes each click cheaper."
             if sim["basis"] == "cpm" else
             "Assumed: each click costs the same, so a higher click-through rate alone does not change cost per "
             "meeting. It helps only if it lowers cost per click.")
    return (f"Only the {sim['lever_label']} changes in the treatment. Every other stage keeps this campaign's "
            f"own rates, so the effect on cost per meeting is worked out, not assumed. {price}"
            + (f" {sim['note']}" if sim["note"] else ""))


def change_text(sim):
    """What the assumed change would do to cost per meeting, before any luck."""
    change = sim["expected_cost_change"]
    if change is None:
        return ""
    if abs(change) < 0.0005:
        return "On the numbers alone, this change would not move cost per qualified meeting."
    return f"On the numbers alone, this change would move cost per qualified meeting by {change:+.0%}."


def what_if_table(segment, basis):
    out = []
    for r in what_if(segment, basis):
        change = f"{r['change_pct']:+}%" + (" (capped at 100%)" if r["capped"] else "")
        moved = f"{r['cost_change']:+.0%}" if abs(r["cost_change"]) >= 0.0005 else "No change"
        out.append({"Stage": r["label"][0].upper() + r["label"][1:], "Change": change,
                    "Cost per CRM lead (₹)": inr(r["cost_per_crm_lead"]),
                    "Cost per qualified meeting (₹)": inr(r["cost_per_qualified_meeting"]),
                    "Change in cost per meeting": moved})
    return out


def plain_line(sim):
    """One plain sentence about the result, for the top of a sandbox card."""
    c, t = (a["qualified_meetings"] for a in sim["arms"])   # arms are listed Control first
    if sim["safety"]["triggered"]:
        return (f"The new version was paused after spending ₹{sim['safety']['spend_at_stop']:,.0f} "
                "with no CRM lead, so the arms are not compared.")
    counts = f"New version: {t} meetings. Original: {c} meetings."
    return counts + {
        "TREATMENT WINS": " The gap is bigger than luck would explain.",
        "CONTROL WINS": " The original is clearly better, more than luck would explain.",
    }.get(sim["verdict"], " With numbers this small, the gap could still be luck.")


def lift_text(sim):
    """Relative lift in meetings per rupee, with its 95% interval. Empty when the arms are not compared."""
    low, high, point = sim["lift_low"], sim["lift_high"], sim["lift"]
    if low is None:
        return ""

    def p(v):
        return "no upper limit" if v is None or v == float("inf") else f"{v:+.0%}"

    observed = f"{point:+.0%}" if point is not None else "not defined (control had no meetings)"
    return f"Lift in meetings per rupee: {observed}, 95% interval {p(low)} to {p(high)} (0% = no difference)."


def sim_summary(sim):
    safety = sim["safety"]
    if safety["triggered"]:
        why = ("It was set up to send no CRM leads (for example a broken form). " if sim["broken"] else
               "By bad luck it had no CRM lead by then. ")
        return (f"SIMULATED verdict: {sim['verdict']}. {why}The new version spent ₹{safety['spend_at_stop']:,.0f} "
                f"(week {safety['week']}) with no CRM lead, so it was paused. The arms are not compared, "
                "because they did not spend the same amount.")
    shares = ", ".join(f"{k.lower()} {v:.0%}" for k, v in sim["repeat_share"].items())
    text = (f"SIMULATED verdict: {sim['verdict']}. {change_text(sim)} {lift_text(sim)} "
            f"Across {sim['repeats']} repeat runs of this assumption: {shares}.")
    if safety["limit"]:
        text += (f" Safety stop (₹{safety['limit']:,.0f} with no CRM lead): not triggered. Chance that a normal "
                 f"version would be paused by bad luck: {safety['false_pause_chance']:.1%}.")
    if sim["typical"]:
        text += (" This single run is limited to typical outcomes (the middle half); "
                 "the repeat-run percentages include all outcomes.")
    if sim["low_data"]:
        text += " Warning: fewer than 5 meetings expected per arm, which is too little to judge."
    return text


def segment_of(result, test):
    return next(s for s in result["segments"]
                if s["platform"] == test["platform"] and s["audience"] == test["audience"])


def diagnosis_table(result, segment):
    """Where along the funnel this campaign falls short."""
    rows = []
    for f in diagnose(result, segment):
        bench = "no same-platform peer" if f["benchmark"] is None else (
            f"{fmt(f['key'], f['benchmark'])} ({f['benchmark_name']})")
        worse = f["worse_by"]
        verdict = ("not compared" if worse is None else "WEAK" if f["weak"] else
                   "similar" if worse > 0.95 else "better")
        times = "n/a" if worse is None else f"{worse:.2f}x" if worse < 1e6 else "no result"
        rows.append({"Stage": f["label"], "This campaign": fmt(f["key"], f["own"]), "Benchmark": bench,
                     "Times worse (1.00 = same)": times,
                     "Verdict": verdict + (" (thin data)" if f["thin"] else "")})
    return rows


# label, key in the metrics, how to show it, higher is better (None: a count, shown but not judged)
DETAIL = [
    ("Impressions", "impressions", "count", None), ("Clicks", "clicks", "count", None),
    ("Click-through rate", "ctr", "pct", True), ("Cost per click (₹)", "cpc", "inr", False),
    ("Platform leads", "platform_leads", "count", None), ("Click to platform lead", "click_to_lead", "pct", True),
    ("CRM leads", "crm_leads", "count", None), ("Platform lead to CRM lead", "crm_to_platform", "pct", True),
    ("Qualified meetings", "qualified_meetings", "count", None),
    ("CRM lead to qualified meeting", "lead_to_meeting", "pct", True),
    ("Cost per CRM lead (₹)", "cost_per_crm_lead", "inr", False),
    ("Cost per qualified meeting (₹)", "cost_per_qualified_meeting", "inr", False),
]


def _show(kind, key, value):
    if value is None:
        return "n/a"
    if kind == "count":
        return f"{value:,.0f}"
    if kind == "inr":
        return f"{value:,.1f}" if key == "cpc" and value < 100 else f"{value:,.0f}"
    return f"{value:.0%}" if key == "crm_to_platform" else f"{value:.1%}"


def detail_table(result, segment):
    """Every funnel metric for a campaign beside its platform average and the account average.

    Counts are shown as the average per campaign for the two averages, so they can be read next to one campaign.
    The judgement uses the platform average (the account average for stages other than click-through rate and
    cost per click when the platform has no other campaign).
    """
    peers = [s for s in result["segments"] if s["platform"] == segment["platform"]]
    platform = metrics(peers) if len(peers) > 1 else None
    account = result["total"]
    rows = []
    def avg(group, n, key, kind):
        if group is None:
            return None
        return group[key] / n if kind == "count" else group[key]

    for label, key, kind, higher in DETAIL:
        own = segment[key]
        p_avg, a_avg = avg(platform, len(peers), key, kind), avg(account, len(result["segments"]), key, kind)
        bench = p_avg if p_avg is not None else (None if key in ("ctr", "cpc") else a_avg)
        verdict, times = "", ""
        if higher is not None and own is not None and bench:
            worse = (bench / own if own else float("inf")) if higher else own / bench
            times = f"{worse:.2f}x" if worse < 1e6 else "no result"
            verdict = "WEAK" if worse >= WEAK_RATIO else "similar" if worse > 0.95 else "better"
        rows.append({"Metric": label, "This campaign": _show(kind, key, own),
                     "Platform average": _show(kind, key, p_avg) if platform else "n/a (only campaign on platform)",
                     "Account average": _show(kind, key, a_avg), "Times worse than platform": times,
                     "Verdict": verdict})
    return rows


def reasons_table(result, segment, timing):
    return [{"Stage": r["stage"], "Possible reason": r["reason"], "How to check": r["test"]}
            for r in reasons(result, segment, timing)]


def attention_list(result, timings):
    """Campaigns with a weak stage or a week-by-week dip, worst cost per meeting first."""
    found = [s for s in result["segments"] if needs_a_look(result, s, timings[s["name"]])]
    return sorted(found, key=lambda s: -(s["cost_per_qualified_meeting"] or 0))


def default_simulations(result, test, weeks=4, seed=42):
    segment = segment_of(result, test)
    limit, _ = safety_stop(result, segment)
    lever = test.get("stage", "lead_to_meeting")
    runs = [(label, simulate(segment, effect, weeks=weeks, seed=seed, safety_limit=limit, lever=lever))
            for label, effect in scenarios(lever)]
    if limit is not None:
        runs.append((BROKEN_LABEL, simulate(segment, -100, weeks=weeks, seed=seed, safety_limit=limit, broken=True,
                                            lever="crm_share")))
    return runs


def ideas_table(ideas):
    return [{"Rank": t["rank"], "Stage": t["stage_label"], "Possible reason": t["reason"], "Test": t["title"],
             "One variable": t["variable"]} for t in ideas]


def _md(rows):
    if not rows:
        return "_none_"

    def cell(v):
        return str(v).replace("|", "\\|")

    keys = list(rows[0])
    lines = ["| " + " | ".join(keys) + " |", "|" + "---|" * len(keys)]
    lines += ["| " + " | ".join(cell(r[k]) for k in keys) + " |" for r in rows]
    return "\n".join(lines)


def markdown_report(result, tests, simulations, sim_segment="", explanation=None, other_ideas=(), ai_ideas=()):
    ex = result["excluded"]
    timings_first = all_timings(result)
    problems = ([{"Row": b["row"], "Type": "invalid (excluded)", "Problem": b["problem"]}
                 for b in result["bad_rows"][:100]]
                + [{"Row": b["row"], "Type": "suspect (kept)", "Problem": b["problem"]}
                   for b in result["suspect_rows"][:100]])
    parts = [
        "# Campaign Summary", "",
        f"Rows read: {result['rows_read']:,}. Mature rows used: {result['rows_used']:,}. "
        f"Weeks used: {', '.join(result['weeks_used'])}. Excluded: {ex['immature']} immature, "
        f"{ex['no_delivery']} no delivery, {len(result['bad_rows'])} invalid. "
        f"Missing week + segment rows: {result['missing_count']}.", "",
        "## Results (mature rows only)", "", _md(segment_table(result, timings_first)), "",
        "## Reach and clicks", "", inference(result)["top"][0], "",
        *[f"- **{name}:** {text}" for name, text in inference(result)["top"][1]],
        "" if inference(result)["top"][1] else "_No campaign is weak on click-through rate or cost per click._", "",
        _md(reach_table(result)), "",
        "## Leads and meetings", "", inference(result)["lead"][0], "",
        *[f"- **{name}:** {text}" for name, text in inference(result)["lead"][1]],
        "" if inference(result)["lead"][1] else "_No campaign is weak at a lead or meeting stage._", "",
        _md(lead_table(result)), "",
        "## Flags", "", _md([{"Segment": f["segment"], "Flag": f["detail"]} for f in result["flags"][:100]]), "",
        "## Data gaps", "", _md([{"Week": g["week"], "Segment": g["segment"], "Gap": g["gap"]}
                                 for g in result["gaps"][:100]]), "",
        "## Invalid and suspect rows", "",
        _md(problems),
        "", "## Ranked A/B tests", "",
    ]
    if not tests:
        parts.append("No test is justified: no segment crossed the cost thresholds with enough spend.")
    timings = timings_first
    look = attention_list(result, timings)
    if look:
        parts += ["## Why campaigns are weak (stage, week and possible reasons)", "",
                  "The data shows which stage is weak and when it moved. It cannot show why, so each reason is a "
                  "hypothesis with a way to check it.", ""]
        for s in look[:10]:
            parts += [f"### {s['name']}", "", root_cause(result, s)[1], "", timings[s["name"]]["sentence"], "",
                      _md(detail_table(result, s)), "", _md(reasons_table(result, s, timings[s["name"]])), ""]
        if len(look) > 10:
            parts += [f"_{len(look) - 10} more campaigns have a weak stage or a dip. See the web page._", ""]
    if tests:
        chosen = segment_of(result, tests[0])
        parts += [f"### Where {chosen['name']} loses cost per meeting", "", root_cause(result, chosen)[1], "",
                  _md(diagnosis_table(result, chosen)), ""]
    for t in tests[:2]:
        needed = t["weeks_to_detect_doubling"]
        parts += [f"### {t['rank']}. {t['title']} ({t['segment']})", "",
                  f"- **Weak stage:** {t['stage_label']}. **Possible reason:** {t['reason']}",
                  f"- **Why:** {t['why']}", f"- **Why ranked here:** {t['ranked_on']}",
                  f"- **Hypothesis:** {t['hypothesis']}",
                  f"- **One variable:** {t['variable']}", f"- **Metric:** {t['metric']}",
                  f"- **Stop rule:** {t['stop_rule']}",
                  "- **Rough weeks to detect a doubling:** "
                  + (str(needed) if needed else "cannot be estimated (no meetings yet)"),
                  f"- **Before running:** {t['needs']}", ""]
    if other_ideas:
        parts += ["## Other possible reasons and tests (same metric and stop rule)", "",
                  "The data shows which stage is weak. It cannot show which reason is true; a test does.", "",
                  _md(ideas_table(other_ideas)), ""]
    if simulations:
        parts += ["## Sandbox test (SIMULATED)", "",
                  f"Segment: {sim_segment}. These are not real results. The treatment effect is an assumption.", ""]
        for label, sim in simulations:
            parts += [f"### {label}", ""]
            if not sim["ok"]:
                parts += [sim["reason"], ""]
                continue
            assumption = ("no CRM leads at all" if sim["broken"] else
                          f"{sim['effect_pct']:+}% {sim['lever_label']}")
            parts += [f"Assumed change: {assumption}. {sim['weeks']} weeks, seed {sim['seed']}.", "",
                      _md(arm_table(sim)), "", "Why each arm stopped:", ""] + [
                      f"- {line}" for line in stop_lines(sim)] + [
                      "", _md(arm_funnel(sim)), "", f"_{funnel_note(sim)}_", "",
                      sim_summary(sim), "", f"**Next step:** {sim['next_step']}", ""]
        first = next((sim for _, sim in simulations if sim["ok"]), None)
        if first and tests:
            parts += ["### What each single change would do (expected, no luck)", "",
                      _md(what_if_table(segment_of(result, tests[0]), first["basis"])), ""]
    if explanation:
        parts += ["## Explanation (written by Sarvam, check against the tables)", "", explanation, ""]
    if ai_ideas and tests:
        parts += ["## AI ideas, not verified", "",
                  _md([{"AI idea": i["idea"], "Hypothesis": i["hypothesis"],
                        "One variable": (i["variable"] + (" (CHECK: " + variable_warning(i["variable"]) + ")"
                                                          if variable_warning(i["variable"]) else ""))}
                       for i in ai_ideas]), "",
                  f"- **Metric (set by code):** {tests[0]['metric']}",
                  f"- **Stop rule (set by code):** {tests[0]['stop_rule']}", ""]
    return "\n".join(parts) + "\n"
