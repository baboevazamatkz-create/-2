"""Local by default; explicit isolated demo only behind the private Cloud gateway."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
import uvicorn

from server.auth import MODE

if __name__ == "__main__":
    uvicorn.run(
        "server.main:app",
        host="0.0.0.0" if MODE == "demo" else "127.0.0.1",
        port=3000,
        access_log=False,
        proxy_headers=False,
    )
