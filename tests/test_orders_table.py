"""Regression: investigate + undo + review work on a table that is not `tickets`.

The store records which table it covers (a (:Config) node), so the CLI needs no --table
after the first Recorder; examples/adopt.py records an `orders` table.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(args, cwd):
    env = {**os.environ, "PYTHONPATH": str(ROOT), "NO_COLOR": "1"}
    return subprocess.run([sys.executable, "-m", "unwind.cli", "--db", "shop.db", "--graph", "shop.rl", *args],
                          cwd=cwd, env=env, capture_output=True, text=True)


def _record(tmp_path, extra=()):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    script = (
        "import sqlite3\n"
        "from unwind.recorder import Recorder\n"
        "db = sqlite3.connect('shop.db')\n"
        "db.execute('CREATE TABLE orders (id INTEGER PRIMARY KEY, price TEXT, note TEXT)')\n"
        "db.execute(\"INSERT INTO orders VALUES (1, '10.00', ''), (2, '20.00', '')\"); db.commit()\n"
        "with Recorder('shop.db', 'shop.rl', table='orders', prefix='order') as rec:\n"
        "    rec.write('pricer', 1, 'price', '0.01')\n"
        "    price = rec.read('summarizer', 1, 'price')\n"
        "    rec.write('summarizer', 1, 'note', f'bargain at {price}')\n"
        "    rec.write('pricer', 2, 'price', '0.02')\n"
        "    rec.begin_task('summarizer')\n"
        "    rec.write('summarizer', 2, 'note', 'normal order')\n"
    )
    subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env, check=True)
    # a human fixes order 2's price by hand, outside the recorder -> REVIEW outside-edit
    import sqlite3
    db = sqlite3.connect(tmp_path / "shop.db")
    db.execute("UPDATE orders SET price = '19.99' WHERE id = 2")
    db.commit()
    db.close()


def test_investigate_undo_review_on_orders(tmp_path):
    _record(tmp_path)
    r = _run(["investigate", "pricer"], tmp_path)
    assert r.returncode == 0, r.stderr
    r = _run(["undo", "pricer"], tmp_path)
    assert r.returncode == 0, r.stderr
    r = _run(["review", "INC-pricer"], tmp_path)
    assert r.returncode == 0, r.stderr
    assert "1 write(s) need a human" in r.stdout and "outside-edit" in r.stdout
    import sqlite3
    rows = sqlite3.connect(tmp_path / "shop.db").execute("SELECT * FROM orders ORDER BY id").fetchall()
    assert rows == [(1, "10.00", ""), (2, "19.99", "normal order")]


def test_table_mismatch_is_refused(tmp_path):
    _record(tmp_path)
    r = _run(["--table", "tickets", "review", "INC-pricer"], tmp_path)
    assert r.returncode != 0 and "records table 'orders'" in r.stderr
