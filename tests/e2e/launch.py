"""Start the app against an isolated DB with an in-memory keyring. Usage: launch.py <db_path> <port>"""
import os, sys
from pathlib import Path
db_path = Path(sys.argv[1]).resolve(); port = sys.argv[2]
os.environ['BUDGET_PORT'] = port
ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'src'
sys.path.insert(0, str(SRC))
import keyring
from keyring.backend import KeyringBackend
class MemoryKeyring(KeyringBackend):
    priority = 100
    store = {}
    def get_password(self, s, u): return self.store.get((s, u))
    def set_password(self, s, u, p): self.store[(s, u)] = p
    def delete_password(self, s, u): self.store.pop((s, u), None)
keyring.set_keyring(MemoryKeyring())
import app
app.DB_PATH = db_path
try:
    app.DB_PATH.relative_to(ROOT / 'data')
except ValueError:
    pass
else:
    raise AssertionError(f'test DB must not be under data/: {app.DB_PATH}')
assert app.DB_PATH.resolve() != (ROOT / 'data' / '經費管理.db').resolve(), app.DB_PATH
sys.argv.append('--no-browser')
app.main()
