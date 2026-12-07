"""The ad funnel stage by stage: where each campaign is weak, and how a stage change moves cost per meeting.
Code only; no AI.

    cost per qualified meeting = cost per click / (click to platform lead x platform lead to CRM lead
                                                   x CRM lead to qualified meeting)

This holds exactly for any group of rows, so a gap in cost per meeting is the product of the gaps at
each stage.
"""
from analysis import LOW_VOLUME

WEAK_RATIO = 1.25   # a stage is "weak" when it is this many times worse than its benchmark (a tool choice)

# key, label, numerator, denominator, higher is better, funnel part, compared with same-platform peers only
STAGES = [
    {"key": "ctr", "label": "Click-through rate", "num": "clicks", "den": "impressions",
     "higher": True, "part": "top", "peers_only": True},
    {"key": "cpc", "label": "Cost per click", "num": "spend_inr", "den": "clicks",
     "higher": False, "part": "top", "peers_only": True},
    {"key": "click_to_lead", "label": "Click to platform lead", "num": "platform_leads", "den": "clicks",
     "higher": True, "part": "lead", "peers_only": False},
    {"key": "crm_share", "label": "Platform lead to CRM lead", "num": "crm_leads", "den": "platform_leads",
     "higher": True, "part": "lead", "peers_only": False},
    {"key": "lead_to_meeting", "label": "CRM lead to qualified meeting", "num": "qualified_meetings",
     "den": "crm_leads", "higher": True, "part": "lead", "peers_only": False},
]
STAGE = {s["key"]: s for s in STAGES}


def family(platform):
    """Google, LinkedIn, Meta, or other. Used to pick the test library and the cost basis."""
    name = str(platform).lower()
    if "google" in name:
        return "google"
    if "linkedin" in name:
        return "linkedin"
    if any(word in name for word in ("meta", "facebook", "instagram")):
        return "meta"
    return "other"


def default_basis(platform):
    """How the platform charges: 'cpc' (Google, paid per click) or 'cpm' (LinkedIn and Meta, per impression).
    Platforms you have not told us about are treated as per impression; the page lets you change it."""
    return "cpc" if family(platform) == "google" else "cpm"


def fmt(key, value):
    if value is None:
        return "n/a"
    if key == "cpc":
        return f"₹{value:,.1f}" if value < 100 else f"₹{value:,.0f}"
    return f"{value:.0%}" if key == "crm_share" else f"{value:.1%}"


def _rate(group, stage):
    bottom = sum(s[stage["den"]] for s in group)
    return sum(s[stage["num"]] for s in group) / bottom if bottom else None


def diagnose(result, segment):
    """One finding per stage for a campaign, compared with its benchmark.

    Benchmark: other campaigns on the same platform (this campaign is included in them) when there are
    at least two. Otherwise all campaigns, except click-through rate and cost per click, which differ by
    platform and so are not compared across platforms.
    """
    peers = [s for s in result["segments"] if s["platform"] == segment["platform"]]
    findings = []
    for stage in STAGES:
        if len(peers) > 1:
            group, name = peers, f"all {segment['platform']} campaigns"
        elif stage["peers_only"]:
            group, name = None, "no same-platform peer"
        else:
            group, name = [result["total"]], "all campaigns"
        own = _rate([segment], stage)
        bench = _rate(group, stage) if group else None
        worse = None
        if own is not None and bench:
            if stage["higher"]:
                worse = bench / own if own else float("inf")
            else:
                worse = own / bench
        counted = stage["num"] != "spend_inr"
        thin = counted and segment[stage["num"]] < LOW_VOLUME
        finding = {"key": stage["key"], "label": stage["label"], "part": stage["part"], "own": own,
                   "benchmark": bench, "benchmark_name": name, "worse_by": worse, "thin": thin,
                   "weak": worse is not None and worse >= WEAK_RATIO}
        if own is None:
            finding["text"] = f"{stage['label']}: no data"
        elif bench is None or worse is None:
            finding["text"] = f"{stage['label']} is {fmt(stage['key'], own)}. {name.capitalize()}, so no comparison."
        else:
            finding["text"] = (f"{stage['label']} is {fmt(stage['key'], own)} against {fmt(stage['key'], bench)} "
                               f"for {name}" + (f" ({worse:.1f}x worse)" if worse >= 1.05 else
                                                " (similar)" if worse > 0.95 else " (better)"))
            if thin:
                finding["text"] += f". Based on fewer than {LOW_VOLUME} events, so treat with care"
        findings.append(finding)
    return findings


def weakest(findings):
    """Comparable stages, worst first. If none is clearly weak, the largest gap is still listed first."""
    comparable = [f for f in findings if f["worse_by"] is not None]
    comparable.sort(key=lambda f: -(f["worse_by"]))
    weak = [f for f in comparable if f["weak"]]
    return weak or comparable[:1]


def root_cause(result, segment):
    """(findings, sentence): where along the funnel the cost per meeting is being lost."""
    findings = diagnose(result, segment)
    chosen = weakest(findings)
    cpqm, average = segment["cost_per_qualified_meeting"], result["total"]["cost_per_qualified_meeting"]
    head = (f"Cost per qualified meeting is {cpqm / average:.1f}x the average. " if cpqm and average else
            "No qualified meetings yet. ")
    if not chosen:
        return findings, head + "No stage can be compared with a benchmark."
    first = chosen[0]
    if not first["weak"]:
        return findings, head + ("No stage is clearly weak (none is 1.25x worse than its benchmark), so the gap is "
                                 f"spread over small differences. The largest: {first['text']}.")
    more = [f["label"].lower() for f in chosen[1:]]
    return findings, head + f"The biggest gap: {first['text']}." + (
        f" Also weak: {', '.join(more)}." if more else "")


def inference(result):
    """Two sets of findings for the summary. Each is (overall line, [(campaign, text)])."""
    t = result["total"]
    top_line = (f"All campaigns: {t['impressions']:,} impressions, {t['clicks']:,} clicks, click-through rate "
                f"{fmt('ctr', t['ctr'])}, cost per click {fmt('cpc', t['cpc'])}.")
    cpl, cpqm = t["cost_per_crm_lead"], t["cost_per_qualified_meeting"]
    lead_line = (f"All campaigns: {t['platform_leads']:,} platform leads, {t['crm_leads']:,} CRM leads "
                 f"({fmt('crm_share', t['crm_to_platform'])} of platform leads), {t['qualified_meetings']:,} qualified "
                 f"meetings ({fmt('lead_to_meeting', t['lead_to_meeting'])} of CRM leads). Cost per CRM lead "
                 f"{'₹' + format(cpl, ',.0f') if cpl else 'n/a'}, cost per qualified meeting "
                 f"{'₹' + format(cpqm, ',.0f') if cpqm else 'n/a'}.")
    top, lead = [], []
    for s in result["segments"]:
        for f in diagnose(result, s):
            if f["weak"]:
                (top if f["part"] == "top" else lead).append((f["worse_by"], s["name"], f["text"]))
    top.sort(reverse=True)
    lead.sort(reverse=True)
    return {"top": (top_line, [(n, t_) for _, n, t_ in top]), "lead": (lead_line, [(n, t_) for _, n, t_ in lead])}


def reach_table(result):
    def row(name, s):
        return {"Campaign": name, "Impressions": f"{s['impressions']:,}", "Clicks": f"{s['clicks']:,}",
                "CTR": fmt("ctr", s["ctr"]), "Cost per click (₹)": fmt("cpc", s["cpc"]).lstrip("₹"),
                "Cost per 1,000 impressions (₹)": "n/a" if s["cpm"] is None else f"{s['cpm']:,.0f}"}
    return [row(s["name"], s) for s in result["segments"]] + [row("TOTAL", result["total"])]


def lead_table(result):
    def inr(v):
        return "n/a" if v is None else f"{v:,.0f}"

    def row(name, s):
        return {"Campaign": name, "Platform leads": f"{s['platform_leads']:,}",
                "Click to lead": fmt("click_to_lead", s["click_to_lead"]), "CRM leads": f"{s['crm_leads']:,}",
                "CRM share": fmt("crm_share", s["crm_to_platform"]),
                "Cost per CRM lead (₹)": inr(s["cost_per_crm_lead"]),
                "Qualified meetings": f"{s['qualified_meetings']:,}",
                "Lead to meeting": fmt("lead_to_meeting", s["lead_to_meeting"]),
                "Cost per meeting (₹)": inr(s["cost_per_qualified_meeting"])}
    return [row(s["name"], s) for s in result["segments"]] + [row("TOTAL", result["total"])]


# Table column that shows each stage, so weak cells can be coloured
STAGE_COLUMN = {"ctr": "CTR", "cpc": "Cost per click (₹)", "click_to_lead": "Click to lead",
                "crm_share": "CRM share", "lead_to_meeting": "Lead to meeting"}


def weak_cells(result):
    """Campaign name -> set of table column names that are weak."""
    out = {}
    for s in result["segments"]:
        out[s["name"]] = {STAGE_COLUMN[f["key"]] for f in diagnose(result, s) if f["weak"]}
    return out
