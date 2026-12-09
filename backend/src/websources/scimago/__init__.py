"""Scimago export loader and format checks (no network) move here in
stage 6 of docs/plans/web-sources-apis.md: ``parse_export``,
``issn_candidates`` and ``metric_values``, plus the load-time checks for
the manual download (a wrong year, a missing column or an unknown name
fails the step). The stub exists so the import-linter contracts name all
four site modules from the start."""
