import sys
import os
from app.db.session import SessionLocal
from app.models.models import Contract

db = SessionLocal()

c1 = db.query(Contract).filter(Contract.contract_number == 'CT-RENEW-001').first()
if c1:
    c1.title = "UrgentTech Global SaaS Subscription Agreement"

c2 = db.query(Contract).filter(Contract.contract_number == 'CT-RENEW-002').first()
if c2:
    c2.title = "FutureWorks IVD Manufacturing Master Agreement"

db.commit()
print("Updated contract names")
db.close()
