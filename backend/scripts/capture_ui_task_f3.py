"""Task F3: open the real screens with Playwright and capture evidence.

Local only. Uses the seeded demo admin account from DEMO.md and Chrome already
installed on the machine (Playwright channel="chrome", no browser download).

For each page it records the URL, HTTP status, visible heading text, console
errors, page errors and failed API responses, and saves a desktop screenshot to
results/task-f3-ui/. It does not submit any approval decision or create data.

Run from backend/ with the backend (127.0.0.1:8000) and frontend
(127.0.0.1:3000) running:

    .venv/Scripts/python.exe scripts/capture_ui_task_f3.py
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = BACKEND_ROOT.parent / "results" / "task-f3-ui"
BASE = "http://127.0.0.1:3000"
API = "http://127.0.0.1:8000/api/v1"
EMAIL = "admin@acme.io"
PASSWORD = "admin1234!"


def main() -> int:
    from playwright.sync_api import sync_playwright

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": BASE,
        "viewport": {"width": 1440, "height": 900},
        "browser": "chrome (Playwright channel=chrome, headless)",
        "account": EMAIL,
        "pages": [],
    }

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900}, locale="en-US")
        page = context.new_page()

        console_errors: list[str] = []
        page_errors: list[str] = []
        failed_responses: list[str] = []
        current = {"name": "login"}

        def on_console(msg):
            if msg.type == "error":
                console_errors.append(f"[{current['name']}] {msg.text}")

        def on_pageerror(err):
            page_errors.append(f"[{current['name']}] {err}")

        def on_response(resp):
            if resp.status >= 400:
                failed_responses.append(
                    f"[{current['name']}] {resp.status} {resp.url}")

        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("response", on_response)

        # --- login through the real form -----------------------------------
        page.goto(f"{BASE}/login", wait_until="networkidle")
        page.fill('input[type="email"]', EMAIL)
        page.fill('input[type="password"]', PASSWORD)
        page.click('button[type="submit"]')
        # Admin lands on /admin/users, other roles on /dashboard.
        page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
        page.wait_for_load_state("networkidle")
        token = page.evaluate("() => localStorage.getItem('access_token')")
        assert token, "login did not store an access token"
        headers = {"Authorization": f"Bearer {token}"}

        # --- look up synthetic rows for detail pages ------------------------
        contracts = page.request.get(
            f"{API}/contracts?limit=100", headers=headers).json()
        items = contracts if isinstance(contracts, list) else contracts.get("items", [])
        demo1 = next(c for c in items if c.get("contract_number") == "SYN-DEMO-001")
        demo2 = next(c for c in items if c.get("contract_number") == "SYN-DEMO-002")
        contract_id = demo1["id"]
        orgs = page.request.get(f"{API}/organizations", headers=headers).json()
        org_items = orgs if isinstance(orgs, list) else orgs.get("items", orgs.get("organizations", []))
        synthetic_org = next(o for o in org_items if o.get("is_synthetic"))
        org_id = synthetic_org["id"]

        def capture(name: str, url: str, wait_text: str | None = None,
                    full_page: bool = True, action=None) -> dict:
            current["name"] = name
            before_console = len(console_errors)
            before_page = len(page_errors)
            before_failed = len(failed_responses)
            resp = page.goto(url, wait_until="networkidle")
            page.wait_for_timeout(800)
            if wait_text:
                try:
                    page.get_by_text(wait_text, exact=False).first.wait_for(
                        state="visible", timeout=15000)
                except Exception:
                    pass
            if action is not None:
                action(page)
                page.wait_for_timeout(800)
            shot = OUT_DIR / f"{name}.png"
            page.screenshot(path=str(shot), full_page=full_page)
            body_text = page.inner_text("body")
            headings = page.eval_on_selector_all(
                "h1, h2", "els => els.map(e => e.innerText.trim()).filter(Boolean)")
            entry = {
                "name": name,
                "url": url,
                "http_status": resp.status if resp is not None else None,
                "title": page.title(),
                "headings": headings[:20],
                "text_len": len(body_text),
                "screenshot": str(shot.relative_to(BACKEND_ROOT.parent)).replace("\\", "/"),
                "console_errors": console_errors[before_console:],
                "page_errors": page_errors[before_page:],
                "failed_responses": failed_responses[before_failed:],
            }
            report["pages"].append(entry)
            print(f"{name}: status={entry['http_status']} headings={headings[:3]} "
                  f"console_errors={len(entry['console_errors'])} "
                  f"failed={len(entry['failed_responses'])}")
            return entry

        capture("settings_company", f"{BASE}/settings/company", "Company profile")
        capture("playbook", f"{BASE}/playbook", "From the viewpoint of")
        capture("contracts", f"{BASE}/contracts", "Contracts")
        capture(
            "contract_detail_findings",
            f"{BASE}/contracts/{contract_id}",
            "SYN-DEMO-001",
            action=_open_risks_tab,
        )
        capture("contracts_new", f"{BASE}/contracts/new", "Contract type and our role")
        capture(
            "upload_dialog",
            f"{BASE}/contracts",
            "Contracts",
            full_page=False,
            action=lambda pg: _open_upload_dialog(pg),
        )
        capture("organizations", f"{BASE}/organizations", "Organizations")
        capture("organization_detail", f"{BASE}/organizations/{org_id}", "Contacts (")
        # Viewport screenshot: the approvals inbox lists every contract card and
        # a full-page image would be tens of megabytes and unreadable.
        capture("approvals", f"{BASE}/approvals", "SYN-DEMO-001", full_page=False)
        try:
            capture(
                "approval_decision_modal",
                f"{BASE}/approvals",
                "SYN-DEMO-001",
                full_page=False,
                action=lambda pg: _open_decision_modal(pg),
            )
        except Exception as exc:  # record and keep the rest of the report
            report["pages"].append({
                "name": "approval_decision_modal", "error": f"{type(exc).__name__}: {exc}",
                "console_errors": console_errors[-5:],
            })
            print(f"approval_decision_modal failed: {exc}")

        browser.close()

    report["console_errors_total"] = len(console_errors)
    report["page_errors_total"] = len(page_errors)
    report["failed_responses_total"] = len(failed_responses)
    report["console_errors"] = console_errors
    report["page_errors"] = page_errors
    report["failed_responses"] = failed_responses
    (OUT_DIR / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"console errors: {len(console_errors)}; page errors: {len(page_errors)}; "
          f"failed responses: {len(failed_responses)}")
    print(f"wrote {OUT_DIR / 'report.json'}")
    return 0


def _open_risks_tab(page) -> None:
    """Open the Risks tab and wait for the three-block findings panel."""
    button = page.get_by_role("button", name="Risks (7)", exact=False).first
    if not button.is_visible():
        button = page.locator('button:has-text("Risks (")').first
    button.click(timeout=10000)
    page.get_by_text("Suggested mitigation", exact=False).first.wait_for(
        state="visible", timeout=20000)


def _open_upload_dialog(page) -> None:
    page.get_by_role("button", name="New contract").first.click(timeout=10000)
    page.get_by_text("Upload & Create Contract", exact=False).first.wait_for(
        state="visible", timeout=10000)


def _open_decision_modal(page) -> None:
    # Open the dialog on the seeded pending-Legal contract (SYN-DEMO-001) to
    # capture the risk findings beside the decision controls. Do not submit.
    card = page.locator(".card", has_text="SYN-DEMO-001").first
    card.scroll_into_view_if_needed()
    button = card.locator('button:has-text("Request Changes")').first
    button.click(timeout=10000)
    page.get_by_text("Risk findings for this decision", exact=False).first.wait_for(
        state="visible", timeout=10000)


if __name__ == "__main__":
    raise SystemExit(main())
