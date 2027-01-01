# Training and improving the risk model

This is the operating manual for the machine-learning risk classifier that
feeds `RiskFinding.score_nlp`. It is a normal supervised workflow: labeled
dataset -> train/holdout split -> cross-validation -> metrics -> versioned
artifact -> served by the API.

Everything runs locally with the dependencies already in
`backend/requirements.txt` (scikit-learn 1.6, numpy, joblib). No GPU, no model
downloads.

## 1. The dataset

File: `backend/ml/datasets/risk_clauses.jsonl` — one JSON object per line:

```json
{"text": "Vendor's liability under this Agreement shall be unlimited and uncapped.", "label": "unlimited_liability", "severity": "critical"}
```

| Field | Meaning |
|-------|---------|
| `text` | A clause body, as it appears in a contract |
| `label` | The risk class (12 risk classes + `safe_clause`) |
| `severity` | `low` / `medium` / `high` / `critical` for that class |

Rules that keep accuracy honest:

- **One clause per row.** Do not paste a whole contract into one row.
- **Balance the classes.** Roughly equal rows per label; `safe_clause` should
  include hard negatives (mutual caps, Net 45, yearly audits with notice).
- **No near-duplicates across the split.** If two rows differ only by a word,
  the model memorises them and the score lies. Paraphrase instead of cloning.
- **Label the clause, not the contract.** A contract with one risky clause also
  has nine safe clauses; both belong in the dataset.

## 2. Training and checking

```bash
cd backend
.venv/Scripts/python scripts/train_risk_model.py        # Windows
# source .venv/bin/activate && python scripts/train_risk_model.py   # macOS/Linux
```

What the script does:

1. Loads the dataset and makes a stratified train/holdout split.
2. Runs 5-fold stratified cross-validation on the training split and compares
   `ComplementNB`, `LogisticRegression(class_weight="balanced")` and
   `MultinomialNB` by **macro-F1**.
3. Fits the vectorizer on the training split only, so the holdout score is a
   real estimate for unseen clauses.
4. Prints accuracy, macro-F1, weighted F1, top-2 accuracy, the risky/safe
   binary head accuracy, a per-class precision/recall/F1 table, and the actual
   misclassified clauses.
5. Writes the artifact to `backend/ml/models/risk_model.joblib` and a JSON
   report to `backend/ml/reports/risk_model_report.json`.

Useful flags:

```bash
--data path/to/other.jsonl       # try a different dataset
--test-size 0.2 --seed 7         # repeat the split with another seed
--min-macro-f1 0.80              # CI gate: exit 1 when quality drops
```

The `--min-macro-f1` gate is wired into `backend/tests/test_ml_training.py`
(artifact must be `risk-clf-v2` with holdout macro-F1 >= 0.75), so a bad model
fails the test suite instead of shipping.

## 3. Reading the results

- **macro-F1** is the number to watch: it counts every label equally, so one
  badly learned class cannot hide behind the big ones.
- **Per-class recall** below ~0.7 means that risk type is being missed in
  contracts — add rows for it.
- **Confusion matrix** in the report shows which pair the model mixes up.
  Confusing `broad_indemnification` with `unlimited_liability` is expected
  (the language overlaps); confusing either with `safe_clause` is not.
- **Misclassified examples** printed at the end are the fastest source of new
  training rows: correct the label or add two paraphrases of the same intent.
- Seed-set scores overstate production accuracy, because the dataset is
  hand-written and the holdout comes from the same distribution. The number
  that matters is the score after adding real contracts (step 4).

## 4. Growing the dataset from real reviews

Reviewers already accept or correct AI findings in the review workbench. Turn
those decisions into labels:

```bash
cd backend
.venv/Scripts/python scripts/export_training_data.py --dry-run   # preview
.venv/Scripts/python scripts/export_training_data.py             # append
.venv/Scripts/python scripts/train_risk_model.py                 # retrain
```

Only accepted findings are exported (`AIReviewFinding.human_review_status`),
mapped from `finding_type`/`severity` onto the reviewed clause body. The script
deduplicates by normalized text, so running it twice adds nothing. Corrections
are deliberately not auto-labelled — review the clause and add the correct
label by hand so wrong human labels do not poison training.

This is the loop to repeat: reviewers accept findings -> export -> retrain ->
compare macro-F1 and per-class recall -> deploy.

## 5. How the API uses the model

`MLRiskEngine` (`backend/app/services/ai/ml_risk_engine.py`) loads
`ml/models/risk_model.joblib` at first use:

- Artifact present -> served as-is, with `model_version`, `trained_at` and the
  training metrics attached to the engine.
- No artifact -> it retrains in memory from the dataset file (MultinomialNB),
  so the API still works after a fresh clone.
- No dataset -> it falls back to the small corpus embedded in the module.

`risk.py` calls `predict_clause` per clause and merges ML findings with the
rule and NLP detectors. Every finding still carries `score_rule`, `score_nlp`
and its predictive n-grams, so the model stays explainable.

## 6. Checklist before shipping a model

- [ ] Dataset rows are clauses, balanced, and paraphrased (no clones).
- [ ] Holdout macro-F1 and the per-class table were reviewed.
- [ ] The report is committed or attached so the change is reviewable.
- [ ] `pytest tests/test_ml_training.py tests/test_ai.py -v` passes.
- [ ] A few real contracts were re-analysed and the findings still make sense.
