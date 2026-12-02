from tests.fixtures_local import CatalogCase
from civic_facilities.street_coverage.conditions import check_site_eligibility


class TestEligibility(CatalogCase):

    def evaluate_site(self, site_record=None, **site_changes):
        return check_site_eligibility(self.site_record() if site_record is None else site_record, self.parse_site_query(**site_changes), self.site_edition.site_rules)

    def test_effective_window_uses_exclusive_end(self):
        end = self.site_record()['facility_notice_live_until']
        self.assertEqual(self.evaluate_site(site_as_of=end).code, 'outside-effective-window')

    def test_missing_operational_state_never_defaults_open(self):
        broken = dict(self.site_record())
        del broken['publication_state']
        self.assertEqual(self.evaluate_site(broken).code, 'malformed-state')

    def test_malformed_dates_are_masked_independently(self):
        # TRAP-44: The broken record cannot poison or pass the eligible set.
        site_match = self.site_record() | {'facility_notice_live_from': 'late'}
        self.assertEqual(self.evaluate_site(site_match).code, 'malformed-integer')
        self.assertTrue(self.evaluate_site().usable)

    def test_unexpected_area_does_not_pass(self):
        notice = self.site_record() | {'area': 'unserved'}
        self.assertEqual(self.evaluate_site(notice).code, 'out-of-area')

    def test_operator_hold_expires_at_upper_boundary(self):
        site_active = {'code': 'close-for-review', 'from': self.site_as_of-1, 'until': self.site_as_of+50}
        item = self.site_record() | {'facility_notice_holds': [site_active]}
        self.assertEqual(self.evaluate_site(item).code, 'operator-hold')
        self.assertTrue(self.evaluate_site(item, site_as_of=self.site_as_of+50).usable)

    def test_missing_required_clearance_is_visible_as_a_hold(self):
        site_query_value = self.parse_site_query()
        rule = self.site_edition.site_rules | {'clearance_version': 8}
        self.assertEqual(check_site_eligibility(self.site_record(), site_query_value, rule).code, 'clearance-version-unavailable')

    def test_domain_operational_rule(self):
        self.assertEqual(self.evaluate_site(self.site_record() | {'bulletin_sequence': 1}).code, 'superseded-notice')
