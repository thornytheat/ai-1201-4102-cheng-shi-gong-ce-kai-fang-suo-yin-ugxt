from dataclasses import dataclass, field

from ..contracts import FacilityNoticeMatch


@dataclass(frozen=True)
class FacilityNoticeSelection:
    found: tuple[FacilityNoticeMatch, ...]
    holds: dict[str, int] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    route: dict = field(default_factory=dict)


@dataclass(frozen=True)
class FacilityNoticeMerit:
    relevance: float
    situation: float
    available: float

    @classmethod
    def of(cls, site_match):
        return cls(site_match.site_score, site_match.site_signals['publish_observed_value'], site_match.site_signals.get('publish_clearance_quantity') or 0.0)
