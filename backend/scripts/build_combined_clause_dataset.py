"""Build a combined CUAD + LEDGAR clause dataset.

Outputs backend/ml/datasets/combined_clauses.jsonl with train/dev/test splits.
- CUAD rows are reused verbatim (contract-level splits preserved).
- LEDGAR rows are mapped via ledgar_to_clm_mapping; unmapped labels dropped.
- LEDGAR train is split 85/15 into train/dev (stratified, seeded) for tuning.
- LEDGAR test stays in test.
- Duplicates (same label + normalized text) are removed.
- A validation split is created because no separate validation file exists.
"""
from __future__ import annotations
import json, random, hashlib, sys, collections
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

CUAD_JSONL = BACKEND_ROOT / "ml" / "datasets" / "cuad_clauses.jsonl"
LEDGAR_DIR = Path(r"C:\Users\Veronica\Desktop\final papers\proj\CUAD_v1\full_contract_pdf")
OUT = BACKEND_ROOT / "ml" / "datasets" / "combined_clauses.jsonl"
META = BACKEND_ROOT / "ml" / "datasets" / "combined_meta.json"

import pyarrow.parquet as pq
from ledgar_to_clm_mapping import LEDGAR_TO_CLM
from cuad_common import normalize_text

SEED = 42
rng = random.Random(SEED)

def read_cuad():
    rows=[]
    with CUAD_JSONL.open(encoding='utf-8') as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows

def read_ledgar(split):
    p = LEDGAR_DIR / f"{split}.parquet"
    t = pq.read_table(str(p))
    md = t.schema.metadata
    hf = None
    for k,v in md.items():
        if k.decode()=='huggingface':
            hf = json.loads(v.decode())
    names = hf['info']['features']['label']['names']
    texts = t.column('text').to_pylist()
    labels = t.column('label').to_pylist()
    out=[]
    for i,(txt,lab) in enumerate(zip(texts,labels)):
        name = names[lab]
        clm = LEDGAR_TO_CLM.get(name)
        if clm is None:
            continue
        txt = (txt or "").strip()
        if len(txt) < 40:
            continue
        out.append({
            "contract_id": f"ledgar-{split}-{i}",
            "split": split,  # placeholder; reassigned for train
            "label": clm,
            "text": txt,
            "source": "ledgar",
            "ledgar_label": name,
            "char_start": None,
            "char_end": None,
        })
    return out, names

def main():
    cuad_rows = read_cuad()
    # keep cuad as-is
    combined = list(cuad_rows)

    train_rows, _ = read_ledgar("train")
    test_rows, _ = read_ledgar("test")

    # split ledgar train 85/15 into train/dev, stratified by label
    by_label = {}
    for r in train_rows:
        by_label.setdefault(r["label"], []).append(r)
    ledgar_train=[]; ledgar_dev=[]
    for lab, items in by_label.items():
        rng.shuffle(items)
        n_dev = max(1, int(round(len(items)*0.15)))
        # ensure at least 1 train
        if n_dev >= len(items):
            n_dev = max(0, len(items)-1)
        ledgar_dev.extend(items[:n_dev])
        ledgar_train.extend(items[n_dev:])
    for r in ledgar_train:
        r["split"]="train"
    for r in ledgar_dev:
        r["split"]="dev"
    for r in test_rows:
        r["split"]="test"

    combined.extend(ledgar_train)
    combined.extend(ledgar_dev)
    combined.extend(test_rows)

    # dedupe by (label, normalized text)
    seen=set()
    deduped=[]
    dup=0
    for r in combined:
        key=(r["label"], normalize_text(r["text"]))
        if key in seen:
            dup+=1
            continue
        seen.add(key)
        deduped.append(r)
    combined=deduped

    # write
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w",encoding="utf-8") as fh:
        for r in combined:
            fh.write(json.dumps(r, ensure_ascii=False)+"\n")

    # stats
    splits=collections.Counter(r["split"] for r in combined)
    labels=collections.Counter(r["label"] for r in combined)
    sources=collections.Counter(r.get("source") for r in combined)
    meta={
        "total": len(combined),
        "splits": dict(splits),
        "sources": dict(sources),
        "num_labels": len(labels),
        "labels": dict(sorted(labels.items())),
        "duplicates_removed": dup,
        "ledgar_train_rows": len(train_rows),
        "ledgar_test_rows": len(test_rows),
        "ledgar_dev_rows": len(ledgar_dev),
    }
    META.write_text(json.dumps(meta,indent=2),encoding="utf-8")
    print(json.dumps(meta,indent=2))

if __name__=="__main__":
    main()
