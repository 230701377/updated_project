"""
Shared CUAD v1 loading, mapping and splitting helpers.

CUAD (Hendrycks et al., NeurIPS 2021 Datasets & Benchmarks, DOI
10.5281/zenodo.4595826) annotates 510 SEC EDGAR commercial contracts with
lawyer-supervised spans for 41 clause categories.  This module is the single
place where the dataset is read and where CUAD's category names are translated
into the clause categories this project already uses, so training, evaluation
and the serving model cannot drift apart.

Design notes that matter for the report:

* Splits are made **per contract**, never per clause.  Clauses from one
  contract are near-duplicates of each other, so a random clause split would
  leak the test set into training.
* Only categories with a real counterpart in ``clauses.CATEGORIES`` are
  mapped.  CUAD's entity / date categories (Parties, Effective Date, ...) and
  categories this project has no equivalent for (Non-Disparagement,
  Liquidated Damages, ...) are left unmapped rather than forced onto a wrong
  label.  Unmapped categories are listed in the generated metadata.
* CUAD is used only for clause and contract-type evaluation.  It carries no
  risk severity labels, so it is never used to score the risk engine.
"""
from __future__ import annotations

import csv
import json
import os
import random
import re
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent

# Default locations: the CUAD_v1 folder either inside or beside this repo.
DEFAULT_CUAD_DIR = Path(
    os.environ.get("CUAD_DIR", PROJECT_ROOT / "CUAD_v1")
).expanduser()
CUAD_DIR_CANDIDATES = (
    DEFAULT_CUAD_DIR,
    PROJECT_ROOT / "CUAD_v1",
    PROJECT_ROOT.parent / "CUAD_v1",
)

DATASETS_DIR = BACKEND_ROOT / "ml" / "datasets"
REPORTS_DIR = BACKEND_ROOT / "ml" / "reports"
MODELS_DIR = BACKEND_ROOT / "ml" / "models"

CUAD_JSON = "CUAD_v1.json"
CUAD_MASTER_CSV = "master_clauses.csv"
CUAD_TEXT_DIR = "full_contract_txt"

#: CUAD category -> clause category from ``app.services.ai.clauses.CATEGORIES``.
#: ``None`` entries are documented but deliberately unmapped.
CUAD_TO_CLM: Dict[str, Optional[str]] = {
    # Direct clause-type counterparts.
    "Governing Law": "governing_law",
    "Non-Compete": "non_compete",
    "Exclusivity": "exclusivity",
    "No-Solicit Of Employees": "non_solicitation",
    "No-Solicit Of Customers": "non_solicitation",
    "Termination For Convenience": "termination",
    "Anti-Assignment": "assignment",
    "Audit Rights": "audit_rights",
    "Cap On Liability": "limitation_of_liability",
    "Uncapped Liability": "limitation_of_liability",
    "Warranty Duration": "warranty",
    "Insurance": "insurance",
    "Renewal Term": "renewal",
    "Notice Period To Terminate Renewal": "auto_renewal",
    "Price Restrictions": "pricing",
    # Licensing and IP ownership all sit under the project's single
    # intellectual_property category.
    "License Grant": "intellectual_property",
    "Ip Ownership Assignment": "intellectual_property",
    "Joint Ip Ownership": "intellectual_property",
    "Non-Transferable License": "intellectual_property",
    "Irrevocable Or Perpetual License": "intellectual_property",
    "Affiliate License-Licensor": "intellectual_property",
    "Affiliate License-Licensee": "intellectual_property",
    "Unlimited/All-You-Can-Eat-License": "intellectual_property",
    # Documented as intentionally unmapped.
    "Document Name": None,
    "Parties": None,
    "Agreement Date": None,
    "Effective Date": None,
    "Expiration Date": None,
    "Most Favored Nation": None,
    "Competitive Restriction Exception": None,
    "Non-Disparagement": None,
    "Rofr/Rofo/Rofn": None,
    "Change Of Control": None,
    "Revenue/Profit Sharing": None,
    "Minimum Commitment": None,
    "Volume Restriction": None,
    "Source Code Escrow": None,
    "Post-Termination Services": None,
    "Liquidated Damages": None,
    "Covenant Not To Sue": None,
    "Third Party Beneficiary": None,
}

#: Why each unmapped category was left out.  Lives in the report so a reader
#: can see the mapping was a deliberate decision, not an oversight.
UNMAPPED_REASONS = {
    "Document Name": "Metadata field (contract title), not a clause class.",
    "Parties": "Entity extraction field, not a clause class.",
    "Agreement Date": "Date extraction field, not a clause class.",
    "Effective Date": "Date extraction field, not a clause class.",
    "Expiration Date": "Date extraction field, not a clause class.",
    "Most Favored Nation": "No matching category in the project taxonomy.",
    "Competitive Restriction Exception": "Exception to a mapped clause; would contradict non_compete.",
    "Non-Disparagement": "No matching category in the project taxonomy.",
    "Rofr/Rofo/Rofn": "No matching category in the project taxonomy.",
    "Change Of Control": "No matching category in the project taxonomy.",
    "Revenue/Profit Sharing": "No matching category in the project taxonomy.",
    "Minimum Commitment": "Purchase commitment; no matching clause category.",
    "Volume Restriction": "No matching category in the project taxonomy.",
    "Source Code Escrow": "No matching category in the project taxonomy.",
    "Post-Termination Services": "No matching category in the project taxonomy.",
    "Liquidated Damages": "No matching category in the project taxonomy.",
    "Covenant Not To Sue": "No matching category in the project taxonomy.",
    "Third Party Beneficiary": "No matching category in the project taxonomy.",
}

#: Contract-type labels used by this project (mirrors the backend enum).
CLM_CONTRACT_TYPES = (
    "vendor",
    "supplier",
    "sow",
    "software",
    "sla",
    "service",
    "purchase",
    "procurement",
    "partnership",
    "other",
    "nda",
    "msa",
    "maintenance",
    "license",
    "lease",
    "insurance",
    "employment",
    "customer",
    "consulting",
)

# Ordered keyword rules: first match wins.  CUAD's "Document Name-Answer" is a
# free-text contract title ("DISTRIBUTOR AGREEMENT"), so this is a keyword
# mapping written for this project, NOT a CUAD ground-truth label.  The report
# must say so, because label noise here caps the measured accuracy.
CONTRACT_TYPE_RULES: Sequence[Tuple[str, str]] = (
    ("nda", r"NON[- ]DISCLOSURE|CONFIDENTIALITY|\bNDA\b"),
    ("msa", r"MASTER SERVICE|MASTER AGREEMENT|\bMSA\b"),
    ("sow", r"STATEMENT OF WORK|WORK ORDER|\bSOW\b"),
    ("sla", r"SERVICE LEVEL|\bSLA\b"),
    ("software", r"SOFTWARE|SAAS|SUBSCRIPTION|HOSTING|CLOUD|APPLICATION SERVICE"),
    ("maintenance", r"MAINTENANCE|\bSUPPORT\b"),
    ("lease", r"LEASE|LETTING|RENTAL|TENANCY"),
    ("insurance", r"INSURANCE"),
    ("employment", r"EMPLOYMENT|OFFER LETTER|SEVERANCE|EMPLOYEE"),
    ("consulting", r"CONSULT|ADVISORY"),
    ("procurement", r"PROCUREMENT|TENDER|\bRFP\b|REQUEST FOR PROPOSAL"),
    (
        "partnership",
        r"JOINT VENTURE|STRATEGIC ALLIANCE|COLLABORATION|PARTNERSHIP|COOPERATION"
        r"|JOINT FILING|CO-BRANDING",
    ),
    ("vendor", r"DISTRIBUTOR|RESELLER|VENDOR|CHANNEL|VALUE ADDED|\bOEM\b"),
    ("supplier", r"SUPPLY|SUPPLIER|MANUFACTURING"),
    ("purchase", r"PURCHASE|SALES AGREEMENT|BUY"),
    ("customer", r"CUSTOMER|END USER|END-USER|\bCLIENT\b"),
    ("license", r"LICEN[CS]E|LICENSING|ROYALTY|TRADEMARK"),
    ("service", r"SERVICE|AGENCY|OUTSOURCING|MANAGED"),
)

_COMPILED_RULES = tuple((label, re.compile(pattern)) for label, pattern in CONTRACT_TYPE_RULES)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def resolve_cuad_dir(explicit: str | Path | None = None) -> Path:
    """Return the CUAD folder, failing loudly with a helpful message."""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.exists():
            raise SystemExit(f"CUAD folder not found at {path}.")
        return path
    for candidate in CUAD_DIR_CANDIDATES:
        if (candidate / CUAD_JSON).exists():
            return candidate
    raise SystemExit(
        f"CUAD not found. Looked in {[str(p) for p in CUAD_DIR_CANDIDATES]}. "
        "Pass --cuad-dir or set CUAD_DIR."
    )


def _read_master_csv(cuad_dir: Path) -> Dict[str, dict]:
    """Map contract title -> {document_name, ...} from master_clauses.csv."""
    out: Dict[str, dict] = {}
    csv_path = cuad_dir / CUAD_MASTER_CSV
    if not csv_path.exists():
        return out
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            filename = (row.get("Filename") or "").strip()
            # CSV lists "X.pdf"; the JSON uses "X".
            title = filename[:-4] if filename.lower().endswith(".pdf") else filename
            out[title] = {
                "document_name": (row.get("Document Name-Answer") or "").strip(),
                "parties": (row.get("Parties-Answer") or "").strip(),
            }
    return out


def map_contract_type(document_name: str) -> Tuple[Optional[str], Optional[str]]:
    """Map a CUAD contract title onto a this project's contract type label.

    Returns ``(label, None)`` on a match and ``(None, reason)`` otherwise.
    """
    if not document_name:
        return None, "empty contract name"
    upper = document_name.upper()
    for label, pattern in _COMPILED_RULES:
        if pattern.search(upper):
            return label, None
    return None, "no keyword rule matched"


def load_contracts(cuad_dir: Path) -> List[dict]:
    """Load every CUAD contract with its gold spans.

    Each returned dict has ``id`` (CUAD title), ``text``, ``cuad_type``,
    ``clm_type`` and ``spans`` (a list of gold annotations with character
    offsets into ``text``).
    """
    json_path = cuad_dir / CUAD_JSON
    if not json_path.exists():
        raise SystemExit(f"{json_path} missing; CUAD_v1.zip was not fully extracted.")

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    csv_index = _read_master_csv(cuad_dir)

    contracts: List[dict] = []
    for item in payload["data"]:
        title = item["title"]
        if not item.get("paragraphs"):
            continue
        # CUAD ships one paragraph per contract holding the full text.
        context = item["paragraphs"][0]["context"]
        spans: List[dict] = []
        for paragraph in item["paragraphs"]:
            for qa in paragraph["qas"]:
                category = qa["id"].rsplit("__", 1)[-1].strip()
                for answer in qa.get("answers") or []:
                    start = int(answer["answer_start"])
                    text = answer["text"]
                    if start < 0 or start + len(text) > len(context):
                        continue
                    spans.append(
                        {
                            "category": category,
                            "text": text,
                            "start": start,
                            "end": start + len(text),
                        }
                    )
        cuad_type = csv_index.get(title, {}).get("document_name", "")
        clm_type, _reason = map_contract_type(cuad_type)
        contracts.append(
            {
                "id": title,
                "text": context,
                "cuad_type": cuad_type,
                "clm_type": clm_type,
                "spans": spans,
            }
        )

    contracts.sort(key=lambda c: c["id"])
    return contracts


# ---------------------------------------------------------------------------
# Splitting (by contract, stratified by coarse contract family)
# ---------------------------------------------------------------------------

def assign_splits(
    contracts: Sequence[dict],
    seed: int = 42,
    train_fraction: float = 0.70,
    dev_fraction: float = 0.15,
) -> Dict[str, str]:
    """Deterministically assign each contract to train/dev/test.

    Stratifying on the coarse contract family (a mapped type, else "unmapped")
    keeps rare families present in every split, while the unit of splitting is
    always the whole contract so no clause can appear on both sides.
    """
    rng = random.Random(seed)
    buckets: Dict[str, List[dict]] = {}
    for contract in contracts:
        key = contract["clm_type"] or "unmapped"
        buckets.setdefault(key, []).append(contract)

    split_of: Dict[str, str] = {}
    test_fraction = max(0.0, 1.0 - train_fraction - dev_fraction)
    for key in sorted(buckets):
        group = sorted(buckets[key], key=lambda c: c["id"])
        rng.shuffle(group)
        n = len(group)
        if n == 1:
            split_of[group[0]["id"]] = "train"
            continue
        n_dev = max(0, int(round(n * dev_fraction)))
        n_test = max(0, int(round(n * test_fraction)))
        # Guarantee at least one training contract per family once n >= 3.
        while n - n_dev - n_test < 1 and (n_dev or n_test):
            if n_dev >= n_test and n_dev:
                n_dev -= 1
            elif n_test:
                n_test -= 1
        n_train = n - n_dev - n_test
        for index, contract in enumerate(group):
            if index < n_train:
                split_of[contract["id"]] = "train"
            elif index < n_train + n_dev:
                split_of[contract["id"]] = "dev"
            else:
                split_of[contract["id"]] = "test"
    return split_of


# ---------------------------------------------------------------------------
# Clause units
# ---------------------------------------------------------------------------

_SENTENCE_SPLIT = re.compile(r"(?<=[.;:])\s+")
_WS = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    return _WS.sub(" ", text).strip().lower()


def _windows(text: str, target: int = 380, hard_max: int = 900) -> Iterator[Tuple[int, int]]:
    """Yield sentence-group windows of roughly ``target`` characters."""
    starts = [0]
    for match in _SENTENCE_SPLIT.finditer(text):
        starts.append(match.end())
    starts.append(len(text))
    begin = starts[0]
    for index in range(1, len(starts)):
        end = starts[index]
        piece = text[begin:end]
        if len(piece) >= target or (index == len(starts) - 1 and piece.strip()):
            if end - begin <= hard_max:
                yield begin, end
            begin = end


def _overlaps(start: int, end: int, intervals: Sequence[Tuple[int, int]]) -> bool:
    return any(start < i_end and end > i_start for i_start, i_end in intervals)


def _overlap_ratio(a: Tuple[int, int], b: Tuple[int, int]) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    shorter = min(a[1] - a[0], b[1] - b[0])
    return inter / shorter if shorter > 0 else 0.0


MIN_CLAUSE_CHARS = 40
MAX_CLAUSE_CHARS = 1500


def build_clause_units(
    contract: dict,
    split: str,
    negatives_per_contract: int = 4,
    seed: int = 42,
) -> Tuple[List[dict], dict]:
    """Turn one contract into labelled clause units.

    Positives are CUAD gold spans whose category maps onto the project
    taxonomy.  Negatives are windows of the same contract that touch no gold
    span at all, so they cannot be a missed annotation of any CUAD category.

    Returns ``(units, stats)``; ``stats`` records how many spans were dropped
    and why, which the report prints so the filtering is auditable.
    """
    stats = {
        "gold_spans": len(contract["spans"]),
        "unmapped_spans": 0,
        "too_short": 0,
        "too_long": 0,
        "duplicate": 0,
        "ambiguous_overlap": 0,
        "kept_positives": 0,
        "negatives": 0,
    }
    all_gold = [(s["start"], s["end"]) for s in contract["spans"]]

    mapped_spans: List[dict] = []
    for span in contract["spans"]:
        category = CUAD_TO_CLM.get(span["category"])
        if category is None:
            stats["unmapped_spans"] += 1
            continue
        text = span["text"].strip()
        if len(text) < MIN_CLAUSE_CHARS:
            stats["too_short"] += 1
            continue
        if len(text) > MAX_CLAUSE_CHARS:
            stats["too_long"] += 1
            continue
        mapped_spans.append({**span, "clm_category": category})

    # Drop spans that overlap a *different* mapped category (ambiguous gold).
    by_category: Dict[str, List[Tuple[int, int]]] = {}
    for span in mapped_spans:
        by_category.setdefault(span["clm_category"], []).append(
            (span["start"], span["end"])
        )

    seen: set = set()
    positives: List[dict] = []
    for span in mapped_spans:
        others = [
            interval
            for category, intervals in by_category.items()
            if category != span["clm_category"]
            for interval in intervals
        ]
        if any(
            _overlap_ratio((span["start"], span["end"]), other) > 0.5
            for other in others
        ):
            stats["ambiguous_overlap"] += 1
            continue
        key = (span["clm_category"], normalize_text(span["text"]))
        if key in seen:
            stats["duplicate"] += 1
            continue
        seen.add(key)
        positives.append(
            {
                "contract_id": contract["id"],
                "split": split,
                "label": span["clm_category"],
                "text": span["text"].strip(),
                "source": "gold_span",
                "cuad_category": span["category"],
                "char_start": span["start"],
                "char_end": span["end"],
            }
        )
    stats["kept_positives"] = len(positives)

    # Negatives: windows that touch no gold annotation of any category.
    rng = random.Random(f"{seed}:{contract['id']}")
    candidates: List[Tuple[int, int, str]] = []
    for start, end in _windows(contract["text"]):
        piece = contract["text"][start:end].strip()
        if len(piece) < 80 or len(piece) > MAX_CLAUSE_CHARS:
            continue
        if _overlaps(start, end, all_gold):
            continue
        candidates.append((start, end, piece))
    rng.shuffle(candidates)
    negatives = [
        {
            "contract_id": contract["id"],
            "split": split,
            "label": "other",
            "text": piece,
            "source": "negative",
            "cuad_category": None,
            "char_start": start,
            "char_end": end,
        }
        for start, end, piece in candidates[:negatives_per_contract]
    ]
    stats["negatives"] = len(negatives)

    return positives + negatives, stats


def document_labels(contract: dict) -> Dict[str, int]:
    """Binary presence label per mapped clause category for one contract."""
    labels: Dict[str, int] = {}
    for span in contract["spans"]:
        category = CUAD_TO_CLM.get(span["category"])
        if category and len(span["text"].strip()) >= MIN_CLAUSE_CHARS:
            labels[category] = 1
    return labels


def write_jsonl(path: Path, rows: Iterable[dict]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            count += 1
    return count


def read_jsonl(path: Path) -> List[dict]:
    rows: List[dict] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows
