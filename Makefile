PYTHON ?= python
.PHONY: install lint test visual build check

install:
	$(PYTHON) -m pip install -e . -r requirements-dev.txt

lint:
	$(PYTHON) -m ruff check pdf2docx test tools

test:
	$(PYTHON) -m pytest --cov=pdf2docx --cov-report=term-missing --cov-precision=2 --cov-fail-under=93

visual:
	$(PYTHON) -m pytest -m visual -v

build:
	$(PYTHON) -m build
	$(PYTHON) -m twine check --strict dist/*

check: lint test build
