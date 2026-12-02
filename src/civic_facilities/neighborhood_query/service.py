from ..contracts import Rejected
from .contracts import PublicAccessNeedQuery, allow_required_terms, read_public_access_need, review_areas, start
from .formulation import apply, dictionary


def review_publish_dictionary(site_rules):
    dictionary(site_rules)
    review_areas(site_rules)
    allow_required_terms(frozenset(), site_rules)


def parse_site_query(public_access_need, site_rules):
    site_draft, required = start(public_access_need, site_rules)
    apply(site_draft, public_access_need, site_rules)
    allowed = review_areas(site_rules)
    allow_required_terms(required, site_rules)
    if site_draft.site_area and allowed and site_draft.site_area not in allowed:
        raise Rejected('unknown-area', f'{site_draft.site_area} is outside published coverage')
    if not site_draft.site_terms and not site_draft.write_public_directory:
        raise Rejected('empty-terms', 'query contains no searchable terms')
    unique_terms = tuple(dict.fromkeys(site_draft.site_terms))
    if len(unique_terms) > 48:
        raise Rejected('too-many-terms', 'at most 48 distinct search terms are allowed')
    return PublicAccessNeedQuery(public_access_need, unique_terms, site_draft.site_area, site_draft.site_minimum, required,
                       tuple(site_draft.site_changes), site_draft.endpoints, site_draft.followup, site_draft.write_public_directory, read_public_access_need(public_access_need.options))
