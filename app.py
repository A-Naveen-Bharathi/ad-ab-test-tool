"""Web page:  streamlit run app.py"""
import hashlib
import html as html_lib
import hmac
import os
import re
import threading
import time
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from analysis import CRM_GAP_RATIO, HIGH_COST_MULTIPLE, LOW_VOLUME, DataError, analyse, metrics
from explain import ExplainError, build_payload, explain, sections
from pdf_report import pdf_report
from funnel import (WEAK_RATIO, default_basis, family, inference, lead_table, reach_table, root_cause,
                    weak_cells, weakest)
from funnel import diagnose as findings_for
from recommend import LIBRARY, candidates, ideas_for, safety_stop, variable_warning, weeks_to_detect_doubling
from report import (BROKEN_LABEL, DEFAULT_EFFECTS, all_timings, arm_funnel, arm_table, attention_list, change_text,
                    detail_table, diagnosis_table, funnel_note, gap_table, ideas_table, inr, plain_line,
                    reasons_table, scenarios, segment_table, sim_summary, statuses, stop_lines, summary,
                    what_if_table)
from simulate import LEVERS, simulate
from analysis import _week_order as week_order
from weekly import CHART_METRICS, DIP_KEY, campaign_weeks, chart_rows, in_dip, main_dip, usable_rows

MAX_AI_CALLS = 5          # per browser session, to protect credit
MAX_AI_CALLS_PER_DAY = 20  # all visitors together; resets if the app restarts
MAX_WRONG_PASSWORDS = 5   # per browser session
MIN_PASSWORD_LENGTH = 12
SHOW_ROWS = 500
CHART_ROWS = 200          # most campaigns drawn in the chart
SUMMARY_ROWS = 5
WHY_ROWS = 15             # campaigns explained under Campaign results
STAGE_LABELS = {"ctr": "Click-through rate", "cpc": "Cost per click", "click_to_lead": "Click to platform lead",
                "crm_share": "Platform lead to CRM lead", "lead_to_meeting": "CRM lead to qualified meeting"}
MIN_SLIDER_WEEKS, MAX_SLIDER_WEEKS = 26, 104   # the slider grows to the weeks needed, up to two years
COLOURS = {"problem": "#DC2626", "check": "#D97706", "good": "#16A34A", "ok": "#9094AD"}
ROW_STYLES = {"problem": "background-color: #FEECEC; color: #991B1B",
              "check": "background-color: #FEF4DC; color: #855506",
              "good": "background-color: #E4F5E9; color: #156534"}
FILTERS = {"All": ("problem", "check", "good", "ok"), "Needs attention": ("problem", "check"),
           "Doing well": ("good",)}

st.set_page_config(page_title="Campaign Summary", page_icon=":material/monitoring:", layout="wide")


def setting(name):
    try:
        value = st.secrets.get(name)
    except Exception:   # no secrets file, e.g. on a laptop
        value = None
    return str(value or os.environ.get(name) or "")


@st.cache_data(max_entries=5, ttl=3600, show_spinner="Reading file...")
def run_analysis(data):
    return analyse(data)


@st.cache_data(max_entries=20, show_spinner="Simulating...")
def run_simulation(segment, effect, weeks, seed, typical, limit, broken=False, lever="lead_to_meeting", basis="cpm"):
    return simulate(segment, effect, weeks=weeks, seed=seed, typical=typical, safety_limit=limit, broken=broken,
                    lever=lever, basis=basis)


@st.cache_resource
def daily_usage():
    """One counter shared by every visitor."""
    return {"day": None, "calls": 0, "lock": threading.Lock()}


def take_daily_slot():
    usage = daily_usage()
    with usage["lock"]:
        today = time.strftime("%Y-%m-%d")
        if usage["day"] != today:
            usage.update(day=today, calls=0)
        if usage["calls"] >= MAX_AI_CALLS_PER_DAY:
            return False
        usage["calls"] += 1
        return True


def plain(text):
    """Escape Markdown, so text from an uploaded file cannot become a link or an image."""
    text = str(text).replace("://", ": //").replace("www.", "www .")
    return re.sub(r"([\\`*_{}\[\]()<>#+!|~$:])", r"\\\1", text)


def no_links(text):
    """Keep the AI reply's headings and bullets, but remove any link or image."""
    return re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("![", "[").replace("://", ": //")


def bullet_points(points):
    return "\n".join(f"- **{part}:** {plain(text)}" for part, text in points)


def show_summary(text):
    """The AI reply: the overall view across the top, then one box for each platform, the A/B tests and the gaps."""
    parts = sections(text)
    for title, body in parts:
        if title == "Overall performance":
            with st.container(border=True):
                st.markdown(f"##### {title}")
                st.markdown(no_links(body))
    boxes = [(title, body) for title, body in parts if title != "Overall performance"]
    for start in range(0, len(boxes), 2):
        for column, (title, body) in zip(st.columns(2), boxes[start:start + 2], strict=False):
            with column.container(border=True, height="stretch"):
                if title:
                    st.markdown(f"##### {title}")
                st.markdown(no_links(body))


def show(rows):
    st.dataframe(rows, hide_index=True, width="stretch")


WEAK_STYLE = "background-color: #FEF4DC; color: #855506; font-weight: 600"


def show_funnel_inference(result):
    """Two sets of findings: reach and clicks, then leads and meetings."""
    parts = inference(result)
    boxes = [("Reach and clicks", "Impressions, clicks, click-through rate, cost per click", parts["top"],
              "No campaign is weak on click-through rate or cost per click."),
             ("Leads and meetings", "Platform leads, CRM leads, qualified meetings, cost per lead and meeting",
              parts["lead"], "No campaign is weak at a lead or meeting stage.")]
    for column, (title, sub, (line, items), empty) in zip(st.columns(2), boxes, strict=True):
        with column.container(border=True, height="stretch"):
            st.markdown(f"##### {title}")
            st.caption(sub)
            st.write(plain(line))
            if items:
                st.markdown("\n".join(f"- **{plain(name)}:** {plain(text)}" for name, text in items[:SUMMARY_ROWS]))
                if len(items) > SUMMARY_ROWS:
                    st.caption(f"{len(items) - SUMMARY_ROWS:,} more in the tables below.")
            else:
                st.write(empty)
    st.caption(f"A stage is weak when it is at least {WEAK_RATIO}x worse than the same platform's campaigns "
               "(click-through rate and cost per click are only compared on the same platform).")


def show_funnel_table(rows, weak):
    """A funnel table with weak stages in amber. The last row is the total."""
    frame = pd.DataFrame(rows[:-1][:SHOW_ROWS] + rows[-1:])

    def shade(row):
        return [WEAK_STYLE if col in weak.get(row["Campaign"], ()) else "" for col in row.index]

    st.dataframe(frame.style.apply(shade, axis=1), hide_index=True, width="stretch")


def show_summary_lists(result):
    """What worked and what needs attention, side by side."""
    worked, attention = summary(result)
    boxes = [(":green[What worked]", worked, "No campaign clearly beat the overall average."),
             (":red[Needs attention]", attention, "No campaign was flagged.")]
    for column, (title, items, empty) in zip(st.columns(2), boxes, strict=True):
        with column.container(border=True, height="stretch"):
            st.markdown(f"##### {title}")
            if not items:
                st.write(empty)
                continue
            st.markdown("\n".join(f"- **{plain(name)}:** {plain(text)}" for name, text in items[:SUMMARY_ROWS]))
            if len(items) > SUMMARY_ROWS:
                st.caption(f"{len(items) - SUMMARY_ROWS:,} more in the table below.")


def show_results(result, status, wanted, timings):
    """Results table with each row coloured by status."""
    *campaigns, total_row = segment_table(result, timings)
    rows = [r for r in campaigns if status[r["Campaign"]] in wanted][:SHOW_ROWS]
    frame = pd.DataFrame(rows + [total_row])

    def shade(row):
        if row["Campaign"] == "TOTAL":
            return ["background-color: #F3F4FA; font-weight: 600"] * len(row)
        return [ROW_STYLES.get(status.get(row["Campaign"]), "")] * len(row)

    st.dataframe(frame.style.apply(shade, axis=1), hide_index=True, width="stretch",
                 column_config={"Cost per qualified meeting (₹)": "Cost/meeting (₹)",
                                "Notes": None,   # hidden here so Possible reason fits; shown in the PDF
                                "Qualified meetings": "Meetings",
                                "CRM / platform leads": "CRM share",
                                "Lead to meeting": "Lead→meeting",
                                "CRM leads": None,   # hidden here so the reason fits; shown in the PDF
                                "Possible reason": st.column_config.TextColumn(
                                    width="large", help="Hover a cell for the full text")})


def cost_chart(result, status, wanted, best_first):
    """Bar chart of cost per qualified meeting. Scrolls inside its own box when long."""
    average = result["total"]["cost_per_qualified_meeting"]
    chosen = [s for s in result["segments"] if status[s["name"]] in wanted and s["spend_inr"] > 0]
    order = list(COLOURS)

    def key(s):
        cost = s["cost_per_qualified_meeting"]
        if best_first:
            return (cost or float("inf"),)
        return (order.index(status[s["name"]]) > 1, -(cost or float("inf")))

    chosen = sorted(chosen, key=key)[:CHART_ROWS]
    if not chosen or not average:
        st.info("Nothing to show for this filter.")
        return
    rows = [{"Campaign": s["name"], "Cost": s["cost_per_qualified_meeting"] or 0, "Status": status[s["name"]],
             "Label": f"₹{s['cost_per_qualified_meeting']:,.0f}" if s["cost_per_qualified_meeting"]
             else "No meetings"} for s in chosen]
    top = max(max(r["Cost"] for r in rows), average) * 1.15
    base = alt.Chart(pd.DataFrame(rows)).encode(
        x=alt.X("Cost:Q", title="Cost per qualified meeting (₹), lower is better",
                scale=alt.Scale(domain=[0, top]), axis=alt.Axis(orient="top", tickCount=6)),
        y=alt.Y("Campaign:N", sort=[r["Campaign"] for r in rows], title=None,
                axis=alt.Axis(labelLimit=300)))
    bars = base.mark_bar(cornerRadiusEnd=4, size=22).encode(
        color=alt.Color("Status:N", legend=None,
                        scale=alt.Scale(domain=order, range=list(COLOURS.values()))),
        tooltip=["Campaign", "Label"])
    labels = base.mark_text(align="left", dx=5, color="#1E2233").encode(text="Label:N")
    line = alt.Chart(pd.DataFrame({"Average": [average]})).mark_rule(strokeDash=[5, 4], color="#1E2233").encode(
        x="Average:Q", tooltip=[alt.Tooltip("Average:Q", title="Overall average", format=",.0f")])
    chart = (bars + labels + line).properties(height=alt.Step(36))
    with st.container(height=440 if len(rows) > 10 else "content", border=len(rows) > 10):
        st.altair_chart(chart, width="stretch")
    scroll = "Scroll inside the box to see all. " if len(rows) > 10 else ""
    st.caption(f"{scroll}{len(rows):,} campaigns shown. Dashed line: overall average, ₹{average:,.0f}. "
               "Red: cost problem. Amber: needs a check. Green: doing well. Grey: other.")


def show_why(result, timings):
    """One expander per campaign with a weak stage or a dip: metrics against averages, timing, reasons."""
    look = attention_list(result, timings)
    if not look:
        st.info("No campaign has a weak stage or a week-on-week dip.")
        return
    st.caption("The data shows which stage is weak and when it moved. It cannot show why, so each reason is a "
               "hypothesis with a way to check it.")
    for s in look[:WHY_ROWS]:
        cost, average = s["cost_per_qualified_meeting"], result["total"]["cost_per_qualified_meeting"]
        tag = f" ({cost / average:.1f}x average)" if cost and average else ""
        with st.expander(f"{s['name']}{tag}"):
            timing = timings[s["name"]]
            st.markdown(plain(root_cause(result, s)[1]))
            st.markdown(plain(timing["sentence"]))
            st.markdown("**Impressions to meetings, against the platform and account average**")
            rows = pd.DataFrame(detail_table(result, s))

            def shade(row):
                return ["background-color: #FEF4DC; color: #855506" if row["Verdict"] == "WEAK" else ""] * len(row)

            st.dataframe(rows.style.apply(shade, axis=1), hide_index=True, width="stretch")
            st.caption("Counts in the two average columns are per campaign. Platform average includes this "
                       "campaign. Weak = at least 1.25x worse than the platform average.")
            reasons = reasons_table(result, s, timing)
            if reasons:
                st.markdown("**Possible reasons and how to check each**")
                show(reasons)
    if len(look) > WHY_ROWS:
        st.caption(f"Showing the {WHY_ROWS} with the highest cost per meeting. {len(look) - WHY_ROWS:,} more are in "
                   "the Campaign deep dive tab.")


PALETTE = ["#4338CA", "#DC2626", "#16A34A", "#D97706", "#0891B2", "#BE185D", "#65A30D", "#7C3AED"]


def show_legend(names, averages):
    """One shared legend for all the charts. Names come from the file, so they are escaped."""
    items = [(n, PALETTE[i % len(PALETTE)], "solid") for i, n in enumerate(names)]
    items += [(a, "#1E2233" if a.startswith("All campaigns") else "#9094AD", "dotted")
              for a in averages]
    html = " &nbsp; ".join(f'<span style="color:{c}">●</span> {html_lib.escape(n)}' for n, c, _ in items)
    st.markdown(f'<div style="font-size:0.85rem">{html}</div>', unsafe_allow_html=True)


def trend_chart(data, order, key, label, kind, names, dip_start):
    """One weekly line chart: the selected campaigns plus the average lines."""
    frame = data[["week", "series", "kind", key]].dropna().rename(columns={key: "value"})
    if frame.empty:
        st.caption(f"{label}: no data.")
        return
    pretty = {"pct": ".1%", "inr": ",.0f", "count": ",.0f"}[kind]
    averages = [n for n in frame["series"].unique() if n not in names]
    palette = PALETTE
    domain = list(names) + averages
    colours = [palette[i % len(palette)] for i in range(len(names))] + ["#9094AD" if "platform" in a.lower() or
                                                                      "average" in a.lower() else "#1E2233"
                                                                      for a in averages]
    x = alt.X("week:N", sort=order, title=None, axis=alt.Axis(labelAngle=0, labelOverlap=True))
    base = alt.Chart(frame).encode(
        x=x, y=alt.Y("value:Q", title=None, scale=alt.Scale(zero=False), axis=alt.Axis(format=pretty)),
        color=alt.Color("series:N", scale=alt.Scale(domain=domain, range=colours), legend=None),
        strokeDash=alt.StrokeDash("kind:N", legend=None, scale=alt.Scale(
            domain=["campaign", "platform average", "account average"], range=[[1, 0], [6, 4], [2, 3]])),
        tooltip=["week", "series", alt.Tooltip("value:Q", title=label, format=pretty)])
    layers = base.mark_line(point=True)
    if dip_start:
        layers = layers + alt.Chart(pd.DataFrame({"week": [dip_start]})).mark_rule(
            color="#DC2626", strokeDash=[4, 3]).encode(x=alt.X("week:N", sort=order))
    st.markdown(f"**{label}**")
    st.altair_chart(layers.properties(height=200), width="stretch")


def show_deep_dive(result, timings, picked):
    """Week-by-week view of the picked campaign, with week filters like a dashboard."""
    ss = st.session_state
    ss.setdefault("dd_immature", False)
    week_list = sorted({r["week"] for r in usable_rows(result, ss["dd_immature"])}, key=week_order)
    if len(week_list) > 1 and not (isinstance(ss.get("dd_weeks"), tuple) and set(ss["dd_weeks"]) <= set(week_list)):
        ss["dd_weeks"] = (week_list[0], week_list[-1])

    def reset_filters():
        for key in ("dd_weeks", "dd_immature"):
            ss.pop(key, None)

    # One strip of controls across the top, like the filter bar of a Looker Studio (Data Studio) report
    with st.container(border=True):
        top = st.columns([3, 1])
        top[0].markdown("**Filters** :gray[change the scorecards, charts and week table. "
                        "The dip check always reads every mature week.]")
        top[1].button("Reset filters", on_click=reset_filters, width="stretch")
        f1, f2 = st.columns([3, 1])
        immature = f2.toggle("Immature weeks", key="dd_immature",
                             help="Include immature weeks. Their leads and meetings are still arriving, so they look "
                                  "worse than they will. The dip check always uses mature weeks only.")
        if len(week_list) > 1:
            first, last = f1.select_slider("Week range", week_list, key="dd_weeks")
            shown_weeks = set(week_list[week_list.index(first):week_list.index(last) + 1])
        else:
            shown_weeks = None
    chosen = [picked]

    # Scorecards for the selection
    rows = [r for r in usable_rows(result, immature, shown_weeks)
            if r["platform"] == picked["platform"] and r["audience"] == picked["audience"]]
    total = metrics(rows) if rows else None
    if total:
        cards = [("Spend", f"₹{total['spend_inr']:,.0f}"), ("Qualified meetings", f"{total['qualified_meetings']:,}"),
                 ("Cost per qualified meeting", inr(total["cost_per_qualified_meeting"])),
                 ("Cost per CRM lead", inr(total["cost_per_crm_lead"])),
                 ("Click-through rate", f"{total['ctr']:.1%}" if total["ctr"] is not None else "n/a"),
                 ("Cost per click", f"₹{total['cpc']:,.1f}" if total["cpc"] is not None else "n/a"),
                 ("Click to platform lead",
                  f"{total['click_to_lead']:.1%}" if total["click_to_lead"] is not None else "n/a"),
                 ("CRM lead to meeting",
                  f"{total['lead_to_meeting']:.1%}" if total["lead_to_meeting"] is not None else "n/a")]
        for row in (cards[:4], cards[4:]):
            for column, (title, value) in zip(st.columns(4), row, strict=True):
                column.metric(title, value, border=True)

    st.subheader("What changed, week by week")
    for s in chosen:
        timing = timings[s["name"]]
        with st.container(border=True):
            st.markdown(f"**{plain(s['name'])}**")
            st.markdown(plain(timing["sentence"]))
            reasons = reasons_table(result, s, timing)
            if reasons:
                st.caption("Possible reasons: " + plain("; ".join(dict.fromkeys(r["Possible reason"]
                                                                                for r in reasons[:2]))))

    data, order = chart_rows(result, chosen, immature, shown_weeks)
    frame = pd.DataFrame(data)
    single = timings[picked["name"]]
    show_legend([s["name"] for s in chosen], [a for a in frame["series"].unique()
                                              if a not in {s["name"] for s in chosen}])
    st.caption("Solid line: this campaign. Dashed: platform average. "
               "Dotted: all campaigns. For counts and spend, averages are per campaign. "
               "Red dashed vertical line: where that metric started to get worse.")
    for group, title in (("top", "Reach and clicks"), ("lead", "Leads and meetings")):
        st.subheader(title)
        charts = [m for m in CHART_METRICS if m[3] == group]
        for pair in range(0, len(charts), 2):
            for column, (key, label, kind, _) in zip(st.columns(2), charts[pair:pair + 2], strict=False):
                dip = single["dips"].get(DIP_KEY.get(key, "")) if single and single["dips"] else None
                with column.container(border=True):
                    trend_chart(frame, order, key, label, kind, [s["name"] for s in chosen],
                                dip["start"] if dip and dip["reported"] else None)

    with st.expander("Week-by-week table"):
        for s in chosen:
            weeks = campaign_weeks(result, s, immature, shown_weeks)
            if not weeks:
                continue
            dip = main_dip(timings[s["name"]])
            table, previous = [], None
            for w in weeks:
                cost = w["cost_per_qualified_meeting"]
                change = "" if previous in (None, 0) or cost is None else f"{cost / previous - 1:+.0%}"
                table.append({"Week": w["week"] + (" (immature)" if w["maturity"] == "immature" else ""),
                              "Spend (₹)": f"{w['spend_inr']:,.0f}", "Impressions": f"{w['impressions']:,}",
                              "Clicks": f"{w['clicks']:,}", "CTR": f"{w['ctr']:.1%}" if w["ctr"] is not None else "",
                              "Cost/click (₹)": f"{w['cpc']:,.1f}" if w["cpc"] is not None else "",
                              "Platform leads": f"{w['platform_leads']:,}", "CRM leads": f"{w['crm_leads']:,}",
                              "Meetings": f"{w['qualified_meetings']:,}",
                              "Cost/meeting (₹)": inr(cost) if cost is not None else "no meetings",
                              "Cost/meeting vs last week": change, "In dip": "yes" if in_dip(w["week"], dip) else ""})
                previous = cost
            st.markdown(f"**{plain(s['name'])}**")
            frame_ = pd.DataFrame(table)

            def shade(row):
                return ["background-color: #FEF4DC; color: #855506" if row["In dip"] else ""] * len(row)

            st.dataframe(frame_.style.apply(shade, axis=1), hide_index=True, width="stretch")


st.title("Campaign Summary")
st.caption("Upload ad results to see what costs too much and what to test next. "
           "Code does the maths, AI only explains it, and sandbox results are simulated.")

sample_file = Path(__file__).with_name("sample_data.csv")
sample = sample_file.read_bytes() if sample_file.exists() else None
with st.sidebar:
    st.header("Your data")
    uploaded = st.file_uploader("CSV file", type=["csv"])
    use_sample = False
    if sample:
        use_sample = st.toggle("Use sample data")
        st.download_button("Download sample CSV", sample, "sample_data.csv", "text/csv", width="stretch")
data = uploaded.getvalue() if uploaded else (sample if use_sample else None)
if data is None:
    with st.container(border=True):
        st.subheader("Start here")
        st.write("Upload a CSV in the left panel, or switch on **Use sample data**.")
        st.caption("Columns needed: week, platform, audience, impressions, clicks, spend_inr, platform_leads, "
                   "crm_leads, qualified_meetings, maturity")
    st.stop()

try:
    result = run_analysis(data)
except DataError as e:
    st.error(str(e))
    st.stop()

# A new file clears any earlier explanation
file_id = hashlib.sha256(data).hexdigest()
if st.session_state.get("file_id") != file_id:
    st.session_state.file_id = file_id
    st.session_state.explanation = None

problem = candidates(result)
status = statuses(result)
attention_count = sum(v in FILTERS["Needs attention"] for v in status.values())
total = result["total"]

timings = all_timings(result)


def campaign_options():
    """The one saved campaign choice, kept valid. Used by the deep dive and the A/B tests.
    Returns (platforms, {label: campaign}). Campaigns with a cost problem come first."""
    ss = st.session_state
    suggested = {s["name"]: n for n, s in enumerate(problem)}
    platforms = list(dict.fromkeys([s["platform"] for s in problem] + [s["platform"] for s in result["segments"]]))
    if ss.get("pick_platform") not in platforms:   # a new file can remove the saved choice
        ss["pick_platform"] = platforms[0]
    here = sorted((s for s in result["segments"] if s["platform"] == ss["pick_platform"]),
                  key=lambda s: (0, suggested[s["name"]]) if s["name"] in suggested
                  else (1, -(s["cost_per_qualified_meeting"] or 0)))
    labels = {s["audience"] + ("  (Suggested)" if s["name"] in suggested else ""): s for s in here}
    if ss.get("pick_campaign") not in labels:      # another platform or a new file removes the saved choice
        ss["pick_campaign"] = next(iter(labels))
    return platforms, labels


def campaign_picker(prefix, platforms, labels):
    """Platform and Campaign boxes. Each tab has its own copy (prefix), and all copies show the one saved choice."""
    ss = st.session_state

    def platform_changed():
        ss["pick_platform"], ss["pick_campaign"] = ss[f"{prefix}_platform"], None

    def campaign_changed():
        ss["pick_campaign"] = ss[f"{prefix}_campaign"]

    a, b = st.columns(2)
    a.selectbox("Platform", platforms, key=f"{prefix}_platform", on_change=platform_changed)
    b.selectbox("Campaign", list(labels), key=f"{prefix}_campaign", on_change=campaign_changed,
                help="The same choice is used in Campaign deep dive and A/B tests. Suggested campaigns have a cost "
                     "problem and are listed first. Any campaign can be chosen.")


if result["segments"]:
    platform_choices, label_choices = campaign_options()
    for box in ("dd", "ab"):   # every copy of the boxes starts from the one saved choice
        st.session_state[f"{box}_platform"] = st.session_state["pick_platform"]
        st.session_state[f"{box}_campaign"] = st.session_state["pick_campaign"]
    picked = label_choices[st.session_state["pick_campaign"]]
else:
    picked = None
overview, deep, testing, ai, checks = st.tabs(
    ["Overview", "Campaign deep dive", "A/B tests", "AI explanation", "Data checks"])

with overview:
    cpqm = total["cost_per_qualified_meeting"]
    c = st.columns(4)
    c[0].metric("Spend", f"₹{total['spend_inr']:,.0f}", border=True)
    c[1].metric("Qualified meetings", f"{total['qualified_meetings']:,}", border=True)
    c[2].metric("Cost per qualified meeting", f"₹{cpqm:,.0f}" if cpqm else "n/a", border=True)
    c[3].metric("Campaigns needing attention", attention_count, border=True)
    left_out = sum(result["excluded"].values()) + len(result["bad_rows"])
    st.caption(f"Based on {result['rows_used']:,} mature rows. {left_out:,} rows left out, "
               f"{result['missing_count']:,} missing. See Data checks.")
    st.subheader("Summary")
    show_summary_lists(result)
    st.subheader("Where the funnel is weak")
    show_funnel_inference(result)
    st.subheader("Campaigns")
    choice = st.segmented_control("Show", list(FILTERS), default="All") or "All"
    cost_chart(result, status, FILTERS[choice], best_first=choice == "Doing well")
    st.subheader("Campaign results")
    show_results(result, status, FILTERS[choice], timings)
    st.caption(f"'Average' means all campaigns together. Needs attention: cost above {HIGH_COST_MULTIPLE}x average, "
               f"spend with no meetings, or CRM below {CRM_GAP_RATIO:.0%} of platform leads. Doing well: no flag, "
               f"cost below average and at least {LOW_VOLUME} qualified meetings.")
    st.subheader("Why each campaign is weak")
    show_why(result, timings)
    st.subheader("Funnel by campaign")
    weak = weak_cells(result)
    reach_tab, lead_tab = st.tabs(["Reach and clicks", "Leads and meetings"])
    with reach_tab:
        show_funnel_table(reach_table(result), weak)
    with lead_tab:
        show_funnel_table(lead_table(result), weak)
    st.caption("Amber cells are weak stages. Cost per qualified meeting = cost per click / (click to lead x "
               "platform lead to CRM lead x CRM lead to meeting), so each stage gap multiplies into the cost gap.")

with deep:
    if picked:
        with st.container(border=True):
            campaign_picker("dd", platform_choices, label_choices)
        show_deep_dive(result, timings, picked)

tests, ideas = [], []
run_weeks = 4
with testing:
    if not problem:
        st.info("No campaign crossed the cost thresholds with enough spend, so none is suggested. "
                "You can still pick any campaign below.")
    else:
        with st.expander(f"Campaigns with a cost problem: {len(problem)}, ranked by extra spend",
                         expanded=len(problem) > 1):
            show([{"Rank": n, "Platform": s["platform"], "Campaign": s["audience"],
                   "Cost per qualified meeting (₹)": inr(s["cost_per_qualified_meeting"]),
                   "Extra spend (₹)": inr(s["excess_spend"])} for n, s in enumerate(problem[:SHOW_ROWS], 1)])
    if result["segments"]:
        st.subheader("1. Choose a campaign")
        campaign_picker("ab", platform_choices, label_choices)
        chosen = picked
        if chosen["name"] not in {p["name"] for p in problem}:
            st.caption("This campaign has no cost problem flag. It can still be tested.")
        # Test length is set in step 4 (the sandbox). Its last value is read here so the stop rule follows it.
        needed_weeks = weeks_to_detect_doubling(chosen["qualified_meetings"] / chosen["weeks"]) or 0
        # the slider reaches the weeks the stop rule asks for
        max_weeks = max(MIN_SLIDER_WEEKS, min(needed_weeks, MAX_SLIDER_WEEKS))
        run_weeks = st.session_state["run_weeks"] = min(max(int(st.session_state.get("run_weeks", 4)), 1), max_weeks)
        ideas = ideas_for(result, chosen, run_weeks)
        tests = ideas[:2]
        if not tests:
            st.info("No test idea fits this campaign.")
    if tests:
        needed = tests[0]["weeks_to_detect_doubling"]
        if needed and needed > run_weeks:
            st.warning(f"Even a doubling would need about {needed} weeks to detect. "
                       f"A {run_weeks}-week test will probably be inconclusive for smaller effects.")
        findings, where = root_cause(result, chosen)
        st.subheader("2. Where the cost is being lost")
        st.info(plain(where))
        show(diagnosis_table(result, chosen))
        st.caption("Benchmark: the same platform's campaigns (this one included). The data shows which stage is weak. "
                   "It cannot show why, so each possible reason has its own test below.")
        st.subheader("3. The two recommended tests")
        for column, t in zip(st.columns(2), tests, strict=False):
            with column.container(border=True):
                st.badge(f"Test {t['rank']}")
                st.subheader(t["title"])
                st.markdown(f"**Weak stage:** {t['stage_label']}")
                st.markdown(f"**Possible reason:** {t['reason']}")
                st.markdown(f"**Hypothesis:** {t['hypothesis']}")
                st.markdown(f"**One variable:** {t['variable']}")
                st.markdown(f"**Metric:** {t['metric']}")
                st.markdown(f"**Why ranked here:** {plain(t['ranked_on'])}")
                st.caption(f"Before running: {t['needs']}")
        with st.container(border=True):
            st.subheader("Stop rule")
            st.caption("The same for every test and idea for this campaign.")
            st.markdown(bullet_points(tests[0]["stop_points"]))
        with st.expander(f"All {len(ideas)} possible reasons and tests for the weak stages of this campaign"):
            show(ideas_table(ideas))
            st.caption("Reasons and tests come from a fixed library for each platform, not from AI. "
                       "The data cannot say which reason is true; running the test does.")
        with st.expander("Reasons and tests for every stage, by platform"):
            pick_family = st.segmented_control("Platform", ["Google", "LinkedIn", "Meta"], default="Google",
                                               key="library_platform") or "Google"
            code = pick_family.lower()
            show([{"Stage": STAGE_LABELS[i["stage"]], "Possible reason": i["reason"], "Test": i["title"],
                   "One variable": i["variable"]} for i in LIBRARY if code in i["platforms"]])
            if not any(family(s["platform"]) == code for s in result["segments"]):
                st.caption(f"There are no {pick_family} rows in this file, so these are ideas only. "
                           "Nothing here was diagnosed from your data.")

simulations, sim_segment, seed = [], "", 42
with testing:
    if ideas:
        st.divider()
        st.subheader("4. Try a test in the sandbox")
        st.error("SIMULATED: these are not real campaign results. The change you assume is an assumption, and "
                 "the effect on cost per meeting is worked out from it. The stop rule above applies.")
        segment = chosen
        st.markdown(f"**Campaign:** {plain(segment['name'])}. Change it in step 1.")
        # Weak stages come first and are marked Suggested. If none is clearly weak, the largest gap is suggested.
        stages = findings_for(result, segment)
        suggested_stages = sorted((f for f in stages if f["weak"]), key=lambda f: -f["worse_by"]) or weakest(stages)[:1]
        order = [f["key"] for f in suggested_stages] + [f["key"] for f in stages
                                                        if f["key"] not in {x["key"] for x in suggested_stages}]
        gaps = {f["key"]: f for f in stages}

        def stage_option(key):
            worse = gaps[key]["worse_by"]
            gap = ("no benchmark" if worse is None else "no result" if worse == float("inf") else
                   f"{worse:.1f}x worse than benchmark" if worse >= 1.05 else
                   "similar to benchmark" if worse > 0.95 else "better than benchmark")
            is_suggested = key in {x["key"] for x in suggested_stages}
            return f"{STAGE_LABELS[key]}  (Suggested: {gap})" if is_suggested else f"{STAGE_LABELS[key]}  ({gap})"

        lever = st.selectbox("Type of test: the stage you change", order, format_func=stage_option,
                             key=f"stage_{segment['name']}",
                             help="Suggested stages are the weak ones, worst first. The test changes this stage only; "
                                  "every other stage keeps the campaign's own rate.")
        run_weeks = st.slider("Test length (weeks), fixed before the test starts", 1, max_weeks, key="run_weeks",
                              help="Changing this also changes the stop rule and the warning in steps 2 and 3.")
        sim_segment = f"{segment['name']} ({STAGE_LABELS[lever]})"
        lever_label = LEVERS[lever]
        st.caption(f"This test changes one stage: {lever_label}. Every other stage keeps this campaign's own rate.")
        found = next((f for f in findings_for(result, segment) if f["key"] == lever), None)
        if found and found["benchmark"] and found["own"]:
            need = found["benchmark"] / found["own"] - 1
            st.caption(f"For reference: to match {found['benchmark_name']}, {lever_label} would need to change "
                       f"by {need:+.0%}.")
        basis_names = {"cpm": "Paid per impression (LinkedIn, Meta)", "cpc": "Paid per click (Google)"}
        basis = st.radio("How this platform charges", list(basis_names), format_func=basis_names.get,
                         index=list(basis_names).index(default_basis(segment["platform"])), horizontal=True,
                         key=f"basis_{segment['platform']}",
                         help="Decides what a better click-through rate does. Per impression: each click gets "
                              "cheaper. Per click: cost per click stays the same, so cost per meeting does not "
                              "move.")
        defaults = DEFAULT_EFFECTS[lever]
        direction = " (negative = cheaper clicks)" if lever == "cpc" else ""
        a, b, d = st.columns(3)
        small = a.number_input(f"Small change: % in {lever_label}{direction}", -90, 500, defaults[0],
                               key=f"small_{lever}")
        large = b.number_input(f"Large change: % in {lever_label}{direction}", -90, 500, defaults[1],
                               key=f"large_{lever}")
        seed = int(d.number_input("Random seed", 0, 1_000_000, 42))
        typical = st.checkbox("Limit the random swing to typical outcomes", value=True,
                              help="Each arm stays in the middle half of likely results. Untick to see the "
                              "full luck a real test could have.")
        limit, _ = safety_stop(result, segment)
        runs = [(label, f"{label} ({effect:+}% {lever_label})", dict(effect=effect, lever=lever))
                for (label, _), effect in zip(scenarios(lever), [small, large], strict=True)]
        if limit is not None:
            runs.append((BROKEN_LABEL, f"{BROKEN_LABEL}: tests the safety stop",
                         dict(effect=-100, broken=True, lever="crm_share")))
        columns = st.columns(2) * 2
        for column, (label, title, options) in zip(columns, runs, strict=False):
            sim = run_simulation(segment, options["effect"], run_weeks, seed, typical, limit,
                                 options.get("broken", False), options["lever"], basis)
            simulations.append((label, sim))
            with column.container(border=True):
                st.subheader(title)
                if not sim["ok"]:
                    st.info(sim["reason"])
                    continue
                colour = {"INCONCLUSIVE": "orange", "TREATMENT WINS": "green",
                          "STOPPED BY SAFETY STOP": "blue"}.get(sim["verdict"], "red")
                st.badge(f"SIMULATED: {sim['verdict']}", color=colour)
                for box, arm in zip(st.columns(2), sim["arms"], strict=True):
                    box.metric(f"{arm['arm']} meetings", arm["qualified_meetings"], border=True)
                show(arm_table(sim))
                st.markdown(plain_line(sim))
                if not sim["safety"]["triggered"]:
                    st.markdown(f"**Expected effect on cost per qualified meeting:** {change_text(sim)}")
                st.info(f"**Next step:** {sim['next_step']}")
                with st.expander("Details: why each arm stopped, interval, repeat runs"):
                    st.markdown("\n".join(f"- {line}" for line in stop_lines(sim)))
                    st.caption(sim_summary(sim))
                with st.expander("Funnel by arm: impressions to CRM leads (simulated)"):
                    show(arm_funnel(sim))
                    st.caption(funnel_note(sim))
                with st.expander("Week by week"):
                    show([{"Week": w["week"], "Arm": w["arm"], "Spend (₹)": inr(w["spend_inr"]),
                           "Impressions": w["impressions"], "Clicks": w["clicks"],
                           "Platform leads": w["platform_leads"], "CRM leads": w["crm_leads"],
                           "Qualified meetings": w["qualified_meetings"]} for w in sim["weekly"]])
        st.subheader("What each single change would do")
        st.caption("Expected cost per meeting if one stage changes and the others stay put. No luck involved. "
                   "Uses the pricing choice above.")
        show(what_if_table(segment, basis))

explanation_text, ai_ideas = None, []
with ai:
    st.caption("Clicking Explain sends the summary shown at the bottom of this tab, including campaign names, "
               "to Sarvam.")
    api_key = setting("SARVAM_API_KEY")
    password = setting("APP_PASSWORD")
    no_password_ok = setting("ALLOW_NO_PASSWORD") == "1"
    payload = build_payload(result, tests, [s for _, s in simulations], ideas)
    payload_id = hashlib.sha256(repr(payload).encode()).hexdigest()

    if not api_key:
        st.info("No API key is set, so there is no AI explanation. Everything else works.")
    elif not password and not no_password_ok:
        st.info("AI is off until an APP_PASSWORD is set, to protect the API credit.")
    elif password and len(password) < MIN_PASSWORD_LENGTH:
        st.info(f"AI is off: APP_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters.")
    else:
        entered = st.text_input("Access password", type="password") if password else ""
        calls = st.session_state.get("ai_calls", 0)
        wrong = st.session_state.get("wrong_passwords", 0)
        st.caption(f"Each click uses API credit. {max(0, MAX_AI_CALLS - calls)} left in this session.")
        if st.button("Explain these results", type="primary", disabled=calls >= MAX_AI_CALLS):
            if wrong >= MAX_WRONG_PASSWORDS:
                st.error("Too many wrong passwords in this session.")
            elif password and not hmac.compare_digest(entered.encode(), password.encode()):
                st.session_state.wrong_passwords = wrong + 1
                st.error("Wrong password.")
            elif not take_daily_slot():
                st.error("Today's limit for AI explanations has been reached.")
            else:
                st.session_state.ai_calls = calls + 1
                try:
                    with st.spinner("Asking Sarvam..."):
                        reply = explain(payload, api_key)
                    st.session_state.explanation = dict(reply, payload_id=payload_id)
                except ExplainError as e:
                    st.error(str(e))

    explanation = st.session_state.get("explanation")
    if explanation and explanation["payload_id"] == payload_id:
        explanation_text, ai_ideas = explanation["text"], explanation["ideas"]
        show_summary(explanation_text)
        if explanation["truncated"]:
            st.warning("The reply was cut off at the length limit.")
        if tests:
            st.subheader("AI ideas, not verified")
            if ai_ideas:
                st.caption("Written by Sarvam from campaign numbers only. It has not seen your ads, keywords "
                           "or landing page. The metric and stop rule are set by code.")
                for column, idea in zip(st.columns(2), ai_ideas, strict=False):
                    with column.container(border=True):
                        st.badge("Not verified", color="orange")
                        st.text(idea["idea"])
                        st.caption("Hypothesis")
                        st.text(idea["hypothesis"])
                        st.caption("One variable")
                        st.text(idea["variable"])
                        if variable_warning(idea["variable"]):
                            st.caption(f":orange[Check: {variable_warning(idea['variable'])}]")
                st.info(f"**Metric:** {tests[0]['metric']}\n\n**Stop rule:** {plain(tests[0]['stop_rule'])}")
            else:
                st.caption(explanation["ideas_note"])
        if explanation["unmatched"]:
            note = "Check these numbers, not found in the data sent: " + ", ".join(
                f"{n:g}" for n in explanation["unmatched"])
            st.warning(note)
            explanation_text += "\n\n" + note
        else:
            st.caption("Every number in this text appears in the data sent. Wording still needs your check.")
    with st.expander("Exactly what is sent to Sarvam"):
        st.json(payload, expanded=False)

with checks:
    c = st.columns(5)
    c[0].metric("Rows read", f"{result['rows_read']:,}", border=True)
    c[1].metric("Mature rows used", f"{result['rows_used']:,}", border=True)
    c[2].metric("Immature / no delivery",
                f"{result['excluded']['immature']:,} / {result['excluded']['no_delivery']:,}", border=True)
    c[3].metric("Invalid rows", f"{len(result['bad_rows']):,}", border=True)
    c[4].metric("Missing rows", f"{result['missing_count']:,}", border=True)
    weeks_used = result["weeks_used"]
    st.write("Weeks used: " + (", ".join(weeks_used) if len(weeks_used) <= 12 else
                               f"{len(weeks_used)} weeks, {weeks_used[0]} to {weeks_used[-1]}"))
    if result["bad_rows"]:
        st.warning("Invalid rows were left out of all calculations.")
        show(result["bad_rows"][:SHOW_ROWS])
    if result["suspect_rows"]:
        st.warning("Suspect rows were kept in the calculations. Please check them.")
        show(result["suspect_rows"][:SHOW_ROWS])
    if result["gaps"]:
        st.subheader("Data gaps by week")
        show(gap_table(result)[:SHOW_ROWS])
        if len(result["gaps"]) >= SHOW_ROWS:
            st.caption(f"Showing the first {SHOW_ROWS}.")

with st.sidebar:
    st.divider()
    st.download_button(
        "Download summary (PDF)",
        lambda: pdf_report(result, tests, simulations, sim_segment, explanation_text, ideas[2:], ai_ideas),
        "campaign_summary.pdf", "application/pdf", type="primary", width="stretch")
    st.caption("To include the AI explanation, run it first.")
