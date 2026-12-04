"""The README's "Adopt it in 10 lines" example must run and do what it says."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_adopt_example_runs(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    out = subprocess.run([sys.executable, str(ROOT / "examples" / "adopt.py")], cwd=tmp_path, env=env,
                         capture_output=True, text=True, check=True).stdout
    assert "'REVERT': 2" in out and "'KEEP': 1" in out and "'applied': 2" in out
    # bad price and the note built on it are reverted; the good note on order 2 is untouched
    assert "(1, '10.00', '')" in out and "(2, '20.00', 'normal order')" in out
