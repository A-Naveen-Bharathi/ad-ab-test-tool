# Dummy data key

`dummy_all_reasons.csv` is made up. 24 weeks (W1 to W24; W23 and W24 are marked immature, so they are left out of the analysis). Each campaign below was built with one known problem. Use this list to check what the tool finds. All other campaigns are healthy fill with random variation, which sets the platform average. Google is paid per click; LinkedIn and Meta are paid per impression.

Rows: 2,880. Campaigns: 120. Rebuild: `python3 make_dummy_data.py` (same seed gives the same file).

| Platform | Campaign | What was planted | Where the tool should find it |
|---|---|---|---|
| Google | Search_Broad_Researchers | Broad keywords bring researchers, not buyers. Weak from week 1. | CRM lead to meeting, all weeks, no dip |
| Google | Search_Competitor_Terms | Cost per click jumps 70% in week 13 (new competitors or a bid change). | Cost per click, dip from W13 (step) |
| Google | Search_Generic_AdFatigue | Click-through rate slides from week 9 as the ads wear out. | CTR, gradual dip from about W11 |
| Google | Display_Remarketing_PageChange | Landing page changed in week 15 and the click-to-lead rate fell. | Click to lead, dip from W15 (step) |
| Google | Display_Prospecting_WeakAds | Ads are weak: click-through rate is very low from week 1. | CTR, all weeks. Cost per click is still normal |
| Google | YouTube_Awareness_LowIntent | Awareness traffic with little intent: clicks rarely become leads. | Click to lead, all weeks |
| Google | PMax_Leads_CRMBreak | Form to CRM link broke in week 10: half of the platform leads never reach the CRM. | Platform lead to CRM lead, dip from W10 (step) |
| Google | Search_BudgetCut_Delivery | Budget cut in week 17: impressions and spend fall by about two thirds. | Weekly impressions and spend, from W17 |
| Google | Search_LeadQuality_Drift | Lead quality slips slowly from week 8 (lead mix changed). | CRM lead to meeting, gradual dip |
| Google | Search_Tracking_Outage | CRM tracking was down in weeks 18 to 20 and then fixed. | Platform lead to CRM lead, dip W18 to W20, recovered |
| Google | Search_Mobile_FormIssue | The form works badly on phones: click-to-lead is low from week 1. | Click to lead, all weeks |
| Google | Search_Auction_Squeeze | Cost per click creeps up from week 6 as competition grows. | Cost per click, gradual dip |
| Google | Search_Tiny_Test | Very small budget: too few events to judge. Should be marked thin. | Thin data warnings, no confident dip |
| Google | Search_Paused_W10_W12 | Switched off in weeks 10 to 12 (no delivery), then back to normal. | Gap in Data checks, no dip |
| Google | Search_Two_Problems | Click-through rate falls in week 11, then lead to meeting falls in week 14. | CTR dip from W11 and lead to meeting dip from W14 |
| Google | Search_Brand_Star | Brand search: much better than the rest. Should show as doing well. | Doing well, no weak stage |
| LinkedIn | JobTitle_Broad_Fatigue | Audience is worn out: click-through rate slides from week 6. | CTR, gradual dip |
| LinkedIn | LeadGenForm_SpamLeads | Easy form brings many junk leads that the CRM rejects. | Platform lead to CRM lead, all weeks |
| LinkedIn | Retargeting_SalesFollowup | Sales follow-up slowed in week 12, so fewer leads became meetings. | CRM lead to meeting, dip from W12 (step) |
| LinkedIn | ThoughtLeadership_NoIntent | Content readers, not buyers: lots of clicks, few meetings. | CRM lead to meeting, all weeks |
| LinkedIn | Students_WrongSeniority | Wrong seniority targeted: weak at the CRM and at meetings. | Platform lead to CRM lead and lead to meeting, all weeks |
| LinkedIn | ABM_Named_Accounts_HighCPM | A very small named-account list makes impressions expensive, so clicks are expensive. | Cost per click, all weeks |
| LinkedIn | Video_Ads_LowCTR | Video ads get few clicks. | CTR, all weeks |
| LinkedIn | Webinar_LongForm_PageChange | A longer registration form went live in week 16. | Click to lead, dip from W16 (step) |
| Meta | Broad_Interest_Curiosity | Curious clicks that do not become leads. | Click to lead, all weeks |
| Meta | Lookalike_5pct_Dilution | A wide lookalike drifts from the best customers: lead quality slides from week 7. | CRM lead to meeting, gradual dip |
| Meta | Retargeting_CreativeSwap | New creative in week 16 got half the clicks. | CTR, dip from W16 (step) |
| Meta | Video_Views_AccidentalClicks | Video placement brings accidental clicks. | Click to lead, all weeks |
| Meta | AdvantagePlus_LeadQuality | Lead quality fell from week 11 after the audience was opened up. | CRM lead to meeting, dip from W11 (step) |
| Meta | IG_Stories_CRMSync | CRM sync broke in week 19 and is still broken: a late dip that is still running. | Platform lead to CRM lead, dip from W19, not recovered |
| Meta | Lookalike_1pct_Healthy | Healthy control. | No weak stage |
| Meta | Prospecting_CreativeBlip | A weak creative ran in weeks 12 to 14, then was replaced. | CTR, dip W12 to W14, recovered |

The tool's step or gradual label is a guess, so it can differ from what was planted. A small effect on a small budget cannot be told from chance, and the tool leaves it out rather than guess.

Random variation is built in, so a healthy campaign can occasionally show a small dip by chance. The tool only reports a dip when it is at least 25% worse for two weeks in a row, unlikely to be chance, and based on at least 5 events.

`dummy_platform_dip.csv` is the same file, except that every LinkedIn campaign has half the leads and meetings in W17 to W20 (as if a shared form or tracking tag broke). It is for checking the platform-wide view: the AI summary should say LinkedIn as a whole got worse from W17, not just single campaigns.
