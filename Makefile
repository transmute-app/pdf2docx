PYTHON ?= python
.PHONY: install lint test visual build check

install:
	$(PYTHON) -m pip install -e . -r requirements-dev.txt

lint:
	$(PYTHON) -m ruff check pdf2docx test

test:
	$(PYTHON) -m pytest --cov=pdf2docx --cov-report=term-missing

visual:
	$(PYTHON) -m pytest -m visual -v

build:
	$(PYTHON) -m build
	$(PYTHON) -m twine check --strict dist/*

check: lint test build
