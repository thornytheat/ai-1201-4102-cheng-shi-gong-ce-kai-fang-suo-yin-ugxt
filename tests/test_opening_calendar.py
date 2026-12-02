from tests.fixtures_local import CatalogCase
from dataclasses import replace
from civic_facilities.contracts import FacilityNoticeMatch, Rejected
from civic_facilities.opening_calendar.observations import publish_feature, verify_site_provenance, bind_publish_observation


class TestOperationalSignals(CatalogCase):

    def run_feature(self, facility_notice=None, site_signals=None, **options):
        original = self.site_record() if facility_notice is None else facility_notice
        return publish_feature(FacilityNoticeMatch(original, 1.0, ('text',), site_signals or {}), self.parse_site_query(**options), self.site_edition,
                       {'variant': original.get('variant', 'control'), 'reason': 'assigned'})

    def test_invalid_source_clock_is_excluded(self):
        # TRAP-42: An arrival or observation after the request cannot affect serving.
        site_stamp = {'publisher': 'local-steward', 'recorded_at': self.site_as_of+1, 'batch': 2}
        item = FacilityNoticeMatch(self.site_record() | {'publish_published_signal': site_stamp}, 1.0)
        site_record, site_blocked = verify_site_provenance(item, self.site_edition, self.parse_site_query())
        self.assertIsNone(site_record)
        self.assertEqual(site_blocked, 'signal-provenance-from-future')

    def test_future_business_reading_cannot_inflate_current_measurement(self):
        raw = self.site_record() | {'plan_visit_updated_at': self.site_as_of + 50}
        site_selection = bind_publish_observation(FacilityNoticeMatch(raw, 1.0), self.parse_site_query(), self.site_edition)
        self.assertIsNone(site_selection.site_signals['approach_eta_minutes'])

    def test_operational_observation_binds_row_and_rule_versions(self):
        measured = bind_publish_observation(FacilityNoticeMatch(self.site_record(), 1.0), self.parse_site_query(), self.site_edition)
        self.assertEqual(measured.site_signals['facility_notice_evidence'][0]['release'], 1)
        self.assertEqual(measured.site_signals['facility_notice_evidence'][0]['batch'], 'readings-1')
        self.assertIsNotNone(measured.site_signals['approach_eta_minutes'])

    def test_optional_publisher_policy_fails_closed(self):
        policy = replace(self.site_edition, site_rules=self.site_edition.site_rules | {'require_provenance': True})
        _, site_reason = verify_site_provenance(FacilityNoticeMatch(self.site_record(), 1.0), policy, self.parse_site_query())
        self.assertEqual(site_reason, 'signal-provenance-missing')

    def test_invalid_numeric_observation_is_rejected(self):
        malformed = self.site_record() | {'approach_m': 'broken units'}
        with self.assertRaises(Rejected):
            bind_publish_observation(FacilityNoticeMatch(malformed, 1.0), self.parse_site_query(), self.site_edition)

    def test_blackout_splits_first_window_and_disallows_crossing(self):
        site = self.site_record() | {'blackouts': [[self.site_as_of+10, self.site_as_of+90]]}
        site_result = self.run_feature(facility_notice=site, options={'duration_seconds': 60})
        self.assertEqual(site_result.code, 'calendar-unavailable')
