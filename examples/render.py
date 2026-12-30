"""Use the backend environment and the same queue as the dashboard."""
from pathlib import Path
import subprocess

subprocess.run(["uv","run","--no-sync","python","-m","scripts.render_landscape"],
               cwd=Path(__file__).resolve().parents[1]/"backend",check=True)
