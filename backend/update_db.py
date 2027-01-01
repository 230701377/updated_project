import sys
import os
from app.db.session import SessionLocal
from app.models.models import User
from app.core.security import hash_password

db = SessionLocal()

users_data = [
    {"email": "admin@acme.io", "full_name": "Alex Admin", "role": "admin", "department": "IT", "password": "admin1234!"},
    {"email": "legal@acme.io", "full_name": "Laura Legal", "role": "legal", "department": "Legal", "password": "legal1234!"},
    {"email": "finance@acme.io", "full_name": "Frank Finance", "role": "finance", "department": "Finance", "password": "finance1234!"},
    {"email": "compliance@acme.io", "full_name": "Casey Compliance", "role": "compliance_security", "department": "Compliance", "password": "compliance1234!"},
    {"email": "manager@acme.io", "full_name": "Morgan Manager", "role": "manager", "department": "Operations", "password": "manager1234!"},
    {"email": "exec@acme.io", "full_name": "Evan Executive", "role": "executive", "department": "Executive", "password": "Demo1234!"},
    {"email": "requester@acme.io", "full_name": "Riley Requester", "role": "contract_user", "department": "Engineering", "password": "Demo1234!"},
    {"email": "alice@acme.io", "full_name": "Alice User", "role": "contract_user", "department": "Engineering", "password": "__SUPABASE_ONLY__"},
    {"email": "bob@acme.io", "full_name": "Bob User", "role": "contract_user", "department": "Marketing", "password": "__SUPABASE_ONLY__"},
    {"email": "charlie@acme.io", "full_name": "Charlie User", "role": "contract_user", "department": "Operations", "password": "__SUPABASE_ONLY__"},
]

_CUSTOMER_PASSWORD_SENTINEL = "__SUPABASE_ONLY__"

for u in users_data:
    existing = db.query(User).filter(User.email == u["email"]).first()
    password = u["password"]
    if password == _CUSTOMER_PASSWORD_SENTINEL:
        # Do not store or re-hash a sentinel value in the application DB.
        # Admin must provision/activate customer accounts via Supabase Auth.
        if not existing:
            new_u = User(
                email=u["email"],
                full_name=u["full_name"],
                role=u["role"],
                department=u["department"],
                is_active=False,
            )
            db.add(new_u)
            print(f"Created inactive placeholder for {u['email']}")
        else:
            print(f"Skipped password provisioning for {u['email']} (customer account)")
        continue
    if existing:
        existing.hashed_password = hash_password(password)
        print(f"Updated {u['email']}")
    else:
        new_u = User(
            email=u["email"],
            full_name=u["full_name"],
            role=u["role"],
            department=u["department"],
            hashed_password=hash_password(password),
            is_active=True
        )
        db.add(new_u)
        print(f"Created {u['email']}")

db.commit()
db.close()
