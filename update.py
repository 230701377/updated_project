import re

with open('backend/scripts/seed.py', 'r') as f:
    content = f.read()

new_users = '''USERS = [
    {"email": "admin@acme.io", "full_name": "Alex Admin", "role": "admin", "department": "IT", "password": "admin1234!"},
    {"email": "legal@acme.io", "full_name": "Laura Legal", "role": "legal", "department": "Legal", "password": "legal1234!"},
    {"email": "finance@acme.io", "full_name": "Frank Finance", "role": "finance", "department": "Finance", "password": "finance1234!"},
    {"email": "compliance@acme.io", "full_name": "Casey Compliance", "role": "compliance_security", "department": "Compliance", "password": "compliance1234!"},
    {"email": "manager@acme.io", "full_name": "Morgan Manager", "role": "manager", "department": "Operations", "password": "manager1234!"},
    {"email": "alice@acme.io", "full_name": "Alice User", "role": "contract_user", "department": "Engineering", "password": "__SUPABASE_ONLY__"},
    {"email": "bob@acme.io", "full_name": "Bob User", "role": "contract_user", "department": "Marketing", "password": "__SUPABASE_ONLY__"},
    {"email": "charlie@acme.io", "full_name": "Charlie User", "role": "contract_user", "department": "Operations", "password": "__SUPABASE_ONLY__"},
    {"email": "requester@acme.io", "full_name": "Riley Requester", "role": "contract_user", "department": "Engineering", "password": "Demo1234!"},
]'''

new_ensure_users = '''def _ensure_users(db):
    out = {}
    _CUSTOMER_PASSWORD_SENTINEL = "__SUPABASE_ONLY__"
    for u in USERS:
        existing = db.query(User).filter(User.email == u["email"]).first()
        password = u.get("password", "Demo1234!")
        if password == _CUSTOMER_PASSWORD_SENTINEL:
            if existing:
                out[u["email"]] = existing
            else:
                new_u = User(
                    email=u["email"],
                    full_name=u["full_name"],
                    role=u["role"],
                    department=u["department"],
                    is_active=False,
                )
                db.add(new_u)
                db.flush()
                out[u["email"]] = new_u
            continue
        if existing:
            existing.hashed_password = hash_password(password)
            out[u["email"]] = existing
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
            db.flush()
            out[u["email"]] = new_u
    db.commit()
    return out'''

content = re.sub(r'USERS = \[.*?\]', new_users, content, flags=re.DOTALL)
content = re.sub(r'def _ensure_users\(db\):.*?return out', new_ensure_users, content, flags=re.DOTALL)

with open('backend/scripts/seed.py', 'w') as f:
    f.write(content)
