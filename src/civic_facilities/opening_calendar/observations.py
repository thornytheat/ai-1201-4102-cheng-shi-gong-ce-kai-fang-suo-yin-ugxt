from math import ceil

from ..contracts import Rejected, finite, identifier, integer
from .contracts import FacilityNoticeHold


def setting_int(site_rules, key, default, maximum=4_102_444_800):
    return integer(site_rules.get(key, default), key, maximum=maximum)


def with_site_facts(site_match, value, marker, **values):
    return site_match.enrich(publish_observed_value=value, publish_observation_mode=marker, **values)


def time_value(facility_notice, key):
    return integer(facility_notice.get(key), key)


def verify_site_provenance(site_match, site_edition, site_query):
    origin = site_match.facility_notice.get('publish_published_signal')
    if origin is None and site_edition.site_rules.get('require_provenance') is not True:
        return None, None
    if not isinstance(origin, dict):
        return None, 'signal-provenance-missing'
    source = identifier(origin.get('publisher'), 'signal publisher')
    channels = site_edition.site_rules.get('publish_signal_publishers', [])
    if not isinstance(channels, list) or any(not isinstance(value, str) for value in channels):
        raise Rejected('invalid-signal-sources', 'allowed signal publishers must be a list')
    if channels and source not in channels:
        return None, 'signal-publisher-untrusted'
    time = integer(origin.get('recorded_at'), 'signal recorded time')
    if time > site_query.public_access_need.site_as_of:
        return None, 'signal-provenance-from-future'
    site_version = integer(origin.get('batch'), 'signal batch', site_minimum=1)
    return {'publisher': source, 'observed_at': time, 'batch': site_version, 'release': site_edition.site_edition_id}, None


def intervals(raw, field):
    if not isinstance(raw, list) or len(raw) > 128:
        raise Rejected('invalid-window-list', f'{field} requires a list of intervals')
    site_ranges = []
    for pair in raw:
        if not isinstance(pair, list) or len(pair) != 2:
            raise Rejected('invalid-window', 'intervals require exactly two endpoints')
        start, end = (integer(value, field) for value in pair)
        if start >= end:
            raise Rejected('invalid-window', 'an interval must increase')
        site_ranges.append((start, end))
    site_result = []
    for start, end in sorted(site_ranges):
        if site_result and start <= site_result[-1][1]:
            site_result[-1] = (site_result[-1][0], max(site_result[-1][1], end))
        else:
            site_result.append((start, end))
    return site_result


def available_ranges(openings, closures):
    remaining = []
    for left, right in openings:
        pointer = left
        for start, end in closures:
            if end <= pointer:
                continue
            if start >= right:
                break
            if start > pointer:
                remaining.append((pointer, start))
            pointer = max(pointer, end)
        if pointer < right:
            remaining.append((pointer, right))
    return remaining


def fit(facility_notice, start, duration):
    openings = intervals(facility_notice.get('windows', []), 'windows')
    outages = intervals(facility_notice.get('blackouts', []), 'blackouts')
    return next((end for left, end in available_ranges(openings, outages)
                 if left <= start < end and start + duration <= end), None)


def publish_feature(site_match, site_query, site_edition, site_routing):
    request = site_query.public_access_need
    duration = integer(request.options.get('duration_seconds', site_edition.site_rules.get('visit_duration', 300)),
                       'duration_seconds', 1, 172_800)
    if 'segments' not in site_match.facility_notice:
        end = fit(site_match.facility_notice, request.site_as_of, duration)
        if end is None:
            return FacilityNoticeHold('calendar-unavailable')
        return with_site_facts(site_match, end - request.site_as_of, 'fits-open-window', departure=request.site_as_of, expires=end)
    cursor = request.site_as_of
    passages = []
    speed = finite(site_edition.site_rules.get('travel_mps', 0.75), 'travel_mps', 0.1, 4)
    for segment in site_match.facility_notice['segments']:
        needed = max(1, ceil(segment['distance'] / speed))
        close = fit(segment, cursor, needed)
        if close is None or cursor + needed > segment['facility_notice_live_until']:
            return FacilityNoticeHold('gate-closes-before-arrival')
        passages.append([cursor, cursor + needed])
        cursor += needed
    return with_site_facts(site_match, cursor - request.site_as_of, 'fits-route-windows', passage_times=passages, arrival=cursor)


def calculate_walking(facility_notice, site_requested):
    first = finite(facility_notice.get('approach_m'), 'approach_m', 0, 1500.0)
    second = finite(facility_notice.get('access_lane_cm'), 'access_lane_cm', 0, 250.0)
    third = finite(facility_notice.get('service_capacity'), 'service_capacity', 0, 80.0)
    fourth = finite(facility_notice.get('queue_wait_minutes'), 'queue_wait_minutes', 0, 60.0)
    if min(first, second, third, fourth) < 0:
        raise Rejected('negative-operational-reading', 'operational readings must be nonnegative')
    site_observed = first / 70 + fourth
    return round(site_observed, 4)


def bind_publish_observation(site_match, site_criteria, site_edition):
    capture_field = 'plan_visit_updated_at'
    batch_field = 'plan_visit_batch'
    now = site_criteria.public_access_need.site_as_of
    facility_notice_records = site_match.facility_notice.get('segments') or [site_match.facility_notice]
    values = []
    provenance = set()
    for site_record in facility_notice_records:
        if capture_field not in site_record:
            continue
        site_recorded = integer(site_record[capture_field], capture_field)
        if site_recorded > now:
            continue
        batch = identifier(site_record.get(batch_field), batch_field)
        values.append(calculate_walking(site_record, site_criteria.site_constraints))
        provenance.add((site_record['_revision'], batch, site_recorded))
    if not values:
        return site_match.enrich(approach_eta_minutes=None, facility_notice_evidence=[])
    metric = values[0]
    certified = [{'release': site_number, 'batch': lot, 'as_of': site_clock} for site_number, lot, site_clock in sorted(provenance)]
    return site_match.enrich(approach_eta_minutes=round(metric, 3), facility_notice_evidence=certified,
                      publish_measure_unit='minutes', publish_rules_release=site_edition.site_edition_id)



def site_observation_window(site_match, site_edition, public_access_need):
    age_label = 'plan_visit_max_age_seconds'
    maximum = site_edition.site_rules.get(age_label)
    if maximum is None:
        return True
    allowed_age = integer(maximum, age_label, 0, 604800)
    stamp_field = 'plan_visit_updated_at'
    batches = site_match.facility_notice.get('segments') or [site_match.facility_notice]
    for site_entry in batches:
        value = site_entry.get(stamp_field)
        if type(value) is not int or not 0 <= public_access_need.site_as_of - value <= allowed_age:
            return False
    return True
