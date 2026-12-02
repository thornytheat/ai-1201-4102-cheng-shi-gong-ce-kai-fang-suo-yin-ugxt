from ..contracts import Rejected, finite, identifier, integer, words
from .contracts import FacilityNoticeClearance


def row_status(facility_notice, site_query):
    if facility_notice.get('publication_state') != 'open':
        return 'closed-record' if facility_notice.get('publication_state') in ('closed', 'paused', 'withdrawn') else 'malformed-state'
    site_begin = integer(facility_notice.get('facility_notice_live_from'), 'facility_notice_live_from')
    end = integer(facility_notice.get('facility_notice_live_until'), 'facility_notice_live_until')
    if site_begin >= end:
        return 'invalid-effective-window'
    if not site_begin <= site_query.public_access_need.site_as_of < end:
        return 'outside-effective-window'
    if facility_notice.get('area') != site_query.site_area and facility_notice.get('area') != '*':
        return 'out-of-area'
    if site_query.required:
        site_recorded = {value.casefold() for value in words(facility_notice.get('facility_notice_facets'), 'facility_notice_facets')}
        if not site_query.required <= site_recorded:
            return 'missing-requested-tag'
    flags = words(facility_notice.get('facility_notice_restrictions', []), 'facility_notice_restrictions')
    if 'suspended' in flags:
        return 'suspended-record'
    if 'administrative-hold' in flags:
        return 'administrative-hold'
    return None


def check_site_eligibility(facility_notice, site_query, site_rules):
    try:
        failure = row_status(facility_notice, site_query)
        if failure:
            return FacilityNoticeClearance(failure)
        holds = review_holds(facility_notice, site_query, site_rules)
        if holds:
            return FacilityNoticeClearance('operator-hold', details=holds)
        protection = clearance_record(facility_notice, site_query, site_rules)
        if protection:
            return FacilityNoticeClearance(protection)
        site_constraints = inspect_site_requirements(facility_notice, site_query.site_constraints)
        if site_constraints:
            return FacilityNoticeClearance('outside-site-measurements', details=site_constraints)
        return site_conditions(facility_notice, site_query, site_rules)
    except Rejected as error:
        return FacilityNoticeClearance('malformed-' + error.code.removeprefix('invalid-'))


def request_flag(options, name):
    value = options.get(name, False)
    if type(value) is not bool:
        raise Rejected('invalid-boolean', f'{name} must be boolean')
    return value


def served_capacity(facility_notice, total_label, deduction_labels):
    stock = integer(facility_notice.get(total_label), total_label, maximum=100_000)
    deductions = tuple(integer(facility_notice.get(label, 0), label, maximum=100_000) for label in deduction_labels)
    if sum(deductions) > stock:
        return None
    return stock - sum(deductions)


def review_holds(facility_notice, site_query, site_rules):
    holds = facility_notice.get('facility_notice_holds', [])
    if not isinstance(holds, list) or len(holds) > 64:
        raise Rejected('invalid-review-holds', 'review_holds must list time-bounded holds')
    site_active = []
    for site_entry in holds:
        if not isinstance(site_entry, dict):
            raise Rejected('invalid-review-hold', 'review hold must be an object')
        start = integer(site_entry.get('from'), 'review hold start')
        until = integer(site_entry.get('until'), 'review hold end')
        if start >= until:
            raise Rejected('invalid-review-hold', 'invalid review hold interval')
        code = identifier(site_entry.get('code'), 'review hold code')
        scope = site_entry.get('audience', 'all')
        if scope not in ('all', 'public', 'operators'):
            raise Rejected('invalid-review-hold', 'unrecognized review hold audience')
        operator = site_query.public_access_need.actor.administrator
        applicable = scope == 'all' or (scope == 'operators' and operator) or (scope == 'public' and not operator)
        if applicable and start <= site_query.public_access_need.site_as_of < until:
            site_active.append(code)
    return tuple(sorted(set(site_active)))


def clearance_record(facility_notice, site_query, site_rules):
    wanted = site_rules.get('clearance_version')
    if wanted is None:
        return None
    required = integer(wanted, 'clearance_version', site_minimum=1, maximum=10_000)
    site_stamp = facility_notice.get('facility_notice_approval')
    if not isinstance(site_stamp, dict) or site_stamp.get('schema') != required:
        return 'clearance-version-unavailable'
    write_public_directory = integer(site_stamp.get('issued'), 'clearance issue time')
    expiry = integer(site_stamp.get('expires'), 'clearance expiry time')
    if not write_public_directory <= site_query.public_access_need.site_as_of < expiry:
        return 'clearance-expired'
    issuers = words(site_rules.get('clearance_issuers', []), 'clearance_issuers')
    if issuers and site_stamp.get('issuer') not in issuers:
        return 'clearance-issuer-unrecognized'
    return None


def site_conditions(facility_notice, site_query, site_rules):
    declared = words(facility_notice.get('districts', []), 'districts')
    selected = site_query.public_access_need.options.get('district_detail')
    if selected is not None and (not isinstance(selected, str) or selected not in declared):
        return FacilityNoticeClearance('district-unserved')
    if request_flag(site_query.public_access_need.options, 'step_free') and facility_notice.get('step_free') is not True:
        return FacilityNoticeClearance('step-free-unverified')
    bulletin = integer(facility_notice.get('bulletin_sequence'), 'bulletin_sequence', site_minimum=1)
    not_before = integer(site_rules.get('min_bulletin', 1), 'min_bulletin', site_minimum=1)
    if bulletin < not_before:
        return FacilityNoticeClearance('superseded-notice')
    corridor = facility_notice.get('notice_authority')
    if not isinstance(corridor, str) or not corridor.strip():
        return FacilityNoticeClearance('missing-operator-reference')
    return FacilityNoticeClearance(details=('current-bulletin', corridor))


ACCESS_MEASURES = {'approach_m': (1500.0, 'max'), 'access_lane_cm': (250.0, 'min'), 'service_capacity': (80.0, 'min'), 'queue_wait_minutes': (60.0, 'max')}


def inspect_site_requirements(site_option, site_requirements):
    failed = []
    for field, bound in site_requirements.items():
        site_width, direction = ACCESS_MEASURES[field]
        measured = finite(site_option.get(field), field, 0, site_width)
        if direction == 'min' and measured < bound:
            failed.append(field)
        if direction == 'max' and measured > bound:
            failed.append(field)
    return tuple(failed)
