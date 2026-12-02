from collections import Counter
import math

from ..contracts import Rejected, finite, integer
from .contracts import FacilityNoticeSelection, FacilityNoticeMerit


def top(site_scored):
    return sorted(site_scored, key=lambda site_entry: (-site_entry[0], site_entry[1].key))


def site_unique_matches(site_matches):
    lookup = {}
    for site_match in site_matches:
        previous = lookup.get(site_match.key)
        if previous is None or site_match.site_score > previous.site_score:
            lookup[site_match.key] = site_match
    return list(lookup.values())


def quality(site_match):
    relevant = FacilityNoticeMerit.of(site_match)
    return (relevant.relevance / (1 + relevant.relevance), relevant.situation,
            math.log1p(relevant.available) / 7)


def scaled(site_score, site_match):
    return site_match.enrich(publish_priority_score=round(site_score, 8))


def label(facility_notice, key, default):
    raw = facility_notice.get(key, default)
    return raw if isinstance(raw, str) and raw.strip() else default


def validate_site_score(site_match):
    if isinstance(site_match.site_score, bool) or not isinstance(site_match.site_score, (int, float)) or not math.isfinite(site_match.site_score) or site_match.site_score < 0:
        return 'invalid-relevance'
    strength = site_match.site_signals.get('publish_observed_value')
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not math.isfinite(strength):
        return 'unusable-context-value'
    return None


def tie_policy(site_query, site_rules):
    preference = site_query.public_access_need.options.get('tie_priority', 'stable-id')
    if preference not in ('stable-id', 'freshest'):
        raise Rejected('invalid-tie-priority', 'tie_priority must specify stable-id or freshest')
    return preference


def site_relevance_floor(site_query, site_rules):
    if 'minimum_relevance' not in site_query.public_access_need.options:
        return 0.0
    return finite(site_query.public_access_need.options['minimum_relevance'], 'minimum_relevance', 0, 1_000_000)


def site_walk_distance(site_match, origin):
    distance = site_match.site_signals.get('distance')
    if distance is not None:
        return finite(distance, 'distance', 0, 100_000)
    if origin is None:
        return finite(site_match.facility_notice.get('default_walk_m', 1000), 'default_walk_m', 0, 100_000)
    coordinate = site_match.facility_notice.get('location')
    if not isinstance(coordinate, list) or len(coordinate) != 2:
        raise Rejected('invalid-location', 'location needs two local-meter coordinates')
    return math.dist(origin, tuple(finite(point, 'coordinate', -100_000, 100_000) for point in coordinate))


def select_site_matches(site_matches, site_query, site_rules, site_routing, limit):
    options = site_query.public_access_need.options
    current_site = options.get('origin')
    if current_site is not None and (not isinstance(current_site, list) or len(current_site) != 2):
        raise Rejected('invalid-location', 'use a two-dimensional local walking origin')
    point = tuple(finite(v, 'origin', -100_000, 100_000) for v in current_site) if current_site is not None else None
    allowed = finite(options.get('walk_limit', 3000), 'walk_limit', 1, 100_000)
    selected, site_missing = [], Counter()
    for site in site_matches:
        try:
            distance = site_walk_distance(site, point)
            delay = finite(site.facility_notice.get('queue_wait_minutes', 0), 'queue_wait_minutes', 0, 60)
        except Rejected:
            site_missing['walking-route-incomplete'] += 1
            continue
        if distance > allowed:
            site_missing['outside-walking-radius'] += 1
            continue
        remaining = site.site_signals['expires'] - site_query.public_access_need.site_as_of
        travel = math.ceil(distance / 1.1) + round(delay * 60)
        if travel >= remaining:
            site_missing['closes-before-walk-in'] += 1
            continue
        site_score = 1000 / (1 + travel) + site.site_score / 100
        selected.append((site_score, site.enrich(distance=round(distance, 2), estimated_arrival=site_query.public_access_need.site_as_of + travel)))
    return FacilityNoticeSelection(tuple(scaled(value, venue) for value, venue in top(selected)[:limit]), dict(site_missing), ('walk-before-closing',), site_routing)


def plan_visit_priority(site_match, site_query, site_rules):
    site_recorded = site_match.site_signals.get('approach_eta_minutes')
    if site_recorded is None:
        return site_match
    preference = site_query.public_access_need.options.get('plan_visit_preference')
    if preference is None:
        return site_match
    wanted = finite(preference, 'plan_visit_preference', 0, 1_000_000)
    direction = 1
    deviation = direction * (site_recorded - wanted)
    if deviation > 0:
        return site_match.enrich(site_outside_preference=True)
    relative = min(1.0, -deviation / max(1, wanted))
    return site_match.enrich(site_outside_preference=False,
                      site_relative_preference=round(relative, 4))



def site_timing_eligible(site_record, site_criteria):
    latest = site_criteria.public_access_need.options.get('site_computed_after')
    if latest is None:
        return True
    site_threshold = integer(latest, 'site_computed_after', site_minimum=1)
    if site_threshold > site_criteria.public_access_need.site_as_of:
        raise Rejected('future-ranking-cutoff', 'ranking freshness cutoff cannot be after the request')
    site_stamp = site_record.facility_notice.get('plan_visit_updated_at')
    if not isinstance(site_stamp, int):
        return False
    site_observed = integer(site_stamp, 'plan_visit_updated_at')
    return site_threshold <= site_observed <= site_criteria.public_access_need.site_as_of


def site_readiness_threshold(options):
    value = options.get('site_minimum_clearance')
    if value is None:
        return None
    return finite(value, 'site_minimum_clearance', 0, 100_000)
