# Uses ./.venv if it exists, else the python3 on PATH (e.g. a container or an activated env).
PY ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

.PHONY: venv lock demo faults test relate-check graph-answers clean

venv:
	python3 -m venv .venv && .venv/bin/pip install -q -r requirements.lock && .venv/bin/pip install -q --no-deps -e .

lock:
	uv pip compile pyproject.toml --all-extras --universal --python-version 3.11 -o requirements.lock

demo:
	$(PY) -m unwind.cli demo

faults:
	$(PY) -m unwind.cli faults

test:
	$(PY) -m pytest -q

relate-check:
	sh scripts/relate-check.sh unwind.rl results/stats.json

graph-answers: relate-check
	sh scripts/graph-answers.sh unwind.rl results/graph-answers.txt

clean:
	rm -rf tickets.db unwind.rl results/stats.json results/demo-output.txt results/ground_truth.json .pytest_cache
