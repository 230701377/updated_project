"""Task H-1: collect a small set of real SEC EDGAR EX-10 contracts.

Goal: 60 exhibits (10 each of 6 guessed contract types) from EDGAR full-text
search, with a fixed seed, cached downloads, at most 5 requests per second, a
recorded manifest, CUAD overlap removal and parse-failure records.

Fair access (SEC EDGAR):
  * the User-Agent comes from the SEC_USER_AGENT environment variable or from
    scratch/sec_user_agent.txt (never hard-coded in this file);
  * every request is separated by >= 0.22 s (<= ~4.5 requests per second);
  * every response is cached under data/real_contracts/raw;
  * downloaded text stays inside this project folder.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/h_real_collect.py
"""
from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import json
import random
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

import requests  # noqa: E402

from app.services.parser import has_meaningful_text, parse_document  # noqa: E402

DATA_DIR = ROOT_DIR / "data" / "real_contracts"
RAW_DIR = DATA_DIR / "raw"
CACHE_DIR = DATA_DIR / "cache"
OUT_DIR = ROOT_DIR / "results" / "task-h-real"
MANIFEST = OUT_DIR / "manifest.csv"
SUMMARY = OUT_DIR / "collection_summary.json"
CUAD_DIR = ROOT_DIR.parent / "CUAD_v1" / "full_contract_txt"

SEED = 20261218
PER_TYPE = 10
SIMILARITY_THRESHOLD = 0.85  # difflib ratio on first 3000 normalised chars
PREFILTER_JACCARD = 0.40     # 5-gram Jaccard prefilter before difflib
MAX_PER_CIK = 2
MIN_REQUESTS_INTERVAL = 0.22

# Year windows for the full-text search. Spread over 20 years so the sample
# carries several filing years and both old PDF and newer HTML exhibits.
YEAR_WINDOWS = [2005, 2009, 2012, 2015, 2018, 2021, 2024]
FTS_PAGES = (0, 100)  # from= offsets; 100 hits per page

# Queries that start with "this <type> agreement" match text inside the document
# body of that contract type, so they hit fewer unrelated exhibits than the bare
# phrases. Candidates from these queries are tried first.
TYPE_QUERIES = {
    "nda": [
        '"this non-disclosure agreement"',
        '"this confidentiality agreement"',
        '"this mutual non-disclosure agreement"',
        '"this confidential disclosure agreement"',
        '"non-disclosure agreement"',
        '"confidentiality agreement"',
        '"confidential disclosure agreement"',
    ],
    "services": [
        '"this master services agreement"',
        '"this services agreement"',
        '"this professional services agreement"',
        '"master services agreement"',
        '"professional services agreement"',
        '"services agreement"',
    ],
    "supply_purchase": [
        '"this purchase agreement"',
        '"this supply agreement"',
        '"this master purchase agreement"',
        '"purchase agreement"',
        '"supply agreement"',
        '"master purchase agreement"',
    ],
    "license": [
        '"this license agreement"',
        '"this software license agreement"',
        '"this licensing agreement"',
        '"license agreement"',
        '"licensing agreement"',
        '"software license agreement"',
    ],
    "employment_consulting": [
        '"this employment agreement"',
        '"this consulting agreement"',
        '"employment agreement"',
        '"consulting agreement"',
    ],
    "lease_other": [
        '"this lease agreement"',
        '"this sublease agreement"',
        '"lease agreement"',
        '"sublease agreement"',
    ],
}

FILENAME_HINTS = {
    "nda": r"nda|nondisclos|non-disclos|confiden|cda",
    "services": r"servic|msa|sow",
    "supply_purchase": r"purchas|supply|suppl",
    "license": r"licen",
    "employment_consulting": r"employ|consult",
    "lease_other": r"leas",
}

TYPE_TITLE_PATTERNS = {
    "nda": r"non[\s-]?disclosure|confidential(ity)?\s+(disclosure\s+)?agreement",
    "services": r"services?\s+agreement|master\s+services?\b|statement\s+of\s+work",
    "supply_purchase": r"purchase\s+agreement|supply\s+agreement|product\s+supply|supply\s+contract",
    "license": r"licen[cs]e\s+(and\s+\w+\s+)?agreement|licensing\s+agreement|end[\s-]user\s+licen[cs]e",
    "employment_consulting": r"consult(ing|ancy)\b|employment\b.{0,40}agreement",
    "lease_other": r"lease\b|sublease\b",
}

# Title-region filters. The title is read from the first lines that look like a
# document heading; EDGAR wrappers, redaction notices and sentence lines are
# dropped first.
BOILERPLATE_LINE = re.compile(
    r"confidential (information|treatment)|contained in this document|"
    r"omitted and filed|filed separately|text omitted|securities and exchange|"
    r"marked by|\[\*\]|\(\*\)|\*\*\*|redacted|pages? \d+ of \d+|^page\b|"
    r"table of contents|exhibit index|converted by|execution version|exhibit\s*\d",
    re.IGNORECASE,
)
SENTENCE_START = re.compile(
    r"^(this |these |by and |between |dated |as of |effective |document$|"
    r"the undersigned|pursuant|in connection|whereas|now,? therefore|"
    r"witness|party|parties|article|section|schedule|annex|list of|index)"
)
# Anything that marks an amendment or a non-contract filing in the title.
NON_CONTRACT_TITLE = re.compile(
    r"\b(amend(?:ed|ment|ments)?|restated|severance|separation|settlement|waiver|"
    r"release|acknowledg\w*|consent|joinder|guaranty|guarantee|offer letter|"
    r"securities purchase|note purchase|stock purchase|receivables purchase|"
    r"asset purchase|asset representation|termination|deed of|letter of|"
    r"side letter|addendum|supplement|estoppel|loyalty|non[\s-]?compete|non[\s-]?competition|"
    r"non[\s-]?confidentiality|purchase and sale|mining claims?|non[\s-]?solicit\w*|"
    r"invention assignment|stock option|restricted stock|escrow|"
    r"registration rights|underwriting|indenture|credit agreement|"
    r"trust agreement|indemnification agreement|voting agreement|lock-up|"
    r"shareholder|warrant|sublicen[cs]e|transition and|data processing|"
    r"referral|reseller|distribution|franchise|engagement letter|purchase order|dear)\b",
    re.IGNORECASE,
)
# The first heading lines are also joined (wrapped titles like "SEVERANCE\nAGREEMENT"
# and offer letters that start with "Dear ...") and checked as one block.
HEAD_LINES = 5
# Some wrong documents only show up in the EDGAR file name (for example
# finalassetpurchaseagreement.htm); those candidates are skipped before download.
NON_CONTRACT_FILENAME = re.compile(
    r"asset[_\-]?purchase|stock[_\-]?purchase|merger|severance|separation|"
    r"offer[_\-]?letter|amend|supplement", re.IGNORECASE)

UA = None
_last_request = 0.0
_session = requests.Session()
NETWORK_ERRORS = []


def get_ua() -> str:
    import os

    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua:
        path = ROOT_DIR / "scratch" / "sec_user_agent.txt"
        if path.exists():
            ua = path.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    if not ua or "@" not in ua:
        raise SystemExit(
            "SEC_USER_AGENT is missing. Set it to the User-Agent the user "
            "provided (name + real e-mail), or put it in scratch/sec_user_agent.txt."
        )
    return ua


def polite_get(url: str, cache_path: Path, timeout: int = 60):
    """GET with rate limiting, caching and two retries on transient errors."""
    global _last_request
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return cache_path.read_bytes(), "cache"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    last_exc = None
    for attempt in range(3):
        wait = MIN_REQUESTS_INTERVAL - (time.monotonic() - _last_request)
        if wait > 0:
            time.sleep(wait)
        try:
            _last_request = time.monotonic()
            resp = _session.get(
                url,
                headers={
                    "User-Agent": UA,
                    "Accept-Encoding": "gzip, deflate",
                    "Accept": "*/*",
                },
                timeout=timeout,
            )
            if resp.status_code == 200:
                tmp = cache_path.with_suffix(cache_path.suffix + ".part")
                tmp.write_bytes(resp.content)
                tmp.replace(cache_path)
                return resp.content, "network"
            if resp.status_code == 403 and attempt == 2:
                raise SystemExit(
                    f"EDGAR returned HTTP 403 for {url}. Stop: access is blocked "
                    "or the User-Agent has no contact e-mail."
                )
            if resp.status_code in (404, 410):
                return None, f"http_{resp.status_code}"
            last_exc = RuntimeError(f"HTTP {resp.status_code}")
        except requests.RequestException as exc:
            last_exc = exc
            time.sleep(1.5 * (attempt + 1))
    NETWORK_ERRORS.append({"url": url, "error": str(last_exc)})
    return None, f"error: {last_exc}"


def norm_ws(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"\s+", " ", text).strip()


def norm_alnum(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def shingles(normalised: str, n: int = 5) -> set:
    words = normalised.split()[:600]
    return {" ".join(words[i:i + n]) for i in range(max(0, len(words) - n + 1))}


def load_cuad_index():
    index = []
    if not CUAD_DIR.exists():
        raise SystemExit(f"CUAD text folder not found: {CUAD_DIR}")
    for path in sorted(CUAD_DIR.glob("*.txt")):
        txt = path.read_text(encoding="utf-8", errors="ignore")
        n = norm_alnum(txt)
        index.append(
            {
                "file": path.name,
                "sha256": hashlib.sha256(n.encode("utf-8")).hexdigest(),
                "head": n[:3000],
                "shingles": shingles(n, 5),
            }
        )
    return index


def cuad_overlap(text: str, index) -> dict:
    n = norm_alnum(text)
    digest = hashlib.sha256(n.encode("utf-8")).hexdigest()
    head = n[:3000]
    head_sh = shingles(n, 5)
    best_ratio = 0.0
    best_file = None
    exact = False
    for item in index:
        if item["sha256"] == digest:
            exact = True
            best_ratio = 1.0
            best_file = item["file"]
            break
        if not head_sh or not item["shingles"]:
            continue
        jac = len(head_sh & item["shingles"]) / len(head_sh | item["shingles"])
        if jac < PREFILTER_JACCARD:
            continue
        ratio = difflib.SequenceMatcher(None, head, item["head"]).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_file = item["file"]
    return {
        "exact_hash_match": exact,
        "max_similarity": round(float(best_ratio), 4),
        "closest_cuad_file": best_file,
        "overlap": bool(exact or best_ratio >= SIMILARITY_THRESHOLD),
    }


def fts_search(query: str, year: int, offset: int):
    cache = CACHE_DIR / "fts" / (
        hashlib.sha1(f"{query}|{year}|{offset}".encode("utf-8")).hexdigest()[:16] + ".json"
    )
    from urllib.parse import urlencode

    params = {
        "q": query,
        "forms": "8-K,10-K,10-Q",
        "dateRange": "custom",
        "startdt": f"{year}-01-01",
        "enddt": f"{year}-12-31",
        "from": offset,
    }
    url = "https://efts.sec.gov/LATEST/search-index?" + urlencode(params)
    payload = None
    for attempt in range(3):
        data, how = polite_get(url, cache)
        if not data:
            return []
        try:
            payload = json.loads(data.decode("utf-8", errors="ignore"))
        except Exception:
            payload = None
        if isinstance(payload, dict) and "hits" in payload:
            break
        # EDGAR sometimes returns an error object with HTTP 200 (search cluster
        # connection error). Drop the cached copy and ask again.
        if cache.exists():
            cache.unlink()
        payload = None
        time.sleep(1.0 + attempt)
    if payload is None:
        return []
    out = []
    for hit in payload.get("hits", {}).get("hits", []):
        src = hit.get("_source", {}) or {}
        adsh, _, fname = hit.get("_id", "").partition(":")
        out.append(
            {
                "adsh": adsh or src.get("adsh"),
                "file_name": fname,
                "file_type": (src.get("file_type") or ""),
                "form": src.get("form"),
                "file_date": src.get("file_date") or "",
                "cik": (src.get("ciks") or [""])[0],
                "display_name": (src.get("display_names") or [""])[0],
                "sics": src.get("sics") or [],
                "score": float(hit.get("_score") or 0.0),
            }
        )
    return out


def sic_description(cik: str):
    cache = CACHE_DIR / "company" / f"CIK{cik}.json"
    data, how = polite_get(f"https://data.sec.gov/submissions/CIK{cik}.json", cache)
    if not data:
        return None, None
    try:
        payload = json.loads(data.decode("utf-8", errors="ignore"))
    except Exception:
        return None, None
    return payload.get("sicDescription"), payload.get("name")


def doc_url(adsh: str, cik: str, file_name: str) -> str:
    return (
        f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
        f"{adsh.replace('-', '')}/{file_name}"
    )


def title_lines(text: str, limit: int = 6000) -> list:
    """First heading-like lines of a document, without EDGAR wrappers."""
    out = []
    for ln in (text or "")[:limit].split("\n"):
        s = re.sub(r"\s+", " ", ln).strip()
        if not s:
            continue
        low = s.lower()
        if re.match(r"^(<document>|<type>|<sequence>|<filename>|<description>|<text>)", low):
            continue
        if re.match(r"^(<page>|page\b|\d+$)", low):
            continue
        if re.match(r"^ex[- ]?\d+[\.\d]*\s+\d+\s+\S+", low):
            continue
        if re.match(r"^(exhibit|ex\.?)\s*-?\s*\d+([\.\d]*)?$", low):
            continue
        if re.match(r"^\S+\.(htm|html|txt|pdf)$", low):
            continue
        if BOILERPLATE_LINE.search(low) or SENTENCE_START.search(low):
            continue
        words = s.split()
        if len(words) < 2 and low not in {"lease", "sublease"}:
            continue
        if len(words) > 16 or len(s) > 140:
            continue
        if sum(ch.isalpha() for ch in s) < 3:
            continue
        out.append(s)
        if len(out) >= 6:
            break
    return out


def head_block(text: str, limit: int = 4000, max_lines: int = HEAD_LINES) -> str:
    """First heading-like lines joined, keeping short wrapped title words."""
    out = []
    for ln in (text or "")[:limit].split("\n"):
        s = re.sub(r"\s+", " ", ln).strip()
        if not s:
            continue
        low = s.lower()
        if re.match(r"^(<document>|<type>|<sequence>|<filename>|<description>|<text>)", low):
            continue
        if re.match(r"^(<page>|page\b|\d+$)", low):
            continue
        if re.match(r"^ex[- ]?\d+[\.\d]*\s+\d+\s+\S+", low):
            continue
        if re.match(r"^(exhibit|ex\.?)\s*-?\s*\d+([\.\d]*)?$", low):
            continue
        if re.match(r"^\S+\.(htm|html|txt|pdf)$", low):
            continue
        if BOILERPLATE_LINE.search(low) or SENTENCE_START.search(low):
            continue
        if len(s) > 90 or re.search(r"[.;:]$", s):
            continue
        if sum(ch.isalpha() for ch in s) < 3:
            continue
        out.append(s)
        if len(out) >= max_lines:
            break
    return " ".join(out)


def classify_title(text: str):
    """Return ``(title_region, matched_type, clean)`` from the first lines."""
    lines = title_lines(text)
    region = " | ".join(lines[:4])
    low = region.lower()
    block = head_block(text).lower()
    matched = None
    if NON_CONTRACT_TITLE.search(low) or NON_CONTRACT_TITLE.search(block):
        return region, None, False
    if re.search(TYPE_TITLE_PATTERNS["employment_consulting"], low):
        matched = "employment_consulting"
    elif re.search(r"non[\s-]?disclosure|confidentiality\s+agreement|confidential\s+disclosure", low):
        matched = "nda"
    elif re.search(TYPE_TITLE_PATTERNS["license"], low):
        matched = "license"
    elif re.search(TYPE_TITLE_PATTERNS["lease_other"], low):
        matched = "lease_other"
    elif re.search(TYPE_TITLE_PATTERNS["supply_purchase"], low):
        matched = "supply_purchase"
    elif re.search(TYPE_TITLE_PATTERNS["services"], low):
        matched = "services"
    return region, matched, matched is not None


def main():
    global UA
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--per-type", type=int, default=PER_TYPE)
    args = parser.parse_args()
    UA = get_ua()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    rng = random.Random(args.seed)
    print("Loading CUAD index ...", flush=True)
    cuad_index = load_cuad_index()
    print(f"CUAD texts: {len(cuad_index)}", flush=True)

    # Self-test of the overlap detector: a CUAD text must be caught by exact
    # hash; the same text with one word changed must be caught by similarity.
    sample_cuad_path = sorted(CUAD_DIR.glob("*.txt"))[0]
    sample_cuad_text = sample_cuad_path.read_text(encoding="utf-8", errors="ignore")
    selftest_exact = cuad_overlap(sample_cuad_text, cuad_index)
    perturbed = sample_cuad_text.replace("agreement", "arrangement", 1)
    selftest_perturbed = cuad_overlap(perturbed, cuad_index)
    selftest_random = cuad_overlap(
        "This supply agreement covers widgets and gadgets. " * 60, cuad_index
    )
    cuad_selftest = {
        "cuad_sample_file": sample_cuad_path.name,
        "cuad_text_exact_overlap": selftest_exact["overlap"],
        "cuad_text_exact_hash": selftest_exact["exact_hash_match"],
        "cuad_text_perturbed_overlap": selftest_perturbed["overlap"],
        "cuad_text_perturbed_similarity": selftest_perturbed["max_similarity"],
        "unrelated_text_overlap": selftest_random["overlap"],
        "unrelated_text_similarity": selftest_random["max_similarity"],
    }
    print("CUAD overlap self-test:", cuad_selftest, flush=True)

    rows_accepted = []
    rows_rejected = []
    seen_adsh_doc = set()
    seen_hashes = set()
    cik_count = Counter()
    overlap_dropped = 0
    parse_failures = 0
    title_rejects = 0

    for ctype, queries in TYPE_QUERIES.items():
        # 1. Collect candidates from every year window.
        by_window = {}
        for year in YEAR_WINDOWS:
            cands = []
            seen_local = set()
            for query in queries:
                for offset in FTS_PAGES:
                    hits = fts_search(query, year, offset)
                    for h in hits:
                        ft = (h["file_type"] or "").upper()
                        ext = h["file_name"].rsplit(".", 1)[-1].lower() if "." in h["file_name"] else ""
                        if not ft.startswith("EX-10"):
                            continue
                        if ext not in ("htm", "html", "txt", "pdf"):
                            continue
                        key = (h["adsh"], h["file_name"])
                        if key in seen_adsh_doc or key in seen_local:
                            continue
                        seen_local.add(key)
                        h["year_window"] = year
                        h["ext"] = ext
                        h["precise_query"] = query.lower().startswith('"this ')
                        cands.append(h)
            # Seeded order inside equal-priority groups, then: filename hint for
            # the wanted type first, PDF next, higher EDGAR relevance next.
            rng.shuffle(cands)
            hint = FILENAME_HINTS[ctype]
            cands.sort(
                key=lambda h: (
                    0 if h.get("precise_query") else 1,
                    0 if re.search(hint, h["file_name"], re.IGNORECASE) else 1,
                    0 if h["ext"] == "pdf" else 1,
                    -h.get("score", 0.0),
                )
            )
            by_window[year] = cands
            print(f"[{ctype}] window {year}: {len(cands)} EX-10 candidates", flush=True)

        # 2. Round-robin over windows, download and accept until quota.
        accepted_for_type = 0
        progress = True
        attempts = 0
        while accepted_for_type < args.per_type and progress:
            progress = False
            for year in YEAR_WINDOWS:
                if accepted_for_type >= args.per_type:
                    break
                cands = by_window[year]
                while cands:
                    h = cands.pop(0)
                    progress = True
                    attempts += 1
                    if attempts % 25 == 0:
                        print(
                            f"[{ctype}] attempts={attempts} accepted={accepted_for_type} "
                            f"title_rejects={title_rejects} overlap_drops={overlap_dropped}",
                            flush=True,
                        )
                    key = (h["adsh"], h["file_name"])
                    if key in seen_adsh_doc:
                        continue
                    seen_adsh_doc.add(key)
                    if cik_count[h["cik"]] >= MAX_PER_CIK:
                        continue
                    if NON_CONTRACT_FILENAME.search(h["file_name"]):
                        rows_rejected.append(
                            {**h, "status": "rejected_filename_noncontract", "note": h["file_name"]}
                        )
                        continue
                    ext = h["ext"]
                    url = doc_url(h["adsh"], h["cik"], h["file_name"])
                    local = RAW_DIR / f"{h['adsh']}_{h['file_name']}"
                    data, how = polite_get(url, local)
                    if data is None:
                        rows_rejected.append(
                            {**h, "url": url, "status": "download_failed", "note": str(how)}
                        )
                        continue
                    fname = h["file_name"]
                    try:
                        text, pages, page_text, mime = parse_document(fname, data)
                    except Exception as exc:  # parse failure is recorded, not hidden
                        parse_failures += 1
                        rows_rejected.append(
                            {**h, "url": url, "status": "failed_parse", "note": f"{type(exc).__name__}: {exc}"[:300]}
                        )
                        continue
                    if not has_meaningful_text(text):
                        parse_failures += 1
                        rows_rejected.append(
                            {**h, "url": url, "status": "failed_parse", "note": "no extractable text (scanned or empty)"}
                        )
                        continue
                    title_region, matched_type, clean_title = classify_title(text)
                    if not clean_title or matched_type != ctype:
                        title_rejects += 1
                        rows_rejected.append(
                            {**h, "url": url, "status": "rejected_title_mismatch",
                             "note": f"title={title_region[:160]!r} matched={matched_type!r}"}
                        )
                        continue
                    digest = hashlib.sha256(norm_alnum(text).encode("utf-8")).hexdigest()
                    if digest in seen_hashes:
                        rows_rejected.append({**h, "url": url, "status": "rejected_duplicate_document"})
                        continue
                    ov = cuad_overlap(text, cuad_index)
                    if ov["overlap"]:
                        overlap_dropped += 1
                        rows_rejected.append(
                            {**h, "url": url, "status": "dropped_cuad_overlap",
                             "note": json.dumps(ov)}
                        )
                        continue
                    sic_desc, company = sic_description(h["cik"])
                    rows_accepted.append(
                        {
                            "accession_number": h["adsh"],
                            "url": url,
                            "filing_year": int((h["file_date"] or f"{year}")[:4]),
                            "company_type": sic_desc or (
                                f"SIC {h['sics'][0]}" if h["sics"] else "unknown"
                            ),
                            "contract_type_guess": ctype,
                            "page_count": pages,
                            "format": ext,
                            "cik": h["cik"],
                            "company_name": company or h["display_name"],
                            "sic_code": (h["sics"] or [""])[0],
                            "filing_form": h["form"],
                            "file_type": h["file_type"],
                            "file_name": fname,
                            "local_path": local.relative_to(ROOT_DIR).as_posix(),
                            "sha256": digest,
                            "chars": len(text),
                            "title_region": title_region[:200],
                            "first_line": title_region[:160],
                            "title_match": True,
                            "cuad_exact_hash_match": ov["exact_hash_match"],
                            "cuad_max_similarity": ov["max_similarity"],
                            "cuad_closest_file": ov["closest_cuad_file"] or "",
                            "parse_status": "ok",
                            "parse_note": "",
                        }
                    )
                    seen_hashes.add(digest)
                    cik_count[h["cik"]] += 1
                    accepted_for_type += 1
                    print(
                        f"[{ctype}] ACCEPT {len(rows_accepted)} {h['adsh']} {year} {ext} "
                        f"pages={pages} chars={len(text)} sim={ov['max_similarity']}",
                        flush=True,
                    )
                    break
        print(f"[{ctype}] accepted {accepted_for_type}/{args.per_type}", flush=True)

    # 3. Save manifest.
    base_cols = [
        "accession_number", "url", "filing_year", "company_type", "contract_type_guess",
        "page_count", "format",
    ]
    extra_cols = [
        "cik", "company_name", "sic_code", "filing_form", "file_type", "file_name",
        "local_path", "sha256", "chars", "title_region", "first_line", "title_match",
        "cuad_exact_hash_match", "cuad_max_similarity", "cuad_closest_file",
        "parse_status", "parse_note",
    ]
    with MANIFEST.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=base_cols + extra_cols, extrasaction="ignore")
        w.writeheader()
        for r in rows_accepted:
            w.writerow(r)

    rej_path = OUT_DIR / "rejected_candidates.jsonl"
    with rej_path.open("w", encoding="utf-8") as fh:
        for r in rows_rejected:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": args.seed,
        "per_type_target": args.per_type,
        "year_windows": YEAR_WINDOWS,
        "fts_forms": "8-K,10-K,10-Q",
        "fts_pages": list(FTS_PAGES),
        "type_queries": TYPE_QUERIES,
        "type_title_patterns": TYPE_TITLE_PATTERNS,
        "title_check": {
            "heading_lines": "first 6 heading-like lines; the first 4 are matched",
            "head_block_lines_joined": HEAD_LINES,
            "non_contract_words": NON_CONTRACT_TITLE.pattern,
        },
        "cuad_similarity": {
            "text_normalisation": "unicode NFKC, lower-case, non-alphanumeric to single space",
            "exact_hash": "sha256 of the normalised full text",
            "similarity": "difflib.SequenceMatcher ratio on first 3000 normalised chars",
            "threshold": SIMILARITY_THRESHOLD,
            "prefilter": f"word 5-gram Jaccard >= {PREFILTER_JACCARD} before difflib",
            "cuad_reference_texts": len(cuad_index),
            "detector_selftest": cuad_selftest,
        },
        "max_per_company": MAX_PER_CIK,
        "accepted": len(rows_accepted),
        "accepted_by_type": dict(Counter(r["contract_type_guess"] for r in rows_accepted)),
        "accepted_by_format": dict(Counter(r["format"] for r in rows_accepted)),
        "accepted_by_year": dict(Counter(r["filing_year"] for r in rows_accepted)),
        "distinct_years": len({r["filing_year"] for r in rows_accepted}),
        "distinct_companies": len({r["cik"] for r in rows_accepted}),
        "dropped_cuad_overlap": overlap_dropped,
        "failed_parse": parse_failures,
        "rejected_title_mismatch": title_rejects,
        "rejected_other": len(rows_rejected) - overlap_dropped - parse_failures - title_rejects,
        "rejected_status_counts": dict(Counter(r["status"] for r in rows_rejected)),
        "network_errors": len(NETWORK_ERRORS),
        "network_error_samples": NETWORK_ERRORS[:5],
        "total_chars": sum(r["chars"] for r in rows_accepted),
        "median_pages": sorted(r["page_count"] for r in rows_accepted)[len(rows_accepted) // 2] if rows_accepted else None,
        "requests_note": "cached downloads in data/real_contracts/raw; raw FTS and company JSON cached in data/real_contracts/cache",
    }
    SUMMARY.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
