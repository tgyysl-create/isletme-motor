import sys
from datetime import datetime


def log(mesaj):
    print(f"[{datetime.now():%H:%M:%S}] {mesaj}", flush=True)
    sys.stdout.flush()
