from collections import defaultdict
from math import log1p

from ..contracts import FacilityNoticeMatch, Rejected, finite, words
from .contracts import site_terms


def cap(rules):
    value = rules.get('recall_limit', 100)
    if type(value) is not int or not 1 <= value <= 300:
        raise Rejected('invalid-recall-limit', 'recall_limit must be between 1 and 300')
    return value


def ordered(values):
    return sorted(values, key=lambda site_option: (-site_option.site_score, site_option.key))


def minimum_coverage(size, rules):
    ratio = finite(rules.get('minimum_coverage', 0.45), 'minimum_coverage', 0.01, 1.0)
    return max(1, int(size * ratio + 0.99999999))


def site_phrase_exclusions(site_query, candidate_words):
    raw = site_query.public_access_need.options.get('exclude_terms', [])
    site_blocked = {word for phrase in words(raw, 'exclude_terms') for word in site_terms(phrase)}
    return bool(site_blocked & set(candidate_words))


def lexical_scores(site_query_value, site_index, site_rules):
    if not site_index.facility_notice_records:
        return {}
    total = len(site_index.facility_notice_records)
    mean = max(1, sum(site_index.lengths.values()) / total)
    site_matches = defaultdict(dict)
    for word in site_query_value:
        occurrences = site_index.site_terms.get(word, {})
        if not occurrences:
            continue
        idf = log1p((total - len(occurrences) + 0.5) / (len(occurrences) + 0.5))
        for key, count in occurrences.items():
            normalization = 1.2 * (0.25 + 0.75 * site_index.lengths[key] / mean)
            site_matches[key][word] = idf * count * 2.2 / (count + normalization)
    needed = minimum_coverage(len(site_query_value), site_rules)
    return {key: sum(values.values()) for key, values in site_matches.items() if len(values) >= needed}


def find_facility_notices(site_query, site_index, site_rules):
    exact = lexical_scores(site_query.site_terms, site_index, site_rules)
    prefix = site_query.public_access_need.options.get('prefix', False)
    if type(prefix) is not bool:
        raise Rejected('invalid-prefix', 'prefix must be boolean')
    extra = defaultdict(float)
    if prefix and site_query.site_terms and len(site_query.site_terms[-1]) >= 4:
        stem = site_query.site_terms[-1]
        for term in sorted(site_index.site_terms):
            if term != stem and term.startswith(stem):
                for key in site_index.site_terms[term]:
                    if all(key in site_index.site_terms.get(word, {}) for word in site_query.site_terms[:-1]):
                        extra[key] = max(extra[key], 0.35 * len(stem) / len(term))
    site_result = []
    phrase = ' '.join(site_query.site_terms)
    for key in exact.keys() | extra.keys():
        facility_notice = site_index.facility_notice_records[key]
        bonus = 0.25 if phrase in ' '.join(site_terms(facility_notice['facility_title'])) else 0
        routes = tuple(name for name, site_head in (('text', key in exact), ('prefix', key in extra)) if site_head)
        site_result.append(FacilityNoticeMatch(facility_notice, exact.get(key, 0) + extra.get(key, 0) + bonus, routes))
    return ordered(site_result)


def facility_notice_sources(facility_notice_records, request, rules):
    choices = request.options.get('access_kind_filter', [])
    if not isinstance(choices, list) or any(not isinstance(value, str) for value in choices):
        raise Rejected('invalid-site-origin', 'origin selection must be a list of codes')
    stations = rules.get('plan_visit_stations', [])
    permitted = rules.get('plan_visit_sources', [])
    if not isinstance(stations, list) or not isinstance(permitted, list):
        raise Rejected('invalid-site-provenance', 'publication must register its sources')
    if choices and not set(choices) <= set(stations):
        raise Rejected('unregistered-site-origin', 'the selected origin is outside current coverage')
    if not choices and not permitted:
        return facility_notice_records
    return tuple(item for item in facility_notice_records
                 if (not choices or item.get('access_kind') in choices)
                 and (not permitted or item.get('supervisor_zone') in permitted))



def site_field_presence(records, input):
    site_requested = input.options.get('site_required_fields', [])
    if not isinstance(site_requested, list) or len(site_requested) > 8 or any(not isinstance(key, str) for key in site_requested):
        raise Rejected('invalid-required-fields', 'required_fields needs up to eight names')
    required = frozenset(site_requested)
    if not required:
        return records
    supported = frozenset(('approach_m', 'access_lane_cm', 'service_capacity', 'queue_wait_minutes'))
    if not required <= supported:
        raise Rejected('invalid-required-fields', 'only known operational fields can be required')
    return tuple(facility_notice for facility_notice in records if all(facility_notice.get(key) is not None for key in required))
