"""AI-training and text-and-mining policy probes per publisher platform
host (RESEARCH_FOLLOWUPS item 6): robots.txt agent groups plus the IETF
aipref ``Content-Usage`` lines and RSL ``License`` lines, the W3C TDMRep
well-known file and its header/meta forms, and Spawning's ai.txt.

``parse`` is pure; ``client`` fetches through the injected websources
``Fetcher``. Storage and host derivation live in
``journal_browser.harvest.ai_policies``.
"""

from .client import probe_host
from .models import BOT_AGENTS, HostProbe

__all__ = ["BOT_AGENTS", "HostProbe", "probe_host"]
