# Aipolicy

Weekly probes of the AI-training and text-and-data-mining disclosures a
publisher platform serves: robots.txt agent groups, the IETF aipref
`Content-Usage` lines and RSL `License:` lines, the W3C TDMRep
reservation (well-known JSON, HTTP headers, HTML meta tags), and
Spawning's ai.txt. Part of the `websources` package (RESEARCH_FOLLOWUPS
item 6).

## What the module does

`parse.py` is pure parsing:

- `parse_robots` is a small RFC 9309 reader (the stdlib
  `urllib.robotparser` merges agent groups instead of picking the most
  specific one, ignores `*`/`$` path wildcards, and would drop the
  Content-Usage and License rules entirely). It answers "allow" or
  "disallow" for `/` per agent token, plus the `*` fallback group, and
  collects the Content-Usage dictionaries and the first RSL License
  URL. A token with no group at all gets no verdict (None), not an
  answer.
- `parse_tdmrep_json` reads the well-known file: an array of rules,
  of which the `/` rule answers for the site, else the first rule.
  Reservation 1 is "reserved", 0 is "open", anything else is unset per
  the spec. A bare object is accepted leniently.
- `parse_tdm_headers` / `parse_tdm_meta` read the same reservation as
  response headers or `<meta name="tdm-reservation|tdm-policy">` tags
  (the spec's fallback carriers, in that order).
- `ai_txt_summary` keeps the first content lines of a free-form ai.txt.

`client.py` fetches one host's four documents (robots.txt,
/.well-known/tdmrep.json, the homepage for headers and meta tags, and
ai.txt) through the injected websources `Fetcher`, one second between
requests. Every miss is recorded (status or error), nothing raises.

## Storage side

`journal_browser.harvest.ai_policies` derives the hosts (most common
registrable domain per publisher, stamped into `publishers.platform_host`;
journals on their own domain are probed directly), probes due hosts with
a bounded worker pool, and upserts `ai_policies`. No landing-store
copies: the row keeps the parsed facts, the HTTP statuses and the error,
and every file is a re-fetchable few-KB text. The job is
`jobs/probe_ai_policies.py`, on the weekly source wave.

## Fixtures

Real captures (2026-12-12, polite UA):

- `robots-springer.txt` — link.springer.com: explicit groups for
  CCBot, ClaudeBot, GPTBot, Google-Extended (all `Disallow: /`) over a
  huge `*` group. Group-precedence test material.
- `robots-wiley.txt` — www.wiley.com: `*` allows `/`, no AI groups
  (bots inherit the `*` answer per RFC 9309).
- `robots-elsevier.txt` — www.elsevier.com: bot groups plus an
  allowing `*` group.
- `robots-rslstandard.txt` — rslstandard.org: a real global RSL
  `License:` line.
- `tdmrep-elsevier.json` — the live Elsevier reservation (reserved,
  with a policy URL).

Format examples, not live captures (no large publisher ships these
yet):

- `tdmrep-multi.json` — the multi-rule example from the TDMRep spec
  (no `/` rule: the first rule answers).
- `ai-txt-example.txt` — the ai.txt format with two comment lines.
