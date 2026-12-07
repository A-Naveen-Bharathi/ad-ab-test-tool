"""Rank A/B tests for one campaign. Rules and a fixed library only; no AI.

Campaigns with a cost problem are ranked by extra spend. For the chosen campaign, the weakest funnel
stages come first (see funnel.py), and each stage has its possible reasons and the test for each.
"""
import math
import re

from funnel import diagnose, family, weakest

Z_ALPHA, Z_POWER = 1.959964, 0.841621   # 95% confidence (two-sided), 80% power
SAFETY_MULTIPLE = 3   # safety stop: this many times the cost per CRM lead, with no lead

ALL = ("google", "linkedin", "meta", "other")
SOCIAL = ("linkedin", "meta", "other")


def _r(stage, platforms, reason, title, variable, hypothesis, needs, search_only=False):
    return {"stage": stage, "platforms": platforms, "reason": reason, "title": title, "variable": variable,
            "hypothesis": hypothesis, "needs": needs, "search_only": search_only}


# Every entry is a possible reason a funnel stage is weak, and the one-variable test that would check it.
# The data cannot say which reason is true; the test is how you find out.
LIBRARY = [
    # Click-through rate
    _r("ctr", ALL, "The ad message does not stand out or match what people want",
       "Test a new headline", "Ad headline",
       "A clearer headline raises click-through rate, which lowers cost per qualified meeting.",
       "Prepare one new headline. Keep the audience, image and landing page the same."),
    _r("ctr", ALL, "The call to action is weak", "Test a different call to action", "Call to action text",
       "A stronger call to action raises click-through rate, which lowers cost per qualified meeting.",
       "Prepare one alternative call to action."),
    _r("ctr", ("google",), "The ad does not show the offer or proof", "Add one ad extension",
       "Ad extension (sitelinks)",
       "An extension that shows the offer raises click-through rate, which lowers cost per qualified meeting.",
       "Choose one extension type. Google Ads only.", search_only=True),
    _r("ctr", ("google",), "The description line does not give a reason to click", "Test a new description line",
       "Ad description text",
       "A sharper description raises click-through rate, which lowers cost per qualified meeting.",
       "Prepare one new description.", search_only=True),
    _r("ctr", SOCIAL, "The image or format does not catch attention", "Test a different image", "Ad image",
       "A more eye-catching image raises click-through rate, which lowers cost per qualified meeting.",
       "Prepare one new image. Keep the text the same."),
    _r("ctr", ("linkedin", "meta"), "The format does not suit the feed", "Test a different ad format",
       "Ad format (single image vs video or document)",
       "A format that suits the feed raises click-through rate, which lowers cost per qualified meeting.",
       "Prepare one alternative format."),
    _r("ctr", ("linkedin",), "Too many people who are not a fit see the ad", "Test a tighter job-title audience",
       "Job title targeting",
       "A tighter audience raises click-through rate, which lowers cost per qualified meeting.",
       "Agree which titles to keep. Check the audience stays large enough."),
    # Cost per click
    _r("cpc", ("google",), "Low ad relevance raises the price per click", "Test tighter ad groups",
       "Ad group structure (one theme per group)",
       "Tighter ad groups improve relevance and lower cost per click.",
       "Check how keywords are grouped today.", search_only=True),
    _r("cpc", ("google",), "The bidding strategy overpays for clicks", "Test a different bidding strategy",
       "Bidding strategy (current vs one alternative)",
       "A better-fitting bidding strategy lowers cost per click.",
       "Check the current strategy and the conversion tracking it relies on."),
    _r("cpc", ("google",), "Broad match pulls in costly, loosely related searches", "Test phrase or exact match",
       "Keyword match type",
       "Tighter match types lower cost per click.",
       "Check the current match types. Expect less volume.", search_only=True),
    _r("cpc", ("google",), "Bids are too high on low-value keywords", "Test lower bids on the costliest keywords",
       "Bid level on the costliest keywords",
       "Lower bids on costly keywords lower cost per click.",
       "Search terms or keyword report, to pick the keywords. Not part of this data.", search_only=True),
    _r("cpc", ("google",), "Competitors are bidding up peak hours", "Test a different ad schedule",
       "Ad schedule (hours or days)",
       "Running when auctions are cheaper lowers cost per click.",
       "Check results by hour or day. Not part of this data."),
    _r("cpc", ("linkedin",), "The audience is small and heavily competed", "Test a wider audience", "Audience size",
       "A wider audience lowers cost per click.", "Agree how much wider the audience can go."),
    _r("cpc", ("linkedin",), "The bid type does not match the goal", "Test manual bidding against maximum delivery",
       "Bidding type",
       "A better-fitting bid type lowers cost per click.", "Check the current bid type."),
    _r("cpc", ("linkedin",), "The ad format is expensive for this audience", "Test a different ad format",
       "Ad format (single image vs document or video)",
       "A cheaper format lowers cost per click.", "Prepare one alternative format."),
    _r("cpc", ("linkedin",), "Extra network traffic is weaker or costlier",
       "Test with and without the audience network", "Audience network setting",
       "Removing weaker traffic lowers cost per click.", "Check the current setting."),
    _r("cpc", ("meta",), "Placements mix cheap and costly traffic", "Test automatic placements against feed only",
       "Placements",
       "A better placement mix lowers cost per click.", "Check the current placements."),
    _r("cpc", ("meta",), "The audience is too narrow or overlaps other ads", "Test a broader audience",
       "Audience size", "A broader audience lowers cost per click.", "Check audience overlap between campaigns."),
    _r("cpc", ("meta",), "The creative is tired, so people stop clicking", "Test a fresh creative", "Ad creative",
       "A fresh creative lowers cost per click.", "Prepare one new creative."),
    _r("cpc", ("meta",), "Delivery is not cost-controlled", "Test a cost cap against lowest cost", "Bid strategy",
       "A cost cap lowers cost per click.", "Agree the cost cap level."),
    _r("cpc", ("other",), "The bid or audience is not tuned", "Test a different bid setting", "Bid setting",
       "A better bid setting lowers cost per click.", "Check how this platform charges."),
    # Click to platform lead
    _r("click_to_lead", ALL, "The landing page headline does not match the ad", "Match the headline to the ad",
       "Landing page headline",
       "A matching headline raises the share of clicks that become leads, which lowers cost per qualified meeting.",
       "Confirm ads lead to a landing page you can split-test."),
    _r("click_to_lead", ALL, "The form is too long", "Shorten the form", "Number of form fields",
       "A shorter form raises the share of clicks that become leads, which lowers cost per qualified meeting.",
       "Decide which fields to drop. Watch that lead quality does not fall."),
    _r("click_to_lead", ALL, "The offer is not strong enough", "Test a different offer",
       "Offer (current vs one alternative, such as a demo or a guide)",
       "A stronger offer raises the share of clicks that become leads, which lowers cost per qualified meeting.",
       "Agree the alternative offer and have it ready."),
    _r("click_to_lead", ALL, "The page is slow or hard to use on a phone", "Test a lighter, faster page",
       "Landing page speed",
       "A faster page raises the share of clicks that become leads, which lowers cost per qualified meeting.",
       "Check page speed on a phone first."),
    _r("click_to_lead", ALL, "The page has too much text", "Shorten the landing page", "Landing page length",
       "A shorter page raises the share of clicks that become leads, which lowers cost per qualified meeting.",
       "Decide what to cut. Keep the headline, offer and form the same."),
    _r("click_to_lead", ALL, "The button does not say what happens next", "Test the form button text",
       "Form button text",
       "Clearer button text raises the share of clicks that become leads, which lowers cost per qualified meeting.",
       "Prepare one alternative."),
    _r("click_to_lead", ("google",), "Searchers land on a page that does not fit their search",
       "Send traffic to a dedicated page", "Landing page destination",
       "A page built for the search raises the share of clicks that become leads.",
       "Build the dedicated page."),
    _r("click_to_lead", ("linkedin", "meta"), "Leaving the platform loses people",
       "Compare a native lead form with the landing page", "Where the lead is captured",
       "A different capture step raises the share of clicks that become leads.",
       "Check which is used now, and that both send leads to the CRM."),
    # Platform lead to CRM lead
    _r("crm_share", ALL, "Leads fail to reach the CRM because the sync or tracking breaks",
       "Test a direct form-to-CRM connection against the current sync", "Lead sync method",
       "A direct connection raises the share of platform leads that reach the CRM.",
       "Check the sync log first: this may be a bug to fix, not a test."),
    _r("crm_share", ALL, "Fake, repeat or incomplete leads are filtered out", "Require a work email",
       "Work email requirement",
       "A work-email rule raises the share of platform leads that reach the CRM.",
       "Decide how to handle personal emails."),
    _r("crm_share", ALL, "Leads are dropped by the CRM's own rules", "Test a confirmation step after sign-up",
       "Confirmation step after sign-up",
       "A confirmation step raises the share of platform leads that are accepted by the CRM.",
       "Check the CRM's acceptance rules."),
    _r("crm_share", ALL, "Tracking IDs are lost, so leads cannot be matched", "Test a hidden tracking field",
       "Hidden tracking field",
       "A hidden tracking field raises the share of platform leads that can be matched in the CRM.",
       "Check how leads are matched today."),
    _r("crm_share", ("meta",), "Instant forms collect low-intent leads", "Test a higher-intent instant form",
       "Instant form type (more effort vs less effort)",
       "A higher-intent form raises the share of platform leads that reach the CRM.",
       "Prepare the alternative form."),
    # CRM lead to qualified meeting
    _r("lead_to_meeting", ALL, "Leads are not a good fit", "Add one qualifying question", "One extra form question",
       "A qualifying question filters weak leads and raises the share of CRM leads that become meetings.",
       "Confirm leads come through a form you can edit."),
    _r("lead_to_meeting", ALL, "Follow-up is slow", "Test faster first contact", "Time to first contact",
       "Faster follow-up raises the share of CRM leads that become meetings.",
       "Sales must agree a response time."),
    _r("lead_to_meeting", ALL, "Booking a meeting takes too many steps", "Test an instant booking link",
       "Meeting booking step (link vs email request)",
       "Easier booking raises the share of CRM leads that become meetings.",
       "A booking link must be ready."),
    _r("lead_to_meeting", ALL, "The offer attracts people who do not want a meeting", "Test a demo offer",
       "Offer (current vs demo)",
       "An offer that implies a meeting raises the share of CRM leads that become meetings.",
       "Agree the demo offer."),
    _r("lead_to_meeting", ALL, "Leads go quiet after sign-up", "Test a reminder message after sign-up",
       "Follow-up message after sign-up",
       "A reminder raises the share of CRM leads that become meetings.",
       "Prepare one reminder message."),
    _r("lead_to_meeting", ("google",), "Broad keywords bring researchers, not buyers", "Add a negative keyword list",
       "Negative keyword list",
       "Adding negative keywords raises the share of CRM leads that become meetings.",
       "Search terms report, to build the list. Not part of this data.", search_only=True),
    _r("lead_to_meeting", ("linkedin",), "The wrong seniority or industry is reached", "Narrow job titles or seniority",
       "Job title or seniority targeting",
       "Targeting likely decision makers raises the share of CRM leads that become meetings.",
       "Agree which titles buy. Check the smaller audience can still deliver."),
    _r("lead_to_meeting", ("meta",), "Interest audiences are loose", "Test a lookalike of past meeting-bookers",
       "Audience source (interests vs lookalike)",
       "A lookalike of past meeting-bookers raises the share of CRM leads that become meetings.",
       "Needs a list of past meeting-bookers."),
]


def control_meetings_needed():
    """Qualified meetings the control arm needs for a 50/50 split to detect 2x meetings per rupee."""
    return math.ceil(1.5 * ((Z_ALPHA + Z_POWER) / math.log(2)) ** 2)


def weeks_to_detect_doubling(weekly_meetings):
    """Rough weeks needed for a 50/50 split to detect 2x meetings per rupee."""
    per_arm = weekly_meetings / 2
    if per_arm <= 0:
        return None
    return math.ceil(1.5 * ((Z_ALPHA + Z_POWER) / math.log(2)) ** 2 / per_arm)


# A variable that joins two changes with one of these is probably more than one variable
MULTI_VARIABLE = re.compile(r"\s(?:and|plus|with|along with|as well as|both)\s|[,;&+]", re.IGNORECASE)


def variable_warning(variable):
    """A warning if the text suggests more than one thing changes, else an empty string.
    A rough check on wording only: it flags, it does not reject."""
    if MULTI_VARIABLE.search(re.sub(r"\(.*?\)", "", variable)):
        return "May change more than one thing. Split it into separate tests."
    return ""


def candidates(result):
    """Campaigns with a cost problem, biggest extra spend first."""
    benchmark = result["total"]["cost_per_qualified_meeting"]
    if not benchmark:
        return []
    chosen = []
    for s in result["segments"]:
        if "high_cost" in s["flags"]:
            chosen.append(s)
        # Zero meetings only counts once spend was enough to expect at least one
        elif "no_meetings" in s["flags"] and s["spend_inr"] >= benchmark:
            chosen.append(s)
    return sorted(chosen, key=lambda s: (-s["excess_spend"], s["name"]))


def safety_stop(result, segment):
    """Returns (spend limit, sentence). Based on the higher cost per CRM lead, so a normal
    version is unlikely to be paused by luck."""
    own, overall = segment["cost_per_crm_lead"], result["total"]["cost_per_crm_lead"]
    if not own and not overall:
        return None, "Safety stop: cannot be set, because the file has no CRM leads to base it on."
    limit = SAFETY_MULTIPLE * max(own or 0, overall or 0)
    basis = (f"the higher of this campaign's ₹{own:,.0f} and the overall ₹{overall:,.0f} cost per CRM lead"
             if own and overall else
             f"the overall ₹{overall:,.0f} cost per CRM lead, as this campaign has none")
    return limit, (f"Safety stop: pause the new version if it has spent ₹{limit:,.0f} with no CRM lead "
                   f"({SAFETY_MULTIPLE}x {basis}).")


def _sentence(text):
    return text[:1].upper() + text[1:]


def _options(stage, segment):
    """The library entries for one stage that fit this campaign's platform."""
    fit, search = family(segment["platform"]), "search" in segment["audience"].lower()
    found = [i for i in LIBRARY if i["stage"] == stage and fit in i["platforms"] and (search or not i["search_only"])]
    return sorted(found, key=lambda i: len(i["platforms"]))   # tests made for this platform first


def ideas_for(result, segment, run_weeks=4):
    """Every possible reason and test for the campaign's weak stages, with the best two first.

    Test 1 is the first test for the weakest stage. Test 2 is the first test for the next weakest stage,
    or a second reason for the same stage when only one stage is weak. Each test has the same stop rule.
    """
    chosen = weakest(diagnose(result, segment))
    if not chosen:
        chosen = [f for f in diagnose(result, segment) if f["key"] == "lead_to_meeting"]
    options = [(f, _options(f["key"], segment)) for f in chosen]
    options = [(f, o) for f, o in options if o]
    picked = []
    if options:
        picked.append((options[0][0], options[0][1][0]))
        if len(options) > 1:
            picked.append((options[1][0], options[1][1][0]))
        elif len(options[0][1]) > 1:
            picked.append((options[0][0], options[0][1][1]))
    ordered = picked + [(f, i) for f, o in options for i in o if (f, i) not in picked]

    benchmark = result["total"]["cost_per_qualified_meeting"]
    cpqm = segment["cost_per_qualified_meeting"]
    reason = (f"{segment['name']}: cost per qualified meeting ₹{cpqm:,.0f} against an overall average "
              f"of ₹{benchmark:,.0f}"
              if cpqm else
              f"{segment['name']}: ₹{segment['spend_inr']:,.0f} spent with no qualified meetings")
    cap = segment["spend_inr"] / segment["weeks"] / 2 * run_weeks
    limit, safety = safety_stop(result, segment)
    needed = weeks_to_detect_doubling(segment["qualified_meetings"] / segment["weeks"])
    sample = (f"About {control_meetings_needed()} qualified meetings in the control arm are needed to detect a "
              "doubling (80% power). "
              + (f"At this campaign's rate that takes about {needed} weeks. " if needed else
                 "This campaign has no meetings yet, so the time cannot be estimated. ")
              + "With fewer, a win may be overstated, and INCONCLUSIVE means too little data, not no difference.")
    next_step = ("If INCONCLUSIVE, do not scale. Either run a new test planned for"
                 + (f" about {needed} weeks (a doubling needs that long; a bigger effect needs less)"
                    if needed else " a longer time")
                 + ", with the length fixed before it starts, or archive the idea and test the next one.")
    points = [
        ("Setup", "Fix before starting. Split budget 50/50."),
        ("Length", f"Stop spending after {run_weeks} weeks or ₹{cap:,.0f} per arm, whichever comes first, "
                   "then wait until leads are mature."),
        ("Minimum sample", sample),
        ("Safety stop", _sentence(safety.removeprefix("Safety stop: "))),
        ("No peeking", "Apart from the safety stop, do not stop early because one arm looks better. "
                       "Compare the arms once, at the end."),
        ("Decision", "Name a winner only if the 95% interval for the difference excludes zero; otherwise "
                     "report INCONCLUSIVE. " + next_step),
    ]
    stop_rule = " ".join([points[0][1], points[1][1], f"Minimum sample: {sample}", safety, points[4][1],
                          points[5][1]])

    stop_short = f"After {run_weeks} weeks or ₹{cap:,.0f} per arm, whichever comes first."
    if limit is not None:
        stop_short += f" Pause the new version early if it spends ₹{limit:,.0f} with no CRM lead."

    tests = []
    for rank, (finding, idea) in enumerate(ordered, start=1):
        needs = idea["needs"]
        if "crm_gap" in segment["flags"] and finding["key"] != "crm_share":
            needs += " Also check lead tracking first: CRM leads are well below platform leads."
        tests.append({
            "rank": rank,
            "segment": segment["name"],
            "platform": segment["platform"],
            "audience": segment["audience"],
            "title": idea["title"],
            "stage": finding["key"],
            "stage_label": finding["label"],
            "reason": idea["reason"],
            "why": reason + f". Spend above the overall average: ₹{segment['excess_spend']:,.0f}.",
            "ranked_on": finding["text"],
            "hypothesis": idea["hypothesis"],
            "variable": idea["variable"] + " (everything else unchanged)",
            "metric": "Cost per qualified meeting (guardrail: qualified meeting count must not fall)",
            "stage_metric": finding["label"],
            "stop_rule": stop_rule,
            "stop_points": points,
            "stop_short": stop_short,
            "safety_stop_limit": limit,
            "weeks_to_detect_doubling": needed,
            "needs": needs,
        })
    return tests


def recommend(result, run_weeks=4, platform=None, audience=None):
    """Ideas for the chosen campaign (default: the one with the most extra spend).

    The first two are the ranked A/B tests. Returns [] if no campaign justifies a test.
    """
    found = candidates(result)
    if platform:
        found = [s for s in found if s["platform"].lower() == platform.lower()]
    if audience:
        found = [s for s in found if s["audience"].lower() == audience.lower()]
    return ideas_for(result, found[0], run_weeks) if found else []
