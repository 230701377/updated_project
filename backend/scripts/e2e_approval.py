import sys, time, tempfile, os
sys.path.insert(0, ".")
import requests
from app.db.session import SessionLocal
from app.models.models import Approval
from sqlalchemy import text as st

PROXY = "http://127.0.0.1:3000/api/proxy"
API = "http://127.0.0.1:8000/api/v1"
tok = requests.post(f"{API}/auth/login", json={"email": "admin@acme.io", "password": "admin1234!"}, timeout=30).json()["access_token"]
H = {"Authorization": f"Bearer {tok}"}

body = """MASTER SERVICES AGREEMENT

This Master Services Agreement is entered between Atlas Systems Inc. and Bright Path LLC.

1. Services. Supplier shall provide the services described in each statement of work.
2. Payment. Customer shall pay undisputed invoices within thirty days of receipt.
3. Termination. Either party may terminate for material breach after thirty days notice.
4. Confidentiality. Each party shall protect the other party's confidential information.
5. Limitation of Liability. Liability shall not exceed fees paid in the prior twelve months.
6. Governing Law. This Agreement is governed by the laws of the State of Delaware.
"""
path = os.path.join(tempfile.gettempdir(), "e2e_approval.txt")
open(path, "w", encoding="utf-8").write(body)
with open(path, "rb") as f:
    r = requests.post(f"{PROXY}/contracts/upload", headers=H,
                      files={"file": ("e2e_approval.txt", f, "text/plain")},
                      data={"title": f"E2E APPROVAL {int(time.time())}"}, timeout=120)
print("upload", r.status_code)
cid = r.json()["id"]
for _ in range(40):
    d = requests.get(f"{API}/contracts/{cid}", headers=H, timeout=30).json()
    if d.get("processing_status") in ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED"):
        break
    time.sleep(1)
print("analysis", d.get("processing_status"))

r = requests.post(f"{API}/contracts/{cid}/submit-for-review", headers=H, timeout=60)
print("submit", r.status_code)
if r.status_code >= 400:
    print(r.text[:300]); raise SystemExit(1)

# Each approval activates the next step, so re-read the pending step every time.
for _ in range(8):
    db = SessionLocal()
    row = db.execute(st(
        "select id, step_index, step_name from approvals "
        "where contract_id=:c and decision='pending' order by step_index limit 1"
    ), {"c": cid}).first()
    db.close()
    if not row:
        break
    approve_id, idx, name = row
    res = requests.post(f"{API}/approvals/{approve_id}/approve", headers=H,
                        json={"decision": "approved", "comments": "approved in e2e"},
                        timeout=60)
    print(f"approve step {idx} {name}: {res.status_code}")

final = requests.get(f"{API}/contracts/{cid}", headers=H, timeout=30).json()
print("final status:", final.get("status"))
