"""Connector providers offered to customers, and how their adapter is built."""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from packages.connectors.base import BaseConnector
from packages.connectors.generic_rest import GenericRestConnector
from packages.connectors.quickbooks import QuickBooksConnector
from packages.connectors.shopify import ShopifyConnector
from packages.database.models import ConnectorType


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    category: str
    type: ConnectorType
    adapter: type
    required: Tuple[str, ...]

    @property
    def native(self) -> bool:
        return self.adapter is not GenericRestConnector

    def describe(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "status": "Available",
            "type": self.type.value,
            "category": self.category,
            "adapter": "native" if self.native else "rest",
            "required_credentials": list(self.required),
        }


PROVIDERS: Dict[str, Provider] = {
    p.id: p
    for p in (
        Provider("quickbooks", "QuickBooks Online", "General Ledger", ConnectorType.ERP, QuickBooksConnector,
                 ("realm_id", "access_token")),
        Provider("shopify", "Shopify", "E-Commerce Store", ConnectorType.API, ShopifyConnector,
                 ("shop_domain", "access_token")),
        # No dedicated adapter: these use the REST adapter with the customer's own endpoint
        Provider("sap", "SAP S/4HANA", "Enterprise ERP", ConnectorType.ERP, GenericRestConnector, ("base_url",)),
        Provider("salesforce", "Salesforce", "CRM", ConnectorType.CRM, GenericRestConnector, ("base_url",)),
        Provider("netsuite", "Oracle NetSuite", "Enterprise ERP", ConnectorType.ERP, GenericRestConnector,
                 ("base_url",)),
        Provider("custom", "Custom REST API", "REST", ConnectorType.API, GenericRestConnector, ("base_url",)),
    )
}


def find_provider(value: str) -> Optional[Provider]:
    """Look a provider up by id or display name."""
    wanted = value.strip().lower()
    return PROVIDERS.get(wanted) or next((p for p in PROVIDERS.values() if p.name.lower() == wanted), None)


def missing_credentials(provider: Provider, credentials: Dict[str, Any]) -> List[str]:
    return [key for key in provider.required if not credentials.get(key)]


def build_connector(provider: Provider, organization_id: UUID, credentials: Dict[str, Any], **options: Any) -> BaseConnector:
    """Create the adapter. It must be closed with `disconnect()`."""
    return provider.adapter(
        tenant_id=str(organization_id),
        organization_id=str(organization_id),
        credentials=dict(credentials),
        **options,
    )
