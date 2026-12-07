"""Web page tests, mainly that the paid AI call is protected. No real calls are made."""
import os
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

import explain

APP = str(Path(__file__).with_name("app.py"))
PASSWORD = "test-password-123"  # pragma: allowlist secret
SETTINGS = ["SARVAM_API_KEY", "APP_PASSWORD", "ALLOW_NO_PASSWORD"]


class Page(unittest.TestCase):
    def start(self, **env):
        clean = {k: v for k, v in os.environ.items() if k not in SETTINGS}
        patcher = mock.patch.dict(os.environ, {**clean, **env}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        page = AppTest.from_file(APP, default_timeout=30).run()
        page.toggle[0].set_value(True).run()
        self.assertEqual(len(page.exception), 0)
        return page

    def button(self, page):
        return [b for b in page.button if b.label == "Explain these results"]

    def test_no_key(self):
        self.assertEqual(self.button(self.start()), [])

    def test_key_without_password_is_off(self):
        self.assertEqual(self.button(self.start(SARVAM_API_KEY="fake")), [])  # pragma: allowlist secret

    def test_short_password_is_off(self):
        self.assertEqual(self.button(self.start(SARVAM_API_KEY="fake", APP_PASSWORD="abc")), [])  # pragma: allowlist secret

    def test_wrong_password_never_calls_api(self):
        with mock.patch.object(explain.requests, "post") as post:
            page = self.start(SARVAM_API_KEY="fake", APP_PASSWORD=PASSWORD)
            for _ in range(6):
                page.text_input[0].set_value("wrong")
                self.button(page)[0].click().run()
            self.assertIn("Too many", page.error[-1].value)
            post.assert_not_called()

    def test_right_password_calls_api_and_hides_key(self):
        reply = mock.Mock(status_code=200)
        reply.json.return_value = {"choices": [{"message": {"content": "Total is 5,616.\n===AI_IDEAS===\n"
                                                          '[{"idea": "Try X", "hypothesis": "h", "variable": "v"}]'},
                                               "finish_reason": "stop"}]}
        with mock.patch.object(explain.requests, "post", return_value=reply) as post:
            page = self.start(SARVAM_API_KEY="fake-key-zzz", APP_PASSWORD=PASSWORD)
            page.text_input[0].set_value(PASSWORD)
            self.button(page)[0].click().run()
            post.assert_called_once()
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            self.assertNotIn("fake-key-zzz", str(post.call_args.kwargs["json"]))
            self.assertTrue(any("Total is 5,616." in m.value for m in page.markdown))
            self.assertTrue(any(h.value == "AI ideas, not verified" for h in page.subheader))
            self.assertEqual(len(page.exception), 0)

    def test_the_three_part_reply_gets_a_box_for_each_part(self):
        content = ("## Overall performance\n- Cost per qualified meeting is ₹6,783 on Google.\n"
                   "## Google Ads\n- **Campaigns to scale:** None qualify yet.\n"
                   "- **Immediate action (AI recommendation):** Improve lead quality on Search_Broad.\n"
                   "## LinkedIn Ads\n- **Campaigns to scale:** LinkedIn Retargeting.\n"
                   "## A/B tests\n- AI recommendation: run test 1 first.\n"
                   "===AI_IDEAS===\n[]")
        reply = mock.Mock(status_code=200)
        reply.json.return_value = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
        with mock.patch.object(explain.requests, "post", return_value=reply):
            page = self.start(SARVAM_API_KEY="fake-key-zzz", APP_PASSWORD=PASSWORD)
            page.text_input[0].set_value(PASSWORD)
            self.button(page)[0].click().run()
        headings = [m.value for m in page.markdown if m.value.startswith("##### ")]
        for title in ("Overall performance", "Google Ads", "LinkedIn Ads", "A/B tests"):
            self.assertIn(f"##### {title}", headings)
        self.assertEqual(len(page.exception), 0)


class Sandbox(unittest.TestCase):
    """The A/B tab: any campaign, a Type of test dropdown with the suggested stage first. No AI is called."""

    def page(self):
        patcher = mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if k not in SETTINGS}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        page = AppTest.from_file(APP, default_timeout=60).run()
        page.toggle[0].set_value(True).run()
        self.assertEqual(len(page.exception), 0)
        return page

    def box(self, page, label):
        return next(b for b in page.selectbox if b.label.startswith(label))

    def titles(self, page):
        return [h.value for h in page.subheader]

    def test_suggested_campaign_and_stage_come_first(self):
        page = self.page()
        campaign = self.box(page, "Campaign")
        self.assertIn("(Suggested)", campaign.options[0])
        self.assertIn("Search_Broad", campaign.options[0])
        stage = self.box(page, "Type of test")
        self.assertEqual(len(stage.options), 5)
        self.assertIn("Suggested", stage.options[0])
        self.assertIn("CRM lead to qualified meeting", stage.options[0])
        self.assertNotIn("Suggested", " ".join(stage.options[1:]))
        self.assertTrue(any("Small assumed effect" in t for t in self.titles(page)))

    def test_the_test_label_no_longer_carries_the_campaign_name(self):
        page = self.page()
        self.assertFalse([b for b in page.selectbox if b.label == "Test to run"])
        line = next(m.value for m in page.markdown if "Change it in step 1" in m.value)
        self.assertIn("Search", line)    # the campaign is shown once, in its own line, not inside the test label

    def test_any_campaign_can_be_tested_and_each_stage_runs(self):
        page = self.page()
        for platform_index in range(len(self.box(page, "Platform").options)):
            self.box(page, "Platform").select_index(platform_index).run()
            for campaign_index in range(len(self.box(page, "Campaign").options)):
                self.box(page, "Campaign").select_index(campaign_index).run()
                self.assertEqual(len(page.exception), 0)
                for stage_index in range(5):
                    self.box(page, "Type of test").select_index(stage_index).run()
                    self.assertEqual(len(page.exception), 0, (platform_index, campaign_index, stage_index))
                    self.assertTrue(any("Small assumed effect" in t for t in self.titles(page)))

    def test_a_campaign_with_no_cost_problem_still_works(self):
        page = self.page()
        self.box(page, "Campaign").select_index(1).run()
        self.assertNotIn("(Suggested)", self.box(page, "Campaign").options[1])
        self.assertEqual(len(page.exception), 0)
        stage = self.box(page, "Type of test")
        self.assertIn("Suggested", stage.options[0])    # the largest gap is suggested even if nothing is weak
        self.assertTrue(any("Small assumed effect" in t for t in self.titles(page)))


if __name__ == "__main__":
    unittest.main()


class SandboxLength(Sandbox):
    """The test length is chosen in the sandbox step, and the stop rule above follows it."""

    def slider(self, page):
        return next(s for s in page.slider if s.label.startswith("Test length"))

    def test_the_length_slider_is_in_the_sandbox_and_changes_the_stop_rule(self):
        page = self.page()
        self.assertEqual(len([s for s in page.slider if s.label.startswith("Test length")]), 1)
        self.assertEqual(self.slider(page).value, 4)
        before = " ".join(m.value for m in page.markdown)
        self.slider(page).set_value(9).run()
        self.assertEqual(len(page.exception), 0)
        self.assertEqual(self.slider(page).value, 9)
        self.assertNotEqual(before, " ".join(m.value for m in page.markdown))

    def test_switching_campaign_keeps_the_length_inside_the_new_range(self):
        page = self.page()
        self.slider(page).set_value(self.slider(page).max).run()
        for index in range(len(self.box(page, "Campaign").options)):
            self.box(page, "Campaign").select_index(index).run()
            self.assertEqual(len(page.exception), 0)
            self.assertLessEqual(self.slider(page).value, self.slider(page).max)


class DeepDiveFilters(unittest.TestCase):
    """The Campaign deep dive filter bar, on the 24-week dummy file."""

    def page(self):
        patcher = mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if k not in SETTINGS}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        page = AppTest.from_file(APP, default_timeout=90)
        dummy = Path(__file__).with_name("dummy_all_reasons.csv").read_bytes()
        uploader = mock.patch("streamlit.file_uploader", return_value=mock.Mock(getvalue=lambda: dummy))
        uploader.start()
        self.addCleanup(uploader.stop)
        page.run()
        self.assertEqual(len(page.exception), 0)
        return page

    def test_filters_work_and_reset(self):
        page = self.page()
        self.assertEqual([b.label for b in page.button if b.label == "Reset filters"], ["Reset filters"])
        weeks = next(s for s in page.select_slider if s.label == "Week range")
        self.assertEqual(weeks.value, ("W1", "W22"))
        weeks.set_value(("W5", "W12")).run()
        self.assertEqual(len(page.exception), 0)
        next(b for b in page.button if b.label == "Reset filters").click().run()
        self.assertEqual(len(page.exception), 0)
        self.assertEqual(next(s for s in page.select_slider if s.label == "Week range").value, ("W1", "W22"))

    def test_one_campaign_choice_serves_the_deep_dive_and_the_ab_tests(self):
        page = self.page()
        self.assertFalse(page.multiselect)
        # one pair of boxes in each tab, both showing the one saved choice
        for label in ("Platform", "Campaign"):
            boxes = [b for b in page.selectbox if b.label == label]
            self.assertEqual(len(boxes), 2)
            self.assertEqual(boxes[0].value, boxes[1].value)
        platform = [b for b in page.selectbox if b.label == "Platform"][1]   # change it in the A/B tab
        platform.select("LinkedIn").run()
        self.assertEqual(len(page.exception), 0)
        platforms = [b for b in page.selectbox if b.label == "Platform"]
        self.assertEqual([p.value for p in platforms], ["LinkedIn", "LinkedIn"])
        campaign = [b for b in page.selectbox if b.label == "Campaign"][0]  # change it in the deep dive tab
        picked = campaign.options[2]
        campaign.select_index(2).run()
        self.assertEqual(len(page.exception), 0)
        self.assertEqual([b.value for b in page.selectbox if b.label == "Campaign"], [picked, picked])
        text = " ".join(m.value for m in page.markdown)
        self.assertIn(picked.replace("  (Suggested)", "").replace("_", "\\_"), text)

    def test_scorecards_show_the_whole_campaign_not_a_trimmed_set(self):
        from analysis import analyse
        page = self.page()
        result = analyse(Path(__file__).with_name("dummy_all_reasons.csv").read_bytes())
        platform = next(b for b in page.selectbox if b.label == "Platform").value
        campaign = next(b for b in page.selectbox if b.label == "Campaign").value.replace("  (Suggested)", "")
        segment = next(s for s in result["segments"] if s["platform"] == platform and s["audience"] == campaign)
        spend = [m.value for m in page.metric if m.label == "Spend"][-1]   # the deep dive card, after the Overview's
        self.assertEqual(spend, f"₹{segment['spend_inr']:,.0f}")

    def test_including_immature_weeks_extends_the_range(self):
        page = self.page()
        next(t for t in page.toggle if t.label == "Immature weeks").set_value(True).run()
        self.assertEqual(len(page.exception), 0)
        self.assertEqual(next(s for s in page.select_slider if s.label == "Week range").value, ("W1", "W24"))
