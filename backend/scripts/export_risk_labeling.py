"""Export the 60 draft playbook clause rows for independent risk annotation.

Input : backend/ml/datasets/risk_eval/{dev,test}.jsonl (30 + 30 rows)
Output: results/task-2.5-risk/
        risk_labeling.csv   - blank reviewer columns, no model output
        model_findings.csv  - the model's severity/type for the comparison step
        annotation_guide.md and annotation_guide.pdf

The labels are the five playbook severities: critical, high, medium, low, none.
The exported CSV is intentionally blind: the model's finding is in a separate
file so a reviewer cannot anchor on it.
"""
from __future__ import annotations

import csv
import json
import textwrap
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
RISK_DIR = BACKEND_ROOT / "ml" / "datasets" / "risk_eval"
REPORTS = BACKEND_ROOT / "ml" / "reports"
OUT = BACKEND_ROOT.parent / "results" / "task-2.5-risk"

LABELS = ["critical", "high", "medium", "low", "none"]


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def model_labels() -> dict[str, dict]:
    """Model severity/type per row id from the two saved evaluation reports."""
    out = {}
    for split in ("dev", "test"):
        path = REPORTS / f"risk_evaluation_{split}.json"
        if not path.exists():
            continue
        for row in json.loads(path.read_text(encoding="utf-8")).get("rows", []):
            severities = [s for s in (row.get("predicted_severity") or {}).values()]
            rank = {label: i for i, label in enumerate(LABELS)}
            if severities:
                predicted = min(severities, key=lambda s: rank.get(s, 9))
            else:
                predicted = "none"
            out[row["id"]] = {
                "model_label": predicted,
                "model_types": ";".join(row.get("scored_types") or []),
            }
    return out


def guide_text() -> str:
    return (
        "RISK LABEL ANNOTATION GUIDE (one page)\n\n"
        "What you label: one clause excerpt. Choose the single severity that the "
        "organisation's playbook assigns to the clause as written.\n\n"
        "Labels\n"
        "  critical - unlimited or uncapped liability; the exposure has no ceiling.\n"
        "  high     - one-sided indemnity, missing data-protection terms, or a term "
        "that blocks approval until legal resolves it.\n"
        "  medium   - term, audit or exclusivity language that needs legal review "
        "before signature but is not automatically unacceptable.\n"
        "  low      - a minor deviation from the preferred wording; no approval block.\n"
        "  none     - the clause is the standard protection (for example liability is "
        "capped at fees paid); no finding applies.\n\n"
        "Rules\n"
        "  1. Read only the excerpt shown. Do not infer missing context.\n"
        "  2. A negation can reverse the meaning. 'Liability shall not be unlimited' "
        "is none, not critical.\n"
        "  3. Ignore who the clause favours when the exposure itself is capped.\n"
        "  4. If unsure between two labels, choose the lower severity and write the "
        "reason in notes. Do not leave the label blank.\n"
        "  5. Do not look at model_findings.csv before you finish both reviews.\n\n"
        "Output\n"
        "  Fill reviewer_1_label. A second reviewer fills reviewer_2_label. Use "
        "notes for the reason, quoted wording or a disagreement. Valid values: "
        "critical, high, medium, low, none.\n\n"
        "Why this set exists: the 60 rows are a draft evaluation set authored for "
        "this project. They are not expert annotations. Your labels replace the "
        "draft labels and are the ground truth for the reported risk metrics."
    )


def write_pdf(text: str, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.family": "serif", "pdf.fonttype": 42})
    fig = plt.figure(figsize=(8.27, 11.69))  # A4
    y = 0.965
    for block in text.split("\n"):
        lines = textwrap.wrap(block, width=95) or [""]
        for line in lines:
            fig.text(0.06, y, line, fontsize=8.2, va="top", family="serif")
            y -= 0.0185
        y -= 0.006
    fig.savefig(path, format="pdf", bbox_inches="tight")
    plt.close(fig)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = read_jsonl(RISK_DIR / "dev.jsonl") + read_jsonl(RISK_DIR / "test.jsonl")
    assert len(rows) == 60, len(rows)
    models = model_labels()

    with (OUT / "risk_labeling.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "split", "topic", "excerpt",
                         "reviewer_1_label", "reviewer_2_label", "notes"])
        for row in rows:
            writer.writerow([row["id"], row["split"], row["topic"], row["excerpt"], "", "", ""])

    with (OUT / "model_findings.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "model_label", "model_types"])
        for row in rows:
            finding = models.get(row["id"], {})
            writer.writerow([row["id"], finding.get("model_label", ""),
                             finding.get("model_types", "")])

    text = guide_text()
    (OUT / "annotation_guide.md").write_text(text, encoding="utf-8")
    write_pdf(text, OUT / "annotation_guide.pdf")
    print(f"wrote {len(rows)} rows to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
