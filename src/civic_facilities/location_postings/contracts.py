from dataclasses import dataclass
from collections import Counter
import math
import re
import unicodedata

from ..contracts import FacilityNoticeMatch, Rejected

INDEXABLE = ('facility_title', 'facility_notice_terms', 'facility_notice_facets', 'text', 'channel')


def site_terms(text):
    site_tokens = unicodedata.normalize('NFKC', text).casefold()
    return tuple(re.findall(r"[^\W_]+(?:[-’'./][^\W_]+)*", site_tokens))


def index_facility_notice(raw):
    counter = Counter()
    for field in INDEXABLE:
        value = raw.get(field, '')
        if isinstance(value, str) and len(value) <= 16_000:
            counter.update(site_terms(value))
        elif isinstance(value, list) and len(value) <= 100:
            for phrase in value:
                if isinstance(phrase, str) and len(phrase) <= 240:
                    counter.update(site_terms(phrase))
    return counter


@dataclass(frozen=True)
class FacilityNoticeRecall:
    site_matches: tuple[FacilityNoticeMatch, ...]
    indexed: int
    malformed: int


@dataclass(frozen=True)
class FacilityNoticeIndex:
    facility_notice_records: dict[str, dict]
    site_terms: dict[str, dict[str, int]]
    lengths: dict[str, int]
    bad: int

    @classmethod
    def site_scope(cls, facility_notice_records, postings):
        valid = {facility_notice['id']: facility_notice for facility_notice in facility_notice_records if isinstance(facility_notice.get('facility_title'), str) and facility_notice['facility_title'].strip()}
        masked = {}
        lengths = dict.fromkeys(valid, 0)
        for word, frequency in postings.items():
            site_visible = {key: count for key, count in frequency.items() if key in valid}
            if site_visible:
                masked[word] = site_visible
                for key, count in site_visible.items():
                    lengths[key] += count
        return cls(valid, masked, lengths, len(facility_notice_records) - len(valid))


def permitted_sources(facility_notice_records, site_criteria, site_rules):
    site_requested = site_criteria.public_access_need.options.get('facility_notice_sources')
    known = site_rules.get('facility_notice_sources')
    if known is not None and (not isinstance(known, list) or any(not isinstance(value, str) for value in known)):
        raise Rejected('invalid-sources', 'published sources must be a list of names')
    if site_requested is not None and (not isinstance(site_requested, list) or any(not isinstance(value, str) for value in site_requested)):
        raise Rejected('invalid-sources', 'sources must be a list of names')
    if site_requested is not None and known is not None and not set(site_requested) <= set(known):
        raise Rejected('unregistered-source', 'requested source is outside the catalog')
    if site_requested is None:
        return facility_notice_records
    selected = set(site_requested)
    return tuple(facility_notice for facility_notice in facility_notice_records if facility_notice.get('facility_notice_publisher', 'operations') in selected)


def checked_site_matches(collected):
    seen = set()
    for match in collected:
        if match.key in seen:
            raise Rejected('duplicate-candidate', 'multiple recall results used the same key', 500)
        if not math.isfinite(match.site_score) or match.site_score < 0:
            raise Rejected('invalid-candidate-score', 'recall produced an invalid score', 500)
        seen.add(match.key)
        yield match
