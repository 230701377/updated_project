"""Consolidate r10 raw outputs into results.json and the 10-row paper table."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[2] / "results" / "exp-r10-risk-gate"


def main() -> int:
    summary = json.loads((BASE / "adversarial" / "adversarial_summary.json").read_text(encoding="utf-8"))
    latency = json.loads((BASE / "latency.json").read_text(encoding="utf-8"))
    false_block = json.loads((BASE / "false_block.json").read_text(encoding="utf-8"))
    audit_matrix = json.loads((BASE / "audit_matrix.json").read_text(encoding="utf-8"))
    audit_db = json.loads((BASE / "audit_db_probe.json").read_text(encoding="utf-8"))

    latency_summary = {
        "n_per_condition": latency["n_per_condition"],
        "condition": latency["condition"],
        "off": {k: latency["results"]["off"][k] for k in (
            "runs", "errors", "median_ms", "mean_ms", "p95_ms", "min_ms", "max_ms")},
        "on": {k: latency["results"]["on"][k] for k in (
            "runs", "errors", "median_ms", "mean_ms", "p95_ms", "min_ms", "max_ms")},
        "added_latency_ms_median": latency["added_latency_ms_median"],
        "added_latency_ms_p95": latency["added_latency_ms_p95"],
        "audit_chain_valid": latency["audit_chain_valid"],
        "note": latency["note"],
    }

    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": summary["seed"],
        "hypothesis_version": summary["hypothesis_version"],
        "experiment": "r10 database-enforced version binding and risk gate with audited override",
        "migration": "0030_exp_risk_gate (disposable databases only; not applied to live)",
        "backup": "../CLM_backup_20261225_pre_r10",
        "base_configurations": summary["base_configurations"],
        "mutation": {
            "summary": summary["mutation_summary"],
            "mutants": summary["mutants"],
        },
        "latency": latency_summary,
        "false_block": {
            "counts": false_block["counts"],
            "detail_final_step": false_block["detail"],
            "detail_any_approved_step": false_block.get("detail_any_approved_step", []),
            "read_only": false_block["read_only"],
            "note": false_block["note"],
        },
        "audit_matrix": {
            "chain_entries": audit_matrix["chain_entries"],
            "override_event_entries": audit_matrix["override_event_entries"],
            "verifiers": audit_matrix["verifiers"],
            "cases": [
                {"case": c["case"],
                 "detected": {k: v["detected"] for k, v in c["verifiers"].items()}}
                for c in audit_matrix["cases"]
            ],
            "note": audit_matrix["note"],
        },
        "audit_db_probe": {
            "override_audit_entries": audit_db["override_audit_entries"],
            "chain_valid": audit_db["chain_valid"],
            "chain_total_entries": audit_db["chain_total_entries"],
            "anchor_valid": audit_db["anchor_valid"],
            "anchor_covers_override_event": audit_db["anchor_covers_override_event"],
            "note": audit_db["note"],
        },
        "limitations": [
            "One seed (20261223), one machine, one local PostgreSQL instance.",
            "The reference state machine is written by the authors; it is an independent specification, not a third-party oracle.",
            "Migration 0030_exp_risk_gate and its triggers run only on disposable databases and are not in production.",
            "R1 checks the binding of the step being approved, not the bindings of earlier approved steps.",
            "R2 applies to the last approval step and checks all open critical findings of the contract (not version-scoped).",
            "R3 authorizes the admin role only and defines the contract submitter as owner_id, falling back to uploaded_by_user_id.",
            "One local latency run; one 12.7 s outlier sample occurred in the checks-off condition; median and p95 are reported.",
            "The false-block count uses the current review_status/timestamps of a read-only live-data copy; no historical status log exists.",
        ],
    }
    (BASE / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    by_key = {(b["config"], b["r10_triggers"]): b for b in summary["base_configurations"]}
    labels = {
        "A_app_only": "A: app checks only",
        "B_trigger_only": "B: trigger only (direct SQL)",
        "C_app_lock": "C: app checks + row lock",
        "D_full": "D: full (app + lock + base trigger)",
    }
    lines = [
        "| Evaluation | Configuration / implementation | Measured result |",
        "|---|---|---|",
    ]
    for config in ("A_app_only", "B_trigger_only", "C_app_lock", "D_full"):
        for r10 in ("off", "on"):
            b = by_key[(config, r10)]
            lines.append(
                f"| Generated adversarial sequences (100) | {labels[config]}, r10 triggers {r10} | "
                f"violations {b['sequence_violation_rate']*100:.1f}% "
                f"({b['sequences_with_violation']}/{b['sequences']}); "
                f"legitimate rejected {b['legitimate_rejection_rate']*100:.1f}% "
                f"({b['legitimate_ops_rejected']}/{b['legitimate_ops']}); "
                f"SQL attacks allowed {b['sql_kinds_failed']}/{b['sql_kinds_total']} |"
            )
    ms = summary["mutation_summary"]
    lines.append(
        f"| Mutation testing ({ms['total']} one-at-a-time weakenings) | 8 database + 3 application mutants | "
        f"detected {ms['detected']}/{ms['total']} ({ms['detection_rate']*100:.1f}%) |"
    )
    off = latency_summary["off"]
    on = latency_summary["on"]
    lines.append(
        f"| Cost, override audit and false blocks | latency n={latency_summary['n_per_condition']} each; "
        f"override audit matrix; live-data read-only copy | "
        f"final-approval median/p95 off {off['median_ms']:.2f}/{off['p95_ms']:.2f} ms vs "
        f"on {on['median_ms']:.2f}/{on['p95_ms']:.2f} ms (added "
        f"{latency_summary['added_latency_ms_median']:.2f}/"
        f"{latency_summary['added_latency_ms_p95']:.2f} ms); "
        f"override tamper modify/delete/reorder detected by all verifiers, truncate tail by DB anchor "
        f"+ signed external, replace chain+anchor by signed external; "
        f"false blocks {false_block['counts']['false_block_final_step_open_critical_at_decision']}/113 "
        f"final-step ({false_block['counts']['false_block_any_approved_step_at_decision']}/113 "
        f"at any approved step) |"
    )
    assert len(lines) == 12, len(lines)
    (BASE / "paper_table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote results.json and paper_table.md with", len(lines) - 2, "rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
