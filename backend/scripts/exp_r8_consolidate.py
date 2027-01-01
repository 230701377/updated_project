"""Build the consolidated r8 results table, JSON/CSV and figures from the
adversarial and atomic experiment outputs."""
from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "results" / "exp-r8-unified"
ADV = BASE / "adversarial"
ATOMIC = BASE / "atomic"
FIG = BASE / "figures"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    FIG.mkdir(parents=True, exist_ok=True)
    adv = load(ADV / "adversarial_summary.json")
    atomic = load(ATOMIC / "atomic_results.json")

    base_cfgs = adv.get("base_configurations", [])
    mutants = adv.get("mutants", [])
    mut_sum = adv.get("mutation_summary", {})
    fail = atomic["failure_injection"]
    retry = atomic["retry"]
    conc = atomic["concurrency"]
    vr = atomic["version_and_risk"]
    ov = atomic["transaction_overhead"]
    audit = atomic["audit_integrity"]

    paper_rows = []
    for b in base_cfgs:
        paper_rows.append({
            "part": "Adversarial", "item": b["config"], "metric": "generated sequence invariant-violation rate",
            "legacy_or_config": b["config"],
            "value": f"{b['sequence_violation_rate'] * 100:.1f}% ({b['sequences_with_violation']}/{b['sequences']})",
        })
        paper_rows.append({
            "part": "Adversarial", "item": b["config"], "metric": "legitimate operations rejected",
            "legacy_or_config": b["config"],
            "value": f"{b['legitimate_rejection_rate'] * 100:.1f}% ({b['legitimate_ops_rejected']}/{b['legitimate_ops']})",
        })
        paper_rows.append({
            "part": "Adversarial", "item": b["config"], "metric": "direct-SQL attack kinds allowed",
            "legacy_or_config": b["config"],
            "value": f"{b['sql_kinds_failed']}/{b['sql_kinds_total']}",
        })
    paper_rows.append({
        "part": "Mutation", "item": "all mutants", "metric": "mutation detection rate",
        "legacy_or_config": "n/a",
        "value": f"{mut_sum.get('detected', 0)}/{mut_sum.get('total', 0)} ({mut_sum.get('detection_rate', 0) * 100:.1f}%)",
    })
    for impl in ("legacy", "atomic"):
        f = fail[impl]
        paper_rows.append({
            "part": "Atomic", "item": "failure injection", "metric": "inconsistent states (all injected stages)",
            "legacy_or_config": impl, "value": f"{f['inconsistent_trials']}/{f['trials']} ({f['inconsistent_rate'] * 100:.1f}%)",
        })
    for impl in ("legacy", "atomic"):
        r = retry[impl]
        paper_rows.append({
            "part": "Atomic", "item": "retry after failure", "metric": "state still inconsistent after retry",
            "legacy_or_config": impl, "value": f"{r['final_inconsistent']}/{r['trials']}",
        })
    for impl in ("legacy", "atomic"):
        c = conc[impl]
        paper_rows.append({
            "part": "Atomic", "item": "concurrency", "metric": "duplicate decisions / inconsistent trials",
            "legacy_or_config": impl, "value": f"{c['duplicate_decisions']} / {c['inconsistent']} of {c['trials']}",
        })
    for impl in ("legacy", "atomic"):
        v = vr[impl]
        paper_rows.append({
            "part": "Consistency", "item": "version binding", "metric": "stale approvals authorized",
            "legacy_or_config": impl, "value": f"{v['stale_approvals_authorized']}/{v['stale_approval_trials']}",
        })
        paper_rows.append({
            "part": "Consistency", "item": "risk scoping", "metric": "stale risk findings shown",
            "legacy_or_config": impl, "value": f"{v['stale_risk_findings_shown']}",
        })
        paper_rows.append({
            "part": "Consistency", "item": "risk gate", "metric": "unsafe approvals with open blocking risk",
            "legacy_or_config": impl, "value": f"{v['unsafe_approvals_with_blocking_risk']}/{v['risk_gate_trials']}",
        })
    paper_rows.append({
        "part": "Audit", "item": "all probes", "metric": "audit chain valid / duplicate or orphan entries",
        "legacy_or_config": "both",
        "value": f"{audit['chain_valid']} / {audit['duplicate_audit_approvals']} dup, {audit['orphan_audit_entries_pending_approval']} orphan",
    })
    for o in ov["success"]:
        paper_rows.append({
            "part": "Overhead", "item": "successful final approval", "metric": "median / p95 latency (ms)",
            "legacy_or_config": o["implementation"],
            "value": f"{o['median_ms']:.2f} / {o['p95_ms']:.2f} (n={o['n']})",
        })
    for o in ov["rollback"]:
        paper_rows.append({
            "part": "Overhead", "item": "rollback at after_audit", "metric": "median / p95 latency (ms)",
            "legacy_or_config": o["implementation"],
            "value": f"{o['median_ms']:.2f} / {o['p95_ms']:.2f} (n={o['n']})",
        })

    consolidated = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": adv.get("seed"),
        "hypothesis_version": adv.get("hypothesis_version"),
        "adversarial": {
            "base_configurations": base_cfgs,
            "mutation_summary": mut_sum,
            "mutants": mutants,
        },
        "atomic": {
            "failure_injection": fail,
            "retry": retry,
            "concurrency": conc,
            "version_and_risk": vr,
            "audit_integrity": audit,
            "transaction_overhead": ov,
        },
        "paper_table": paper_rows,
    }
    (BASE / "consolidated_results.json").write_text(json.dumps(consolidated, indent=2), encoding="utf-8")
    with (BASE / "consolidated_results.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["part", "item", "metric", "legacy_or_config", "value"])
        w.writeheader()
        w.writerows(paper_rows)

    # Compact paper-ready table. The full metric list stays in the CSV/JSON.
    bmap = {b["config"]: b for b in base_cfgs}
    def cfg_row(key):
        b = bmap.get(key, {})
        return (f"{b.get('sequence_violation_rate', 0) * 100:.1f}% ({b.get('sequences_with_violation', 0)}/{b.get('sequences', 0)})",
                f"{b.get('legitimate_rejection_rate', 0) * 100:.1f}% ({b.get('legitimate_ops_rejected', 0)}/{b.get('legitimate_ops', 0)})",
                f"{b.get('sql_kinds_failed', 0)}/{b.get('sql_kinds_total', 0)}",
                "yes" if b.get("concurrency_failed") else "no")
    lines = [
        "| Evaluation | Configuration / implementation | Measured result |",
        "|---|---|---|",
    ]
    for key, label in (("A_app_only", "A: app checks only"),
                       ("B_trigger_only", "B: trigger only (direct SQL)"),
                       ("C_app_lock", "C: app checks + row lock"),
                       ("D_full", "D: full (app + lock + trigger)")):
        v, lr, sql, conc_flag = cfg_row(key)
        lines.append(f"| Generated adversarial sequences (100) | {label} | violations {v}; legitimate rejected {lr}; SQL attacks allowed {sql}; concurrency defect {conc_flag} |")
    lines.append(f"| Mutation testing (16 one-at-a-time weakenings) | 12 DB + 4 app mutants | detected {mut_sum.get('detected', 0)}/{mut_sum.get('total', 0)} ({mut_sum.get('detection_rate', 0) * 100:.1f}%) |")
    lf, af = fail["legacy"], fail["atomic"]
    lines.append(f"| Failure injection (5 trials x stage) | legacy vs atomic | inconsistent states {lf['inconsistent_trials']}/{lf['trials']} vs {af['inconsistent_trials']}/{af['trials']} |")
    lr, ar = retry["legacy"], retry["atomic"]
    lines.append(f"| Retry after failure | legacy vs atomic | still inconsistent {lr['final_inconsistent']}/{lr['trials']} vs {ar['final_inconsistent']}/{ar['trials']} |")
    lc, ac = conc["legacy"], conc["atomic"]
    lines.append(f"| Concurrent final approvals (12 and 50 threads) | legacy vs atomic | duplicate decisions {lc['duplicate_decisions']} vs {ac['duplicate_decisions']}; inconsistent trials {lc['inconsistent']} vs {ac['inconsistent']} of {lc['trials']} |")
    lv, av = vr["legacy"], vr["atomic"]
    lines.append(f"| Stale approvals over a new version | legacy vs atomic | authorized {lv['stale_approvals_authorized']}/{lv['stale_approval_trials']} vs {av['stale_approvals_authorized']}/{av['stale_approval_trials']} |")
    lines.append(f"| Stale risk findings shown | legacy vs atomic | {lv['stale_risk_findings_shown']} vs {av['stale_risk_findings_shown']} |")
    lines.append(f"| Risk gate with open critical finding | legacy vs atomic | unsafe approvals {lv['unsafe_approvals_with_blocking_risk']}/{lv['risk_gate_trials']} vs {av['unsafe_approvals_with_blocking_risk']}/{av['risk_gate_trials']} |")
    lines.append(f"| Audit integrity | all probes | chain valid {audit['chain_valid']}; duplicate approvals {audit['duplicate_audit_approvals']}; orphan entries {audit['orphan_audit_entries_pending_approval']} |")
    lo = next(o for o in ov["success"] if o["implementation"] == "legacy")
    ao = next(o for o in ov["success"] if o["implementation"] == "atomic")
    lrb = next(o for o in ov["rollback"] if o["implementation"] == "legacy")
    arb = next(o for o in ov["rollback"] if o["implementation"] == "atomic")
    lines.append(f"| Transaction latency (ms) | legacy vs atomic | success median/p95 {lo['median_ms']:.2f}/{lo['p95_ms']:.2f} vs {ao['median_ms']:.2f}/{ao['p95_ms']:.2f}; rollback median/p95 {lrb['median_ms']:.2f}/{lrb['p95_ms']:.2f} vs {arb['median_ms']:.2f}/{arb['p95_ms']:.2f} |")
    (BASE / "paper_table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Figures
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        if base_cfgs:
            labels = [b["config"].split("_")[0] for b in base_cfgs]
            vr_pct = [b["sequence_violation_rate"] * 100 for b in base_cfgs]
            fr_pct = [b["legitimate_rejection_rate"] * 100 for b in base_cfgs]
            sql_allowed = [b["sql_kinds_failed"] for b in base_cfgs]
            x = range(len(labels))
            fig, axes = plt.subplots(1, 2, figsize=(9, 3.4))
            w = 0.38
            axes[0].bar([i - w / 2 for i in x], vr_pct, w, label="Invariant-violation rate", color="#c0392b")
            axes[0].bar([i + w / 2 for i in x], fr_pct, w, label="Legitimate rejection rate", color="#2980b9")
            axes[0].set_xticks(list(x)); axes[0].set_xticklabels(labels)
            axes[0].set_ylabel("% of generated sequences / operations")
            axes[0].set_title("Hypothesis-generated sequences")
            axes[0].legend(fontsize=8)
            axes[1].bar(list(x), sql_allowed, color="#8e44ad")
            axes[1].set_xticks(list(x)); axes[1].set_xticklabels(labels)
            axes[1].set_ylabel("Attack kinds allowed (of 15)")
            axes[1].set_title("Direct-SQL attack suite")
            for i, v in enumerate(sql_allowed):
                axes[1].text(i, v + 0.2, str(v), ha="center", fontsize=8)
            fig.tight_layout()
            fig.savefig(FIG / "fig_adversarial_configs.png", dpi=180)
            plt.close(fig)

        if mutants:
            # Evidence strength per mutant: DB mutants show SQL attack kinds
            # exposing the defect; app mutants show app-level properties failed.
            db_m = [m for m in mutants if m["kind"] == "db"]
            app_m = [m for m in mutants if m["kind"] == "app"]
            fig, axes = plt.subplots(1, 2, figsize=(11, max(3.4, 0.32 * max(len(db_m), len(app_m)) + 1.5)))
            if db_m:
                names = [m["id"] for m in db_m][::-1]
                vals = [len(m["sql_failed_kinds"]) for m in db_m][::-1]
                colors = ["#16a085" if m["detected"] else "#c0392b" for m in db_m][::-1]
                axes[0].barh(names, vals, color=colors)
                axes[0].set_xlabel("SQL attack kinds exposing the weakened protection")
                axes[0].set_title("DB mutants (config D_full)")
                for i, (m, v) in enumerate(zip(db_m[::-1], vals)):
                    if m["detected"]:
                        axes[0].text(v + 0.15, i, "detected", va="center", fontsize=7)
            if app_m:
                names = [m["id"] for m in app_m][::-1]
                vals = [sum(1 for k in ("app_failed", "edges_failed", "concurrency_failed") if m.get(k)) for m in app_m][::-1]
                colors = ["#16a085" if m["detected"] else "#c0392b" for m in app_m][::-1]
                axes[1].barh(names, vals, color=colors)
                axes[1].set_xlim(0, 3.4)
                axes[1].set_xlabel("Failing app-level properties (app / edges / concurrency)")
                axes[1].set_title("App mutants (config C_app_lock, differential)")
                for i, (m, v) in enumerate(zip(app_m[::-1], vals)):
                    axes[1].text(v + 0.08, i, "detected" if m["detected"] else "missed", va="center", fontsize=7)
            fig.tight_layout()
            fig.savefig(FIG / "fig_mutation_detection.png", dpi=180)
            plt.close(fig)

        # Failure-injection inconsistency by stage.
        from collections import defaultdict
        stage_counts = defaultdict(lambda: {"legacy": [0, 0], "atomic": [0, 0]})
        for r in atomic.get("failure_rows", []):
            d = stage_counts[r["failure_stage"]]
            d[r["implementation"]][0] += 1 if r["inconsistent"] else 0
            d[r["implementation"]][1] += 1
        stages = ["none", "after_decide", "after_audit", "after_tracking", "before_commit"]
        stages = [s for s in stages if s in stage_counts]
        x = range(len(stages))
        fig, ax = plt.subplots(figsize=(8.5, 3.4))
        w = 0.38
        for j, impl in enumerate(("legacy", "atomic")):
            rates = [
                (stage_counts[s][impl][0] / stage_counts[s][impl][1] * 100)
                if stage_counts[s][impl][1] else 0 for s in stages
            ]
            ax.bar([i + (j - 0.5) * w for i in x], rates, w, label=impl,
                   color="#c0392b" if impl == "legacy" else "#27ae60")
        ax.set_xticks(list(x)); ax.set_xticklabels(stages)
        ax.set_ylabel("Inconsistent finalization trials (%)")
        ax.set_title("Injected failures: legacy vs atomic finalization")
        ax.legend()
        fig.tight_layout()
        fig.savefig(FIG / "fig_atomic_failures.png", dpi=180)
        plt.close(fig)

        # Transaction overhead.
        fig, ax = plt.subplots(figsize=(7.5, 3.3))
        labels = ["success median", "success p95", "rollback median", "rollback p95"]
        legacy_vals = [
            next(o for o in ov["success"] if o["implementation"] == "legacy")["median_ms"],
            next(o for o in ov["success"] if o["implementation"] == "legacy")["p95_ms"],
            next(o for o in ov["rollback"] if o["implementation"] == "legacy")["median_ms"],
            next(o for o in ov["rollback"] if o["implementation"] == "legacy")["p95_ms"],
        ]
        atomic_vals = [
            next(o for o in ov["success"] if o["implementation"] == "atomic")["median_ms"],
            next(o for o in ov["success"] if o["implementation"] == "atomic")["p95_ms"],
            next(o for o in ov["rollback"] if o["implementation"] == "atomic")["median_ms"],
            next(o for o in ov["rollback"] if o["implementation"] == "atomic")["p95_ms"],
        ]
        x = range(len(labels)); w = 0.38
        ax.bar([i - w / 2 for i in x], legacy_vals, w, label="legacy", color="#c0392b")
        ax.bar([i + w / 2 for i in x], atomic_vals, w, label="atomic (single commit)", color="#27ae60")
        ax.set_xticks(list(x)); ax.set_xticklabels(labels, fontsize=8)
        ax.set_ylabel("Latency (ms)")
        ax.set_title("Transaction latency (same disposable DB)")
        ax.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(FIG / "fig_transaction_overhead.png", dpi=180)
        plt.close(fig)

        # Version / risk consistency.
        fig, ax = plt.subplots(figsize=(7.5, 3.3))
        labels = ["Stale approval authorized (%)", "Stale risk finding shown (%)", "Unsafe risk approval (%)"]
        def pct(a, n):
            return (a / n * 100) if n else 0
        lv = vr["legacy"]; av = vr["atomic"]
        legacy_vals = [
            pct(lv["stale_approvals_authorized"], lv["stale_approval_trials"]),
            pct(lv["stale_risk_findings_shown"], lv["risk_payload_trials"]),
            pct(lv["unsafe_approvals_with_blocking_risk"], lv["risk_gate_trials"]),
        ]
        atomic_vals = [
            pct(av["stale_approvals_authorized"], av["stale_approval_trials"]),
            pct(av["stale_risk_findings_shown"], av["risk_payload_trials"]),
            pct(av["unsafe_approvals_with_blocking_risk"], av["risk_gate_trials"]),
        ]
        x = range(len(labels)); w = 0.38
        ax.bar([i - w / 2 for i in x], legacy_vals, w, label="legacy", color="#c0392b")
        ax.bar([i + w / 2 for i in x], atomic_vals, w, label="improved", color="#27ae60")
        ax.set_xticks(list(x)); ax.set_xticklabels(labels, fontsize=8)
        ax.set_ylabel("% of scenario trials")
        ax.set_title("Stale-version and risk-consistency checks")
        ax.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(FIG / "fig_version_risk.png", dpi=180)
        plt.close(fig)
        print("figures written:", sorted(p.name for p in FIG.glob("*.png")))
    except Exception as exc:  # noqa: BLE001
        print("figure generation failed:", exc)

    print("consolidated table rows:", len(paper_rows))
    print("mutation:", mut_sum)
    print("failure:", {k: fail[k]["inconsistent_trials"] for k in fail},
          "trials:", {k: fail[k]["trials"] for k in fail})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
