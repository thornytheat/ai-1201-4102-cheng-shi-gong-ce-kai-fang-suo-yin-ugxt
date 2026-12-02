from hashlib import sha256

from ..contracts import encode
from .contracts import PublicDirectoryCounts, FALLBACK, READY, SUBJECT_FIELD, verify_site_items
from .receipt import site_release_consistency, format_public_directory, plan_visit_report, document_site_evidence, handoff_note, reconcile_reasons


def write_public_directory(site_edition, site_query, site_options, screened, site_context, site_selection):
    site_docket = format_public_directory(site_selection, site_query, site_edition)
    verify_site_items(site_docket.items, SUBJECT_FIELD)
    document_site_evidence(site_docket.items, site_selection.found)
    site_counts = PublicDirectoryCounts(site_options.indexed, len(site_options.site_matches), len(screened.site_eligible),
                      len(site_context.site_matches), len(site_docket.items))
    site_response = {'state': READY if site_docket.items else FALLBACK, 'items': site_docket.items,
                'release': site_edition.site_edition_id, 'live_release': site_edition.site_head_version, 'at': site_query.public_access_need.site_as_of,
                'request_id': site_query.public_access_need.site_token, 'matched_terms': list(site_query.site_terms), 'rewrites': list(site_query.site_changes),
                'site_processing_counts': site_counts.as_dict(), 'reasons': reconcile_reasons(site_options, screened, site_context, site_selection),
                'notes': list(site_selection.notes)} | site_docket.extra | plan_visit_report(site_docket, site_selection, site_query, site_edition)
    if site_query.write_public_directory:
        site_response['notes'].append(site_query.write_public_directory)
    if not site_docket.items and not site_response['reasons'] and not site_query.write_public_directory:
        site_response['reasons']['no-match'] = 1
    action = handoff_note(site_edition, site_query, site_docket.items, site_response['reasons'])
    if action:
        site_response['handoff'] = action
    site_response.update(site_release_consistency(site_docket.items, site_edition.site_edition_id))
    site_receipt_body = {field: value for field, value in site_response.items() if field != 'request_id'}
    site_response['receipt'] = sha256(encode(site_receipt_body).encode()).hexdigest()[:24]
    return site_response
