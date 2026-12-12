"""Parsers for the AI/TDM policy files a publisher platform serves.

Pure text-to-data functions, no I/O:

- :func:`parse_robots` — a small RFC 9309 reader. The stdlib
  ``urllib.robotparser`` is not used because it merges agent groups
  (it answers from every group whose token matches instead of the one
  most specific group, and it ignores ``*``/``$`` path wildcards); the
  aipref ``Content-Usage`` and RSL ``License`` rules would be dropped
  by it anyway.
- :func:`parse_tdmrep_json` — the W3C TDMRep well-known file (an array
  of rules; the reservation protocol's first-choice signal).
- :func:`parse_tdm_headers` / :func:`parse_tdm_meta` — the same
  reservation carried as HTTP headers or HTML meta tags.
- :func:`ai_txt_summary` — first lines of Spawning's free-form ai.txt.

Verdict vocabulary for robots answers: "allow" / "disallow" for the
``/`` path per agent group, computed with RFC 9309 precedence (most
specific group wins over ``*``; longest matching path wins over short;
``allow`` wins ties).
"""

import json
import re

from .models import BOT_AGENTS

_TRAILING_WS_RE = re.compile(r"[\s]+$")
_WILDCARD_RE = re.compile(r"\*+")


def _strip_comment(line: str) -> str:
    return _TRAILING_WS_RE.sub("", line.split("#", 1)[0]).strip()


def _path_matches(pattern: str, path: str) -> bool:
    """RFC 9309 path matching for one rule path: ``*`` is any run of
    characters, a trailing ``$`` anchors the end, everything else is a
    prefix match. An empty pattern matches every path."""
    if not pattern:
        return True
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    regex = _WILDCARD_RE.sub(".*", re.escape(pattern))
    if not anchored:
        regex += ".*"
    return re.fullmatch(regex, path) is not None


def _group_verdict(rules: list[tuple[str, str]], path: str) -> str | None:
    """allow/disallow for one path inside one group (None: no rule
    matches, which RFC 9309 reads as allowed but we report as
    "allow")."""
    best_len, verdict = -1, None
    for kind, rule_path in rules:
        if kind not in ("allow", "disallow") or not rule_path:
            continue
        if not _path_matches(rule_path, path):
            continue
        length = len(rule_path)
        if length > best_len:
            best_len, verdict = length, kind
        elif length == best_len and kind == "allow":
            verdict = "allow"
    return verdict or ("allow" if best_len >= 0 else None)


def _parse_usage_pref(value: str) -> dict[str, str] | None:
    """One aipref statement string (a structured-field Dictionary, e.g.
    ``train-ai=n, search=y``) -> {label: "y"/"n"}. Unknown labels and
    parameters pass through so a vocabulary extension stays visible;
    entries without a y/n value are dropped."""
    parsed: dict[str, str] = {}
    for item in value.split(","):
        item = item.strip()
        if not item or "=" not in item:
            continue
        label, _, val = item.partition("=")
        val = val.split(";", 1)[0].strip().lower()
        if val in ("y", "n"):
            parsed[label.strip().lower()] = val
    return parsed or None


def _split_content_usage(value: str) -> tuple[str | None, dict[str, str] | None]:
    """``[path-pattern SP] usage-pref`` -> (path, pref). A path is
    present when the first whitespace-delimited token carries no ``=``
    (paths never do; preference dictionaries always do)."""
    token, _, rest = value.partition(" ")
    if "=" in token or not rest:
        pref = _parse_usage_pref(value)
        return (None, pref)
    return (token, _parse_usage_pref(rest))


class _Group:
    __slots__ = ("agents", "rules")

    def __init__(self) -> None:
        self.agents: list[str] = []
        self.rules: list[tuple[str, str]] = []


def parse_robots(text: str, agents: tuple[str, ...] = BOT_AGENTS) -> dict:
    """robots.txt -> {agent: verdict for "/", ..., "content_usage": [...],
    "rsl_license_url": ...}. ``agent`` keys are the requested tokens plus
    ``*``; a verdict is "allow"/"disallow", or None when no group (not
    even ``*``) covers the agent or robots.txt has no rule for the path.

    Group selection follows RFC 9309: the group whose user-agent token
    equals the agent (case-insensitive) wins over ``*``; the first such
    group wins when a file duplicates a token (undefined by the RFC).
    """
    groups: list[_Group] = []
    current: _Group | None = None
    started = False  # a user-agent run may span several lines
    usage: list[dict[str, str | None]] = []
    license_url: str | None = None
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if not line:
            continue
        name, sep, value = line.partition(":")
        if not sep:
            continue
        name = name.strip().lower()
        value = value.strip()
        if name == "user-agent":
            token = value.lower()
            if current is not None and started:
                groups.append(current)
                current = None
            if current is None:
                current = _Group()
            current.agents.append(token)
            started = False
        else:
            if current is None:
                # Directives before any user-agent line: RSL makes
                # License global, so it is kept; crawl rules without a
                # group are meaningless and dropped.
                if name == "license" and license_url is None and value:
                    license_url = value
                continue
            started = True
            if name == "license" and license_url is None and value:
                license_url = value
            elif name == "content-usage":
                path, pref = _split_content_usage(value)
                if pref is not None:
                    entry: dict[str, str | None] = {"path": path}
                    entry.update(pref)
                    usage.append(entry)
            else:
                current.rules.append((name, value))
    if current is not None:
        groups.append(current)

    by_agent: dict[str, list[_Group]] = {}
    star: list[_Group] = []
    for group in groups:
        for token in group.agents:
            if token == "*":
                star.append(group)
            else:
                by_agent.setdefault(token, []).append(group)

    verdicts: dict[str, str | None] = {}
    for agent in agents:
        token = agent.lower()
        candidates = by_agent.get(token)
        if not candidates:
            candidates = star
        verdicts[agent] = _group_verdict(candidates[0].rules, "/") if candidates else None
    if star and "*" not in agents:
        verdicts["*"] = _group_verdict(star[0].rules, "/")
    return {"verdicts": verdicts, "content_usage": usage, "rsl_license_url": license_url}


def parse_tdmrep_json(body: str | bytes) -> tuple[str | None, str | None]:
    """TDMRep well-known JSON -> (reservation, policy_url).

    The file is an array of rules; the site-level answer is the rule
    for ``/`` (its location pattern), else the first rule. A bare
    object is accepted for sites that ignore the array requirement.
    ``tdm-reservation`` 1 = rights reserved, 0 = open, other values are
    protocol errors the spec maps to unset (None).
    """
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return (None, None)
    rules = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    rules = [r for r in rules if isinstance(r, dict)]
    if not rules:
        return (None, None)
    rule = next((r for r in rules if r.get("location") == "/"), rules[0])
    return (_reservation_value(rule.get("tdm-reservation")), rule.get("tdm-policy") or None)


def _reservation_value(raw: object) -> str | None:
    if raw in (1, True, "1"):
        return "reserved"
    if raw in (0, False, "0"):
        return "open"
    return None


def parse_tdm_headers(headers) -> tuple[str | None, str | None]:
    """``tdm-reservation`` / ``tdm-policy`` response headers ->
    (reservation, policy_url)."""
    if not headers:
        return (None, None)
    lower = {str(k).lower(): v for k, v in headers.items()}
    return (
        _reservation_value(lower.get("tdm-reservation")),
        lower.get("tdm-policy") or None,
    )


_META_RE = re.compile(
    r"<meta[^>]+name\s*=\s*[\"']tdm-(reservation|policy)[\"'][^>]*>",
    re.IGNORECASE,
)
_CONTENT_RE = re.compile(r"content\s*=\s*[\"']([^\"']*)[\"']", re.IGNORECASE)


def parse_tdm_meta(html: str) -> tuple[str | None, str | None]:
    """TDMRep ``<meta name="tdm-reservation|tdm-policy">`` tags from an
    HTML head -> (reservation, policy_url)."""
    reservation: str | None = None
    policy: str | None = None
    for tag in _META_RE.finditer(html):
        match = _CONTENT_RE.search(tag.group(0))
        if not match:
            continue
        if tag.group(1).lower() == "reservation" and reservation is None:
            reservation = _reservation_value(match.group(1).strip())
        elif tag.group(1).lower() == "policy" and policy is None:
            policy = match.group(1).strip() or None
    return (reservation, policy)


def ai_txt_summary(body: str, *, max_lines: int = 5, max_chars: int = 200) -> str | None:
    """First content lines of an ai.txt, joined and cut to a short
    summary (the format is free-form prose; Spawning's own file opens
    with a statement of the site's opt-in/opt-out choice)."""
    lines: list[str] = []
    for line in body.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
        if len(lines) >= max_lines:
            break
    if not lines:
        return None
    summary = " ".join(lines)
    return summary[:max_chars].rstrip() or None
