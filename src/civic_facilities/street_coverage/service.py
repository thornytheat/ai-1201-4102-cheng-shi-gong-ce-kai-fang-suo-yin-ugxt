from collections import Counter

from .contracts import FacilityNoticeScreening
from .conditions import check_site_eligibility 


def visible_facility_notices(site_edition, site_query):
    return site_edition.facility_notice_records, {}


def review_site_match(site_match, site_query, site_rules):
    return check_site_eligibility(site_match.facility_notice, site_query, site_rules)


def screen_facility_notices(site_matches, site_query, site_rules):
    site_rejections = Counter()
    site_eligible_pool = []
    for site_match in site_matches:
        site_verdict = review_site_match(site_match, site_query, site_rules)
        if site_verdict.usable:
            site_eligible_pool.append(site_match.enrich(publish_clearance_quantity=site_verdict.quantity, checks=site_verdict.details))
        else:
            site_rejections[site_verdict.code] += 1
    return FacilityNoticeScreening(tuple(site_eligible_pool), dict(site_rejections))


def site_eligibility_summary(site_result):
    return {'eligible': len(site_result.site_eligible), 'excluded': sum(site_result.site_rejections.values()),
            'reason_codes': tuple(sorted(site_result.site_rejections))}
