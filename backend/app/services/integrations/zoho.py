"""Optional Zoho CRM adapter (off by default).

The application works fully without Zoho. When ``ZOHO_ENABLED`` is false the
adapter makes no network call and returns a clear ``disabled`` result with a
deterministic mock payload. When enabled but credentials or base URL are
missing it returns ``not_configured`` and still makes no network call.

The transport is injectable so tests can prove the network is never touched in
the disabled path and the enabled path calls it exactly once. No real credentials
are stored in code or tests.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from app.core.config import settings

Transport = Callable[[str, str, Optional[Dict[str, Any]]], Dict[str, Any]]


def _requests_transport(method: str, url: str, payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Default HTTP transport. Imported lazily so the disabled path needs no HTTP lib."""
    import requests

    response = requests.request(
        method,
        url,
        json=payload,
        timeout=10,
        headers={"Content-Type": "application/json"},
    )
    response.raise_for_status()
    try:
        return response.json()
    except ValueError:
        return {"raw": response.text}


class ZohoAdapter:
    """Small Zoho CRM adapter used by ``/organizations/{id}/zoho-sync``."""

    def __init__(
        self,
        enabled: Optional[bool] = None,
        transport: Optional[Transport] = None,
        api_base_url: Optional[str] = None,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
    ):
        self.enabled = settings.ZOHO_ENABLED if enabled is None else bool(enabled)
        self.transport = transport or _requests_transport
        self.api_base_url = (api_base_url if api_base_url is not None else settings.ZOHO_API_BASE_URL or "").rstrip("/")
        self.client_id = client_id if client_id is not None else settings.ZOHO_CLIENT_ID or ""
        self.client_secret = client_secret if client_secret is not None else settings.ZOHO_CLIENT_SECRET or ""

    @property
    def configured(self) -> bool:
        return bool(self.api_base_url and self.client_id and self.client_secret)

    def _describe(self, action: str, local_id: str, name: str) -> Dict[str, Any]:
        return {
            "action": action,
            "local_id": str(local_id),
            "name": name,
            "mock": {
                "zoho_external_id": f"mock-{action}-{local_id}",
                "name": name,
            },
        }

    def _call(self, method: str, path: str, payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not self.enabled:
            return {
                "provider": "zoho",
                "status": "disabled",
                "network_called": False,
                "message": "Zoho integration is off. No network call was made.",
            }
        if not self.configured:
            return {
                "provider": "zoho",
                "status": "not_configured",
                "network_called": False,
                "message": "Zoho is enabled but URL or credentials are missing. No network call was made.",
            }
        url = f"{self.api_base_url}{path}"
        data = self.transport(method, url, payload)
        return {
            "provider": "zoho",
            "status": "ok",
            "network_called": True,
            "data": data,
        }

    def get_organization(self, local_id: str, name: str) -> Dict[str, Any]:
        if not self.enabled or not self.configured:
            result = self._call("GET", "", None)
            result["result"] = self._describe("org", local_id, name)
            return result
        result = self._call("GET", f"/crm/v2/Accounts/{local_id}", None)
        result["result"] = {"local_id": str(local_id), "name": name}
        return result

    def sync_contact(
        self,
        local_id: str,
        name: str,
        email: Optional[str] = None,
        organization_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload = {"Name": name, "Email": email or "", "Organization_Id": organization_id}
        if not self.enabled or not self.configured:
            result = self._call("POST", "", None)
            result["result"] = self._describe("contact", local_id, name)
            return result
        result = self._call("POST", "/crm/v2/Contacts", payload)
        result["result"] = {"local_id": str(local_id), "name": name, "email": email}
        return result


def default_zoho_adapter() -> ZohoAdapter:
    return ZohoAdapter()
