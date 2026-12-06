"""Owner tool: give a student who forgot their PIN a new one.

    python reset_pin.py "Ravi Kumar" 4821

It uses the same database as the app. For the online database, set DATABASE_URL first:
    Windows PowerShell:  $env:DATABASE_URL = "postgresql://..."
    Mac / Linux:         export DATABASE_URL="postgresql://..."
Without DATABASE_URL it uses the local history.db next to this file.
"""
import os
import sys
from pathlib import Path

import store

if len(sys.argv) != 3: sys.exit(__doc__)
db = store.Store(os.environ.get("DATABASE_URL") or f"sqlite:///{Path(__file__).resolve().parent / 'history.db'}")
err = db.set_pin(sys.argv[1], sys.argv[2])
sys.exit(err) if err else print(f"New PIN set for {sys.argv[1]}. They can sign in with it now.")
