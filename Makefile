# Classical Music Recording Catalogue — build targets. Python 3.11+, stdlib only.

PYTHON ?= $(or $(shell command -v /Users/nicolo/.local/bin/python3.12 2>/dev/null),python3)

.PHONY: all seed build site validate test lux-run lux-check clean

all: build site

seed:            ## non-destructive merge of engine/seed_catalogue.py into data/seed.json
	$(PYTHON) engine/seed_catalogue.py

build:           ## compute Source Verification Scores and write build/catalogue.json
	$(PYTHON) engine/build_catalogue.py

site: build      ## render docs/ (the published GitHub Pages site). No network.
	$(PYTHON) site/render.py
	$(PYTHON) site/build_site.py
	$(PYTHON) site/build_gallery.py

validate:        ## light CI checks on seed, editorial entries, barcodes, and quotes
	$(PYTHON) agents/validate.py

test:            ## run the unit test suite
	$(PYTHON) -m unittest discover -s tests -q

lux-check:       ## check LuX (:8080), SearXNG (:8888), gh auth, and validation
	$(PYTHON) -m tools.lux_worker check --repo .

lux-run:         ## run one bounded local LuX pass (dry-run by default)
	$(PYTHON) -m tools.lux_worker run --repo . --max-identities 10 --max-works 1 --dry-run

clean:
	rm -rf docs/index.html docs/entries.html docs/gallery.html docs/composers docs/works build/catalogue.json .cache
