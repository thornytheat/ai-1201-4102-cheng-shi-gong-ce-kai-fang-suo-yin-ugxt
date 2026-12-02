from tests.fixtures_local import CatalogCase
from civic_facilities.contracts import FacilityNoticeMatch
from civic_facilities.location_postings.service import retrieve_facility_notices
from civic_facilities.street_coverage.service import screen_facility_notices, visible_facility_notices
from civic_facilities.opening_calendar.service import context_for_facility_notices
from civic_facilities.walking_priority.service import order_site_matches
from civic_facilities.opening_calendar.contracts import FacilityNoticeContext


class TestLiveSelection(CatalogCase):

    def ordered(self, **site_changes):
        instructions = self.parse_site_query(**site_changes)
        site_visible = visible_facility_notices(self.site_edition, instructions)[0]
        site_matches = retrieve_facility_notices(instructions, self.site_edition, site_visible)
        site_eligible = screen_facility_notices(site_matches.site_matches, instructions, self.site_edition.site_rules)
        quoted = context_for_facility_notices(site_eligible.site_eligible, instructions, self.site_edition, None)
        return order_site_matches(quoted, instructions, self.site_edition.site_rules)

    def test_default_order_is_nonempty_and_unique(self):
        selected = self.ordered()
        self.assertTrue(selected.found)
        self.assertEqual(len(selected.found), len({site_match.key for site_match in selected.found}))

    def test_irrelevant_numeric_outlier_does_not_propagate(self):
        # TRAP-32: Invalid floating-point scores cannot enter ordering or JSON.
        site_matches = FacilityNoticeContext((FacilityNoticeMatch(self.site_record(), float('nan')),), {})
        site_outcome = order_site_matches(site_matches, self.parse_site_query(), self.site_edition.site_rules)
        self.assertFalse(site_outcome.found)
        self.assertEqual(site_outcome.holds['invalid-relevance'], 1)

    def test_empty_candidates_preserve_route_metadata(self):
        state = FacilityNoticeContext((), {}, {'variant': 'control'})
        site_result = order_site_matches(state, self.parse_site_query(), self.site_edition.site_rules)
        self.assertEqual(site_result.route, {'variant': 'control'})
        self.assertFalse(site_result.found)

    def test_request_floor_can_disqualify_results(self):
        state = self.ordered(options={'minimum_relevance': 100_000})
        self.assertFalse(state.found)
        self.assertIn('insufficient-relevance', state.holds)

    def test_output_order_is_stable_across_identical_requests(self):
        original = self.ordered()
        another = self.ordered()
        self.assertEqual([site_match.key for site_match in original.found], [site_match.key for site_match in another.found])

    def test_selected_items_are_traceable_to_scored_candidates(self):
        selected = self.ordered()
        for site_result in selected.found:
            self.assertIsInstance(site_result.site_signals['publish_priority_score'], float)
            self.assertGreater(site_result.facility_notice['_revision'], 0)

    def test_preference_changes_actual_business_selection(self):
        site_changes = {'walk_limit': 1}
        self.assertFalse(self.ordered(options=site_changes).found)
