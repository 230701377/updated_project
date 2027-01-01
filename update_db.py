import sys
import os
sys.path.insert(0, os.path.abspath('backend'))
from backend.app.db.session import SessionLocal
from backend.app.models.models import User
from backend.app.core.security import hash_password

db = SessionLocal()

users_data = [
    {"email": "admin@acme.io", "full_name": "Alex Admin", "role": "admin", "department": "IT", "password": "admin1234!"},
    {"email": "legal@acme.io", "full_name": "Laura Legal", "role": "legal", "department": "Legal", "password": "legal1234!"},
    {"email": "finance@acme.io", "full_name": "Frank Finance", "role": "finance", "department": "Finance", "password": "finance1234!"},
    {"email": "compliance@acme.io", "full_name": "Casey Compliance", "role": "compliance_security", "department": "Compliance", "password": "compliance1234!"},
    {"email": "manager@acme.io", "full_name": "Morgan Manager", "role": "manager", "department": "Operations", "password": "manager1234!"},
    {"email": "alice@acme.io", "full_name": "Alice User", "role": "contract_user", "department": "Engineering", "password": "contract1234!"},
    {"email": "bob@acme.io", "full_name": "Bob User", "role": "contract_user", "department": "Marketing", "password": "contract1234!"},
    {"email": "charlie@acme.io", "full_name": "Charlie User", "role": "contract_user", "department": "Operations", "password": "contract1234!"},
]

for u in users_data:
    existing = db.query(User).filter(User.email == u["email"]).first()
    if existing:
        existing.hashed_password = hash_password(u["password"])
        print(f"Updated {u['email']}")
    else:
        new_u = User(
            email=u["email"],
            full_name=u["full_name"],
            role=u["role"],
            department=u["department"],
            hashed_password=hash_password(u["password"]),
            is_active=True
        )
        db.add(new_u)
        print(f"Created {u['email']}")

db.commit()
db.close()
