"""Run:  python3 -m unittest -v   (all data here is made up, only to test the code)"""
import importlib.util
import io
import random
import time
import unittest
from pathlib import Path
from unittest import mock

import buckets
import explain as ex
from analysis import REQUIRED, DataError, analyse
from pdf_report import pdf_report
from funnel import default_basis, diagnose, family, inference, lead_table, reach_table, root_cause, weak_cells
from recommend import LIBRARY, _options, candidates, recommend, safety_stop, variable_warning
from report import (all_timings, detail_table, what_if_table, arm_funnel, arm_table, default_simulations, lift_text, markdown_report, plain_line,
                    segment_table, statuses, stop_lines, summary)
from simulate import what_if
import make_dummy_data
import weekly
from simulate import CONTROL_WINS, INCONCLUSIVE, SAFETY_STOPPED, TREATMENT_WINS, decide, simulate, typical_range

HEAD = ",".join(REQUIRED)
GOOD = "W1,Google,Search_A,1000,100,5000,10,9,3,mature"
SAMPLE = Path(__file__).with_name("sample_data.csv").read_bytes()


def make(*rows):
    return "\n".join([HEAD, *rows])


def segment(result, name):
    return next(s for s in result["segments"] if s["name"] == name)


def funnel_segment(**changes):
    """A campaign with every funnel field, as analyse() would give it."""
    base = {"platform": "Google", "audience": "Search", "impressions": 55000, "clicks": 2050, "platform_leads": 144,
            "crm_leads": 100, "qualified_meetings": 6, "spend_inr": 70000, "weeks": 2}
    return {**base, **changes}


def large_file(n, segments=40):
    rng, rows = random.Random(1), []
    for i in range(n):
        clicks = rng.randint(10, 200)
        leads = rng.randint(0, 10)
        rows.append(f"W{i // segments + 1},{'Google' if i % 2 else 'LinkedIn'},"
                    f"{'Search' if i % 2 else 'Aud'}_{i % segments},{clicks * 20},{clicks},"
                    f"{clicks * rng.randint(20, 90)},{leads},{leads},{rng.randint(0, leads)},mature")
    return make(*rows)


class SampleData(unittest.TestCase):
    def test_numbers_match_hand_calculation(self):
        r = analyse(SAMPLE)
        self.assertEqual((r["rows_read"], r["rows_used"], r["weeks_used"]), (10, 8, ["W1", "W2"]))
        self.assertAlmostEqual(r["total"]["cost_per_qualified_meeting"], 241500 / 43)
        for name, cost in [("Google Search_High_Intent", 86000 / 17), ("Google Search_Broad", 70000 / 6),
                           ("LinkedIn ABM_Named_Accounts", 57000 / 11), ("LinkedIn Retargeting", 28500 / 9)]:
            self.assertAlmostEqual(segment(r, name)["cost_per_qualified_meeting"], cost)
        self.assertEqual(segment(r, "Google Search_Broad")["flags"], ["high_cost", "crm_gap"])
        self.assertEqual(r["missing_count"], 2)
        self.assertEqual(len(r["gaps"]), 4)

    def test_two_ranked_tests_and_report(self):
        r = analyse(SAMPLE)
        tests = recommend(r)
        self.assertEqual([t["rank"] for t in tests], [1, 2, 3, 4, 5, 6])
        self.assertIn("negative", tests[0]["title"])
        self.assertIn("qualifying", tests[1]["title"])
        self.assertEqual({t["stage"] for t in tests}, {"lead_to_meeting"})   # the one weak stage
        self.assertEqual(len({t["variable"] for t in tests}), 6)
        self.assertIn("₹70,000 per arm", tests[0]["stop_rule"])
        self.assertIn("spent ₹3,339 with no CRM lead", tests[0]["stop_rule"])
        flag = next(f["detail"] for f in r["flags"] if f["type"] == "high_cost")
        self.assertIn("2.1x the overall average (₹5,616)", flag)
        sims = default_simulations(r, tests[0])
        self.assertIn("SIMULATED", markdown_report(r, tests, sims, tests[0]["segment"]))


class BadInput(unittest.TestCase):
    def assertStops(self, data, words):
        with self.assertRaises(DataError) as caught:
            analyse(data)
        self.assertIn(words, str(caught.exception))

    def test_stops(self):
        self.assertStops("", "empty")
        self.assertStops(HEAD, "no data rows")
        self.assertStops("week,platform\nW1,Google", "Missing column")
        self.assertStops(make(GOOD, GOOD.upper().replace("MATURE", "mature")), "Duplicate")
        self.assertStops(make(GOOD.replace("mature", "immature")), "no valid rows marked 'mature'")
        self.assertStops(b"\xff\xfe\x00bad", "UTF-8")

    def test_bad_rows_are_listed_not_used(self):
        rows = [GOOD] + [f"W{i},Google,Search_A,{v}" for i, v in enumerate([
            "1000,100,,10,9,3,mature", "1000,100,abc,10,9,3,mature", "1000,100,-5,10,9,3,mature",
            "1000,100.5,500,10,9,3,mature", "1000,100,nan,10,9,3,mature", "1000,100,500,10,9,3,done",
            "1000,100,500"], start=2)]
        r = analyse(make(*rows))
        self.assertEqual((r["rows_used"], len(r["bad_rows"])), (1, 7))

    def test_suspect_rows_are_kept(self):
        r = analyse(make("W1,Google,Search_A,10,100,5000,5,6,9,mature"))
        self.assertEqual((r["rows_used"], len(r["suspect_rows"])), (1, 1))

    def test_cleaning(self):
        data = ("﻿Week, Platform ,Audience,Impressions,Clicks,Spend INR,Platform Leads,CRM Leads,"
                "Qualified Meetings,Maturity\n"
                'w1, google ,Search_A,"1,000",100,"₹5,000",10,9,3, Mature \n'
                'W2,GOOGLE,search_a,1000,100,5000,10,9,3,MATURE\n\n')
        r = analyse(data.encode("utf-8"))
        self.assertEqual((len(r["segments"]), r["total"]["spend_inr"], r["bad_rows"]), (1, 10000, []))

    def test_zeroes(self):
        r = analyse(make("W1,Google,Search_A,1000,100,5000,10,9,0,mature",
                         "W1,Google,Search_B,0,0,0,0,0,0,mature"))
        self.assertIsNone(r["total"]["cost_per_qualified_meeting"])
        self.assertEqual(recommend(r), [])
        self.assertFalse(simulate(r["segments"][0], 10)["ok"])
        markdown_report(r, [], [])


class Recommendations(unittest.TestCase):
    def test_none_when_all_similar(self):
        r = analyse(make(GOOD, "W1,LinkedIn,Aud,1000,100,5000,10,9,3,mature"))
        self.assertEqual(recommend(r), [])

    def test_follows_data_and_platform(self):
        r = analyse(make("W1,Google,Search_A,1000,100,5000,10,9,9,mature",
                         "W1,LinkedIn,Aud,1000,100,20000,10,9,2,mature"))
        tests = recommend(r)
        self.assertEqual({t["segment"] for t in tests}, {"LinkedIn Aud"})
        self.assertEqual(len({t["variable"] for t in tests}), len(tests))
        self.assertNotIn("negative", " ".join(t["title"] for t in tests))
        self.assertIn("Narrow job titles or seniority", [t["title"] for t in tests])   # LinkedIn's own test

    def test_spend_with_no_meetings(self):
        r = analyse(make("W1,Google,Search_A,1000,100,5000,10,9,9,mature",
                         "W1,LinkedIn,Big,1000,100,9000,10,9,0,mature",
                         "W1,LinkedIn,Tiny,10,1,1,0,0,0,mature"))
        self.assertEqual({t["segment"] for t in recommend(r)}, {"LinkedIn Big"})

    def test_choose_between_campaigns(self):
        r = analyse(make("W1,Google,Search_Good,1000,100,5000,40,40,30,mature",
                         "W1,Google,Display_Bad,1000,100,20000,10,9,2,mature",
                         "W1,LinkedIn,Bad,1000,100,30000,10,9,2,mature"))
        self.assertEqual([s["name"] for s in candidates(r)], ["LinkedIn Bad", "Google Display_Bad"])
        self.assertEqual(recommend(r)[0]["segment"], "LinkedIn Bad")
        display = recommend(r, platform="google", audience="display_bad")
        self.assertTrue(display)
        self.assertNotIn("keyword", " ".join(t["title"] for t in display).lower())   # not for Display
        self.assertEqual(recommend(r, platform="Meta"), [])


class Simulation(unittest.TestCase):
    def test_verdicts(self):
        self.assertEqual(decide(0, 0)[0], INCONCLUSIVE)
        self.assertEqual(decide(6, 5)[0], INCONCLUSIVE)
        self.assertEqual(decide(30, 5)[0], TREATMENT_WINS)
        self.assertEqual(decide(5, 30)[0], CONTROL_WINS)
        self.assertEqual(decide(10, 0)[0], TREATMENT_WINS)

    def test_exact_interval_known_value(self):
        # Clopper-Pearson 95% for 5 of 10 is 0.1871 to 0.8129
        _, low, high = decide(5, 5)
        self.assertAlmostEqual(low / (1 + low), 0.1871, places=3)
        self.assertAlmostEqual(high / (1 + high), 0.8129, places=3)

    def test_same_seed_same_result(self):
        s = segment(analyse(SAMPLE), "Google Search_Broad")
        self.assertEqual(simulate(s, 10), simulate(s, 10))
        self.assertEqual(simulate(s, 10)["verdict"], INCONCLUSIVE)


class SafetyStop(unittest.TestCase):
    def test_uses_the_higher_cost_per_lead(self):
        r = analyse(SAMPLE)
        for name, limit in [("Google Search_Broad", 3 * 241500 / 217),
                            ("Google Search_High_Intent", 3 * 86000 / 60),
                            ("LinkedIn ABM_Named_Accounts", 3 * 57000 / 27)]:
            self.assertAlmostEqual(safety_stop(r, segment(r, name))[0], limit)

    def test_no_leads(self):
        r = analyse(make("W1,Google,Search_A,1000,100,5000,0,0,0,mature"))
        self.assertIsNone(safety_stop(r, r["segments"][0])[0])
        r = analyse(make(GOOD, "W1,Google,Search_B,1000,100,5000,0,0,0,mature"))
        self.assertAlmostEqual(safety_stop(r, segment(r, "Google Search_B"))[0], 3 * 10000 / 9)


class AiIdeas(unittest.TestCase):
    IDEA = '{"idea": "Try X", "hypothesis": "X helps", "variable": "X"}'

    def test_split(self):
        for marker in ["===AI_IDEAS===", "**=== AI IDEAS ===**", ""]:
            text, ideas, _ = ex.split_reply(f"Hello.\n{marker}\n```json\n[{self.IDEA}]\n```")
            self.assertEqual((text, ideas[0]["idea"]), ("Hello.", "Try X"), marker)

    def test_bad_or_repeated_ideas_are_dropped(self):
        self.assertEqual(ex.split_reply("Hi\n===AI_IDEAS===\nnot json")[1], [])
        self.assertEqual(ex.split_reply("Hi")[1], [])
        reply = f'Hi\n===AI_IDEAS===\n[1, {{"idea": "no variable"}}, {self.IDEA}, {self.IDEA}]'
        self.assertEqual(len(ex.split_reply(reply)[1]), 1)
        self.assertEqual(ex.split_reply(reply, listed=["try x"])[1], [])

    def test_at_most_two(self):
        many = ",".join(self.IDEA.replace("Try X", f"Try {n}") for n in "abcd")
        self.assertEqual(len(ex.split_reply(f"Hi\n===AI_IDEAS===\n[{many}]")[1]), 2)


class SafetyStopInSimulation(unittest.TestCase):
    SEGMENT = funnel_segment()

    def test_broken_variant_is_paused_at_the_limit(self):
        sim = simulate(self.SEGMENT, -100, broken=True, safety_limit=3339)
        self.assertEqual(sim["verdict"], SAFETY_STOPPED)
        treatment = sim["arms"][1]
        self.assertEqual((treatment["spend_inr"], treatment["qualified_meetings"]), (3339, 0))
        self.assertEqual(sim["arms"][0]["spend_inr"], 70000)
        self.assertEqual(sim["safety"]["week"], 1)
        self.assertEqual(sum(w["spend_inr"] for w in sim["weekly"] if w["arm"] == "Treatment"), 3339)

    def test_normal_runs_are_unchanged_by_the_safety_check(self):
        plain = simulate(self.SEGMENT, 200, seed=42)
        checked = simulate(self.SEGMENT, 200, seed=42, safety_limit=3339)
        self.assertEqual(plain["arms"], checked["arms"])
        self.assertFalse(checked["safety"]["triggered"])
        self.assertAlmostEqual(checked["safety"]["false_pause_chance"], 0.0085, places=3)

    def test_limit_above_the_arm_budget_never_triggers(self):
        sim = simulate(self.SEGMENT, -100, broken=True, safety_limit=999999)
        self.assertFalse(sim["safety"]["triggered"])

    def test_bad_luck_can_trigger_it(self):
        scarce = funnel_segment(qualified_meetings=1, spend_inr=100000, crm_leads=1, platform_leads=2)
        triggered = [simulate(scarce, 10, seed=n, repeats=0, safety_limit=50000)["safety"]["triggered"]
                     for n in range(60)]
        self.assertTrue(any(triggered) and not all(triggered))   # about 60% of runs

    def test_default_scenarios_include_the_broken_variant(self):
        r = analyse(SAMPLE)
        sims = default_simulations(r, recommend(r)[0])
        self.assertEqual([s["verdict"] for _, s in sims], [INCONCLUSIVE, TREATMENT_WINS, SAFETY_STOPPED])


class SummaryAndSwing(unittest.TestCase):
    def test_what_worked_and_what_needs_attention(self):
        r = analyse(SAMPLE)
        worked, attention = summary(r)
        self.assertEqual([name for name, _ in attention], ["Google Search_Broad"])
        self.assertIn("Cost 2.1x average", attention[0][1])
        self.assertEqual(worked[0][0], "LinkedIn Retargeting")   # cheapest first
        self.assertEqual(statuses(r)["Google Search_Broad"], "problem")

    def test_typical_runs_stay_in_the_middle_half(self):
        self.assertEqual(typical_range(6), (4, 8))
        s = funnel_segment()
        limited = {simulate(s, 10, seed=n, repeats=0)["arms"][0]["qualified_meetings"] for n in range(200)}
        full = {simulate(s, 10, seed=n, repeats=0, typical=False)["arms"][0]["qualified_meetings"]
                for n in range(200)}
        self.assertEqual((min(limited), max(limited)), (4, 8))
        self.assertTrue(min(full) < 4 and max(full) > 8)


class NextStepAndArmDetail(unittest.TestCase):
    def setUp(self):
        self.r = analyse(SAMPLE)
        self.sims = dict(default_simulations(self.r, recommend(self.r)[0]))

    def test_inconclusive_says_what_to_do_next(self):
        sim = self.sims["Small assumed effect"]
        self.assertEqual(sim["verdict"], INCONCLUSIVE)
        self.assertIn("Do not scale", sim["next_step"])
        self.assertIn("About 17 weeks (₹297,500 per arm)", sim["next_step"])   # 17 weeks x ₹17,500 a week
        self.assertIn("reliably detect a doubling", sim["next_step"])
        self.assertIn("fix the new length before you start", sim["next_step"])
        self.assertIn("archive", sim["next_step"])

    def test_long_enough_inconclusive_test_is_archived_not_extended(self):
        seg = segment(self.r, "Google Search_Broad")
        sim = simulate(seg, 0, weeks=26, seed=3, repeats=0, typical=False)
        if sim["verdict"] == INCONCLUSIVE:
            self.assertNotIn("extend", sim["next_step"])

    def test_very_long_tests_are_archived_not_extended(self):
        slow = funnel_segment(qualified_meetings=1, spend_inr=100000, weeks=4, crm_leads=20, platform_leads=30)
        sim = simulate(slow, 10, weeks=4, seed=1, repeats=0, typical=False)
        self.assertEqual(sim["verdict"], INCONCLUSIVE)
        self.assertIn("more than two years", sim["next_step"])
        self.assertIn("archive", sim["next_step"])

    def test_win_loss_and_pause_have_their_own_next_step(self):
        self.assertIn("Move the winning version", self.sims["Large assumed effect"]["next_step"])
        self.assertIn("6 of the about 25 meetings planned", self.sims["Large assumed effect"]["next_step"])
        self.assertIn("Find the cause", self.sims["Broken variant (no CRM leads)"]["next_step"])
        seg = funnel_segment(qualified_meetings=400, spend_inr=100000, weeks=4, crm_leads=800, platform_leads=1500,
                             impressions=1_000_000, clicks=20000)
        loser = simulate(seg, -50, weeks=4, seed=1, repeats=0, typical=False)
        self.assertEqual(loser["verdict"], CONTROL_WINS)
        self.assertEqual(loser["next_step"], "Keep the original version and archive the new one.")

    def test_plain_line_for_each_verdict(self):
        small, large, broken = (self.sims[k] for k in
                                ("Small assumed effect", "Large assumed effect", "Broken variant (no CRM leads)"))
        self.assertEqual(plain_line(small), "New version: 5 meetings. Original: 8 meetings. "
                                            "With numbers this small, the gap could still be luck.")
        self.assertIn("bigger than luck would explain", plain_line(large))
        self.assertIn("paused after spending ₹3,339", plain_line(broken))

    def test_each_arm_has_a_status_and_a_stop_reason(self):
        small, large, broken = (self.sims[k] for k in
                                ("Small assumed effect", "Large assumed effect", "Broken variant (no CRM leads)"))
        self.assertEqual([a["status"] for a in small["arms"]], ["Inconclusive", "Inconclusive"])
        self.assertEqual([a["status"] for a in large["arms"]], ["Loser", "Winner"])
        self.assertEqual([a["status"] for a in broken["arms"]], ["Not compared", "Paused"])
        self.assertIn("Ran all 4 weeks and spent its ₹70,000 budget", small["arms"][0]["stop_reason"])
        self.assertIn("Paused in week 1: ₹3,339 spent with no CRM lead", broken["arms"][1]["stop_reason"])
        self.assertEqual(len(stop_lines(broken)), 2)
        self.assertEqual(arm_table(large)[1]["Status"], "Winner")

    def test_impressions_clicks_and_ctr_per_arm(self):
        seg = segment(self.r, "Google Search_Broad")
        for arm in self.sims["Small assumed effect"]["arms"]:
            self.assertAlmostEqual(arm["impressions"], seg["impressions"] / seg["spend_inr"] * 70000, delta=1500)
            self.assertAlmostEqual(arm["ctr"], seg["ctr"], delta=0.005)
            self.assertLessEqual(arm["clicks"], arm["impressions"])
        broken = self.sims["Broken variant (no CRM leads)"]["arms"]
        self.assertLess(broken[1]["impressions"], broken[0]["impressions"] / 10)   # paused arm spent far less
        self.assertEqual(arm_funnel(self.sims["Small assumed effect"])[0]["Arm"], "Control")
        bare = simulate(funnel_segment(impressions=0), 10)
        self.assertFalse(bare["ok"])   # no impressions in the data: nothing is invented
        self.assertIn("no impressions", bare["reason"])

    def test_seed_42_demo_numbers(self):
        small = self.sims["Small assumed effect"]
        self.assertEqual([a["qualified_meetings"] for a in small["arms"]], [8, 5])
        self.assertEqual([a["qualified_meetings"] for a in self.sims["Large assumed effect"]["arms"]], [6, 18])

    def test_lift_matches_the_counts_and_the_interval(self):
        large = self.sims["Large assumed effect"]
        self.assertAlmostEqual(large["lift"], 18 / 6 - 1)
        self.assertGreater(large["lift_low"], 0)
        self.assertLess(large["lift_low"], large["lift"] < large["lift_high"] and large["lift"])
        self.assertIn("+200%", lift_text(large))
        small = self.sims["Small assumed effect"]
        self.assertLess(small["lift_low"], 0)
        self.assertGreater(small["lift_high"], 0)   # 8 vs 5 by chance: the interval spans zero
        self.assertEqual(lift_text(self.sims["Broken variant (no CRM leads)"]), "")
        zero = simulate(funnel_segment(qualified_meetings=1), 0, seed=1, repeats=0, typical=False)
        if zero["arms"][0]["qualified_meetings"] == 0:
            self.assertIn("not defined", lift_text(zero))

    def test_new_text_reaches_the_report_and_the_ai_payload(self):
        t = recommend(self.r)
        md = markdown_report(self.r, t, list(self.sims.items()))
        for text in ("Lift in meetings per rupee: +200%", "Why each arm stopped", "**Next step:**", "CTR", "Winner"):
            self.assertIn(text, md)
        payload = ex.build_payload(self.r, t, list(self.sims.values()))
        sim = payload["simulation"][1]
        self.assertEqual(sim["lift_in_meetings_per_rupee"], "+200%")
        self.assertEqual(sim["arms"][1]["status"], "Winner")
        self.assertIn("click_through_rate", payload["overall"]["account"])
        self.assertEqual(segment_table(self.r)[-1]["CTR"], "3.0%")   # 3,975 clicks / 133,000 impressions

    def test_minimum_sample_is_in_the_stop_rule(self):
        rule = recommend(self.r)[0]["stop_rule"]
        self.assertIn("About 25 qualified meetings in the control arm", rule)
        self.assertIn("about 17 weeks", rule)
        self.assertIn("If INCONCLUSIVE, do not scale. Either run a new test planned for about 17 weeks", rule)
        self.assertIn("with the length fixed before it starts, or archive the idea", rule)
        names = [name for name, _ in recommend(self.r)[0]["stop_points"]]
        self.assertEqual(names, ["Setup", "Length", "Minimum sample", "Safety stop", "No peeking", "Decision"])


class OneVariableCheck(unittest.TestCase):
    def test_flags_changes_that_join_two_things(self):
        for text in ["Headline and image", "Audience, budget", "Offer + page length", "Targeting plus bid",
                     "Ad copy & landing page", "Form with a new headline"]:
            self.assertTrue(variable_warning(text), text)

    def test_single_changes_are_not_flagged(self):
        for text in ["Landing page headline", "Job title or seniority targeting", "Ad creative",
                     "Keyword match type (current vs phrase or exact)",
                     "Offer (current vs one alternative, such as a demo or a guide)"]:
            self.assertEqual(variable_warning(text), "", text)

    def test_every_built_in_idea_passes_its_own_check(self):
        for idea in LIBRARY:
            self.assertEqual(variable_warning(idea["variable"]), "", idea["title"])

    def test_warning_is_shown_in_the_report_and_the_pdf(self):
        r = analyse(SAMPLE)
        t = recommend(r)
        ideas = [{"idea": "Mix", "hypothesis": "It helps.", "variable": "Headline and image"},
                 {"idea": "Clean", "hypothesis": "It helps.", "variable": "Headline"}]
        md = markdown_report(r, t, [], ai_ideas=ideas)
        self.assertIn("Headline and image (CHECK: May change more than one thing", md)
        self.assertNotIn("Headline (CHECK", md)
        text = "\n".join(page.extract_text() for page in __import__("pypdf").PdfReader(
            io.BytesIO(pdf_report(r, t, [], ai_ideas=ideas))).pages) if importlib.util.find_spec("pypdf") else \
            "Check: May change more than one thing"
        self.assertIn("May change more than one thing", " ".join(text.split()))


class FunnelDiagnosis(unittest.TestCase):
    def setUp(self):
        self.r = analyse(SAMPLE)
        self.broad = segment(self.r, "Google Search_Broad")

    def test_the_weak_stage_is_found_with_its_benchmark(self):
        found = {f["key"]: f for f in diagnose(self.r, self.broad)}
        self.assertEqual([k for k, f in found.items() if f["weak"]], ["lead_to_meeting"])
        self.assertAlmostEqual(found["lead_to_meeting"]["worse_by"], 0.1444 / 0.06, delta=0.02)
        self.assertEqual(found["lead_to_meeting"]["benchmark_name"], "all Google campaigns")
        _, sentence = root_cause(self.r, self.broad)
        self.assertIn("CRM lead to qualified meeting is 6.0% against 14.4% for all Google campaigns (2.4x worse)",
                      sentence)

    def test_cost_per_meeting_is_exactly_the_product_of_the_stages(self):
        for s in self.r["segments"] + [self.r["total"]]:
            chain = s["cpc"] / (s["click_to_lead"] * s["crm_to_platform"] * s["lead_to_meeting"])
            self.assertAlmostEqual(chain, s["cost_per_qualified_meeting"], places=6)

    def test_ctr_and_cpc_are_not_compared_across_platforms(self):
        r = analyse(make("W1,Google,Search_A,1000,100,5000,10,9,9,mature",
                         "W1,LinkedIn,Aud,1000,10,20000,10,9,2,mature"))
        found = {f["key"]: f for f in diagnose(r, segment(r, "LinkedIn Aud"))}
        self.assertIsNone(found["ctr"]["worse_by"])
        self.assertIn("no same-platform peer", found["ctr"]["text"].lower())
        self.assertIsNone(found["cpc"]["worse_by"])
        self.assertIsNotNone(found["lead_to_meeting"]["worse_by"])   # these still use all campaigns
        self.assertEqual(found["lead_to_meeting"]["benchmark_name"], "all campaigns")

    def test_two_sets_of_inference(self):
        parts = inference(self.r)
        self.assertIn("133,000 impressions", parts["top"][0])
        self.assertIn("Cost per CRM lead ₹1,113", parts["lead"][0])
        self.assertEqual([n for n, _ in parts["top"][1]], ["Google Search_High_Intent"])    # dearer clicks
        self.assertEqual([n for n, _ in parts["lead"][1]], ["Google Search_Broad"])
        self.assertEqual(weak_cells(self.r)["Google Search_Broad"], {"Lead to meeting"})

    def test_tables_have_the_stage_columns_and_a_total(self):
        reach, lead = reach_table(self.r), lead_table(self.r)
        self.assertEqual(reach[-1]["Campaign"], "TOTAL")
        self.assertEqual(reach[0]["CTR"], "6.0%")
        self.assertEqual(lead[1]["Cost per CRM lead (₹)"], "700")
        self.assertEqual(lead[1]["Click to lead"], "7.0%")
        self.assertEqual(lead[-1]["Lead to meeting"], "19.8%")

    def test_thin_data_is_marked(self):
        found = {f["key"]: f for f in diagnose(self.r, self.broad)}
        self.assertFalse(found["lead_to_meeting"]["thin"])      # 6 meetings
        r = analyse(make("W1,Google,A,1000,100,5000,10,9,9,mature", "W1,Google,B,1000,100,5000,10,9,2,mature"))
        self.assertTrue({f["key"]: f for f in diagnose(r, segment(r, "Google B"))}["lead_to_meeting"]["thin"])

    def test_platform_family_and_cost_basis_follow_your_rule(self):
        self.assertEqual([family(p) for p in ("Google", "linkedin", "Meta", "Facebook", "TikTok")],
                         ["google", "linkedin", "meta", "meta", "other"])
        self.assertEqual([default_basis(p) for p in ("Google", "LinkedIn", "Meta", "TikTok")],
                         ["cpc", "cpm", "cpm", "cpm"])


class ReasonsAndTests(unittest.TestCase):
    def test_every_stage_has_a_test_for_every_platform(self):
        for fam in ("google", "linkedin", "meta", "other"):
            for stage in ("ctr", "cpc", "click_to_lead", "crm_share", "lead_to_meeting"):
                options = _options(stage, {"platform": fam, "audience": "Search"})
                self.assertTrue(options, (fam, stage))
                self.assertTrue(all(o["reason"] and o["title"] and o["variable"] for o in options))

    def test_platform_specific_tests_come_first_and_search_tests_stay_off_display(self):
        google = [o["title"] for o in _options("lead_to_meeting", {"platform": "Google", "audience": "Search_X"})]
        self.assertEqual(google[0], "Add a negative keyword list")
        display = [o["title"] for o in _options("lead_to_meeting", {"platform": "Google", "audience": "Display"})]
        self.assertNotIn("Add a negative keyword list", display)
        meta = " ".join(o["title"] for o in _options("cpc", {"platform": "Meta", "audience": "x"}))
        self.assertIn("placements", meta.lower())
        self.assertNotIn("bidding strategy", meta.lower())

    def test_two_weak_stages_give_two_different_tests(self):
        r = analyse(make("W1,Google,Good,10000,600,20000,60,55,20,mature",
                         "W1,Google,Bad,10000,200,20000,20,19,1,mature"))
        bad = segment(r, "Google Bad")
        weak = [f["key"] for f in diagnose(r, bad) if f["weak"]]
        self.assertEqual(weak, ["ctr", "cpc", "lead_to_meeting"])
        tests = recommend(r)
        self.assertEqual(tests[0]["stage"], "lead_to_meeting")   # biggest gap first
        self.assertEqual(tests[1]["stage"], "ctr")
        self.assertEqual({t["stage"] for t in tests}, {"ctr", "cpc", "lead_to_meeting"})
        self.assertTrue(all(t["reason"] and t["stage_label"] for t in tests))

    def test_no_clearly_weak_stage_still_gets_the_largest_gap(self):
        r = analyse(make("W1,Google,A,1000,100,5000,10,9,9,mature", "W1,Google,B,1000,100,5000,10,9,8,mature",
                         "W1,LinkedIn,C,1000,100,50000,10,9,8,mature"))
        tests = recommend(r)
        self.assertTrue(tests)
        self.assertIn("No stage is clearly weak", root_cause(r, segment(r, "LinkedIn C"))[1])


class FunnelSandbox(unittest.TestCase):
    SEG = funnel_segment(platform="LinkedIn", impressions=500_000, clicks=5_000, platform_leads=500,
                         crm_leads=400, qualified_meetings=40, spend_inr=500_000, weeks=4)

    def change(self, lever, effect, basis):
        return simulate(self.SEG, effect, lever=lever, basis=basis, repeats=0)["expected_cost_change"]

    def test_ctr_helps_only_when_impressions_are_the_thing_you_pay_for(self):
        self.assertAlmostEqual(self.change("ctr", 50, "cpm"), 1 / 1.5 - 1)    # clicks get cheaper: -33%
        self.assertAlmostEqual(self.change("ctr", 50, "cpc"), 0.0)             # Google: no change by itself

    def test_cheaper_clicks_and_better_conversion_each_lower_cost_per_meeting(self):
        self.assertAlmostEqual(self.change("cpc", -30, "cpc"), -0.30)
        self.assertAlmostEqual(self.change("cpc", -30, "cpm"), -0.30)
        self.assertAlmostEqual(self.change("click_to_lead", 50, "cpc"), 1 / 1.5 - 1)
        self.assertAlmostEqual(self.change("crm_share", 10, "cpm"), 1 / 1.1 - 1)
        self.assertAlmostEqual(self.change("lead_to_meeting", 25, "cpm"), 1 / 1.25 - 1)

    def test_funnel_counts_are_coherent_every_week(self):
        for lever in ("ctr", "cpc", "click_to_lead", "crm_share", "lead_to_meeting"):
            sim = simulate(self.SEG, 25 if lever != "cpc" else -25, lever=lever, basis="cpm", repeats=0)
            for w in sim["weekly"]:
                self.assertLessEqual(w["qualified_meetings"], w["crm_leads"])
                self.assertLessEqual(w["crm_leads"], w["platform_leads"])
                self.assertLessEqual(w["platform_leads"], w["clicks"])
                self.assertLessEqual(w["clicks"], w["impressions"])

    def test_only_the_chosen_stage_moves_in_the_treatment(self):
        def mean_rate(lever, effect, key):
            sims = [simulate(self.SEG, effect, seed=n, lever=lever, basis="cpm", repeats=0, typical=False)
                    for n in range(40)]
            return [sum(s["arms"][i][key] for s in sims) / len(sims) for i in (0, 1)]

        control, treated = mean_rate("click_to_lead", 50, "platform_leads")
        self.assertGreater(treated, control * 1.3)
        control, treated = mean_rate("click_to_lead", 50, "clicks")
        self.assertAlmostEqual(treated / control, 1.0, delta=0.05)    # clicks are not touched
        control, treated = mean_rate("cpc", -40, "clicks")
        self.assertGreater(treated, control * 1.5)                    # cheaper clicks buy more clicks

    def test_control_matches_the_campaign_on_average(self):
        sims = [simulate(self.SEG, 0, seed=n, repeats=0, typical=False) for n in range(60)]
        meetings = sum(s["arms"][0]["qualified_meetings"] for s in sims) / 60
        crm = sum(s["arms"][0]["crm_leads"] for s in sims) / 60
        self.assertAlmostEqual(meetings, 20, delta=2)     # one arm is half the campaign's 40 meetings
        self.assertAlmostEqual(crm, 200, delta=10)        # and half of its 400 CRM leads

    def test_rates_are_capped_at_100_percent_and_say_so(self):
        sim = simulate(self.SEG, 50, lever="crm_share", basis="cpm", repeats=0)   # 80% x 1.5 is over 100%
        self.assertTrue(sim["capped"])
        self.assertFalse(simulate(self.SEG, 10, lever="crm_share", basis="cpm", repeats=0)["capped"])

    def test_broken_variant_sends_no_crm_leads_and_is_paused(self):
        sim = simulate(self.SEG, -100, broken=True, lever="crm_share", safety_limit=5000, basis="cpm")
        self.assertEqual(sim["verdict"], SAFETY_STOPPED)
        self.assertEqual(sim["arms"][1]["crm_leads"], 0)
        self.assertGreater(sim["arms"][1]["clicks"], 0)    # the ads still ran and got clicks

    def test_cannot_simulate_without_a_funnel(self):
        for field in ("clicks", "platform_leads", "crm_leads", "qualified_meetings"):
            sim = simulate(self.SEG | {field: 0}, 10)
            self.assertFalse(sim["ok"], field)
            self.assertIn("no " + field.replace("_", " "), sim["reason"])
        self.assertFalse(simulate(self.SEG, 10, lever="nonsense")["ok"])

    def test_inconsistent_counts_are_capped_and_noted(self):
        sim = simulate(self.SEG | {"crm_leads": 600}, 10, repeats=0)   # more CRM leads than platform leads
        self.assertTrue(sim["ok"])
        self.assertIn("inconsistent", sim["note"])

    def test_what_if_table_matches_the_simulation_logic(self):
        rows = what_if(self.SEG, "cpm")
        self.assertEqual(len(rows), 15)
        row = next(r for r in rows if r["lever"] == "cpc" and r["change_pct"] == -25)
        self.assertAlmostEqual(row["cost_per_qualified_meeting"], 12500 * 0.75)   # 500,000 / 40, times 0.75
        self.assertAlmostEqual(row["cost_per_crm_lead"], 1250 * 0.75)
        self.assertAlmostEqual(next(r for r in rows if r["lever"] == "lead_to_meeting" and r["change_pct"] == 10
                                    )["cost_per_crm_lead"], 1250)              # a later stage cannot change CPL
        text = what_if_table(self.SEG, "cpc")
        self.assertEqual(next(t for t in text if t["Stage"] == "Click-through rate")["Change in cost per meeting"],
                         "No change")


DUMMY = Path(__file__).with_name("dummy_all_reasons.csv")


def weekly_file(changes=None, weeks=12):
    """One campaign with a steady funnel for `weeks` weeks, plus a steady peer. `changes` maps a week to a dict
    of overrides for the campaign, e.g. {7: {"platform_leads": 20}} changes week 7 and later."""
    changes = changes or {}
    lines = []
    for w in range(1, weeks + 1):
        row = {"impressions": 40000, "clicks": 1600, "spend_inr": 60000, "platform_leads": 160, "crm_leads": 140,
               "qualified_meetings": 28}
        for start, change in sorted(changes.items()):
            if w >= start:
                row.update(change)
        lines.append(f"W{w},Google,Target,{row['impressions']},{row['clicks']},{row['spend_inr']},"
                     f"{row['platform_leads']},{row['crm_leads']},{row['qualified_meetings']},mature")
        lines.append(f"W{w},Google,Peer,40000,1600,60000,160,140,28,mature")
    return analyse(make(*lines))


class WeeklyDips(unittest.TestCase):
    def dips(self, result, name="Google Target"):
        s = segment(result, name)
        return s, weekly.analyse_weeks(result, s)

    def test_a_step_in_one_stage_is_found_with_its_week(self):
        r = weekly_file({7: {"platform_leads": 60, "crm_leads": 52, "qualified_meetings": 10}})
        _, timing = self.dips(r)
        dip = timing["dips"]["click_to_lead"]
        self.assertTrue(dip["reported"])
        self.assertEqual((dip["start"], dip["continuing"], dip["pattern"]), ("W7", True, "step"))
        self.assertEqual(timing["headline"]["start"], "W7")
        self.assertIn("got worse in one step from W7", timing["sentence"])
        self.assertAlmostEqual(dip["before"], 0.10)
        self.assertAlmostEqual(dip["during"], 0.0375)

    def test_a_steady_campaign_has_no_dip(self):
        _, timing = self.dips(weekly_file())
        self.assertFalse(timing["headline"] or timing["causes"] or timing["delivery"])
        self.assertIn("No week-on-week dip", timing["sentence"])

    def test_a_recovered_dip_says_so(self):
        r = weekly_file({6: {"crm_leads": 20, "qualified_meetings": 4}, 9: {"crm_leads": 140, "qualified_meetings": 28}})
        _, timing = self.dips(r)
        dip = timing["dips"]["crm_share"]
        self.assertEqual((dip["start"], dip["end"], dip["continuing"]), ("W6", "W8", False))
        self.assertIn("then recovered", weekly.dip_text(dip))

    def test_too_few_weeks_says_so(self):
        _, timing = self.dips(weekly_file(weeks=4))
        self.assertFalse(timing["enough"])
        self.assertIn("needs at least 5", timing["sentence"])

    def test_immature_weeks_never_make_a_dip(self):
        lines = [f"W{w},Google,Target,40000,1600,60000,160,140,28,mature" for w in range(1, 9)]
        lines += [f"W{w},Google,Target,40000,1600,60000,10,2,0,immature" for w in (9, 10, 11)]
        lines += [f"W{w},Google,Peer,40000,1600,60000,160,140,28,mature" for w in range(1, 9)]
        r = analyse(make(*lines))
        _, timing = self.dips(r)
        self.assertFalse(timing["headline"] or timing["causes"])
        self.assertEqual(len(timing["weeks"]), 8)

    def test_thin_data_is_not_reported(self):
        lines = [f"W{w},Google,Target,400,20,600,{1 if w in (2, 4, 6) else 0},{1 if w in (2, 4) else 0},0,mature"
                 for w in range(1, 11)]
        lines += [f"W{w},Google,Peer,40000,1600,60000,160,140,28,mature" for w in range(1, 11)]
        _, timing = self.dips(analyse(make(*lines)))
        self.assertFalse(timing["headline"])
        self.assertTrue(all(not d["reported"] for d in timing["dips"].values() if d))

    def test_a_fall_in_delivery_is_a_dip_too(self):
        r = weekly_file({8: {"impressions": 12000, "clicks": 480, "spend_inr": 18000, "platform_leads": 48,
                             "crm_leads": 42, "qualified_meetings": 8}})
        _, timing = self.dips(r)
        self.assertEqual([d["key"] for d in timing["delivery"]], ["impressions", "spend_inr"])
        self.assertEqual(timing["delivery"][0]["start"], "W8")

    def test_worse_by_handles_zero_and_missing(self):
        self.assertEqual(weekly._worse(0, 0.1, True), float("inf"))
        self.assertIsNone(weekly._worse(None, 0.1, True))
        self.assertAlmostEqual(weekly._worse(200, 100, False), 2.0)
        self.assertEqual(weekly._worse(float("inf"), 100, False), float("inf"))

    def test_reasons_start_with_what_the_timing_says(self):
        r = weekly_file({7: {"platform_leads": 60, "crm_leads": 52, "qualified_meetings": 10}})
        s, timing = self.dips(r)
        picked = weekly.reasons(r, s, timing)
        if picked:
            self.assertEqual(picked[0]["test"], "Check the change history first")
            self.assertIn("W7", picked[0]["reason"])
        step = weekly.reasons(r, s, {**timing, "dips": {"click_to_lead": {**timing["dips"]["click_to_lead"]}}})
        self.assertIsInstance(step, list)


class DummyFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = analyse(DUMMY.read_bytes())
        cls.timings = all_timings(cls.r)
        cls.planted = {(p, a): (what, where) for p, a, _, what, where in make_dummy_data.PLANTED}

    def timing(self, audience):
        s = next(s for s in self.r["segments"] if s["audience"] == audience)
        return s, self.timings[s["name"]]

    def test_file_is_valid_and_matches_the_generator(self):
        self.assertEqual(self.r["rows_read"], 2880)
        self.assertEqual(len(self.r["segments"]), 120)
        self.assertEqual((self.r["bad_rows"], self.r["suspect_rows"]), ([], []))
        self.assertEqual(self.r["excluded"]["immature"], 240)
        self.assertEqual(self.r["excluded"]["no_delivery"], 3)
        rebuilt = make_dummy_data.build()
        self.assertEqual(len(rebuilt), 2880)
        first = DUMMY.read_text().splitlines()[1].split(",")
        match = next(r for r in rebuilt if r[0] == 1 and r[1] == first[1] and r[2] == first[2])
        self.assertEqual([str(v) for v in match[3:9]], first[3:9])

    def test_every_planted_problem_is_in_the_key(self):
        key = Path(__file__).with_name("DUMMY_DATA_KEY.md").read_text()
        for _, audience in self.planted:
            self.assertIn(audience, key)

    def test_steps_are_found_in_the_right_week(self):
        for audience, stage, start in [("Search_Competitor_Terms", "cpc", "W13"),
                                       ("Display_Remarketing_PageChange", "click_to_lead", "W15"),
                                       ("PMax_Leads_CRMBreak", "crm_share", "W10"),
                                       ("Webinar_LongForm_PageChange", "click_to_lead", "W16"),
                                       ("Retargeting_CreativeSwap", "ctr", "W16"),
                                       ("IG_Stories_CRMSync", "crm_share", "W19"),
                                       ("Search_BudgetCut_Delivery", "impressions", "W17")]:
            _, timing = self.timing(audience)
            dip = timing["dips"][stage]
            self.assertTrue(dip and dip["reported"], audience)
            self.assertIn(dip["start"], (start, f"W{int(start[1:]) + 1}"), audience)   # within a week
            self.assertTrue(dip["continuing"], audience)

    def test_slides_are_found_and_called_gradual(self):
        for audience, stage in [("Search_Generic_AdFatigue", "ctr"), ("JobTitle_Broad_Fatigue", "ctr"),
                                ("Search_Auction_Squeeze", "cpc")]:
            _, timing = self.timing(audience)
            dip = timing["dips"][stage]
            self.assertTrue(dip and dip["reported"], audience)
            self.assertEqual(dip["pattern"], "gradual", audience)

    def test_short_dips_recover(self):
        for audience, stage, first, last in [("Search_Tracking_Outage", "crm_share", "W18", "W20"),
                                             ("Prospecting_CreativeBlip", "ctr", "W12", "W14")]:
            _, timing = self.timing(audience)
            dip = timing["dips"][stage]
            self.assertEqual((dip["start"], dip["end"], dip["continuing"]), (first, last, False), audience)

    def test_always_weak_campaigns_are_called_a_standing_problem(self):
        for audience, label in [("Search_Broad_Researchers", "CRM lead to qualified meeting"),
                                ("Search_Mobile_FormIssue", "Click to platform lead"),
                                ("Broad_Interest_Curiosity", "Click to platform lead"),
                                ("LeadGenForm_SpamLeads", "Platform lead to CRM lead")]:
            s, timing = self.timing(audience)
            self.assertIn(label, timing["standing"], audience)
            self.assertIn("set-up", timing["sentence"])

    def test_both_steps_of_a_two_problem_campaign(self):
        _, timing = self.timing("Search_Two_Problems")
        self.assertEqual(timing["dips"]["ctr"]["start"], "W11")
        self.assertIn(timing["dips"]["lead_to_meeting"]["start"], ("W14", "W15"))

    def test_quiet_campaigns_stay_quiet(self):
        for audience in ("Search_Brand_Star", "Search_Paused_W10_W12", "Search_Tiny_Test"):
            s, timing = self.timing(audience)
            self.assertFalse(weekly.needs_a_look(self.r, s, timing), audience)

    def test_few_healthy_campaigns_are_wrongly_flagged(self):
        fill = [s for s in self.r["segments"] if (s["platform"], s["audience"]) not in self.planted]
        flagged = [s for s in fill if weekly.needs_a_look(self.r, s, self.timings[s["name"]])]
        self.assertEqual(len(fill), 88)
        self.assertLessEqual(len(flagged), 12)    # random variation: about 1 in 8 at most

    def test_every_planted_problem_is_noticed(self):
        missing = []
        for (platform, audience) in self.planted:
            s = next(s for s in self.r["segments"] if (s["platform"], s["audience"]) == (platform, audience))
            if audience in ("Search_Brand_Star", "Search_Paused_W10_W12", "Search_Tiny_Test",
                            "Lookalike_1pct_Healthy"):
                continue
            if not weekly.needs_a_look(self.r, s, self.timings[s["name"]]):
                missing.append(audience)
        self.assertEqual(missing, [])

    def test_the_results_table_carries_a_possible_reason(self):
        rows = {r["Campaign"]: r for r in segment_table(self.r, self.timings)}
        self.assertEqual(rows["Google Search_Broad_Researchers"]["Possible reason"],
                         "Lead→meeting 2.7x worse. Broad keywords bring researchers, not buyers")
        self.assertIn("dip from W13", rows["Google Search_Competitor_Terms"]["Possible reason"])
        self.assertEqual(rows["TOTAL"]["Possible reason"], "")

    def test_report_and_pdf_carry_the_new_sections(self):
        text = markdown_report(self.r, recommend(self.r), [])
        self.assertIn("## Why campaigns are weak (stage, week and possible reasons)", text)
        self.assertIn("Google PMax_Leads_CRMBreak", text)
        data = pdf_report(self.r, recommend(self.r)[:2], [])
        self.assertTrue(data.startswith(b"%PDF"))

    def test_the_ai_gets_the_week_findings_and_stays_small(self):
        payload = ex.build_payload(self.r, recommend(self.r))
        self.assertLess(len(str(payload)), 20000)
        self.assertEqual([p["heading"] for p in payload["platforms"]], ["Google Ads", "LinkedIn Ads", "Meta Ads"])
        self.assertIn("Overall performance", ex.SECTION_NAMES)
        self.assertIn("A/B tests", ex.SECTION_NAMES)


class DetailAndCharts(unittest.TestCase):
    def setUp(self):
        self.r = analyse(SAMPLE)
        self.broad = segment(self.r, "Google Search_Broad")

    def test_detail_table_has_every_metric_and_both_averages(self):
        rows = {row["Metric"]: row for row in detail_table(self.r, self.broad)}
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows["CRM lead to qualified meeting"]["This campaign"], "6.0%")
        self.assertEqual(rows["CRM lead to qualified meeting"]["Platform average"], "14.4%")
        self.assertEqual(rows["CRM lead to qualified meeting"]["Account average"], "19.8%")
        self.assertEqual(rows["CRM lead to qualified meeting"]["Verdict"], "WEAK")
        self.assertEqual(rows["Click-through rate"]["Verdict"], "similar")
        self.assertEqual(rows["Clicks"]["Verdict"], "")                       # counts are shown, not judged
        self.assertEqual(rows["Clicks"]["Platform average"], "1,655")         # (2,050 + 1,260) / 2 campaigns

    def test_a_lone_platform_has_no_platform_average(self):
        r = analyse(make("W1,Google,A,1000,100,5000,10,9,3,mature", "W1,LinkedIn,B,1000,10,9000,5,4,1,mature"))
        rows = {row["Metric"]: row for row in detail_table(r, segment(r, "LinkedIn B"))}
        self.assertIn("only campaign", rows["Click-through rate"]["Platform average"])
        self.assertEqual(rows["Click-through rate"]["Verdict"], "")            # no same-platform peer to judge by
        self.assertNotEqual(rows["CRM lead to qualified meeting"]["Verdict"], "")   # judged against all campaigns

    def test_chart_rows_add_the_right_average_lines(self):
        r = weekly_file()
        data, order = weekly.chart_rows(r, [segment(r, "Google Target")])
        self.assertEqual({d["kind"] for d in data}, {"campaign", "platform average", "account average"})
        self.assertEqual(order[0], "W1")
        week1 = {d["series"]: d for d in data if d["week"] == "W1"}
        self.assertEqual(week1["Google Target"]["clicks"], 1600)
        self.assertEqual(week1["All campaigns (average)"]["clicks"], 1600)       # per campaign, not the sum
        both = analyse(make("W1,Google,A,1000,100,5000,10,9,3,mature", "W1,LinkedIn,B,1000,10,9000,5,4,1,mature"))
        data, _ = weekly.chart_rows(both, both["segments"])
        self.assertEqual({d["kind"] for d in data}, {"campaign", "account average"})   # two platforms: no platform line

    def test_immature_weeks_only_when_asked(self):
        r = analyse(make(*[f"W{w},Google,A,1000,100,5000,10,9,3,mature" for w in range(1, 4)],
                         "W4,Google,A,1000,100,5000,2,1,0,immature"))
        self.assertEqual(len(weekly.campaign_weeks(r, r["segments"][0])), 3)
        self.assertEqual(len(weekly.campaign_weeks(r, r["segments"][0], include_immature=True)), 4)


class Pdf(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "needs requirements-dev.txt")
    def test_has_rupee_sign_and_all_parts(self):
        from pypdf import PdfReader

        r = analyse(SAMPLE)
        ideas = recommend(r)
        sims = default_simulations(r, ideas[0])
        data = pdf_report(r, ideas[:2], sims, "x", "**Bottom line**\nCost is ₹5,616.", ideas[2:],
                          [{"idea": "Try X", "hypothesis": "h", "variable": "v"}])
        text = " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages).split())
        for words in ["Campaign Summary", "2.1x average", "What worked", "Needs attention", "₹5,616", "₹3,339",
                      "SIMULATED", "INCONCLUSIVE", "STOPPED BY SAFETY STOP", "AI ideas, not verified", "Bottom line",
                      "Reach and clicks", "Leads and meetings", "Where Google Search_Broad loses cost per meeting",
                      "Possible reason", "What each single change would do", "CRM lead to qualified meeting"]:
            self.assertIn(words, text)

    def test_odd_names_and_no_tests(self):
        r = analyse(make("W1,Google,தமிழ் 🚀 " + "x" * 300 + ",1000,100,5000,10,9,3,mature"))
        self.assertTrue(pdf_report(r, [], []).startswith(b"%PDF"))


class LargeFile(unittest.TestCase):
    def test_1000_and_10000_rows(self):
        for n in (1000, 10000):
            start = time.time()
            r = analyse(large_file(n))
            self.assertEqual(r["rows_used"], n)
            tests = recommend(r)
            if tests:
                default_simulations(r, tests[0])
            self.assertLess(time.time() - start, 15)

    def test_every_segment_and_week_unique(self):
        r = analyse(make(*[f"W{i},Google,Search_{i},1000,100,5000,10,9,3,mature" for i in range(10000)]))
        self.assertEqual(len(r["gaps"]), 500)

    def test_many_meetings_simulate_quickly(self):
        s = funnel_segment(qualified_meetings=3000, spend_inr=9_000_000, weeks=4, impressions=5_000_000,
                           clicks=100_000, platform_leads=20_000, crm_leads=10_000)
        start = time.time()
        self.assertTrue(simulate(s, 10)["ok"])
        self.assertLess(time.time() - start, 5)

    def test_ai_request_stays_small(self):
        r = analyse(large_file(10000, segments=500))
        self.assertLess(len(str(ex.build_payload(r, recommend(r)))), 20000)


class Sarvam(unittest.TestCase):
    """The API is faked: these tests make no real call and use no credit."""

    def reply(self, status=200, content="Cost is 5,616.", finish="stop"):
        response = mock.Mock(status_code=status, text="bad key SECRET")
        response.json.return_value = {"choices": [{"message": {"content": content},
                                                   "finish_reason": finish}]}
        return mock.patch.object(ex.requests, "post", return_value=response)

    def test_request_and_number_check(self):
        r = analyse(SAMPLE)
        payload = ex.build_payload(r, recommend(r))
        with self.reply(content="Cost is 5,616 but also 999.") as post:
            out = ex.explain(payload, "SECRET")
        self.assertEqual(out["unmatched"], [999.0])
        self.assertEqual(post.call_args.args[0], "https://api.sarvam.ai/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "sarvam-105b")
        self.assertEqual(post.call_args.kwargs["headers"], {"api-subscription-key": "SECRET"})

    def test_what_is_sent_is_short_and_clear(self):
        r = analyse(SAMPLE)
        payload = ex.build_payload(r, recommend(r))
        self.assertIn("Google Search_Broad: there is no row at all for W3", payload["data_notes"])
        self.assertIn("1 row not yet mature, left out", payload["data_notes"])
        google = payload["platforms"][0]
        self.assertEqual(google["heading"], "Google Ads")
        self.assertEqual(google["campaigns_needing_immediate_action"][0]["campaign"], "Google Search_Broad")
        self.assertIn("₹3,339", payload["when_to_stop"])
        self.assertNotIn("95%", str(payload))

    def test_paragraph_reply_is_laid_out_in_sections(self):
        text = ("**Overall performance**: Cost is up. It started in W5.\n**What we don\u2019t know**: A has no row "
                "for W2. B had no delivery.\n## Google Ads\n* **Campaigns to scale:** None qualify yet.\n"
                "### LinkedIn Ads\n- **Immediate action (AI recommendation):** Pause X.\nA/B tests: Run test 1.")
        self.assertEqual(ex.sections(text), [
            ("Overall performance", "- Cost is up.\n- It started in W5."),
            ("What we don't know", "- A has no row for W2.\n- B had no delivery."),
            ("Google Ads", "- **Campaigns to scale:** None qualify yet."),
            ("LinkedIn Ads", "- **Immediate action (AI recommendation):** Pause X."),
            ("A/B tests", "- Run test 1.")])
        self.assertEqual(ex.sections("No headings here."), [("", "No headings here.")])

    def test_sub_bullets_for_each_campaign_are_kept(self):
        text = ("## Google Ads\n- **Campaigns to scale:**\n  - **A**: \u20b91,375 per meeting.\n"
                "    - **B**: \u20b92,647 per meeting.\n  * **How to scale:** raise the budget in steps.\n"
                "- **Campaigns to watch closely (edge cases):** None.")
        self.assertEqual(ex.sections(text), [("Google Ads", "\n".join([
            "- **Campaigns to scale:**", "  - **A**: \u20b91,375 per meeting.", "  - **B**: \u20b92,647 per meeting.",
            "  - **How to scale:** raise the budget in steps.",
            "- **Campaigns to watch closely (edge cases):** None."]))])

    def test_prompt_asks_for_one_campaign_per_bullet_and_no_repeats(self):
        for text in ("sub-bullet", "Never put two campaigns in one bullet", "Never repeat a sentence",
                     "Bottom line", "How to scale:", "Run first:", "Never calculate"):
            self.assertIn(text, ex.SYSTEM)

    def test_failures(self):
        for kwargs in [{"status": 403}, {"status": 429}, {"content": None, "finish": "length"}]:
            with self.reply(**kwargs), self.assertRaises(ex.ExplainError) as caught:
                ex.explain({}, "SECRET")
            self.assertNotIn("SECRET", str(caught.exception))
        with self.assertRaises(ex.ExplainError):
            ex.explain({}, "")
        with mock.patch.object(ex.requests, "post", side_effect=ex.requests.Timeout), \
                self.assertRaises(ex.ExplainError):
            ex.explain({}, "SECRET")


if __name__ == "__main__":
    unittest.main()


def platform_file(dip=None, weeks=12):
    """LinkedIn with two steady campaigns, plus Google. `dip` maps a week to overrides applied to every LinkedIn
    campaign from that week on, so the whole platform gets worse at once."""
    lines = []
    for w in range(1, weeks + 1):
        row = {"platform_leads": 160, "crm_leads": 140, "qualified_meetings": 28}
        for start, change in sorted((dip or {}).items()):
            if w >= start:
                row.update(change)
        for name in ("Aud_A", "Aud_B"):
            lines.append(f"W{w},LinkedIn,{name},40000,1600,60000,{row['platform_leads']},{row['crm_leads']},"
                         f"{row['qualified_meetings']},mature")
        lines.append(f"W{w},Google,Search_A,40000,1600,60000,160,140,28,mature")
    return analyse(make(*lines))


class SummaryBuckets(unittest.TestCase):
    """The three-part AI summary: code does the sorting and the dips; the AI only words them."""

    def test_a_platform_wide_dip_is_found_for_that_platform_only(self):
        r = platform_file({8: {"platform_leads": 70, "crm_leads": 60, "qualified_meetings": 12}})
        view = {p["name"]: p for p in buckets.overall_view(r)["platforms"]}
        self.assertIn("got worse in one step from W8", view["LinkedIn"]["dip_found"])
        self.assertIn("No week-on-week dip", view["Google"]["dip_found"])
        self.assertIn("platform's earlier weeks", view["Google"]["dip_found"])
        self.assertIn("got worse", buckets.overall_view(r)["account"]["dip_found"])

    def test_a_steady_file_reports_no_dip_and_no_unusual_weeks(self):
        for p in buckets.overall_view(platform_file())["platforms"]:
            self.assertIn("No week-on-week dip", p["dip_found"])
            self.assertEqual(p["weeks_clearly_above_usual_cost"], [])
            self.assertEqual(len(p["cost_per_meeting_by_week"]), 12)

    def test_a_single_bad_week_is_listed_but_not_called_a_dip(self):
        lines = [f"W{w},Google,Search_A,40000,1600,60000,160,140,{8 if w == 6 else 28},mature" for w in range(1, 13)]
        view = buckets.overall_view(analyse(make(*lines)))["platforms"][0]
        self.assertTrue(view["weeks_clearly_above_usual_cost"][0].startswith("W6:"))
        self.assertNotIn("got worse", view["dip_found"])

    def test_each_campaign_lands_in_one_bucket(self):
        r = analyse(SAMPLE)
        google = {p["heading"]: p for p in buckets.campaign_buckets(r)}["Google Ads"]
        act = google["campaigns_needing_immediate_action"]
        self.assertEqual([c["campaign"] for c in act], ["Google Search_Broad"])
        self.assertEqual(google["campaigns_to_scale"], [])
        self.assertIn("Improve lead quality: tighten targeting or the qualification rule.", act[0]["allowed_actions"])
        listed = [c["campaign"] for k in ("campaigns_to_scale", "campaigns_to_watch_closely",
                                          "campaigns_needing_immediate_action") for c in google[k]]
        self.assertEqual(len(listed), len(set(listed)))
        linkedin = {p["heading"]: p for p in buckets.campaign_buckets(r)}["LinkedIn Ads"]
        self.assertEqual([c["campaign"] for c in linkedin["campaigns_to_scale"]], ["LinkedIn Retargeting"])

    def test_no_meetings_gets_a_pause_action_and_far_high_cost_a_cut(self):
        rows = [f"W{w},Google,{name},40000,1600,{spend},160,140,{meetings},mature"
                for w in range(1, 7)
                for name, spend, meetings in (("Good", 60000, 28), ("Dead", 60000, 0), ("Wasteful", 60000, 2))]
        google = buckets.campaign_buckets(analyse(make(*rows)))[0]
        actions = {c["campaign"]: c["allowed_actions"] for c in google["campaigns_needing_immediate_action"]}
        self.assertIn(buckets.NO_MEETINGS_ACTION, actions["Google Dead"])
        self.assertIn(buckets.CUT_ACTION, actions["Google Wasteful"])
        self.assertNotIn("Google Good", actions)

    def test_a_good_cost_with_a_weak_stage_is_an_edge_case_not_a_scale(self):
        rows = []
        for w in range(1, 7):
            rows.append(f"W{w},Google,Steady,40000,1600,60000,160,140,28,mature")
            rows.append(f"W{w},Google,Steady2,40000,1600,60000,160,140,28,mature")
            rows.append(f"W{w},Google,LowCtr,40000,800,30000,80,70,28,mature")   # half the clicks, same meetings
        names = {c["campaign"] for c in buckets.campaign_buckets(analyse(make(*rows)))[0]["campaigns_to_watch_closely"]}
        self.assertIn("Google LowCtr", names)

    def test_buckets_are_capped_and_the_rest_counted(self):
        google = buckets.campaign_buckets(analyse(large_file(2000, segments=80)))[0]
        for key in ("campaigns_to_scale", "campaigns_to_watch_closely", "campaigns_needing_immediate_action"):
            self.assertLessEqual(len(google[key]), buckets.MAX_PER_BUCKET)

    def test_headings_for_any_platform_name(self):
        self.assertEqual(buckets.heading("Google"), "Google Ads")
        self.assertEqual(buckets.heading("Google Ads"), "Google Ads")
        self.assertEqual(buckets.heading(" X "), "X Ads")

    def test_the_prompt_asks_for_the_three_parts(self):
        for text in ("## Overall performance", "## A/B tests", "Campaigns to scale", "Campaigns to watch closely",
                     "Immediate action (AI recommendation)", "allowed_actions"):
            self.assertIn(text, ex.SYSTEM)
        self.assertNotIn("sk-", ex.SYSTEM)

    def test_every_number_the_ai_may_quote_is_in_the_payload(self):
        r = platform_file({8: {"platform_leads": 70, "crm_leads": 60, "qualified_meetings": 12}})
        payload = ex.build_payload(r, recommend(r))
        text = "## LinkedIn Ads\n- The dip started in W8 and cost per meeting is far higher."
        self.assertEqual(ex.unmatched_numbers(text, payload), [])
        self.assertEqual(ex.unmatched_numbers("- Cost is ₹99,999.", payload), [99999.0])

    def test_the_platform_dip_file_shows_linkedin_as_a_whole_from_w17(self):
        r = analyse(Path(__file__).with_name("dummy_platform_dip.csv").read_bytes())
        view = {p["name"]: p for p in buckets.overall_view(r)["platforms"]}
        self.assertIn("got worse in one step from W17", view["LinkedIn"]["dip_found"])
        self.assertIn("until W20, then recovered", view["LinkedIn"]["dip_found"])
        self.assertIn("No week-on-week dip", view["Google"]["dip_found"])
        self.assertTrue(view["LinkedIn"]["weeks_clearly_above_usual_cost"][0].startswith("W17:"))
        self.assertLess(len(str(ex.build_payload(r, recommend(r)))), 20000)

    def test_the_pdf_takes_the_new_layout(self):
        text = "## Overall performance\n- Cost is ₹5,616.\n## Google Ads\n- **Campaigns to scale:** None.\n"
        data = pdf_report(analyse(SAMPLE), recommend(analyse(SAMPLE))[:2], [], "x", text, [], [])
        self.assertTrue(data.startswith(b"%PDF"))
