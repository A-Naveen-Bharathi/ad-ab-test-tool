# Ad analysis and A/B test tool

Upload ad results as a CSV. Python calculates cost per qualified meeting, flags gaps, ranks two
A/B tests and runs a **simulated** sandbox test. Sarvam (`sarvam-105b`) only explains the computed results.

## CSV columns
`week, platform, audience, impressions, clicks, spend_inr, platform_leads, crm_leads, qualified_meetings, maturity`

`maturity` is `mature`, `immature` or `no_delivery`. Only `mature` rows are used.

## Run on a Mac
Needs Python 3.11 or newer (3.12 recommended, from python.org). Run one line at a time.

```
cd ~/Downloads/ad-ab-test-tool
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m unittest
```

To use the AI explanation, run this line **by itself**, paste the key, press Enter (nothing is shown):
```
read -s SARVAM_API_KEY
```
Then:
```
export SARVAM_API_KEY
export ALLOW_NO_PASSWORD=1
streamlit run app.py --server.address localhost
```
`--server.address localhost` stops others on your network opening the page. Without a key, run only the last line.

Command line: `python cli.py sample_data.csv` (add `--explain` to call Sarvam).

## Host on Streamlit Community Cloud
1. Push this folder to GitHub.
2. At share.streamlit.io choose **Create app**, pick the repository, branch `main`, file `app.py`.
3. In **Advanced settings** choose Python 3.12 and paste into **Secrets** (your own values):
```
SARVAM_API_KEY = "paste-key-here"          # pragma: allowlist secret
APP_PASSWORD = "at-least-12-characters"    # pragma: allowlist secret
```
Never set `ALLOW_NO_PASSWORD` on a hosted app.

## Security
| Item | How it is handled |
|---|---|
| API key | Read from Streamlit secrets or an environment variable; never in code, page or report |
| Paid AI call | Off without a password of 12+ characters; 5 per session, 20 per day, 5 wrong tries per session |
| Redirects | Not followed, so the key is not forwarded to another address |
| Errors | Hosted visitors do not see tracebacks (`.streamlit/config.toml`) |
| Uploads | 10 MB limit; kept in server memory, cached for up to an hour; not written to disk by this code |
| Sent to Sarvam | A summary including segment names, only when Explain is clicked |

Session limits reset on page reload and the daily limit resets on app restart. The password is the main protection.

## Method
| Item | Rule |
|---|---|
| Cost per qualified meeting | Total spend / total qualified meetings, mature rows only |
| High cost flag | Above 1.5x the overall average (all campaigns in the file, mature rows) |
| CRM gap flag | CRM leads below 80% of platform leads |
| Low volume | Fewer than 5 qualified meetings |
| Campaign ranking | Spend above what the meetings would cost at the total rate |
| Funnel stages | Cost per qualified meeting = cost per click / (click to platform lead x platform lead to CRM lead x CRM lead to meeting). CTR is shown beside it. Overview gives two sets of inference: reach and clicks (impressions, clicks, CTR, CPC), and leads and meetings (platform to CRM lead gap, CRM lead to meeting %, cost per CRM lead, cost per meeting) |
| Weak stage | A stage is weak when it is at least 1.25x worse than the same platform's campaigns (this one included; all campaigns if the platform has only one). CTR and CPC are compared only with the same platform. A finding with fewer than 5 events is marked thin |
| Possible reasons | Each weak stage gets reasons from the library (and a timing reason when a dip was found). The Campaign results table has a short reason column; a block under it per campaign shows every metric from impressions to meetings against the platform average and the account average |
| Week-by-week dip | A run of at least 2 mature weeks where a metric is 1.25x or more worse than the same campaign's earlier weeks (at least 3 earlier weeks). Rates and cost per meeting must also be unlikely to be chance (about 3.5 standard errors, strict because many start and end weeks are tried) and rest on at least 5 events. Cost per click and weekly impressions or spend have no chance test: 3 weeks in a row. Step or gradual is a guess from the numbers. Only mature weeks are used |
| Standing problem | A weak stage with no dip is reported as weak all along, pointing to set-up rather than a recent change |
| Idea ranking | Test 1 = first test for the weakest stage; Test 2 = first test for the next weakest stage (or the second reason for the same stage if only one is weak). The rest are listed |
| Test ideas | A library of about 45 reasons, each with its own test, for every stage on Google, LinkedIn, Meta and other platforms. Search-keyword tests show only for Search audiences. Meta entries are ideas only: there is no Meta data in the sample, so they are untested |
| Stop rule | Fixed weeks or spend per arm, 50/50, look once; winner only if the 95% interval excludes no difference. States the meetings needed in the control arm to detect a doubling (80% power) and what to do if INCONCLUSIVE: extend or archive |
| Safety stop | Pause the new version after spending 3x the higher of the campaign and overall cost per CRM lead with no lead |
| Simulation | Weekly funnel per arm: impressions, clicks, platform leads, CRM leads, meetings, each a random draw from the campaign's own rates. The test changes ONE stage (CTR, cost per click, click to lead, platform to CRM lead, or CRM lead to meeting) by an assumed percentage. Each arm shows its status (winner, loser, inconclusive, paused), why it stopped, relative lift with a 95% interval, and a next step |
| Charging basis | LinkedIn and Meta: price per impression is fixed, so a CTR gain lowers cost per click by the same ratio. Google: price per click, so a CTR gain alone does not change cost per meeting. You can switch the basis on the page. Unknown platforms default to per impression |
| What-if table | Exact (no luck) effect of +10%, +25%, +50% (or the cheaper-click equivalents) on each stage, on cost per CRM lead and cost per qualified meeting |
| One-variable check | AI ideas whose variable joins two changes ("and", "plus", commas, "+") are flagged, not removed. A wording check only |
| Scenarios | A small and a large change to the weak stage (defaults by stage, editable), plus a broken variant with no CRM leads to show the safety stop (it is also checked in the other two); seed 42 (sample: 8 vs 5 meetings, inconclusive; 6 vs 18, treatment wins); by default the single run is limited to typical outcomes (middle half); share of 500 repeat runs, using all outcomes, is shown |

The flag thresholds and effect sizes are choices made for this tool, not figures from the data.

## Code layout
| File | Job |
|---|---|
| `analysis.py` | Load, check, calculate, flag |
| `funnel.py` | Stage rates, weak-stage diagnosis, the two sets of inference |
| `weekly.py` | Week-by-week dips, possible reasons, chart series |
| `make_dummy_data.py` | Builds `dummy_all_reasons.csv`, `dummy_platform_dip.csv` and `DUMMY_DATA_KEY.md` |
| `recommend.py` | Library of reasons and tests, ranking |
| `simulate.py` | Sandbox test and decision rule |
| `buckets.py` | Sorts campaigns into scale / watch / act, finds platform-wide dips, lists allowed actions |
| `explain.py` | Sarvam prompt and call, AI ideas and number check |
| `report.py`, `pdf_report.py` | Tables, text report and PDF report |
| `fonts/` | DejaVu fonts (with licence) for the rupee sign in the PDF |
| `app.py`, `cli.py` | Web page and command line |
| `test_tool.py`, `test_app.py` | Tests (also run by GitHub Actions) |

## The AI summary
Code does the sorting and the maths (`buckets.py`); Sarvam only words it. The summary has three parts:
1. **Overall performance**: the account and each platform, week by week. Code runs the same dip check on each platform and on the whole account, and also lists single weeks that cost clearly more than usual (a single week can be chance).
2. **One box per platform** (any platform in the file): *campaigns to scale*, *campaigns to watch closely (edge cases)* and *immediate action (AI recommendation)*.
   - Act: cost per meeting above 1.5x the overall average, spend with no meetings, or a cost-per-meeting dip that has not recovered.
   - Scale: a good cost (at most 0.8x the platform's), at least 5 meetings, no weak stage and no dip.
   - Watch: anything else with a signal (a weak stage, a dip, a good cost with a slipping stage, few meetings, a CRM gap).
   - For each act campaign, code gives a short list of allowed actions (pause or cut, lower the budget, reduce cost per click, improve click-through rate, fix the landing page, fix lead tracking, tighten targeting). The AI picks from that list and invents no percentages.
3. **A/B tests**: which ranked test to run first, the stop rule and the sandbox result.
All thresholds are choices made for this tool. Up to 3 campaigns are listed in each bucket; the rest are counted.
`dummy_platform_dip.csv` has a LinkedIn-wide dip from W17 to W20, to check the platform view.

## AI ideas
The Explain call also asks Sarvam for up to two extra ideas, shown as **not verified**. Sarvam sees only
campaign numbers and the tool's test list. Code adds the metric and stop rule. They are not simulated or ranked.

## Limits
- The safety stop is a written rule for a real test. The simulation applies it (including a broken variant), but it does not catch poor lead quality.
- Simulated results show how the stop rule behaves. They are not evidence that a change works.
- Week-by-week dips need at least 5 mature weeks (the sample file has 2). A small effect on a small budget cannot be told from chance, so it is not reported. The step or gradual label is a guess. A few healthy campaigns are flagged by chance (about 1 in 12 on the dummy file).
- The data shows which stage is weak, not why. Every reason in the library is a hypothesis with its own test.
- The 1.25x weak threshold is a choice made for this tool. The benchmark includes the campaign itself.
- Meta tests are ideas only and have not been tried on Meta data.
- The ranked tests and idea lists come from fixed rules, not from AI. Keyword ideas show only when the audience name contains "search".
- A segment is compared with a total that includes itself, so one holding most of the spend is hard to flag,
  and a file with a single segment never gets a high-cost flag.
- The stop rule and simulation assume both arms spend the same. If a real test's spend differs,
  compare meetings per rupee, not meeting counts.
- Only the chosen stage carries the assumed effect; all other stages use the campaign's own rates, so differences elsewhere are chance. Rates are capped at 100%, and the page says when that happens.
- The one-variable check reads wording only. "Time of day and day of week" is flagged even if you treat it as one variable.
- Weeks to detect a doubling is a rough estimate (80% power, 95% confidence).
- The AI number check only finds numbers absent from the data sent. It cannot catch a real number used wrongly.

## Demo (2 to 3 minutes)
1. Switch on **Use sample data** in the left panel.
2. **Overview**: headline numbers, what worked and what needs attention, the two inference boxes (reach and clicks; leads and meetings), chart, table and funnel tabs.
3. **Campaign deep dive**: needs a longer file. Use `dummy_all_reasons.csv` (24 weeks, 120 campaigns, answer key in `DUMMY_DATA_KEY.md`). Use the filter bar (platform, campaign, week range, immature weeks, reset); the charts show each stage week by week with platform and account averages, and the dip week marked.
4. **Data checks**: immature, no delivery and missing rows.
5. **A/B tests**: choose a platform and campaign (any campaign; ones with a cost problem are marked Suggested and listed first); show where the cost is lost, the two tests and stop rule, then "4. Try a test in the sandbox" lower on the same tab. Set the **Test length** and pick the **Type of test** (the funnel stage to change; weak stages are marked Suggested and listed first). The stop rule above follows the test length, then show the inconclusive scenario, the funnel by arm, and the what-if table.
6. **AI explanation**: enter the password if asked and click Explain. Use `dummy_platform_dip.csv` to show a platform-wide dip.
7. Download the summary PDF from the left panel.
