import os, sys, glob, json, random
sys.path.insert(0, ".")
from app.services.parser import parse_document
from app.services.ai.clauses import extract_clauses, classify_clauses_detailed_batch
from app.services.ai.contract_classification_service import contract_classification_service

ROOT = r"C:/Users/Veronica/Desktop/final papers/proj/CUAD_v1/full_contract_pdf"
random.seed(11)

files = glob.glob(os.path.join(ROOT, "Part_I", "*", "*.pdf"))
by_cat = {}
for f in files:
    cat = os.path.basename(os.path.dirname(f))
    by_cat.setdefault(cat, []).append(f)

picks = []
for cat, fs in sorted(by_cat.items()):
    random.shuffle(fs)
    picks.extend(fs[:2])

rows = []
for path in picks:
    cat = os.path.basename(os.path.dirname(path))
    name = os.path.basename(path)
    try:
        data = open(path, "rb").read()
        text, pages, page_text, mime = parse_document(name, data)
        cls = extract_clauses(page_text)
        det = classify_clauses_detailed_batch(cls) if cls else []
        pred = contract_classification_service.classify_text(text, filename=name)
        cats = {}
        for d in det:
            cats[d["category"]] = cats.get(d["category"], 0) + 1
        title = (text or "").strip().split("\n", 1)[0][:70]
        rows.append({
            "cat": cat,
            "file": name[:55],
            "title": title,
            "pages": pages,
            "textlen": len(text or ""),
            "clauses": len(cls),
            "pred_type": pred.get("predicted_class"),
            "conf": pred.get("confidence"),
            "source": pred.get("source"),
            "status": pred.get("status"),
            "evidence": (pred.get("evidence") or {}).get("excerpt"),
            "top_cats": sorted(cats.items(), key=lambda kv: -kv[1])[:4],
        })
    except Exception as e:
        rows.append({"cat": cat, "file": name[:55], "error": f"{type(e).__name__}: {e}"})

print(json.dumps(rows, indent=1))
with open("scripts/gap_eval_results.json", "w", encoding="utf-8") as f:
    json.dump(rows, f, indent=1)
