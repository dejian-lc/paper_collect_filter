"""Run both backend and frontend together (development mode)."""
import os
import subprocess
import sys
import time
import threading


BACKEND_HOST = os.environ.get("BACKEND_HOST", "127.0.0.1")
BACKEND_PORT = os.environ.get("BACKEND_PORT", "8000")
FRONTEND_HOST = os.environ.get("FRONTEND_HOST", "127.0.0.1")
FRONTEND_PORT = os.environ.get("FRONTEND_PORT", "7860")


def run_backend():
    subprocess.run([sys.executable, "run_backend.py"])


def run_frontend():
    time.sleep(2)  # Wait for backend to start
    env = os.environ.copy()
    env.setdefault("BACKEND_URL", f"http://{BACKEND_HOST}:{BACKEND_PORT}")
    subprocess.run([sys.executable, "run_frontend.py"], env=env)


if __name__ == "__main__":
    backend_thread = threading.Thread(target=run_backend, daemon=True)
    backend_thread.start()

    print(f"Backend starting on http://{BACKEND_HOST}:{BACKEND_PORT} ...")
    print(f"Frontend starting on http://{FRONTEND_HOST}:{FRONTEND_PORT} ...")

    run_frontend()
