from dataclasses import dataclass, field

from ..contracts import FacilityNoticeMatch


@dataclass(frozen=True)
class FacilityNoticeContext:
    site_matches: tuple[FacilityNoticeMatch, ...]
    held: dict[str, int]
    site_decision: dict = field(default_factory=dict)


@dataclass(frozen=True)
class FacilityNoticeReading:
    value: float
    observed_at: int
    site_version: int
    marker: str


@dataclass(frozen=True)
class FacilityNoticeHold:
    code: str
