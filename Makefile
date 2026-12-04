PY ?= .venv/bin/python

.PHONY: venv demo faults test clean

venv:
	python3 -m venv .venv && $(PY) -m pip install -q -e '.[test]'

demo:
	$(PY) -m unwind.cli demo

faults:
	$(PY) -m unwind.cli faults

test:
	$(PY) -m pytest -q

clean:
	rm -rf tickets.db unwind.rl results/stats.json results/demo-output.txt results/ground_truth.json .pytest_cache
