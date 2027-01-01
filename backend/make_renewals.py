import sys
import os
from datetime import datetime, timedelta, timezone
from app.db.session import SessionLocal
from app.models.models import User, Contract

db = SessionLocal()

alice = db.query(User).filter(User.email == 'alice@acme.io').first()
if not alice:
    print("Alice not found")
    sys.exit(1)

# Contract 1: Action Required (Expiring very soon, notice period passed)
now = datetime.now(timezone.utc)
c1 = Contract(
    title="Sample Renewal - Urgent (Action Required)",
    contract_number="CT-RENEW-001",
    contract_type="vendor",
    status="active",
    counterparty="UrgentTech Services",
    owner_id=alice.id,
    department="Engineering",
    value_amount=15000.0,
    value_currency="USD",
    effective_date=now - timedelta(days=350),
    expiration_date=now + timedelta(days=15),  # Expires in 15 days
    auto_renew=True,
    renewal_notice_days=30, # Notice was required 30 days before, so 15 days ago! ACTION REQUIRED
    description="This is a sample contract injected to demonstrate the ACTION REQUIRED state on the Renewals page.",
)

# Contract 2: Upcoming Renewal (Expiring in 90 days)
c2 = Contract(
    title="Sample Renewal - Upcoming (90 Days)",
    contract_number="CT-RENEW-002",
    contract_type="msa",
    status="active",
    counterparty="FutureWorks Cloud",
    owner_id=alice.id,
    department="Engineering",
    value_amount=85000.0,
    value_currency="USD",
    effective_date=now - timedelta(days=275),
    expiration_date=now + timedelta(days=90),  # Expires in 90 days
    auto_renew=False,
    renewal_notice_days=60,
    description="This is a sample contract injected to demonstrate an upcoming renewal on the Renewals page.",
)

db.add(c1)
db.add(c2)
db.commit()
print("Added 2 sample renewal contracts for Alice")
db.close()
