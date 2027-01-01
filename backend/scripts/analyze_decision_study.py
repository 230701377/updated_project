"""Analyse returned risk-at-decision walkthrough records (Task R5).

Reads ``participant_record.csv`` (one row per participant per scenario) and
``scenarios.json``. Never invents rows: a header-only CSV prints "no data".

Reported
--------
* rows, participants, version counts;
* per version: risk-notice recall (matched seeded risk keywords), false alarms
  on safe scenarios, median time, decision appropriateness rate;
* paired comparison per participant (with vs without findings): risk-notice
  recall and median time; two-sided Wilcoxon signed-rank test and sign test
  for decision appropriateness when n >= 5; descriptive only when n < 5.

Run from backend/:

    .venv/Scripts/python.exe scripts/analyze_decision_study.py \
      --records ../results/task-r5-study/participant_record.csv \
      --scenarios ../results/task-r5-study/scenarios.json \
      --out ../results/task-r5-study/study_results.json
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from pathlib import Path

from scipy.stats import binomtest, wilcoxon


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def notice_metrics(record: dict, scenario: dict) -> tuple[int, int, int]:
    """Return (seeded_total, seeded_noticed, false_alarms)."""
    text = (record.get("risks_noticed") or "").lower()
    seeded = scenario.get("seeded_risks") or []
    if not seeded:
        false_alarm = 0 if (text.strip() in {"", "none", "no", "n/a", "nothing"}) else 1
        return 0, 0, false_alarm
    noticed = 0
    for risk in seeded:
        if any(keyword.lower() in text for keyword in risk.get("keywords", [])):
            noticed += 1
    return len(seeded), noticed, 0


def decision_ok(record: dict, scenario: dict) -> bool | None:
    decision = (record.get("decision") or "").strip().lower()
    expected = scenario.get("expected_decision", "")
    if decision not in {"approve", "changes_requested", "reject"}:
        return None
    if expected == "reject_or_changes_requested":
        return decision in {"reject", "changes_requested"}
    return decision == expected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path)
    parser.add_argument("--scenarios", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if not args.scenarios or (not args.records and not args.self_test):
        parser.error("--records and --scenarios are required (unless --self-test is used)")
    scenarios_path = args.scenarios or (
        Path(__file__).resolve().parents[2] / "results" / "task-r5-study" / "scenarios.json"
    )
    scenarios = {s["scenario_id"]: s for s in json.loads(
        scenarios_path.read_text(encoding="utf-8"))["scenarios"]}
    if args.self_test:
        rows = [
            {"participant_id": "T1", "scenario_id": "SYN-01", "version": "with_findings",
             "risks_noticed": "unlimited liability; termination without cause",
             "decision": "reject", "time_taken_seconds": "30", "confidence_1_5": "4"},
            {"participant_id": "T1", "scenario_id": "SYN-02", "version": "without_findings",
             "risks_noticed": "none", "decision": "approve", "time_taken_seconds": "20",
             "confidence_1_5": "4"},
        ]
    else:
        rows = read_csv(args.records)

    valid = [r for r in rows if r.get("participant_id") and r.get("scenario_id") in scenarios]
    if not valid:
        print("no data: participant_record.csv has no completed rows; nothing to analyse")
        return 0

    per_version: dict[str, dict] = {}
    for version in ("with_findings", "without_findings"):
        subset = [r for r in valid if r.get("version") == version]
        seeded = noticed = false_alarms = 0
        decisions = []
        times = []
        for record in subset:
            scenario = scenarios[record["scenario_id"]]
            total, got, fa = notice_metrics(record, scenario)
            seeded += total
            noticed += got
            false_alarms += fa
            ok = decision_ok(record, scenario)
            if ok is not None:
                decisions.append(ok)
            try:
                times.append(float(record.get("time_taken_seconds", "")))
            except ValueError:
                pass
        per_version[version] = {
            "rows": len(subset),
            "participants": len({r["participant_id"] for r in subset}),
            "risk_notice_recall": round(noticed / seeded, 4) if seeded else None,
            "seeded_risks": seeded,
            "seeded_noticed": noticed,
            "false_alarms": false_alarms,
            "decision_appropriate_rate": round(sum(decisions) / len(decisions), 4)
            if decisions else None,
            "median_time_seconds": round(statistics.median(times), 2) if times else None,
        }

    by_participant: dict[str, dict[str, list[dict]]] = {}
    for record in valid:
        by_participant.setdefault(record["participant_id"], {}).setdefault(
            record.get("version", ""), []).append(record)

    paired = []
    for pid, versions in sorted(by_participant.items()):
        if "with_findings" not in versions or "without_findings" not in versions:
            continue
        item = {"participant_id": pid}
        for version in ("with_findings", "without_findings"):
            subset = versions[version]
            seeded = noticed = 0
            decisions, times = [], []
            for record in subset:
                scenario = scenarios[record["scenario_id"]]
                total, got, _ = notice_metrics(record, scenario)
                seeded += total
                noticed += got
                ok = decision_ok(record, scenario)
                if ok is not None:
                    decisions.append(1 if ok else 0)
                try:
                    times.append(float(record.get("time_taken_seconds", "")))
                except ValueError:
                    pass
            item[version] = {
                "recall": noticed / seeded if seeded else None,
                "decision_rate": sum(decisions) / len(decisions) if decisions else None,
                "median_time": statistics.median(times) if times else None,
            }
        paired.append(item)

    comparison: dict = {"paired_participants": len(paired), "tests": None}
    if paired:
        recall_pairs = [(p["with_findings"]["recall"], p["without_findings"]["recall"])
                        for p in paired
                        if p["with_findings"]["recall"] is not None
                        and p["without_findings"]["recall"] is not None]
        time_pairs = [(p["with_findings"]["median_time"], p["without_findings"]["median_time"])
                      for p in paired
                      if p["with_findings"]["median_time"] is not None
                      and p["without_findings"]["median_time"] is not None]
        decision_pairs = [(p["with_findings"]["decision_rate"], p["without_findings"]["decision_rate"])
                          for p in paired
                          if p["with_findings"]["decision_rate"] is not None
                          and p["without_findings"]["decision_rate"] is not None]
        tests = {"recall": None, "time": None, "decision": None}
        if len(paired) >= 5:
            if recall_pairs:
                diff = [a - b for a, b in recall_pairs]
                if any(d != 0 for d in diff):
                    res = wilcoxon([a for a, _ in recall_pairs], [b for _, b in recall_pairs],
                                   zero_method="wilcox", alternative="two-sided")
                    tests["recall"] = {"n": len(paired), "mean_with": round(statistics.mean(a for a, _ in recall_pairs), 4),
                                       "mean_without": round(statistics.mean(b for _, b in recall_pairs), 4),
                                       "wilcoxon_statistic": float(res.statistic),
                                       "p_value": round(float(res.pvalue), 4)}
                else:
                    tests["recall"] = {"n": len(paired), "note": "all paired differences are zero"}
            if time_pairs:
                diff = [a - b for a, b in time_pairs]
                if any(d != 0 for d in diff):
                    res = wilcoxon([a for a, _ in time_pairs], [b for _, b in time_pairs],
                                   zero_method="wilcox", alternative="two-sided")
                    tests["time"] = {"n": len(paired),
                                     "median_with": round(statistics.median(a for a, _ in time_pairs), 2),
                                     "median_without": round(statistics.median(b for _, b in time_pairs), 2),
                                     "wilcoxon_statistic": float(res.statistic),
                                     "p_value": round(float(res.pvalue), 4)}
                else:
                    tests["time"] = {"n": len(paired), "note": "all paired differences are zero"}
            if decision_pairs:
                better = sum(1 for a, b in decision_pairs if a > b)
                worse = sum(1 for a, b in decision_pairs if a < b)
                if better + worse:
                    p = binomtest(better, better + worse, 0.5).pvalue
                    tests["decision"] = {"n": len(paired), "with_better": better,
                                         "without_better": worse,
                                         "sign_test_p": round(float(p), 4)}
                else:
                    tests["decision"] = {"n": len(paired), "note": "no paired differences"}
        comparison["tests"] = tests
        comparison["descriptive_only"] = len(paired) < 5

    report = {
        "rows": len(valid),
        "participants": len({r["participant_id"] for r in valid}),
        "per_version": per_version,
        "paired": paired,
        "comparison": comparison,
        "caveats": [
            "Synthetic scenarios; small convenience sample.",
            "n < 5 is descriptive only; do not report significance.",
            "Risk-notice recall uses seeded keyword matching, not an expert judgement.",
            "No real contract data and no personal data beyond participant code.",
        ],
    }
    text_value = json.dumps(report, indent=2)
    print(text_value)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text_value, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
