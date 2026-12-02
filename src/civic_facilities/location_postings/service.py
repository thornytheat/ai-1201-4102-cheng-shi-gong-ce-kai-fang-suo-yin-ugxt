from .contracts import FacilityNoticeRecall, FacilityNoticeIndex, checked_site_matches, index_facility_notice as index_facility_notice, permitted_sources
from .matching import site_field_presence, cap, find_facility_notices, facility_notice_sources


def retrieve_facility_notices(site_criteria, site_edition, visible_facility_notices):
    site_scope = permitted_sources(visible_facility_notices, site_criteria, site_edition.site_rules)
    site_options = facility_notice_sources(site_scope, site_criteria.public_access_need, site_edition.site_rules)
    site_index = FacilityNoticeIndex.site_scope(site_field_presence(site_options, site_criteria.public_access_need), site_edition.postings)
    if site_criteria.write_public_directory:
        return FacilityNoticeRecall((), len(site_index.facility_notice_records), site_index.bad)
    site_options = find_facility_notices(site_criteria, site_index, site_edition.site_rules)
    site_verified = tuple(checked_site_matches(site_options))
    return FacilityNoticeRecall(site_verified[:cap(site_edition.site_rules)], len(site_index.facility_notice_records), site_index.bad)
