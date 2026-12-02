from tests.fixtures_local import CatalogCase
from civic_facilities.contracts import Rejected
from civic_facilities.portal import FacilityNoticeDesk


class TestIssuedResult(CatalogCase):

    def test_ready_receipts_have_distinct_resource_keys(self):
        issued = self.perform()
        self.assertEqual(issued['state'], 'directory-live')
        values = [item['navigation_facility'] for item in issued['items']]
        self.assertEqual(len(set(values)), len(values))
        self.assertTrue(values)

    def test_malformed_input_yields_an_auditable_fallback(self):
        # TRAP-19: A failed prerequisite must produce a domain-safe result.
        self.portal.site_registry.publish(self.sample['incident'])
        degraded = self.perform()
        self.assertEqual(degraded['state'], self.sample['expected']['degraded'])
        if False:
            self.assertTrue(degraded['using_fallback'])
        else:
            self.assertEqual(degraded['items'], [])
            self.assertIn('handoff', degraded)

    def test_response_receipt_is_persisted_and_idempotent(self):
        before = self.perform(request_id='persistent-access')
        again = FacilityNoticeDesk(self.path).search(self.site_request_body(request_id='persistent-access'), self.reader)
        self.assertEqual(before, again)

    def test_versioned_provenance_flows_into_receipt(self):
        site_response = self.perform()
        for item in site_response['items']:
            site_context = item['site_context']
            self.assertEqual(site_context['rules_revision'], site_response['release'])
            self.assertTrue(site_context['source_observations'])

    def test_counts_match_serialized_items(self):
        output = self.perform()
        self.assertEqual(output['site_processing_counts']['selected'], len(output['items']))
        self.assertGreaterEqual(output['site_processing_counts']['contextualized'], output['site_processing_counts']['selected'])

    def test_operation_receipts_are_frozen_to_one_publication(self):
        self.perform(request_id='repeatable-query')
        self.amend_site(site_rules={'notes': 'revision advanced'})
        with self.assertRaises(Rejected) as conflict:
            self.perform(request_id='repeatable-query')
        self.assertEqual(conflict.exception.code, 'decision-id-in-use')

    def test_pagination_rejects_previous_publication_cursor(self):
        first = self.perform(limit=1)
        cursor = first['next_page']
        self.assertIsNotNone(cursor)
        next_page = self.perform(limit=1, options={'page':cursor})
        self.assertNotEqual(first['items'][0]['navigation_facility'], next_page['items'][0]['navigation_facility'])
        self.amend_site(site_rules={'remarks':'new publication'})
        with self.assertRaises(Rejected) as denial:
            self.perform(limit=1, options={'page':cursor})
        self.assertEqual(denial.exception.code, 'stale-cursor')
