import sys, os
os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())

# Wipe cached app modules to simulate a cold import
for k in list(sys.modules):
    if k.startswith('app'):
        del sys.modules[k]

ns = __import__('app.main', fromlist=['app'])
app = ns.app

print('customer-related mounted routes from fresh import:')
for r in app.routes:
    if r.path and 'customer' in r.path:
        print(' ', r.path, tuple(r.methods))
