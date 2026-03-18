"""Start the FastAPI backend server."""
import os
import sys

# Ensure working directory is V2/ so that `backend` package is importable
os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import uvicorn
from backend.api import app

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
