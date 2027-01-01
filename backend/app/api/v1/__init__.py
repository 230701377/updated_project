from app.api.v1 import (
    auth,
    contracts,
    ai,
    approvals,
    obligations,
    qa,
    audit,
    analytics,
    templates,
    websockets,
    redlines,
    signatures,
    reviews,
    ai_reviews,
    reviewer,
    customer,
    tracking,
    notifications,
    governance,
)

__all__ = [
    "auth",
    "contracts",
    "ai",
    "approvals",
    "obligations",
    "qa",
    "audit",
    "analytics",
    "templates",
    "websockets",
    "redlines",
    "signatures",
    "reviews",
    "ai_reviews",
    "reviewer",
    "customer",
    "tracking",
    "notifications",
    "governance",
]


def start_customer_realtime_listener(app):
    return customer.start_customer_realtime_listener(app)
