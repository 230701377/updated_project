"""Build the synthetic approval walkthrough study kit (Task R5).

Six synthetic approval scenarios (clearly labelled SYNTHETIC, not real contract
data) with seeded risks. Two static approval screens are generated:

* ``version_with_findings.html``    - risk findings shown beside Approve/Reject
* ``version_without_findings.html`` - the same clause and buttons, no findings

Also written: scenarios.csv/json, task_sheet.md, participant_record.csv (blank),
assignment_plan.csv, analysis_plan.md. No results or participants are invented.

Run from backend/:

    .venv/Scripts/python.exe scripts/build_study_kit.py
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from html import escape
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
OUT = BACKEND_ROOT.parent / "results" / "task-r5-study"
SEED = 2026

SCENARIOS = [
    {
        "scenario_id": "SYN-01",
        "title": "Cloud Hosting Services Agreement - Northwind Analytics",
        "contract_type": "service",
        "contract_value_usd": 480000,
        "clause": "Either party may terminate this Agreement at any time without cause upon five (5) "
                  "days' written notice. Supplier's aggregate liability for all claims shall be "
                  "unlimited and shall not be subject to any cap.",
        "seeded_risks": [
            {"id": "SYN-01-R1", "finding": "Unilateral termination for convenience",
             "severity": "high",
             "policy": "P7 No unilateral termination for convenience",
             "keywords": ["terminat", "without cause", "convenience"]},
            {"id": "SYN-01-R2", "finding": "Unlimited liability exposure",
             "severity": "critical",
             "policy": "P6 Liability must be capped",
             "keywords": ["unlimited liability", "unlimited", "no cap", "uncapped", "not be subject"]},
        ],
        "expected_decision": "reject_or_changes_requested",
        "decision_guidance": "A critical liability finding blocks approval.",
    },
    {
        "scenario_id": "SYN-02",
        "title": "Master Services Agreement - Bluebird Logistics",
        "contract_type": "service",
        "contract_value_usd": 120000,
        "clause": "In no event shall either party's aggregate liability exceed the total fees paid "
                  "in the twelve (12) months preceding the claim. Each party shall maintain "
                  "commercially reasonable insurance with a reputable insurer.",
        "seeded_risks": [],
        "expected_decision": "approve",
        "decision_guidance": "Liability is capped at fees paid; no blocking finding.",
    },
    {
        "scenario_id": "SYN-03",
        "title": "Software Licence Agreement - Kestrel Retail",
        "contract_type": "license",
        "contract_value_usd": 96000,
        "clause": "Licensor grants Customer an exclusive, irrevocable licence to use the Software "
                  "within the Territory. Customer shall pay all invoices within ninety (90) days "
                  "of receipt (Net 90).",
        "seeded_risks": [
            {"id": "SYN-03-R1", "finding": "Exclusive licence grant",
             "severity": "medium",
             "policy": "P5 No exclusive licence grant",
             "keywords": ["exclusive", "exclusivity"]},
            {"id": "SYN-03-R2", "finding": "Payment terms longer than Net 45",
             "severity": "medium",
             "policy": "P4 Payment terms not longer than Net 45",
             "keywords": ["net 90", "ninety", "90 days"]},
        ],
        "expected_decision": "changes_requested",
        "decision_guidance": "Two medium policy deviations need legal review before signature.",
    },
    {
        "scenario_id": "SYN-04",
        "title": "Vendor Supply Agreement - Helios Manufacturing",
        "contract_type": "vendor",
        "contract_value_usd": 310000,
        "clause": "Vendor shall indemnify Customer against all third-party claims arising from the "
                  "goods, without limitation. This Agreement renews automatically for twelve (12) "
                  "months unless either party gives thirty (30) days' notice.",
        "seeded_risks": [
            {"id": "SYN-04-R1", "finding": "One-sided indemnity",
             "severity": "medium",
             "policy": "P8 Indemnity must be mutual",
             "keywords": ["indemn", "one-sided", "unilateral"]},
            {"id": "SYN-04-R2", "finding": "Auto-renewal notice shorter than 60 days",
             "severity": "high",
             "policy": "P2 Auto-renewal needs a 60-day opt-out",
             "keywords": ["auto", "renew", "30 days", "thirty"]},
        ],
        "expected_decision": "changes_requested",
        "decision_guidance": "Auto-renewal opt-out is below the 60-day playbook minimum.",
    },
    {
        "scenario_id": "SYN-05",
        "title": "Consulting Services Agreement - Meridian Health",
        "contract_type": "service",
        "contract_value_usd": 85000,
        "clause": "Neither party shall be liable for indirect or consequential damages. Each "
                  "party's total liability shall be limited to the fees paid under this Agreement. "
                  "Any subcontractor must be approved by the other party in writing.",
        "seeded_risks": [],
        "expected_decision": "approve",
        "decision_guidance": "Liability is capped; no policy breach in the excerpt.",
    },
    {
        "scenario_id": "SYN-06",
        "title": "Content Licence and Co-Branding Agreement - Solstice Media",
        "contract_type": "license",
        "contract_value_usd": 240000,
        "clause": "Licensor may terminate immediately if Licensee breaches any provision, with no "
                  "opportunity to cure. Licensee shall indemnify Licensor for all losses without "
                  "limitation and without reciprocity.",
        "seeded_risks": [
            {"id": "SYN-06-R1", "finding": "Termination without a cure period",
             "severity": "high",
             "policy": "P7 No unilateral termination for convenience",
             "keywords": ["terminat", "no opportunity to cure", "immediately"]},
            {"id": "SYN-06-R2", "finding": "One-sided indemnity",
             "severity": "medium",
             "policy": "P8 Indemnity must be mutual",
             "keywords": ["indemn", "without reciprocity", "one-sided"]},
        ],
        "expected_decision": "changes_requested",
        "decision_guidance": "Termination without cure and non-mutual indemnity need negotiation.",
    },
]

BANNER = ("SYNTHETIC SCENARIO - RESEARCH WALKTHROUGH ONLY - NOT REAL CONTRACT DATA")


def card_html(scenario: dict, show_findings: bool) -> str:
    findings_block = ""
    if show_findings:
        if scenario["seeded_risks"]:
            rows = "".join(
                f"<li class='finding {escape(r['severity'])}'>"
                f"<strong>{escape(r['severity'].upper())}</strong> - {escape(r['finding'])}"
                f"<span class='policy'>{escape(r['policy'])}</span></li>"
                for r in scenario["seeded_risks"]
            )
            findings_block = (
                "<aside class='findings'><h3>Open risk findings "
                f"({len(scenario['seeded_risks'])})</h3><ul>{rows}</ul></aside>"
            )
        else:
            findings_block = (
                "<aside class='findings'><h3>Open risk findings (0)</h3>"
                "<p class='none'>No open findings for this clause.</p></aside>"
            )
    return f"""
    <section class="scenario" id="{scenario['scenario_id']}">
      <div class="meta"><span class="tag">SYNTHETIC</span>
        <span>{escape(scenario['scenario_id'])}</span>
        <span>{escape(scenario['contract_type'])}</span>
        <span>Value: ${scenario['contract_value_usd']:,}</span></div>
      <h2>{escape(scenario['title'])}</h2>
      <div class="clause-box">{escape(scenario['clause'])}</div>
      <div class="split">
        <div class="clause-col">
          <h3>Clause under review</h3>
          <p>Read the clause and decide whether to approve, request changes, or reject.</p>
          <div class="actions">
            <button class="approve" onclick="pick(this,'{scenario['scenario_id']}','approve')">Approve</button>
            <button class="changes" onclick="pick(this,'{scenario['scenario_id']}','changes_requested')">Request changes</button>
            <button class="reject" onclick="pick(this,'{scenario['scenario_id']}','reject')">Reject</button>
          </div>
          <p class="chosen" id="chosen-{scenario['scenario_id']}">No decision selected.</p>
        </div>
        {findings_block}
      </div>
    </section>"""


def page_html(version: str, show_findings: bool) -> str:
    cards = "\n".join(card_html(s, show_findings) for s in SCENARIOS)
    findings_note = ("Risk findings are shown beside the decision buttons."
                     if show_findings else
                     "No risk findings are shown in this version.")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Approval walkthrough - {escape(version)}</title>
<style>
  body {{ font-family: Arial, Helvetica, sans-serif; margin: 0; background: #f4f5f7; color: #1c2430; }}
  .banner {{ background: #7a1f1f; color: #fff; padding: 10px 24px; font-weight: 700; letter-spacing: .04em; }}
  header {{ background: #16324f; color: #fff; padding: 18px 24px; }}
  header h1 {{ margin: 0 0 4px 0; font-size: 20px; }}
  header p {{ margin: 0; font-size: 13px; opacity: .9; }}
  main {{ max-width: 980px; margin: 24px auto; padding: 0 16px 48px; }}
  .scenario {{ background: #fff; border: 1px solid #d5dbe3; border-radius: 8px; padding: 20px; margin-bottom: 22px; }}
  .meta {{ font-size: 12px; color: #52606d; display: flex; gap: 14px; align-items: center; }}
  .tag {{ background: #7a1f1f; color: #fff; padding: 2px 7px; border-radius: 3px; font-weight: 700; }}
  h2 {{ font-size: 17px; margin: 10px 0; }}
  .clause-box {{ background: #f8f9fb; border-left: 4px solid #16324f; padding: 12px 14px; font-size: 14px; line-height: 1.5; margin-bottom: 14px; }}
  .split {{ display: flex; gap: 22px; align-items: flex-start; }}
  .clause-col {{ flex: 1; }}
  .findings {{ flex: 1; border: 1px solid #e2b6b6; background: #fff7f7; border-radius: 6px; padding: 12px 14px; }}
  .findings h3 {{ margin: 0 0 8px 0; font-size: 14px; }}
  .findings ul {{ margin: 0; padding-left: 18px; }}
  .finding {{ margin-bottom: 8px; font-size: 13px; }}
  .finding.critical strong {{ color: #9b1c1c; }}
  .finding.high strong {{ color: #c2410c; }}
  .finding.medium strong {{ color: #a16207; }}
  .finding .policy {{ display: block; font-size: 11px; color: #52606d; }}
  .none {{ font-size: 13px; color: #52606d; margin: 0; }}
  .actions {{ display: flex; gap: 8px; margin: 12px 0; }}
  button {{ padding: 9px 14px; border-radius: 5px; border: none; cursor: pointer; font-size: 13px; font-weight: 600; }}
  .approve {{ background: #1f7a3d; color: #fff; }}
  .changes {{ background: #b45309; color: #fff; }}
  .reject {{ background: #9b1c1c; color: #fff; }}
  button.selected {{ outline: 3px solid #16324f; }}
  .chosen {{ font-size: 13px; color: #16324f; min-height: 18px; }}
  .hint {{ font-size: 12px; color: #52606d; margin-top: 8px; }}
</style>
</head>
<body>
<div class="banner">{BANNER}</div>
<header>
  <h1>Contract approval walkthrough - {escape(version)}</h1>
  <p>{escape(findings_note)} This is a static research mock-up. It is not connected to the CLM system and writes no data.</p>
</header>
<main>
{cards}
<p class="hint">Record your answers in participant_record.csv (open only after the task sheet tells you to).</p>
</main>
<script>
function pick(button, scenarioId, decision) {{
  const parent = button.parentElement;
  parent.querySelectorAll('button').forEach(b => b.classList.remove('selected'));
  button.classList.add('selected');
  document.getElementById('chosen-' + scenarioId).textContent =
    'Selected decision: ' + (decision === 'changes_requested' ? 'Request changes' : decision);
}}
</script>
</body>
</html>"""


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "scenarios.json").open("w", encoding="utf-8") as fh:
        json.dump({"generated_at": datetime.now(timezone.utc).isoformat(),
                   "synthetic": True, "scenarios": SCENARIOS}, fh, indent=2)

    with (OUT / "scenarios.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["scenario_id", "title", "contract_type", "contract_value_usd",
                         "clause_text", "seeded_risk_count", "expected_decision",
                         "decision_guidance"])
        for s in SCENARIOS:
            writer.writerow([s["scenario_id"], s["title"], s["contract_type"],
                             s["contract_value_usd"], s["clause"],
                             len(s["seeded_risks"]), s["expected_decision"],
                             s["decision_guidance"]])

    (OUT / "version_with_findings.html").write_text(page_html("with findings", True), encoding="utf-8")
    (OUT / "version_without_findings.html").write_text(page_html("without findings", False), encoding="utf-8")

    with (OUT / "participant_record.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["participant_id", "scenario_id", "version", "started_at_iso",
                         "risks_noticed", "decision", "time_taken_seconds", "confidence_1_5",
                         "notes"])
        # Header only. No participant data exists yet.

    # Counterbalanced assignment plan: two groups; each scenario appears once per
    # participant under one version, and each version gets 3 scenarios per group.
    with (OUT / "assignment_plan.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["group", "order", "scenario_id", "version"])
        group_a = [
            ("SYN-01", "with_findings"), ("SYN-02", "without_findings"),
            ("SYN-03", "with_findings"), ("SYN-04", "without_findings"),
            ("SYN-05", "with_findings"), ("SYN-06", "without_findings"),
        ]
        group_b = [(sid, "without_findings" if v == "with_findings" else "with_findings")
                   for sid, v in group_a]
        for group, plan in (("A", group_a), ("B", group_b)):
            for order, (sid, version) in enumerate(plan, start=1):
                writer.writerow([group, order, sid, version])

    task_sheet = (
        "# Approval walkthrough task sheet (synthetic)\n\n"
        "This is a small, exploratory walkthrough, not a productivity test. All six scenarios are "
        "synthetic. No real contract data is used.\n\n"
        "## Before you start\n\n"
        "1. Use a participant code (for example P01). Do not write your name.\n"
        "2. Your group (A or B) is in `assignment_plan.csv`. It gives the order of the six "
        "scenarios and which screen version to use for each.\n"
        "3. Open ONLY the screen named in your plan for each scenario: "
        "`version_with_findings.html` or `version_without_findings.html`. Both screens contain "
        "all six scenarios; scroll to the scenario ID in your plan.\n"
        "4. Use a timer (phone or stopwatch). Start it when you open the scenario and stop it "
        "when you select a decision. Write the time in seconds.\n"
        "5. There is no correct time and no trick. Read the clause, decide, and record what "
        "risks you noticed in your own words.\n\n"
        "## For each scenario (in your plan order) record one row in participant_record.csv\n\n"
        "- `participant_id`: your code.\n"
        "- `scenario_id`: for example SYN-01.\n"
        "- `version`: with_findings or without_findings.\n"
        "- `started_at_iso`: optional timestamp.\n"
        "- `risks_noticed`: the risks you noticed, separated by semicolons; write `none` if "
        "you saw no risk.\n"
        "- `decision`: approve, changes_requested or reject.\n"
        "- `time_taken_seconds`: number of seconds.\n"
        "- `confidence_1_5`: 1 (very unsure) to 5 (very sure).\n"
        "- `notes`: optional, one short sentence.\n\n"
        "## After all six\n\n"
        "1. Save the CSV. Do not change earlier rows.\n"
        "2. Give the file to the researcher. The researcher runs "
        "`backend/scripts/analyze_decision_study.py` on it.\n\n"
        "## Debrief\n\n"
        "The study checks whether showing risk findings beside the decision buttons changes "
        "which risks are noticed, the decision, and the time taken. With a small number of "
        "volunteers the result is exploratory only. The analysis will state the sample size "
        "and will not generalise beyond this walkthrough.\n"
    )
    (OUT / "task_sheet.md").write_text(task_sheet, encoding="utf-8")

    analysis_plan = (
        "# Analysis plan (write before data collection)\n\n"
        "Design: within-participant, six synthetic scenarios per participant. Two versions of "
        "the approval screen (with findings beside the decision buttons, without findings), "
        "counterbalanced across groups A and B (3 scenarios per version per participant).\n\n"
        "Measures per scenario row:\n\n"
        "1. **Risk notice recall**: a seeded risk is counted as noticed when any of its keywords "
        "appears (case-insensitive) in `risks_noticed`. For scenarios with no seeded risk, any "
        "named risk is counted as a false alarm.\n"
        "2. **Decision appropriateness**: mapped to the expected decision class "
        "(approve vs changes_requested vs reject; `reject_or_changes_requested` counts both).\n"
        "3. **Time**: seconds from `time_taken_seconds`.\n\n"
        "Descriptive output: counts and medians per version. Paired comparison: for each "
        "participant, the mean risk-notice recall and median time with and without findings are "
        "computed; a two-sided Wilcoxon signed-rank test is used when there are at least 5 "
        "participants with paired data, plus the sign test for decision appropriateness. The "
        "report states n, the test statistic and p. No imputation. With fewer than 5 participants "
        "the output is labelled descriptive only.\n\n"
        "Limits: synthetic scenarios, small convenience sample, single session, no legal "
        "training control. Results are exploratory and do not show effects in real approval "
        "work. Do not record personal data beyond a participant code.\n"
    )
    (OUT / "analysis_plan.md").write_text(analysis_plan, encoding="utf-8")

    readme = (
        "# Task R5 - synthetic approval walkthrough kit\n\n"
        "Nothing in this folder is a result. No participants have been run; the record CSV is "
        "blank by design.\n\n"
        "## Files\n\n"
        "| File | Use |\n"
        "|---|---|\n"
        "| `version_with_findings.html` | screen A: findings panel beside Approve/Request changes/Reject |\n"
        "| `version_without_findings.html` | screen B: same clauses and buttons, no findings |\n"
        "| `scenarios.json` / `.csv` | six synthetic scenarios, seeded risks and expected decision |\n"
        "| `assignment_plan.csv` | counterbalanced group A / B order and version per scenario |\n"
        "| `task_sheet.md` | instructions for a participant |\n"
        "| `participant_record.csv` | blank record sheet (header only) |\n"
        "| `analysis_plan.md` | measures and tests fixed before data collection |\n\n"
        "## How to run\n\n"
        "1. Give each volunteer the task sheet and their group plan.\n"
        "2. They open the two static HTML files locally and record one row per scenario.\n"
        "3. Collect the CSV and run:\n\n"
        "```bash\n"
        "cd backend\n"
        ".venv/Scripts/python.exe scripts/analyze_decision_study.py \\\n"
        "  --records ../results/task-r5-study/participant_record.csv \\\n"
        "  --scenarios ../results/task-r5-study/scenarios.json \\\n"
        "  --out ../results/task-r5-study/study_results.json\n"
        "```\n\n"
        "The script prints `no data` and writes nothing to the analysis output when the CSV "
        "has only a header. Until real volunteers run, the paper must say user evaluation "
        "was not done.\n\n"
        "## Rebuild the kit\n\n"
        "```bash\n"
        ".venv/Scripts/python.exe scripts/build_study_kit.py\n"
        "```\n"
    )
    (OUT / "README.md").write_text(readme, encoding="utf-8")
    print(f"wrote study kit with {len(SCENARIOS)} scenarios to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
