"""Sandbox A/B test. Every number produced here is SIMULATED.

Each week of each arm runs through the whole funnel: impressions, clicks, platform leads, CRM leads and
qualified meetings. The control rates come from the chosen campaign's mature data. In the treatment arm
ONE stage changes by an amount you assume (the lever); the other stages keep the campaign's own rates, so
the effect on cost per meeting is worked out, not assumed.
With equal spend per arm, the 95% interval for the ratio of meetings per rupee is exact
(Clopper-Pearson) up to 100 meetings and a Wilson approximation above that.
A ratio of 1 is the same as a difference of zero.
"""
import math
import random
from functools import lru_cache

from funnel import default_basis
from recommend import control_meetings_needed, weeks_to_detect_doubling

TREATMENT_WINS = "TREATMENT WINS"
CONTROL_WINS = "CONTROL WINS"
INCONCLUSIVE = "INCONCLUSIVE"
SAFETY_STOPPED = "STOPPED BY SAFETY STOP"


def _poisson(rng, mean):
    if mean <= 0:
        return 0
    if mean > 50:   # normal approximation for large means
        return max(0, int(round(rng.gauss(mean, math.sqrt(mean)))))
    limit, k, p = math.exp(-mean), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _binomial(rng, n, p):
    """Number of successes in n tries. Exact for small cases, normal or Poisson approximations otherwise."""
    if n <= 0 or p <= 0:
        return 0
    if p >= 1:
        return n
    spread = n * p * (1 - p)
    if spread >= 20:
        return min(n, max(0, int(round(rng.gauss(n * p, math.sqrt(spread))))))
    if p < 0.1:
        return min(n, _poisson(rng, n * p))
    return sum(rng.random() < p for _ in range(n))


LEVERS = {"ctr": "click-through rate", "cpc": "cost per click", "click_to_lead": "click-to-lead rate",
          "crm_share": "platform-to-CRM lead rate", "lead_to_meeting": "CRM-lead-to-meeting rate"}
WHAT_IF = {"ctr": (10, 25, 50), "cpc": (-10, -25, -50), "click_to_lead": (10, 25, 50),
           "crm_share": (10, 25, 50), "lead_to_meeting": (10, 25, 50)}
FUNNEL_FIELDS = ["impressions", "clicks", "platform_leads", "crm_leads", "qualified_meetings"]


def _binom_cdf(k, n, p):
    if p <= 0:
        return 1.0
    if p >= 1:
        return 1.0 if k >= n else 0.0
    lp, lq, top = math.log(p), math.log1p(-p), math.lgamma(n + 1)
    return min(1.0, sum(
        math.exp(top - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
        for i in range(k + 1)))


@lru_cache(maxsize=20000)
def share_interval(k, n):
    """95% interval for the treatment's share of all meetings (k of n)."""
    if n > 100:    # Wilson score interval: close at this size, and much faster
        z, p = 1.959964, k / n
        d = 1 + z * z / n
        mid = (p + z * z / (2 * n)) / d
        half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
        return mid - half, mid + half

    def solve(count, target):   # p where cdf(count) = target; cdf falls as p rises
        lo, hi = 0.0, 1.0
        for _ in range(50):
            mid = (lo + hi) / 2
            if _binom_cdf(count, n, mid) > target:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2

    low = 0.0 if k == 0 else solve(k - 1, 0.975)
    high = 1.0 if k == n else solve(k, 0.025)
    return low, high


def decide(treatment, control):
    """Returns (verdict, ratio_low, ratio_high) for equal spend in both arms."""
    n = treatment + control
    if n == 0:
        return INCONCLUSIVE, 0.0, math.inf
    low, high = share_interval(treatment, n)
    low = math.inf if low >= 1 else low / (1 - low)
    high = math.inf if high >= 1 else high / (1 - high)
    if low > 1:
        return TREATMENT_WINS, low, high
    if high < 1:
        return CONTROL_WINS, low, high
    return INCONCLUSIVE, low, high


def typical_range(mean):
    """The middle half of a Poisson distribution: (25th percentile, 75th percentile)."""
    if mean <= 0:
        return 0, 0
    if mean > 50:   # normal approximation for large means
        half = 0.6745 * math.sqrt(mean)
        return math.floor(mean - half), math.ceil(mean + half)
    k, p = 0, math.exp(-mean)
    total, low = p, None
    while total < 0.75:
        if low is None and total >= 0.25:
            low = k
        k += 1
        p *= mean / k
        total += p
    return (k if low is None else low), k


def lift_range(sim_low, sim_high, treatment, control):
    """Relative lift in meetings per rupee: (point, low, high), each None when it cannot be stated.
    Equal spend in both arms, so the ratio of meetings is the ratio per rupee."""
    point = treatment / control - 1 if control else None
    low = None if sim_low is None else sim_low - 1
    high = None if sim_high is None else sim_high - 1
    return point, low, high


def arm_outcomes(verdict, weeks, budget, safety):
    """Status and the reason each arm stopped."""
    ran = f"Ran all {weeks} weeks and spent its ₹{budget:,.0f} budget"
    if safety["triggered"]:
        return {"Control": ("Not compared", ran),
                "Treatment": ("Paused", f"Paused in week {safety['week']}: ₹{safety['spend_at_stop']:,.0f} spent "
                                        "with no CRM lead")}
    status = {"TREATMENT WINS": ("Loser", "Winner"), "CONTROL WINS": ("Winner", "Loser")}.get(
        verdict, ("Inconclusive", "Inconclusive"))
    return {"Control": (status[0], ran), "Treatment": (status[1], ran)}


def next_step(verdict, weeks, needed_weeks, per_arm_weekly, control_meetings, planned):
    if verdict == SAFETY_STOPPED:
        return ("Find the cause first, for example the lead form or CRM tracking, then restart the test. "
                "Do not compare the arms from this run.")
    if verdict == CONTROL_WINS:
        return "Keep the original version and archive the new one."
    if verdict == TREATMENT_WINS:
        text = ("Move the winning version to all traffic, then check cost per qualified meeting on the real data "
                "once leads are mature. A simulated win is not proof.")
        if control_meetings < planned:
            text += (f" The control arm had {control_meetings} of the about {planned} meetings planned, "
                     "so the size of the win may be overstated.")
        return text
    if needed_weeks and needed_weeks > 104:
        return (f"Do not scale. A doubling would need about {needed_weeks} weeks at this campaign's rate, more than "
                "two years, so archive the idea and test the next one.")
    if needed_weeks and needed_weeks > weeks:
        return (f"Do not scale. About {needed_weeks} weeks (₹{needed_weeks * per_arm_weekly:,.0f} per arm) is what "
                "this campaign needs to reliably detect a doubling. A bigger effect needs less time. If you test "
                "longer, fix the new length before you start and look once, at the end. Or archive the idea and "
                "test the next one.")
    return ("Do not scale. The test was already long enough to detect a doubling, so the new version is probably "
            "not that much better. Archive it and test the next idea.")


def funnel_rates(segment):
    """The campaign's own stage rates. Returns (rates, note) or (None, reason it cannot be built)."""
    needed = ["spend_inr", "impressions", "clicks", "platform_leads", "crm_leads", "qualified_meetings"]
    missing = [k for k in needed if not segment.get(k)]
    if missing:
        return None, ("This campaign has no " + ", no ".join(k.replace("_", " ") for k in missing) +
                      " in the mature data, so there is no funnel to simulate from.")
    rates = {"ctr": segment["clicks"] / segment["impressions"], "cpc": segment["spend_inr"] / segment["clicks"],
             "click_to_lead": segment["platform_leads"] / segment["clicks"],
             "crm_share": segment["crm_leads"] / segment["platform_leads"],
             "lead_to_meeting": segment["qualified_meetings"] / segment["crm_leads"]}
    note = ""
    if any(rates[k] > 1 for k in ("ctr", "click_to_lead", "crm_share", "lead_to_meeting")):
        note = ("Some counts are inconsistent (for example more CRM leads than platform leads), so that stage "
                "is treated as 100% in the simulation.")
        for k in ("ctr", "click_to_lead", "crm_share", "lead_to_meeting"):
            rates[k] = min(rates[k], 1.0)
    return rates, note


def apply_lever(base, lever, effect_pct, basis, broken=False):
    """The treatment arm's rates: one stage changed by effect_pct. Returns (rates, capped)."""
    rates, capped, e = dict(base), False, effect_pct / 100
    if lever == "cpc":
        rates["cpc"] = base["cpc"] * (1 + e)
    elif lever in LEVERS:
        rates[lever] = min(base[lever] * (1 + e), 1.0)
        capped = base[lever] * (1 + e) > 1
        if lever == "ctr" and basis == "cpm":   # impressions cost the same, so more clicks make each click cheaper
            rates["cpc"] = base["cpc"] * base["ctr"] / rates["ctr"]
    if broken:
        rates["crm_share"] = 0.0
    return rates, capped


def meetings_per_rupee(rates):
    return rates["click_to_lead"] * rates["crm_share"] * rates["lead_to_meeting"] / rates["cpc"]


def crm_leads_per_rupee(rates):
    return rates["click_to_lead"] * rates["crm_share"] / rates["cpc"]


def _week(rng, rates, spend):
    impressions = round(spend / rates["cpc"] / rates["ctr"])
    clicks = _binomial(rng, impressions, rates["ctr"])
    platform_leads = _binomial(rng, clicks, rates["click_to_lead"])
    crm_leads = _binomial(rng, platform_leads, rates["crm_share"])
    return {"spend_inr": spend, "impressions": impressions, "clicks": clicks, "platform_leads": platform_leads,
            "crm_leads": crm_leads, "qualified_meetings": _binomial(rng, crm_leads, rates["lead_to_meeting"])}


def what_if(segment, basis):
    """Expected cost per meeting if one stage changes and the others stay put. No randomness."""
    base, _ = funnel_rates(segment)
    if base is None:
        return []
    cpl, cpqm = segment["spend_inr"] / segment["crm_leads"], segment["spend_inr"] / segment["qualified_meetings"]
    rows = []
    for lever, changes in WHAT_IF.items():
        for change in changes:
            rates, capped = apply_lever(base, lever, change, basis)
            gain = meetings_per_rupee(rates) / meetings_per_rupee(base)
            rows.append({"lever": lever, "label": LEVERS[lever], "change_pct": change, "capped": capped,
                         "cost_per_crm_lead": cpl * crm_leads_per_rupee(base) / crm_leads_per_rupee(rates),
                         "cost_per_qualified_meeting": cpqm / gain, "cost_change": 1 / gain - 1})
    return rows


def _arm_row(arm, weekly, outcome):
    rows = [w for w in weekly if w["arm"] == arm]
    total = {k: sum(w[k] for w in rows) for k in ["spend_inr"] + FUNNEL_FIELDS}

    def div(a, b):
        return a / b if b else None
    return {"arm": arm, **total,
            "ctr": div(total["clicks"], total["impressions"]), "cpc": div(total["spend_inr"], total["clicks"]),
            "click_to_lead": div(total["platform_leads"], total["clicks"]),
            "crm_share": div(total["crm_leads"], total["platform_leads"]),
            "lead_to_meeting": div(total["qualified_meetings"], total["crm_leads"]),
            "cost_per_crm_lead": div(total["spend_inr"], total["crm_leads"]),
            "cost_per_qualified_meeting": div(total["spend_inr"], total["qualified_meetings"]),
            "status": outcome[0], "stop_reason": outcome[1]}


def simulate(segment, effect_pct, weeks=4, seed=42, repeats=500, typical=True, safety_limit=None, broken=False,
             lever="lead_to_meeting", basis=None):
    """effect_pct: assumed change in the chosen stage (the lever) for the treatment: +10 = 10% higher rate.
    For lever "cpc" it is the change in cost per click, so -10 means 10% cheaper clicks.

    basis: "cpc" (Google: paid per click, so a better CTR alone does not make clicks cheaper) or "cpm"
    (LinkedIn, Meta: paid per impression, so a better CTR makes each click cheaper). Default: by platform.

    typical=True redraws the single run until both arm totals are in the middle half of likely
    outcomes, so one seed cannot show a freak result. The repeat-run shares always use all outcomes.

    safety_limit: pause the treatment if it has spent this much with no CRM lead. broken=True simulates a
    version that sends no CRM leads at all (for example a broken form), to show the safety stop firing.
    """
    base, note = funnel_rates(segment)
    if base is None:
        return {"ok": False, "reason": note}
    if lever not in LEVERS:
        return {"ok": False, "reason": f"Unknown stage: {lever}."}
    if weeks < 1 or (effect_pct <= -100 and not broken):
        return {"ok": False, "reason": "Weeks must be at least 1 and the change above -100%."}
    basis = basis or default_basis(segment.get("platform", ""))

    treated, capped = apply_lever(base, lever, effect_pct, basis, broken)
    weekly_spend = segment["spend_inr"] / segment["weeks"] / 2   # per arm
    control_mean = meetings_per_rupee(base) * weekly_spend
    treatment_mean = meetings_per_rupee(treated) * weekly_spend
    arm_rates = {"Control": base, "Treatment": treated}

    rng = random.Random(seed)  # noqa: S311  # nosec B311
    ranges = {"Control": typical_range(control_mean * weeks), "Treatment": typical_range(treatment_mean * weeks)}
    for _ in range(1000):
        weekly = []
        for week in range(1, weeks + 1):
            for arm, rates in arm_rates.items():
                weekly.append({"week": week, "arm": arm, **_week(rng, rates, weekly_spend)})
        totals = {arm: sum(w["qualified_meetings"] for w in weekly if w["arm"] == arm) for arm in arm_rates}
        if not typical or all(ranges[a][0] <= totals[a] <= ranges[a][1] for a in totals):
            break

    # Safety stop: the treatment is paused if it spends safety_limit with no CRM lead. A separate random
    # sequence is used, so the normal results for a given seed do not change.
    baseline_crm_rate = segment["crm_leads"] / segment["spend_inr"]
    safety = {"limit": safety_limit, "triggered": False, "spend_at_stop": None, "week": None,
              "false_pause_chance": math.exp(-baseline_crm_rate * safety_limit) if safety_limit else None}
    arm_budget = weekly_spend * weeks
    if safety_limit is not None and safety_limit < arm_budget:
        guard = random.Random(seed + 2)  # noqa: S311  # nosec B311
        if _poisson(guard, crm_leads_per_rupee(treated) * safety_limit) == 0:
            weekly = [w for w in weekly if w["arm"] == "Control"]
            for week in range(1, weeks + 1):
                spend = min(max(safety_limit - (week - 1) * weekly_spend, 0), weekly_spend)
                weekly.append({"week": week, "arm": "Treatment", **_week(guard, treated, spend)})
            weekly.sort(key=lambda w: (w["week"], w["arm"] != "Control"))
            totals["Treatment"] = sum(w["qualified_meetings"] for w in weekly if w["arm"] == "Treatment")
            safety.update(triggered=True, spend_at_stop=safety_limit, week=math.ceil(safety_limit / weekly_spend))

    if safety["triggered"]:
        verdict, low, high = SAFETY_STOPPED, None, None
    else:
        verdict, low, high = decide(totals["Treatment"], totals["Control"])
    outcomes = arm_outcomes(verdict, weeks, arm_budget, safety)
    arms = [_arm_row(arm, weekly, outcomes[arm]) for arm in arm_rates]

    lift = lift_range(low, high, totals["Treatment"], totals["Control"]) if not safety["triggered"] \
        else (None, None, None)
    planned = control_meetings_needed()
    needed_weeks = weeks_to_detect_doubling(segment["qualified_meetings"] / segment["weeks"])
    steps = next_step(verdict, weeks, needed_weeks, weekly_spend, totals["Control"], planned)

    # How often would each verdict appear under the same assumption?
    other = random.Random(seed + 1)  # noqa: S311  # nosec B311
    counts = {TREATMENT_WINS: 0, CONTROL_WINS: 0, INCONCLUSIVE: 0}
    for _ in range(0 if safety["triggered"] else repeats):
        counts[decide(_poisson(other, treatment_mean * weeks),
                      _poisson(other, control_mean * weeks))[0]] += 1

    return {
        "ok": True,
        "label": "SIMULATED",
        "effect_pct": effect_pct, "weeks": weeks, "seed": seed, "typical": typical,
        "lever": lever, "lever_label": LEVERS[lever], "basis": basis, "capped": capped, "note": note,
        "expected_cost_change": (control_mean / treatment_mean - 1) if treatment_mean else None,
        "arms": arms, "weekly": weekly,
        "verdict": verdict, "ratio_low": low, "ratio_high": high,
        "expected_meetings_per_arm": {"Control": control_mean * weeks, "Treatment": treatment_mean * weeks},
        "repeats": repeats,
        "repeat_share": {k: v / repeats for k, v in counts.items()} if repeats and not safety["triggered"] else {},
        "safety": safety, "broken": broken,
        "lift": lift[0], "lift_low": lift[1], "lift_high": lift[2],
        "planned_control_meetings": planned, "next_step": steps,
        "low_data": control_mean * weeks < 5,
    }
