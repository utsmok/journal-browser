"""Value objects for the aipolicy websource: one parsed probe per host."""

from dataclasses import dataclass, field

#: Agent tokens the robots parser must answer for; ``*`` is the fallback
#: group. The keys double as AiPolicy column names (hyphens -> underscores).
BOT_AGENTS: tuple[str, ...] = ("gptbot", "ccbot", "google-extended", "claudebot")


@dataclass
class HostProbe:
    """Everything one host answered, parsed. ``None`` verdicts mean the
    file was missing or the host never mentioned the agent; they are not
    answers. ``error`` carries the first transport failure so the job can
    keep the row and retry next week."""

    host: str
    robots_bots: dict[str, str | None] = field(default_factory=dict)
    content_usage: list[dict[str, str | None]] = field(default_factory=list)
    rsl_license_url: str | None = None
    tdm_reservation: str | None = None  # "reserved" | "open"
    tdm_policy_url: str | None = None
    tdm_source: str | None = None  # "json" | "headers" | "meta"
    ai_txt_present: bool = False
    ai_txt_summary: str | None = None
    http_statuses: dict[str, int | None] = field(default_factory=dict)
    error: str | None = None

    @property
    def has_facts(self) -> bool:
        """False when nothing was answered: no verdict, no usage line, no
        TDM signal, no ai.txt. The caller skips the row write then."""
        return bool(
            any(v is not None for v in self.robots_bots.values())
            or self.content_usage
            or self.rsl_license_url
            or self.tdm_reservation
            or self.ai_txt_present
            or self.error
        )
