from dataclasses import dataclass

from ..contracts import FacilityNoticeMatch


@dataclass(frozen=True)
class FacilityNoticeScreening:
    site_eligible: tuple[FacilityNoticeMatch, ...]
    site_rejections: dict[str, int]


@dataclass(frozen=True)
class FacilityNoticeClearance:
    code: str | None = None
    quantity: float | None = None
    details: tuple[str, ...] = ()

    @property
    def usable(self):
        return self.code is None
