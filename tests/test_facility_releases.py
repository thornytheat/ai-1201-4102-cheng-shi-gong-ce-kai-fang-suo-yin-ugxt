from tests.fixtures_local import CatalogCase
from civic_facilities.contracts import Rejected
from civic_facilities.portal import FacilityNoticeDesk


class TestReleaseLedger(CatalogCase):

    def test_publications_advance_and_retry_is_idempotent(self):
        options = {'settings': {'review_note': 'verified by steward'}}
        once = self.amend_site(**options)
        repeated = self.amend_site(**options)
        self.assertEqual(once, repeated)
        self.assertEqual(self.portal.site_registry.current_site(), 2)

    def test_operation_key_cannot_describe_two_amendments(self):
        self.amend_site(site_rules={'review_note': 'first'})
        with self.assertRaisesRegex(Rejected, r'[Oo]peration|identifier|token'):
            self.amend_site(site_rules={'review_note': 'changed'})

    def test_release_restores_previous_postings(self):
        # TRAP-54: A historical edition must pair records with its own index.
        key = self.first['id']
        cue = 'backdated-phrase'
        self.amend_site(upsert=[self.first | {'facility_notice_terms': [cue]}])
        self.assertIn(key, self.portal.site_registry.site_snapshot().postings[cue])
        self.assertNotIn(cue, self.portal.site_registry.site_snapshot(1).postings)
        restore = self.portal.site_registry.rollback({'base': 2, 'to': 1, 'operation_id': 'restore-postings'})
        self.assertEqual(restore['revision'], 3)
        self.assertNotIn(cue, self.portal.site_registry.site_snapshot().postings)

    def test_permanent_withdrawal_survives_rollback(self):
        key = self.first['id']
        self.amend_site(ban=[key])
        self.portal.site_registry.rollback({'base': 2, 'to': 1, 'operation_id': 'restore-others'})
        self.assertNotIn(key, {facility_notice['id'] for facility_notice in self.portal.site_registry.site_snapshot().facility_notice_records})
        self.assertNotIn(key, {facility_notice['id'] for facility_notice in self.portal.site_registry.site_snapshot(1).facility_notice_records})

    def test_two_writers_cannot_both_advance_same_base(self):
        from concurrent.futures import ThreadPoolExecutor

        def write(name):
            try:
                return self.amend_site(operation_id=name, site_rules={'revision_writer': name})['revision']
            except Rejected as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            site_observed = set(pool.map(write, ('publisher-a', 'publisher-b')))
        self.assertEqual(site_observed, {2, 'stale-base'})

    def test_new_process_recovers_same_release_data(self):
        self.amend_site(site_rules={'verified': True})
        site_window = FacilityNoticeDesk(self.path).site_registry.site_snapshot()
        self.assertEqual(site_window.site_edition_id, 2)
        self.assertIs(site_window.site_rules['verified'], True)

    def test_bad_amendment_rolls_back_atomically(self):
        item = self.first | {'facility_notice_terms': ['removed marker']}
        with self.assertRaises(Rejected):
            self.amend_site(upsert=[item], site_rules={'public_access_need_aliases': {'part 420': 'no-model'}})
        self.assertEqual(self.portal.site_registry.current_site(), 1)
        self.assertNotIn('removed', self.portal.site_registry.site_snapshot().postings)
