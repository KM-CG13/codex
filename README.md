# LLMO Audit

LLMO Audit is a deterministic website-auditing core for evaluating whether pages
are crawlable, extractable, structured, and easy for search and AI systems to
understand.

The core deliberately separates:

1. fetching and preserving page snapshots;
2. extracting normalized facts from those snapshots;
3. evaluating versioned rules;
4. aggregating site-level metrics;
5. rendering the same facts for different audiences.

AI-based semantic analysis and external AI visibility monitoring are optional
future layers. They are not required for the deterministic technical audit.

## Current v0.1 scope

- Same-site crawling with robots.txt and sitemap discovery
- Content-addressed, compressed HTML snapshots
- HTML, metadata, links, canonical, robots directives, and structured-data extraction
- Versioned page- and site-level rules with evidence
- Category scores and critical blockers (no opaque overall score)
- Deterministic JSON output
- Engineer and sales/stakeholder HTML reports generated from the same findings
- Local HTML analysis without network access

## Installation

Python 3.12 or newer is required.

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
```

Browser rendering and semantic clustering are planned extensions and are not
implemented in v0.1.

## Usage

Analyze one saved HTML file:

```powershell
.\.venv\Scripts\llmo-audit analyze-html .\page.html `
  --url https://example.com/page `
  --output .\output
```

Reports are generated in Japanese by default. Use `--locale en` for English:

```powershell
.\.venv\Scripts\llmo-audit analyze-html .\page.html `
  --url https://example.com/page `
  --output .\output `
  --locale en
```

Crawl and analyze a public site:

```powershell
.\.venv\Scripts\llmo-audit scan https://example.com `
  --max-pages 100 `
  --concurrency 1 `
  --output .\output
```

`--concurrency` defaults to `1`. Raising it processes completed responses in
stable URL order, and `--crawl-delay` still limits request start frequency per host.

Reuse a previous analysis with conditional requests. Unchanged pages reuse their
saved extraction results, while site-level rules are recalculated:

```powershell
.\.venv\Scripts\llmo-audit scan https://example.com `
  --previous .\output\previous `
  --output .\output\current
```

Output:

```text
output/
  manifest.json
  site-context.json
  snapshots.jsonl
  pages.jsonl
  findings.json
  site-summary.json
  snapshots/
  report-engineer.html
  report-sales.html
```

The files under `snapshots/` and the manifest are run metadata. The canonical
diagnostic output is `findings.json`, whose ordering and IDs are stable for the
same extracted input, engine version, ruleset version, and analysis settings.

Re-run a newer ruleset against the preserved extracted facts without network access:

```powershell
.\.venv\Scripts\llmo-audit reanalyze .\output --locale ja
```

Changing the report locale does not change `findings.json`, Finding IDs, or scores.

Export the JSON Schema contract used by integrations and report layers:

```powershell
.\.venv\Scripts\llmo-audit export-schema --output .\schemas
```

Schema compatibility and migration rules are documented in
[docs/schema-migrations.md](docs/schema-migrations.md).

Convert both HTML reports to print-ready PDFs using an installed Chrome or Edge:

```powershell
.\.venv\Scripts\llmo-audit export-pdf .\output
```

PDF files are written to `output/pdf/` by default. Use `--browser` when the
browser executable cannot be detected automatically.

Create and replay a reviewed golden case without accessing the source site again:

```powershell
.\.venv\Scripts\llmo-audit golden-intake .\output\example `
  --output .\artifacts\example-intake.md

.\.venv\Scripts\llmo-audit golden-create .\output\example `
  .\golden\cases\example `
  --case-id example `
  --title "Example site" `
  --source-kind private

.\.venv\Scripts\llmo-audit golden-check .\golden
```

When a ruleset change is intentional, review the unified diff and update one case
explicitly with `golden-approve`. See
[docs/golden-datasets.md](docs/golden-datasets.md) for provenance, redistribution,
CI, and corpus-selection guidance.

The intake scan blocks shareable cases containing secret or session signals and
stores neither detected values nor value-derived hashes. Its scope and limitations
are documented in [docs/intake-safety.md](docs/intake-safety.md).

Measure the corpus against the recommended 10-20-site selection matrix:

```powershell
.\.venv\Scripts\llmo-audit golden-report .\golden `
  --policy .\golden\corpus-policy.json `
  --output .\artifacts\golden-coverage.md `
  --json-output .\artifacts\golden-coverage.json
```

The repository includes seven byte-reproducible synthetic golden cases. Regenerate
them into an empty comparison directory with:

```powershell
.\.venv\Scripts\python scripts\generate_synthetic_corpus.py `
  --output .\.tmp\regenerated-cases
```

Run the complete repository quality gate with:

```powershell
.\.venv\Scripts\python scripts\verify_repository.py
```

## Important semantics

- `fail`: a rule is demonstrably violated.
- `warning`: an improvement opportunity or heuristic concern.
- `unknown`: the analyzer lacks enough evidence to decide.
- `not_applicable`: the rule does not apply to the page.
- `error`: the analyzer itself failed to evaluate the rule.

Fetch failures are never silently converted into page-quality failures.

## Development

```powershell
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
.\.venv\Scripts\ruff format --check .
```

The regression fixtures under `tests/fixtures/` and replayable golden cases are
the primary contract for extractor and rule behavior.

See [docs/roadmap.md](docs/roadmap.md) for completed milestones and the proposed
rendering, semantic-AI, benchmarking, and external-visibility phases.
