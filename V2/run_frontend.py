"""Start the Gradio frontend."""
import os
import sys

# Ensure working directory is V2/ so that packages are importable
os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from frontend.gradio_app import build_ui

if __name__ == "__main__":
    app = build_ui()
    app.launch(server_name="0.0.0.0", server_port=7860)
