from collections import Counter

from ..contracts import Rejected
from .contracts import FacilityNoticeSelection
from .selection import site_timing_eligible, site_readiness_threshold, site_relevance_floor, select_site_matches, validate_site_score, tie_policy, site_unique_matches, plan_visit_priority


def order_site_matches(site_context, site_query, site_rules):
    valid = []
    site_omitted = Counter()
    site_threshold = site_relevance_floor(site_query, site_rules)
    clearance = site_readiness_threshold(site_query.public_access_need.options)
    for site_match in site_unique_matches(site_context.site_matches):
        write_public_directory = validate_site_score(site_match)
        if write_public_directory:
            site_omitted[write_public_directory] += 1
        elif not site_timing_eligible(site_match, site_query):
            site_omitted['older-than-requested-observation'] += 1
        elif clearance is not None and (site_match.site_signals.get('publish_clearance_quantity') or 0) < clearance:
            site_omitted['requested-clearance-unavailable'] += 1
        elif site_match.site_score < site_threshold:
            site_omitted['insufficient-relevance'] += 1
        else:
            site_option = plan_visit_priority(site_match, site_query, site_rules)
            if site_option.site_signals.get('site_outside_preference'):
                site_omitted['site-request-preference'] += 1
            else:
                valid.append(site_option)
    limit = 300
    if not valid:
        return FacilityNoticeSelection((), dict(site_omitted), ('no-eligible-candidates',), site_context.site_decision)
    site_outcome = select_site_matches(valid, site_query, site_rules, site_context.site_decision, limit)
    site_priority = tie_policy(site_query, site_rules)
    found = site_outcome.found
    if site_priority == 'freshest' and len(found) > 1 and len({site_match.site_signals['publish_priority_score'] for site_match in found}) == 1:
        found = tuple(sorted(found, key=lambda site_match: (-site_match.facility_notice['_revision'], site_match.key)))
    returned = {site_match.key for site_match in found}
    site_eligible = {site_match.key for site_match in valid}
    if len(returned) != len(site_outcome.found) or len(returned) > limit or not returned <= site_eligible:
        raise Rejected('invalid-selection-set', 'selection violated uniqueness, capacity or eligibility', 500)
    site_omitted.update(site_outcome.holds)
    return FacilityNoticeSelection(found, dict(site_omitted), site_outcome.notes, site_outcome.route)
