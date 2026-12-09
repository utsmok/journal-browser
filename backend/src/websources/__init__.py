"""Web-source clients: fetching and parsing for pages built for people.

One subpackage per site we read by parsing pages: ``openaccessnl``,
``oaforward``, ``peopleutwente`` and ``scimago`` (the Scimago export
loader). Each client takes an injected ``Fetcher``, returns typed models,
never touches a database, and raises ``SourceChangedError`` or
``AccessBlockedError`` instead of returning empty results — the contract
is :mod:`websources.core`. ``journal_browser.harvest`` decides where bytes
are stored and what is written to the database; the import-linter
contracts keep that direction one-way. Design and per-source plans:
docs/plans/web-sources-apis.md.
"""
