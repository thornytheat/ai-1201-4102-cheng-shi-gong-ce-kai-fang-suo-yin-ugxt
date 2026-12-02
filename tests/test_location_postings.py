from tests.fixtures_local import CatalogCase
from dataclasses import replace
from civic_facilities.contracts import Rejected
from civic_facilities.location_postings.service import index_facility_notice, retrieve_facility_notices
from civic_facilities.street_coverage.service import visible_facility_notices


class TestRetrieval(CatalogCase):

    def gathered(self, **site_changes):
        plan = self.parse_site_query(**site_changes)
        return retrieve_facility_notices(plan, self.site_edition, visible_facility_notices(self.site_edition, plan)[0]).site_matches

    def test_query_returns_candidates_with_recall_channels(self):
        site_matches = self.gathered()
        self.assertTrue(site_matches)
        self.assertTrue(all(site_option.site_channels for site_option in site_matches))

    def test_permuting_visible_records_keeps_same_order(self):
        # TRAP-53: Result order must be invariant to source batch order.
        plan = self.parse_site_query()
        site_visible = visible_facility_notices(self.site_edition, plan)[0]
        normal = retrieve_facility_notices(plan, self.site_edition, site_visible)
        permuted = retrieve_facility_notices(plan, self.site_edition, site_visible[::-1])
        self.assertEqual([(site_match.key, site_match.site_score) for site_match in normal.site_matches], [(site_match.key, site_match.site_score) for site_match in permuted.site_matches])

    def test_index_drops_invalid_index_fields_but_keeps_other_terms(self):
        source = self.first | {'facility_notice_terms': ['Abert', None, 13], 'text': 'Abert'}
        self.assertEqual(index_facility_notice(source)['abert'], 2)

    def test_out_of_catalog_supply_source_is_rejected(self):
        with self.assertRaises(Rejected) as fault:
            self.gathered(options={'access_kind_filter': ['not-on-register']})
        self.assertEqual(fault.exception.code, 'unregistered-site-origin')

    def test_invalid_recall_capacity_cannot_silently_hide_candidates(self):
        instructions = self.parse_site_query()
        invalid = replace(self.site_edition, site_rules=self.site_edition.site_rules | {'recall_limit': 0})
        with self.assertRaises(Rejected):
            retrieve_facility_notices(instructions, invalid, visible_facility_notices(self.site_edition, instructions)[0])

    def test_query_with_no_hits_has_no_arbitrary_fallback_candidate(self):
        self.assertFalse(self.gathered(site_query_value='cobaltbramble'))

    def test_prefix_search_exposes_prefix_channel(self):
        text = 'accessible restroo'
        site_matches_in_scope = self.gathered(site_query_value=text, options={'prefix': True})
        self.assertTrue(any('prefix' in match.site_channels for match in site_matches_in_scope))
