"""The campaign summary as a PDF. The bundled DejaVu font is used because it has the rupee sign."""
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

from explain import sections
from recommend import variable_warning
from funnel import inference, lead_table, reach_table, root_cause
from report import (all_timings, arm_funnel, arm_table, attention_list, detail_table, diagnosis_table, funnel_note,
                    gap_table, ideas_table, inr, reasons_table, segment_of, segment_table, sim_summary, statuses,
                    stop_lines, summary, what_if_table)

FONTS = Path(__file__).with_name("fonts")
MAX_CAMPAIGN_ROWS, MAX_LIST_ROWS = 40, 100
SUMMARY_ROWS = 5
MAX_WHY_ROWS = 8      # campaigns explained in full in the PDF

INK, MUTED, WHITE = (30, 34, 51), (107, 112, 133), (255, 255, 255)
BRAND, BRAND_DARK = (67, 56, 202), (36, 30, 110)
PANEL, LINE = (243, 244, 250), (222, 224, 236)
ALERT, ALERT_BG = (153, 27, 27), (254, 236, 236)
GOOD, GOOD_BG = (21, 101, 52), (228, 245, 233)
WARN, WARN_BG = (133, 85, 6), (254, 244, 220)
VERDICT_COLOURS = {"TREATMENT WINS": (GOOD, GOOD_BG), "CONTROL WINS": (ALERT, ALERT_BG),
                   "STOPPED BY SAFETY STOP": (BRAND_DARK, PANEL),
                   "INCONCLUSIVE": (WARN, WARN_BG)}


class _Report(FPDF):
    def __init__(self):
        super().__init__(orientation="landscape", format="A4")
        self.add_font("DejaVu", "", FONTS / "DejaVuSans.ttf")
        self.add_font("DejaVu", "B", FONTS / "DejaVuSans-Bold.ttf")
        self.set_margins(14, 14, 14)
        self.set_auto_page_break(True, margin=16)
        self.add_page()

    def footer(self):
        self.set_y(-11)
        self.set_font("DejaVu", "", 7)
        self.set_text_color(*MUTED)
        self.cell(0, 5, "Campaign Summary")
        self.set_x(self.l_margin)
        self.cell(0, 5, f"Page {self.page_no()}", align="R")

    def room(self, height):
        """Start a new page if less than this much space is left."""
        if self.get_y() + height > self.h - 16:
            self.add_page()

    def text_block(self, text, size=9, bold=False, colour=INK, gap=1.5):
        self.set_font("DejaVu", "B" if bold else "", size)
        self.set_text_color(*colour)
        self.multi_cell(0, size * 0.54, str(text), new_x="LMARGIN", new_y="NEXT", align="L")
        self.ln(gap)

    def section(self, title, note="", room=45):
        self.room(room)
        self.ln(3)
        y = self.get_y()
        self.set_fill_color(*BRAND)
        self.rect(self.l_margin, y + 0.6, 1.6, 6, style="F")
        self.set_x(self.l_margin + 4)
        self.set_font("DejaVu", "B", 13)
        self.set_text_color(*BRAND_DARK)
        self.cell(0, 7, title, new_x="LMARGIN", new_y="NEXT")
        self.ln(1)
        if note:
            self.text_block(note, 8, colour=MUTED, gap=2)

    def banner(self, title, subtitle):
        self.set_fill_color(*BRAND_DARK)
        self.rect(0, 0, self.w, 30, style="F")
        self.set_xy(self.l_margin, 7)
        self.set_font("DejaVu", "B", 20)
        self.set_text_color(*WHITE)
        self.cell(0, 10, title, new_x="LMARGIN", new_y="NEXT")
        self.set_font("DejaVu", "", 9)
        self.cell(0, 6, subtitle, new_x="LMARGIN", new_y="NEXT")
        self.set_y(36)

    def cards(self, items):
        gap, top = 4, self.get_y()
        width = (self.epw - gap * (len(items) - 1)) / len(items)
        for n, (label, value) in enumerate(items):
            x = self.l_margin + n * (width + gap)
            self.set_fill_color(*PANEL)
            self.rect(x, top, width, 21, style="F", round_corners=True, corner_radius=2)
            self.set_xy(x + 4, top + 3)
            self.set_font("DejaVu", "", 8)
            self.set_text_color(*MUTED)
            self.cell(width - 8, 4, label)
            self.set_xy(x + 4, top + 9)
            self.set_font("DejaVu", "B", 16)
            self.set_text_color(*INK)
            self.cell(width - 8, 8, value)
        self.set_xy(self.l_margin, top + 25)

    def callout(self, title, text, colour, fill):
        self.room(14 + 4.8 * (text.count("\n") + 1))
        self.set_text_color(*colour)
        self.set_fill_color(*fill)
        self.set_font("DejaVu", "B", 10)
        self.multi_cell(0, 6, title, new_x="LMARGIN", new_y="NEXT", fill=True, padding=(2, 3, 0, 3), align="L")
        self.set_font("DejaVu", "", 8.5)
        self.set_text_color(*INK)
        self.multi_cell(0, 4.8, text, new_x="LMARGIN", new_y="NEXT", fill=True, padding=(1, 3, 2.5, 3), align="L")
        self.ln(2.5)

    def grid(self, rows, widths=None, limit=MAX_LIST_ROWS, align="LEFT", highlight=None):
        if not rows:
            self.text_block("None.", colour=MUTED)
            return
        self.set_font("DejaVu", "", 8)
        self.set_text_color(*INK)
        self.set_fill_color(*WHITE)   # unstyled cells use the current fill
        self.set_draw_color(*LINE)
        self.set_line_width(0.2)
        head = FontFace(emphasis="BOLD", color=INK, fill_color=PANEL)
        with self.table(col_widths=widths, text_align=align, line_height=4.4, headings_style=head,
                        borders_layout="HORIZONTAL_LINES", padding=(1.2, 2)) as table:
            for n, values in enumerate([list(rows[0])] + [list(r.values()) for r in rows[:limit]]):
                row = table.row()
                colours = (highlight or {}).get(values[0]) if n > 0 else None
                style = FontFace(color=colours[0], fill_color=colours[1]) if colours else None
                for value in values:
                    row.cell(str(value), style=style)
        if len(rows) > limit:
            self.text_block(f"Showing the first {limit} of {len(rows):,} rows.", 7, colour=MUTED)
        self.ln(2)

    def reply_text(self, text):
        """The Sarvam reply as plain headings and bullets."""
        for title, body in sections(text):
            if title:
                self.room(18)
                self.ln(1.5)
                self.text_block(title, 10, bold=True, colour=BRAND_DARK, gap=0.8)
            for line in body.splitlines():
                nested = line.startswith("  ")
                line = line.lstrip("#").strip().replace("**", "").replace("`", "")
                if line.startswith(("- ", "* ")):
                    line = ("      –  " if nested else "•  ") + line[2:]
                self.text_block(line, 9, gap=0.8)


def pdf_report(result, tests, simulations, sim_segment="", explanation=None, other_ideas=(), ai_ideas=()):
    pdf = _Report()
    total, ex, weeks = result["total"], result["excluded"], result["weeks_used"]
    week_text = ", ".join(weeks) if len(weeks) <= 12 else f"{weeks[0]} to {weeks[-1]} ({len(weeks)} weeks)"
    status = statuses(result)
    colours = {"problem": (ALERT, ALERT_BG), "check": (WARN, WARN_BG), "good": (GOOD, GOOD_BG)}
    pdf.banner("Campaign Summary", f"Weeks used: {week_text}   |   Mature rows only: "
                                   f"{result['rows_used']:,} of {result['rows_read']:,}")
    cpqm = total["cost_per_qualified_meeting"]
    pdf.cards([("Spend", f"₹{total['spend_inr']:,.0f}"),
               ("Qualified meetings", f"{total['qualified_meetings']:,}"),
               ("Cost per qualified meeting", f"₹{cpqm:,.0f}" if cpqm else "n/a"),
               ("Campaigns needing attention", str(sum(v in ("problem", "check") for v in status.values())))])
    worked, attention = summary(result)
    pdf.section("Summary", room=50)
    for title, items, empty, colour, fill in [
            ("What worked", worked, "No campaign clearly beat the overall average.", GOOD, GOOD_BG),
            ("Needs attention", attention, "No campaign was flagged.", ALERT, ALERT_BG)]:
        lines = [f"•  {name}: {text}" for name, text in items[:SUMMARY_ROWS]] or [empty]
        if len(items) > SUMMARY_ROWS:
            lines.append(f"{len(items) - SUMMARY_ROWS:,} more in the table below.")
        pdf.callout(title, "\n".join(lines), colour, fill)

    pdf.section("Campaign results", "Red: cost problem. Amber: needs a check. Green: doing well "
                "(no flag, cost below average, 5 or more qualified meetings). Average means all campaigns together.")
    timings = all_timings(result)
    *campaigns, total_row = segment_table(result, timings)
    pdf.grid(campaigns[:MAX_CAMPAIGN_ROWS] + [total_row], (40, 17, 11, 13, 16, 20, 16, 17, 42, 56),
             MAX_CAMPAIGN_ROWS + 1, align=("LEFT",) + ("RIGHT",) * 7 + ("LEFT", "LEFT"),
             highlight={name: colours[v] for name, v in status.items() if v in colours})
    if len(campaigns) > MAX_CAMPAIGN_ROWS:
        pdf.text_block(f"Showing the {MAX_CAMPAIGN_ROWS} campaigns with the most spend.", 7, colour=MUTED)

    parts = inference(result)
    pdf.section("Reach and clicks", "Impressions, clicks, click-through rate and cost per click. Weak = at least "
                "1.25x worse than the same platform's campaigns.", room=60)
    pdf.callout("Inference", "\n".join([parts["top"][0]] + [f"•  {n}: {t}" for n, t in parts["top"][1][:SUMMARY_ROWS]]
                                       or ["No campaign is weak on click-through rate or cost per click."]),
                WARN, WARN_BG)
    pdf.grid(reach_table(result)[:-1][:MAX_CAMPAIGN_ROWS] + reach_table(result)[-1:], (40, 14, 12, 10, 14, 20),
             MAX_CAMPAIGN_ROWS + 1, align=("LEFT",) + ("RIGHT",) * 5)
    pdf.section("Leads and meetings", "Platform leads, CRM leads, qualified meetings, cost per lead and per meeting.",
                room=60)
    pdf.callout("Inference", "\n".join([parts["lead"][0]] + [f"•  {n}: {t}" for n, t in parts["lead"][1][:SUMMARY_ROWS]]
                                       or ["No campaign is weak at a lead or meeting stage."]), WARN, WARN_BG)
    pdf.grid(lead_table(result)[:-1][:MAX_CAMPAIGN_ROWS] + lead_table(result)[-1:],
             (36, 12, 11, 11, 10, 14, 12, 11, 14), MAX_CAMPAIGN_ROWS + 1, align=("LEFT",) + ("RIGHT",) * 8)

    look = attention_list(result, timings)
    if look:
        pdf.section("Why campaigns are weak", "Stage, week and possible reasons. The data shows which stage is weak "
                    "and when it moved. It cannot show why, so each reason is a hypothesis with a way to check it.",
                    room=60)
    for campaign in look[:MAX_WHY_ROWS]:
        timing = timings[campaign["name"]]
        pdf.room(80)
        pdf.text_block(campaign["name"], 10, bold=True, gap=0.5)
        pdf.text_block(root_cause(result, campaign)[1] + " " + timing["sentence"], 8, colour=MUTED)
        pdf.grid(detail_table(result, campaign), (30, 14, 22, 14, 14, 10),
                 align=("LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "LEFT"))
        rows = reasons_table(result, campaign, timing)
        if rows:
            pdf.grid(rows, (22, 60, 22))
    if len(look) > MAX_WHY_ROWS:
        pdf.text_block(f"{len(look) - MAX_WHY_ROWS:,} more campaigns have a weak stage or a dip. See the web page.",
                       7, colour=MUTED)

    if tests:
        chosen = segment_of(result, tests[0])
        pdf.section(f"Where {chosen['name']} loses cost per meeting", root_cause(result, chosen)[1], room=70)
        pdf.grid(diagnosis_table(result, chosen), (24, 14, 30, 14, 18),
                 align=("LEFT", "RIGHT", "LEFT", "RIGHT", "LEFT"))
        pdf.section("Recommended A/B tests", f"{tests[0]['segment']}. {tests[0]['why'].split('. ', 1)[-1]}", room=70)
        rows = [("Weak stage", "stage_label"), ("Possible reason", "reason"), ("Why ranked here", "ranked_on"),
                ("Hypothesis", "hypothesis"), ("One variable", "variable"), ("Before running", "needs")]
        pdf.grid([dict({"": label}, **{f"Test {t['rank']}: {t['title']}": t[key] for t in tests})
                  for label, key in rows], (18,) + (41,) * len(tests))
        pdf.text_block(f"Metric for every test: {tests[0]['metric']}", 9, bold=True)
        needed = tests[0]["weeks_to_detect_doubling"]
        if needed:
            pdf.text_block(f"Rough weeks to detect a doubling of meetings per rupee: {needed}.", 8, colour=MUTED)

        pdf.section("Stop rule", "The same rule applies to every test and idea for this campaign.", room=55)
        pdf.grid([{"Part": part, "Rule": text} for part, text in tests[0]["stop_points"]], (18, 82))
    if other_ideas:
        pdf.section("Other possible reasons and tests", "The data shows which stage is weak. It cannot show which "
                    "reason is true; a test does. Same metric and stop rule.", room=40)
        pdf.grid(ideas_table(other_ideas), (6, 18, 30, 24, 22))

    if simulations:
        pdf.section("Sandbox test (SIMULATED)",
                    f"{sim_segment}. These are not real results. The change you assume is an assumption; the effect "
                    "on cost per meeting is worked out from it.", room=70)
        for label, sim in simulations:
            pdf.room(60)
            if not sim["ok"]:
                pdf.text_block(f"{label}: {sim['reason']}")
                continue
            assumption = ("no CRM leads at all" if sim["broken"] else f"{sim['effect_pct']:+}% {sim['lever_label']}")
            pdf.text_block(f"{label}: {assumption}, {sim['weeks']} weeks, seed {sim['seed']}", 10, bold=True)
            pdf.grid(arm_funnel(sim), (11, 14, 11, 9, 14, 13, 11, 15), align=("LEFT",) + ("RIGHT",) * 7)
            pdf.grid(arm_table(sim), (16, 18, 14, 14, 16), align=("LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT"))
            pdf.text_block(funnel_note(sim), 7.5, colour=MUTED, gap=1)
            for line in stop_lines(sim):
                pdf.text_block(line, 8.5, gap=0.6)
            pdf.ln(1.5)
            colour, fill = VERDICT_COLOURS[sim["verdict"]]
            pdf.set_font("DejaVu", "", 8.5)
            pdf.set_text_color(*colour)
            pdf.set_fill_color(*fill)
            pdf.multi_cell(0, 4.8, sim_summary(sim), new_x="LMARGIN", new_y="NEXT", fill=True, padding=2.5,
                           align="L")
            pdf.ln(1.5)
            pdf.text_block("Next step: " + sim["next_step"], 8.5, bold=True, gap=3)

    first = next((sim for _, sim in simulations if sim["ok"]), None)
    if first and tests:
        pdf.section("What each single change would do", "Expected cost per meeting if one stage changes and the "
                    "others stay put. No luck involved.", room=60)
        pdf.grid(what_if_table(segment_of(result, tests[0]), first["basis"]), (24, 18, 18, 22, 18),
                 align=("LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT"))

    if explanation:
        pdf.section("In plain words", "Written by Sarvam AI. Check it against the tables above.", room=60)
        pdf.reply_text(explanation)
    if ai_ideas and tests:
        pdf.section("AI ideas, not verified",
                    "Suggested by Sarvam from campaign numbers only. The metric and stop rule above apply.", room=40)
        pdf.grid([{"AI idea": i["idea"], "Hypothesis": i["hypothesis"],
                   "One variable": i["variable"] + (f" (Check: {variable_warning(i['variable'])})"
                                                    if variable_warning(i["variable"]) else "")}
                  for i in ai_ideas], (32, 48, 20))

    pdf.section("Data notes", f"Left out: {ex['immature']} immature, {ex['no_delivery']} no delivery, "
                              f"{len(result['bad_rows'])} invalid. Missing week and campaign rows: "
                              f"{inr(result['missing_count'])}.", room=40)
    pdf.grid(gap_table(result), (12, 55, 33))
    problems = ([{"Row": b["row"], "Type": "Invalid (left out)", "Problem": b["problem"]} for b in result["bad_rows"]]
                + [{"Row": b["row"], "Type": "Suspect (kept)", "Problem": b["problem"]}
                   for b in result["suspect_rows"]])
    if problems:
        pdf.grid(problems, (10, 20, 70))
    return bytes(pdf.output())
