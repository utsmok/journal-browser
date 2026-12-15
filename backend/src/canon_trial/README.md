# canon_trial

Generic record- and work-merge methods under trial for bibliocanon:
edge fusion, topic assignment, version handling, identifier graphs.

Rules:

- `canon_trial` never imports `journal_browser` (import-linter contract in
  `pyproject.toml`). It may depend on bibliocanon and the standard library.
- One experiment per module; delete it when bibliocanon adopts the method.
