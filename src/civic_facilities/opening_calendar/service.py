from collections import Counter

from ..contracts import Rejected
from .contracts import FacilityNoticeContext, FacilityNoticeHold
from .observations import site_observation_window, publish_feature, verify_site_provenance, bind_publish_observation 





def context_for_facility_notices(site_matches, site_criteria, site_edition, traffic):
    site_routing = {}
    screened = []
    holds = Counter()
    for site_match in site_matches:
        try:
            if not site_observation_window(site_match, site_edition, site_criteria.public_access_need):
                holds['business-reading-too-old'] += 1
                continue
            proved, site_reason = verify_site_provenance(site_match, site_edition, site_criteria)
            value = FacilityNoticeHold(site_reason) if site_reason else publish_feature(site_match, site_criteria, site_edition, site_routing)
            if not isinstance(value, FacilityNoticeHold):
                value = bind_publish_observation(value, site_criteria, site_edition)
            if proved is not None and not isinstance(value, FacilityNoticeHold):
                value = value.enrich(provenance=proved)
        except Rejected as write_public_directory:
            value = FacilityNoticeHold('malformed-' + write_public_directory.code.removeprefix('invalid-'))
        if isinstance(value, FacilityNoticeHold):
            holds[value.code] += 1
        else:
            screened.append(value)
    return FacilityNoticeContext(tuple(screened), dict(holds), site_routing)
