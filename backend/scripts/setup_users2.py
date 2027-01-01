import sys
sys.path.append('.')
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models.models import User
from app.core.security import hash_password
import requests

SUPABASE_SERVICE_ROLE_KEY = os.environ.get('SUPABASE_SERVICE_ROLE_KEY')
SUPABASE_URL = os.environ.get('SUPABASE_URL') or 'https://kvwxhfuxoljenoysodoj.supabase.co'

if SUPABASE_SERVICE_ROLE_KEY:
    headers = {'apikey': SUPABASE_SERVICE_ROLE_KEY, 'Authorization': f'Bearer {SUPABASE_SERVICE_ROLE_KEY}', 'Content-Type': 'application/json'}
else:
    raise RuntimeError('SUPABASE_SERVICE_ROLE_KEY must be provided via environment variable; do not commit Supabase service role keys into scripts.')

engine = create_engine('postgresql://contracts:contracts@localhost:5432/contracts')
SessionLocal = sessionmaker(bind=engine)
db = SessionLocal()

CUSTOMER_PASSWORD_SENTINEL = '__SUPABASE_ONLY__'

desired_users = [
    {'email': 'admin@acme.io', 'role': 'admin', 'pw': 'admin1234!', 'name': 'Admin'},
    {'email': 'legal@acme.io', 'role': 'legal', 'pw': 'legal1234!', 'name': 'Legal Team'},
    {'email': 'manager@acme.io', 'role': 'manager', 'pw': 'manager1234!', 'name': 'Manager Team'},
    {'email': 'finance@acme.io', 'role': 'finance', 'pw': 'finance1234!', 'name': 'Finance Team'},
    {'email': 'compliance@acme.io', 'role': 'compliance_security', 'pw': 'compliance1234!', 'name': 'Compliance Team'},
    {'email': 'alice@acme.io', 'role': 'contract_user', 'pw': CUSTOMER_PASSWORD_SENTINEL, 'name': 'Alice Contract'},
    {'email': 'bob@acme.io', 'role': 'contract_user', 'pw': CUSTOMER_PASSWORD_SENTINEL, 'name': 'Bob Contract'},
    {'email': 'charlie@acme.io', 'role': 'contract_user', 'pw': CUSTOMER_PASSWORD_SENTINEL, 'name': 'Charlie Contract'},
]

for d in desired_users:
    u = db.query(User).filter(User.email == d['email']).first()
    if not u:
        u = User(email=d['email'], full_name=d['name'], role=d['role'], is_active=True)
        db.add(u)

    if d['pw'] == CUSTOMER_PASSWORD_SENTINEL:
        u.is_active = False
        u.hashed_password = None
        print(f'Skipped password provisioning for customer account {d["email"]}; must be provisioned in Supabase Auth.')
        continue

    u.hashed_password = hash_password(d['pw'])

    res = requests.get(f'{SUPABASE_URL}/auth/v1/admin/users', headers=headers)
    users_data = res.json()
    su_id = None
    if isinstance(users_data, dict) and 'users' in users_data:
        users_list = users_data['users']
    else:
        users_list = users_data

    for su in users_list:
        if su.get('email') == d['email']:
            su_id = su.get('id')
            break

    if su_id:
        print(f'Updating password for {d["email"]} in Supabase...')
        requests.put(f'{SUPABASE_URL}/auth/v1/admin/users/{su_id}', headers=headers, json={'password': d['pw'], 'email_confirm': True})
    else:
        print(f'Creating {d["email"]} in Supabase...')
        requests.post(f'{SUPABASE_URL}/auth/v1/admin/users', headers=headers, json={'email': d['email'], 'password': d['pw'], 'email_confirm': True})

db.commit()
print('Done!')
