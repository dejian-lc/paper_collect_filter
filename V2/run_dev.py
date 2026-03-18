"""Run both backend and frontend together (development mode)."""
import subprocess
import sys
import time
import threading


def run_backend():
    subprocess.run([sys.executable, "run_backend.py"])


def run_frontend():
    time.sleep(2)  # Wait for backend to start
    subprocess.run([sys.executable, "run_frontend.py"])


if __name__ == "__main__":
    backend_thread = threading.Thread(target=run_backend, daemon=True)
    backend_thread.start()

    print("Backend starting on http://0.0.0.0:8000 ...")
    print("Frontend starting on http://0.0.0.0:7860 ...")

    run_frontend()
