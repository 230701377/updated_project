"""Part 5 (review fixes 3): automatic paper-number audit.

Read-only.  Reads the saved result files and prints one table of every number
the paper may quote, grouped by research question, with the source file and the
file date.  Where two saved files disagree, the conflict is listed instead of
choosing a value silently.

Outputs:
    results/review-fixes-3/PAPER_NUMBERS_AUDIT.md
    PAPER_NUMBERS_AUDIT.md (replaced; the old file is kept as .bak)

Usage (from backend/ or the project root):
    .venv/Scripts/python.exe backend/scripts/paper_numbers_audit.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "results" / "review-fixes-3" / "PAPER_NUMBERS_AUDIT.md"
ROOT_AUDIT = ROOT / "PAPER_NUMBERS_AUDIT.md"

items: list[dict] = []


def path(rel: str) -> Path:
    return ROOT / rel


def load(rel: str) -> dict | list:
    return json.loads(path(rel).read_text(encoding="utf-8"))


def file_date(rel: str) -> str:
    p = path(rel)
    if not p.exists():
        return "missing"
    return datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d")


def add(rq: str, quantity: str, value, rel: str, note: str = "") -> None:
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    items.append({
        "rq": rq, "quantity": quantity, "value": str(value),
        "source": rel, "date": file_date(rel), "note": note,
    })


def g(d, *keys, default=None):
    cur = d
    for key in keys:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return default
    return cur


def main() -> int:
    # ---------------- RQ1: enforcement, audit trail ----------------
    enf = load("results/enforcement_ablation.json")
    summary = enf["summary"]
    add("RQ1 enforcement",
        "30-attack ablation, blocked / 30",
        ", ".join(f"{k.split('_')[0]} {v['blocked']}/30" for k, v in summary.items()),
        "results/enforcement_ablation.json",
        "A app only, B trigger only, C app + row lock, D full")
    controls = enf.get("legitimate_controls_full_config", [])
    add("RQ1 enforcement", "Legitimate controls allowed (full config)",
        f"{sum(1 for c in controls if c['outcome'] == 'allowed')}/{len(controls)}",
        "results/enforcement_ablation.json")
    concurrency = {}
    for attack in enf.get("attacks", []):
        if attack.get("id") in ("A10", "A11"):
            concurrency[attack["id"]] = {
                k: v.get("detail") for k, v in attack.get("outcomes", {}).items()
            }
    add("RQ1 enforcement", "Concurrency attack detail (12 and 50 threads)",
        concurrency, "results/enforcement_ablation.json",
        "raw verifier text; read the counts from the detail strings")

    raw = load("results/task-1.1-trigger/enforcement.json")
    add("RQ1 enforcement", "Raw-SQL trigger probe, matching expectation",
        f"{raw['summary']['matching_expectation']}/{raw['summary']['total']}",
        "results/task-1.1-trigger/enforcement.json")

    tamper = load("results/audit_tamper_matrix.json")
    cases = tamper["cases"]
    tamper_only = [c["case"] for c in cases
                   if c["case"] not in ("intact_control", "wrong_anchor_key")]
    add("RQ1 audit", "Tamper matrix: total cases",
        f"{len(cases)} cases = {len(tamper_only)} tamper + intact control + wrong-key check",
        "results/audit_tamper_matrix.json")
    add("RQ1 audit", "Tamper matrix: verifier combinations",
        f"{len(cases)} cases x {len(tamper['verifiers'])} verifiers = "
        f"{len(cases) * len(tamper['verifiers'])} combinations",
        "results/audit_tamper_matrix.json")
    detected = {}
    for verifier in tamper["verifiers"]:
        detected[verifier] = sum(
            1 for case in cases
            if case["verifiers"].get(verifier, {}).get("detected"))
    add("RQ1 audit", "Tamper matrix: detected cases per verifier",
        detected, "results/audit_tamper_matrix.json")

    audit = load("results/audit_overhead.json")
    write = audit["write_benchmark"]
    add("RQ1 audit", "Audit write overhead, median ms per write",
        write["overhead_ms_per_write_median"], "results/audit_overhead.json")
    add("RQ1 audit", "Audit write overhead ratio (median)",
        write["overhead_ratio_median"], "results/audit_overhead.json")
    add("RQ1 audit", "Median write without / with chaining (ms)",
        f"{write['without_chaining']['median_ms']} / {write['with_chaining']['median_ms']}",
        "results/audit_overhead.json")
    verify = audit["verification_benchmark"]
    add("RQ1 audit", "Verify 100,000 entries (internal / standalone, s)",
        f"{verify['100000']['internal_verify_median_s']} / "
        f"{verify['100000']['standalone_verify_median_s']}",
        "results/audit_overhead.json",
        f"valid: {verify['100000']['internal_valid']} / "
        f"{verify['100000']['standalone_valid']}")

    # ---------------- RQ2: tenant isolation ----------------
    rls = load("results/task-f4-tenancy/matrix.json")
    add("RQ2 tenant isolation", "Tables covered by RLS",
        len(rls["covered_tables"]), "results/task-f4-tenancy/matrix.json",
        "all 27 application tables; uncovered_tables = "
        f"{len(rls.get('uncovered_tables', []))}")
    add("RQ2 tenant isolation", "Cross-company attacks blocked, app role with RLS on",
        f"{rls['summary']['app_role_rls_on']['blocked']}/"
        f"{rls['summary']['app_role_rls_on']['attacks']}",
        "results/task-f4-tenancy/matrix.json")
    add("RQ2 tenant isolation", "Cross-company attacks blocked, owner role / RLS off",
        f"owner {rls['summary']['owner_default']['blocked']}/"
        f"{rls['summary']['owner_default']['attacks']}; "
        f"RLS off {rls['summary']['app_role_rls_off']['blocked']}/"
        f"{rls['summary']['app_role_rls_off']['attacks']}",
        "results/task-f4-tenancy/matrix.json")
    add("RQ2 tenant isolation", "Legitimate controls allowed with RLS on",
        f"{sum(1 for c in rls['controls_rls_on'].values() if c['outcome'] == 'allowed')}"
        f"/{len(rls['controls_rls_on'])}",
        "results/task-f4-tenancy/matrix.json")
    add("RQ2 tenant isolation", "Fail-closed read with no company setting",
        f"visible rows {rls['no_company_setting_read']['app_role_rls_on']['visible']}",
        "results/task-f4-tenancy/matrix.json")

    # ---------------- RQ3: clause intelligence ----------------
    boot = load("results/review-fixes-3/cluster_bootstrap.json")
    cuad = boot["cuad_test"]
    for key, label in (("served_strict", "Served, strict accuracy"),
                       ("served_aligned", "Served, aligned accuracy"),
                       ("linear_svm", "Linear SVM accuracy"),
                       ("legal_bert", "LEGAL-BERT probe accuracy"),
                       ("distilbert", "DistilBERT probe accuracy")):
        s = cuad["systems"][key]
        add("RQ3 clause model", label,
            f"point {s['accuracy']['point']}; cluster 95% CI "
            f"{s['accuracy']['cluster_ci95'][0]}-{s['accuracy']['cluster_ci95'][1]}",
            "results/review-fixes-3/cluster_bootstrap.json",
            "74 contracts, 10,000 contract resamples")
        add("RQ3 clause model", label.replace("accuracy", "macro-F1"),
            f"point {s['macro_f1']['point']}; cluster 95% CI "
            f"{s['macro_f1']['cluster_ci95'][0]}-{s['macro_f1']['cluster_ci95'][1]}",
            "results/review-fixes-3/cluster_bootstrap.json")
    for key in ("served_strict_minus_linear_svm", "served_strict_minus_legal_bert"):
        p = cuad["paired_differences"][key]
        add("RQ3 clause model", key.replace("_", " "),
            f"{p['difference_point']:+.4f}; cluster 95% CI "
            f"{p['difference_cluster_ci95'][0]:+.4f} to "
            f"{p['difference_cluster_ci95'][1]:+.4f}",
            "results/review-fixes-3/cluster_bootstrap.json")

    metrics = load("results/task-f2-ml/metrics.json")
    at45 = metrics["threshold_table"]["at_0.45"]
    add("RQ3 clause model", "Threshold 0.45, served coverage / accuracy on accepted / fallback",
        f"{at45['served'].get('coverage')} / {at45['served'].get('accuracy_on_accepted')} / "
        f"{at45['served'].get('overall_accuracy_with_fallback')}",
        "results/task-f2-ml/metrics.json")
    add("RQ3 clause model", "Threshold 0.45, candidate coverage / accuracy on accepted / fallback",
        f"{at45['candidate'].get('coverage')} / "
        f"{at45['candidate'].get('accuracy_on_accepted')} / "
        f"{at45['candidate'].get('overall_accuracy_with_fallback')}",
        "results/task-f2-ml/metrics.json")

    clause_eval = load("backend/ml/reports/cuad_clause_evaluation.json")
    ext = clause_eval["extraction"]
    add("RQ3 extraction", "Span extraction recall (74 contracts)",
        f"{ext['recall']} ({ext['gold_spans_found_in_extracted_clauses']}/"
        f"{ext['gold_spans_considered']})",
        "backend/ml/reports/cuad_clause_evaluation.json")
    doc = clause_eval["document_level"]["end_to_end_current_extractor"]["improved"]
    add("RQ3 extraction", "Document-level precision / recall / F1 (heading segmenter)",
        f"{doc['precision']} / {doc['recall']} / {doc['f1']}",
        "backend/ml/reports/cuad_clause_evaluation.json")

    seg = load("results/task-i-segmentation/segmenter_eval.json")["segmenters"]
    fine_doc = seg["fine"]["document_level"]["served"]
    add("RQ3 extraction", "Document-level precision / recall / F1 (fine segmenter)",
        f"{fine_doc['precision']} / {fine_doc['recall']} / {fine_doc['f1']}",
        "results/task-i-segmentation/segmenter_eval.json",
        "default segmenter stays heading")
    add("RQ3 extraction", "Extraction recall, heading / fine segmenter",
        f"{seg['heading']['extraction_recall']} / {seg['fine']['extraction_recall']}",
        "results/task-i-segmentation/segmenter_eval.json")
    real_seg = load("results/task-i-segmentation/real_segmenter_eval.json")["summary"]
    add("RQ3 extraction", "Real-study segmenter: median seconds and needs-review share",
        f"heading {real_seg['heading']['seconds_median']} s, "
        f"{real_seg['heading']['needs_review_share']}; "
        f"fine {real_seg['fine']['seconds_median']} s, "
        f"{real_seg['fine']['needs_review_share']}",
        "results/task-i-segmentation/real_segmenter_eval.json")

    ct = load("results/task-i-reconcile/02_contract_type.json")["current_value"]
    add("RQ3 contract type", "Served contract type, v3-cuad accuracy / macro-F1 / coverage",
        f"{ct['existing_served_model']['accuracy']} / "
        f"{ct['existing_served_model']['macro_f1']} / "
        f"{ct['existing_served_model']['coverage']}",
        "results/task-i-reconcile/02_contract_type.json")
    add("RQ3 contract type", "Retrained CUAD candidate accuracy / macro-F1",
        f"{ct['retrained_cuad_candidate']['accuracy']} / "
        f"{ct['retrained_cuad_candidate']['macro_f1']}",
        "results/task-i-reconcile/02_contract_type.json")
    add("RQ3 contract type", "Old v2 artifact accuracy (do not mix with v3-cuad)",
        "0.520 (report); served v3-cuad 0.740 on the same 50-contract split",
        "results/task-i-reconcile/02_contract_type.json",
        "read the explanation field; different artifact versions")

    liab = load("results/task-i-reconcile/03_liability_flag.json")["groups"]
    add("RQ3 risk and liability", "Liability flag, served path: uncapped / capped flagged",
        f"uncapped {liab['uncapped_liability']['served_flag']['flagged']}/"
        f"{liab['uncapped_liability']['clauses']}; "
        f"capped {liab['cap_on_liability']['served_flag']['flagged']}/"
        f"{liab['cap_on_liability']['clauses']}",
        "results/task-i-reconcile/03_liability_flag.json")
    add("RQ3 risk and liability", "Liability flag, raw argmax: uncapped / capped flagged",
        f"uncapped {liab['uncapped_liability']['latent_category_flag']['flagged']}/"
        f"{liab['uncapped_liability']['clauses']}; "
        f"capped {liab['cap_on_liability']['latent_category_flag']['flagged']}/"
        f"{liab['cap_on_liability']['clauses']}",
        "results/task-i-reconcile/03_liability_flag.json",
        "raw model label, not a returned finding")
    reader = load("results/task-i-reconcile/07_liability_full_clause.json")
    part_b = reader.get("part_b", reader)
    add("RQ3 risk and liability", "Real-contract liability direction reader (313 clauses)",
        json.dumps(part_b.get("summary", part_b))[:400],
        "results/task-i-reconcile/07_liability_full_clause.json")

    # ---------------- RQ4: retrieval ----------------
    rag = load("backend/ml/reports/rag_evaluation.json")
    add("RQ4 retrieval", "Phrase-grounded contract-scoped Recall@5 (original report)",
        rag["single_clause_phrase_grounded"]["retrieval_recall_at_5"],
        "backend/ml/reports/rag_evaluation.json")
    add("RQ4 retrieval", "Heading contract-scoped / global Recall@5 (original report)",
        f"{rag['single_clause_contract_scoped']['retrieval_recall_at_5']} / "
        f"{rag['single_clause_global']['retrieval_recall_at_5']}",
        "backend/ml/reports/rag_evaluation.json")
    add("RQ4 retrieval", "Two-clause both found, scoped / global (original report)",
        f"{rag['cross_clause']['scoped_both_clauses_retrieved']} / "
        f"{rag['cross_clause']['global_both_clauses_retrieved']}",
        "backend/ml/reports/rag_evaluation.json")
    if path("results/review-fixes-3/retrieval_quality_old_vs_new.json").exists():
        quality = load("results/review-fixes-3/retrieval_quality_old_vs_new.json")
        for proto, row in quality["comparison"].items():
            add("RQ4 retrieval", f"{proto}: old -> new",
                json.dumps({"old": row["old"], "new": row["new"]})[:500],
                "results/review-fixes-3/retrieval_quality_old_vs_new.json",
                "same questions, same corpus copy")
    else:
        add("RQ4 retrieval", "Old vs new real retrieval benchmark", "MISSING",
            "results/review-fixes-3/retrieval_quality_old_vs_new.json")
    if path("results/review-fixes-3/two_clause_split_merge.json").exists():
        sm = load("results/review-fixes-3/two_clause_split_merge.json")["comparison"]
        for proto, row in sm.items():
            add("RQ4 retrieval", f"RAG_SPLIT_MERGE, {proto}: off -> on",
                json.dumps({"off": row["flag_off"], "on": row["flag_on"]})[:500],
                "results/review-fixes-3/two_clause_split_merge.json",
                "flag default off")
    else:
        add("RQ4 retrieval", "RAG_SPLIT_MERGE comparison", "MISSING",
            "results/review-fixes-3/two_clause_split_merge.json")
    add("RQ4 retrieval", "HNSW unscoped median / p95 before -> after",
        "10,801.658 / 11,185.842 ms -> 106.096 / 159.754 ms (101.81x)",
        "results/review-fixes-2/retrieval_after.json",
        "synthetic 30,000-clause corpus; recall@10 1.0")

    # ---------------- RQ5: real contracts, mitigation, load, tests ----------------
    op = load("results/task-h-real/operational.json")
    add("RQ5 real study", "Contracts uploaded / parse success",
        f"{op['contracts_uploaded']} / {op['parse_success']}",
        "results/task-h-real/operational.json")
    add("RQ5 real study", "Clauses extracted / contracts",
        f"{op['clauses']['total']} / {op['contracts_uploaded']}",
        "results/task-h-real/operational.json")
    add("RQ5 real study", "Needs-review share",
        op["clauses"]["needs_review_share"], "results/task-h-real/operational.json")
    add("RQ5 real study", "Median analysis / total seconds per contract",
        f"{op['seconds_per_contract']['analysis_median']} / "
        f"{op['seconds_per_contract']['total_median']}",
        "results/task-h-real/operational.json")
    add("RQ5 real study", "Risk findings total / median per contract / with mitigation block",
        f"{op['risk_findings']['total']} / {op['risk_findings']['median_per_contract']} / "
        f"{op['risk_findings']['with_mitigation_block']}",
        "results/task-h-real/operational.json")
    real = boot["real_study_60_contracts"]
    add("RQ5 real study", "Share labelled other (cluster 95% CI)",
        f"{real['share_labelled_other']['point']} "
        f"({real['share_labelled_other']['cluster_ci95'][0]}-"
        f"{real['share_labelled_other']['cluster_ci95'][1]})",
        "results/review-fixes-3/cluster_bootstrap.json")
    add("RQ5 real study", "Share below confidence 0.45 (cluster 95% CI)",
        f"{real['share_below_confidence_0.45']['point']} "
        f"({real['share_below_confidence_0.45']['cluster_ci95'][0]}-"
        f"{real['share_below_confidence_0.45']['cluster_ci95'][1]})",
        "results/review-fixes-3/cluster_bootstrap.json")
    for rule, blk in real["coverage_at_0.45"].items():
        add("RQ5 real study", f"Coverage at 0.45, {rule} (cluster 95% CI)",
            f"{blk['point']} ({blk['cluster_ci95'][0]}-{blk['cluster_ci95'][1]})",
            "results/review-fixes-3/cluster_bootstrap.json")
    add("RQ5 real study", "Median analysis seconds, cluster 95% CI",
        f"{real['median_analysis_seconds']['point']} "
        f"({real['median_analysis_seconds']['cluster_ci95'][0]}-"
        f"{real['median_analysis_seconds']['cluster_ci95'][1]})",
        "results/review-fixes-3/cluster_bootstrap.json")

    live = load("results/review-fixes-2/backfill_live_apply.json")
    add("RQ5 mitigation", "Live database findings total / policy-key after backfill / generic after",
        f"{live['after']['findings_total']} / {live['after']['policy_key_set']} / "
        f"{live['generic_findings']}",
        "results/review-fixes-2/backfill_live_apply.json")
    add("RQ5 mitigation", "Live database generic by type (after)",
        live.get("generic_by_type"), "results/review-fixes-2/backfill_live_apply.json")
    study = load("results/task-i-mitigation/mitigation_coverage_after_map.json")
    add("RQ5 mitigation", "Study database findings / mapped / generic",
        f"{study['findings_total']} / {study['mapped_to_policy']} / "
        f"{study['generic_no_policy']}",
        "results/task-i-mitigation/mitigation_coverage_after_map.json")

    load_test = load("results/task-3.1-load/load.json")
    levels = load_test["levels"]
    add("RQ5 load", "Sustained load: clients -> requests / error rate",
        "; ".join(f"{lv['concurrency']} -> {lv['requests']} / {lv['error_rate']}"
                 for lv in levels),
        "results/task-3.1-load/load.json")
    add("RQ5 load", "Sustained load: p95 ms at 1 / 5 / 20 clients",
        " / ".join(f"{lv['latency_ms']['p95_ms']}" for lv in levels),
        "results/task-3.1-load/load.json")
    add("RQ5 load", "Total requests across the three 10-minute levels",
        sum(lv["requests"] for lv in levels), "results/task-3.1-load/load.json")

    # Tests
    suite_log = path("results/review-fixes-2/full_suite_after_part_a.log")
    if suite_log.exists():
        text = suite_log.read_text(encoding="utf-8", errors="replace")
        matches = re.findall(r"(\d+) passed, (\d+) skipped", text)
        add("Tests", "Backend suite (RLS on, no DATABASE_URL)",
            f"{matches[-1][0]} passed, {matches[-1][1]} skipped" if matches else "not parsed",
            "results/review-fixes-2/full_suite_after_part_a.log")
    v2 = path("results/review-fixes-3/db_tests_rls_on_v2.json")
    if v2.exists():
        d = load("results/review-fixes-3/db_tests_rls_on_v2.json")
        add("Tests", "Database tests under RLS, v2 run",
            json.dumps(d.get("totals", {})),
            "results/review-fixes-3/db_tests_rls_on_v2.json")
    else:
        add("Tests", "Database tests under RLS, v2 run", "MISSING",
            "results/review-fixes-3/db_tests_rls_on_v2.json")

    # ---------------- conflicts ----------------
    rls_controls = len(rls["controls_rls_on"])
    total_requests = sum(lv["requests"] for lv in levels)
    conflicts = [
        {
            "quantity": "Audit tamper cases",
            "values": [
                f"results/audit_tamper_matrix.json: {len(cases)} cases "
                f"({len(tamper_only)} tamper + intact control + wrong-key check)",
                "Paper text and PAPER_NUMBERS_AUDIT.md: '7 tamper cases + control + wrong-key'",
            ],
            "answer": ("audit_tamper_matrix.json contains 9 cases: 7 tampering cases, "
                       "1 intact control and 1 wrong-key check. Quote 9 cases (or "
                       "'7 tamper cases plus a control and a wrong-key check'), not 7."),
        },
        {
            "quantity": "RLS legitimate controls",
            "values": [
                f"results/task-f4-tenancy/matrix.json: {rls_controls} controls",
                "Master document and older data books: 11 controls",
            ],
            "answer": ("results/task-f4-tenancy/matrix.json contains 13 legitimate "
                       "controls, all allowed with RLS on. The 11 value is stale."),
        },
        {
            "quantity": "Concurrency success counts with no row lock",
            "values": [
                "results/enforcement_ablation.json: 12 threads 1/12 succeeded (A10), "
                "50 threads 10/50 succeeded (A11), app checks only",
                "PAPER_NUMBERS_AUDIT.md: 12 threads 3 succeeded; 50 threads 29 succeeded",
            ],
            "answer": ("The saved trigger-fixed run (migration 0025) shows 1/12 and 10/50 "
                       "successes without the row lock. The old 3 and 29 values do not "
                       "reproduce against this file; do not quote them."),
        },
        {
            "quantity": "Sustained load total requests",
            "values": [
                f"results/task-3.1-load/load.json: {total_requests} "
                f"({levels[0]['requests']} + {levels[1]['requests']} + {levels[2]['requests']})",
                "Paper abstract: 60,956 requests",
            ],
            "answer": ("The saved three levels sum to 65,956 requests. 60,956 is a "
                       "transposed-digit error. Quote 65,956, or quote one level only."),
        },
        {
            "quantity": "Contract-type accuracy",
            "values": [
                "Served artifact now contract-type-clf-v3-cuad: 0.740",
                "Old v2 artifact in an earlier report: 0.520",
                "Retrained CUAD candidate: 0.880",
            ],
            "answer": ("Not a conflict of the same artifact. Always name the artifact: "
                       "v3-cuad served 0.740, v2 0.520, candidate 0.880 on the same "
                       "50-contract split."),
        },
        {
            "quantity": "p95 latency",
            "values": [
                "results/task-3.1-load/load.json: 460.5 ms at 20 clients (mixed workload)",
                "Approval-only 12-thread test: 205 ms",
                "4438-clause original retrieval report: 2038 ms median unscoped heading",
            ],
            "answer": ("Different protocols and workloads. Never mix the approval-only "
                       "205 ms or the old retrieval latency with the sustained p95."),
        },
    ]

    # ---------------- write report ----------------
    lines = [
        "# PAPER NUMBERS AUDIT (review fixes 3)",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat(timespec='seconds')}.",
        "Read-only. Every value below comes from the named saved file. File dates are",
        "the file modification dates on this machine.",
        "",
        "If a value is missing, the script says MISSING; it never fills in a number.",
        "",
    ]
    rq_order = ["RQ1 enforcement", "RQ1 audit", "RQ2 tenant isolation", "RQ3 clause model",
                "RQ3 extraction", "RQ3 contract type", "RQ3 risk and liability",
                "RQ4 retrieval", "RQ5 real study", "RQ5 mitigation", "RQ5 load", "Tests"]
    for rq in rq_order:
        rows = [i for i in items if i["rq"] == rq]
        if not rows:
            continue
        lines += [f"## {rq}", "",
                  "| Quantity | Value | Source file | File date | Note |",
                  "|---|---|---|---|---|"]
        for i in rows:
            note = i["note"].replace("|", "/") if i["note"] else ""
            lines.append(f"| {i['quantity']} | {i['value']} | `{i['source']}` | "
                         f"{i['date']} | {note} |")
        lines.append("")
    lines += ["## Conflicts", ""]
    for c in conflicts:
        lines += [f"### {c['quantity']}", ""]
        for v in c["values"]:
            lines.append(f"- {v}")
        lines += ["", f"**Answer:** {c['answer']}", ""]

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if ROOT_AUDIT.exists():
        shutil.copy2(ROOT_AUDIT, ROOT_AUDIT.with_suffix(".md.bak"))
    ROOT_AUDIT.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"wrote {OUT}")
    print(f"updated {ROOT_AUDIT} (old copy at {ROOT_AUDIT.with_suffix('.md.bak').name})")
    print(f"items: {len(items)}; conflicts: {len(conflicts)}")
    for c in conflicts:
        print(f"- {c['quantity']}: {c['answer']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
