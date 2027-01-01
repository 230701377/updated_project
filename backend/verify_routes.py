import importlib, sys
for k in list(sys.modules):
    if k.startswith('app.'):
        del sys.modules[k]
import app.main

app = app.main.app

def walk(n, out):
    if not getattr(n, 'routes', None):
        return
    for r in n.routes:
        if hasattr(r, 'path') and r.path:
            out.append((r.path, r.methods, type(r).__name__))
        walk(r, out)

out = []
walk(app, out)
cust = [(p, m, t) for p, m, t in out if 'customer' in p]
print('TOTAL_MOUNTED_ROUTES', len(out))
print('CUSTOMER_ROUTES', len(cust))
for p, m, t in sorted(cust):
    print(p, m)
