"""Bounded public-document research; no native shell/browser authority."""
from .service import PublicResearchService
from .transport import PublicHttpsResearchTransport, ResearchError

__all__ = ["PublicResearchService", "PublicHttpsResearchTransport", "ResearchError"]
