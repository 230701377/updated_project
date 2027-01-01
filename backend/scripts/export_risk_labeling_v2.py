"""Build the 120-row blind risk labelling sheet (Task R4).

Sources
-------
* the 60-row draft playbook set (``ml/datasets/risk_eval/dev.jsonl`` and
  ``test.jsonl``; clause excerpts, not expert labels);
* 60 CUAD v1 test-split clauses, stratified by gold clause label, sampled with
  seed 2026.

Outputs in ``results/task-r4-risk/``
------------------------------------
``risk_labeling_120_reviewer1.csv``  blank sheet for reviewer 1
``risk_labeling_120_reviewer2.csv``  identical blank sheet for reviewer 2
``model_output_hidden.csv``          model safe/risky label per row (do not open before labelling)
``playbook_policies.csv``            the 8 active playbook policies from the database
``annotation_guide.md`` / ``.pdf``   instructions and label definitions
``row_sources.csv``                  row_id -> source id (kept separate from the sheet)
``label_options.csv``                the three allowed options

The sheet is shuffled (seed 2026). No draft label is present in the sheet.

Run from backend/:

    .venv/Scripts/python.exe scripts/export_risk_labeling_v2.py
"""
from __future__ import annotations

import csv
import json
import random
import sys
import textwrap
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import text  # noqa: E402

from app.db.session import engine  # noqa: E402
from app.services.ai.ml_risk_engine import get_ml_risk_engine  # noqa: E402

OUT = BACKEND_ROOT.parent / "results" / "task-r4-risk"
RISK_DIR = BACKEND_ROOT / "ml" / "datasets" / "risk_eval"
CUAD = BACKEND_ROOT / "ml" / "datasets" / "cuad_clauses.jsonl"
EXISTING_FINDINGS = BACKEND_ROOT.parent / "results" / "task-2.5-risk" / "model_findings.csv"
SEED = 2026
CUAD_SAMPLE_PLAN = {
    "assignment": 5, "audit_rights": 5, "exclusivity": 5, "governing_law": 4,
    "insurance": 5, "intellectual_property": 6, "limitation_of_liability": 6,
    "non_compete": 5, "non_solicitation": 5, "other": 4, "termination": 5, "warranty": 5,
}
LABEL_OPTIONS = ["safe", "risky", "unclear"]


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def load_policies() -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, name, clause_category, requirement, severity, guidance "
            "FROM risk_playbook_policies WHERE is_active = true ORDER BY clause_category, name"
        )).fetchall()
    return [dict(r._mapping) for r in rows]


def existing_model_labels() -> dict[str, str]:
    labels = {}
    if EXISTING_FINDINGS.exists():
        with EXISTING_FINDINGS.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                sev = (row.get("model_label") or "").strip().lower()
                labels[row["id"]] = "risky" if sev and sev != "none" else "safe"
    return labels


def write_pdf(text_value: str, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.family": "serif", "pdf.fonttype": 42})
    fig = plt.figure(figsize=(8.27, 11.69))
    y = 0.965
    for block in text_value.split("\n"):
        for line in (textwrap.wrap(block, width=95) or [""]):
            fig.text(0.06, y, line, fontsize=8.4, va="top", family="serif")
            y -= 0.0185
        y -= 0.006
    fig.savefig(path, format="pdf", bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    playbook_rows = read_jsonl(RISK_DIR / "dev.jsonl") + read_jsonl(RISK_DIR / "test.jsonl")
    assert len(playbook_rows) == 60, len(playbook_rows)

    cuad_rows = [r for r in read_jsonl(CUAD) if r["split"] == "test"]
    by_label: dict[str, list[dict]] = defaultdict(list)
    for index, row in enumerate(cuad_rows):
        by_label[row["label"]].append({"row": row, "index": index})
    sampled = []
    for label, count in CUAD_SAMPLE_PLAN.items():
        pool = by_label.get(label, [])
        take = min(count, len(pool))
        chosen = rng.sample(pool, take)
        for item in chosen:
            sampled.append((label, item))
    assert len(sampled) == 60, len(sampled)

    policies = load_policies()
    existing = existing_model_labels()
    engine_risk = get_ml_risk_engine()

    items = []
    for row in playbook_rows:
        items.append({
            "source": "playbook_draft_set",
            "source_id": row["id"],
            "split": row.get("split"),
            "topic": row.get("topic"),
            "clause_text": row["excerpt"],
            "model_label": existing.get(row["id"], ""),
            "model_severity": "",
        })
    for label, item in sampled:
        row = item["row"]
        text_value = row["text"].strip()
        if len(text_value) > 2000:
            text_value = text_value[:2000] + " [...]"
        prediction = engine_risk.predict_clause(text_value) if engine_risk.is_trained else None
        model_label = "risky" if prediction is not None else "safe"
        model_severity = getattr(prediction, "severity", "") if prediction is not None else "none"
        items.append({
            "source": "cuad_test_clause",
            "source_id": f"cuad_test_{item['index']}",
            "split": "test",
            "topic": label,
            "clause_text": text_value,
            "model_label": model_label,
            "model_severity": model_severity,
        })

    rng.shuffle(items)
    policy_codes = "|".join(f"P{i + 1}" for i in range(len(policies)))
    header = ["row_id", "clause_text", "playbook_policies", "label", "notes"]

    for copy_name in ("risk_labeling_120_reviewer1.csv", "risk_labeling_120_reviewer2.csv"):
        with (OUT / copy_name).open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            for number, item in enumerate(items, start=1):
                writer.writerow([f"R{number:03d}", item["clause_text"], policy_codes, "", ""])

    with (OUT / "model_output_hidden.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["row_id", "model_label", "model_severity"])
        for number, item in enumerate(items, start=1):
            writer.writerow([f"R{number:03d}", item["model_label"], item["model_severity"]])

    with (OUT / "row_sources.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["row_id", "source", "source_id", "topic"])
        for number, item in enumerate(items, start=1):
            writer.writerow([f"R{number:03d}", item["source"], item["source_id"], item["topic"]])

    with (OUT / "playbook_policies.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["code", "policy_id", "name", "clause_category", "requirement",
                         "severity", "guidance"])
        for i, policy in enumerate(policies, start=1):
            writer.writerow([f"P{i}", policy["id"], policy["name"], policy["clause_category"],
                             policy["requirement"], policy["severity"], policy["guidance"]])

    with (OUT / "label_options.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["option", "meaning"])
        writer.writerow(["safe", "The clause matches the playbook standard protection; no escalation."])
        writer.writerow(["risky", "The clause breaches at least one playbook policy or creates material exposure."])
        writer.writerow(["unclear", "The excerpt does not contain enough context to decide."])

    guide = (
        "RISK LABELLING GUIDE - 120 clauses (two independent reviewers)\n\n"
        "What you do\n"
        "  Open your copy (reviewer1 or reviewer2). For each row read the clause text and "
        "choose one label: safe, risky or unclear. Do not open model_output_hidden.csv "
        "until both reviewers finish.\n\n"
        "The label options\n"
        "  safe    - the clause matches the playbook standard protection; no escalation.\n"
        "  risky   - the clause breaches at least one of the 8 playbook policies below, "
        "or creates material legal exposure that a reviewer must escalate.\n"
        "  unclear - the excerpt alone does not give enough context to decide.\n\n"
        "The 8 playbook policies (codes P1-P8; full text in playbook_policies.csv)\n"
        + "\n".join(
            f"  P{i}: {p['name']} [{p['severity']}] - {p['guidance']}"
            for i, p in enumerate(policies, start=1)
        )
        + "\n\n"
        "Rules\n"
        "  1. Judge the clause as written. Do not assume missing context.\n"
        "  2. A negation reverses meaning (for example 'liability shall not be unlimited' is safe).\n"
        "  3. If unsure, choose unclear and write why in notes. Do not leave the label blank.\n"
        "  4. Use notes for a short reason or a quoted phrase.\n"
        "  5. Do not discuss labels with the other reviewer until both copies are complete.\n\n"
        "What happens next\n"
        "  score_risk_sheet.py computes Cohen's kappa between the two reviewers (with a "
        "bootstrap interval), builds the agreed safe/risky set (disagreements and unclear "
        "rows are excluded and counted), and reports the risk model's precision, recall, "
        "F1 and accuracy with confidence intervals.\n\n"
        "Provenance\n"
        "  The sheet mixes 60 excerpts from the project's draft playbook set (not expert "
        "labels) and 60 CUAD test-split clauses. Mixing is intentional so the labels are not "
        "drawn from only one distribution. Labels from the two reviewers are the ground truth."
    )
    (OUT / "annotation_guide.md").write_text(guide, encoding="utf-8")
    write_pdf(guide, OUT / "annotation_guide.pdf")

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": SEED,
        "rows": len(items),
        "sources": {"playbook_draft_set": 60, "cuad_test_clause": 60},
        "policies": len(policies),
        "label_options": LABEL_OPTIONS,
        "note": "Order shuffled. Draft labels and model output are not in the reviewer sheets.",
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
