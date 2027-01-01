import os
os.environ["PYTHONIOENCODING"] = "utf-8"

import app
from app.main import app as a

print("OK_IMPORT")

customer_routes = [str(r.path) for r in a.routes if r.path and "customer" in str(r.path)]
print("CUSTOMER_ROUTES:")
for r in sorted(set(customer_routes)):
    print(" ", r)
