# Uses ./.venv if it exists, else the python3 on PATH (e.g. a container or an activated env).
PY ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

.PHONY: venv demo faults test relate-check clean

venv:
	python3 -m venv .venv && $(PY) -m pip install -q -e '.[test]'

demo:
	$(PY) -m unwind.cli demo

faults:
	$(PY) -m unwind.cli faults

test:
	$(PY) -m pytest -q

relate-check:
	sh scripts/relate-check.sh unwind.rl results/stats.json

clean:
	rm -rf tickets.db unwind.rl results/stats.json results/demo-output.txt results/ground_truth.json .pytest_cache
