from tests.fixtures_local import CatalogCase
from civic_facilities.contracts import Rejected
from civic_facilities.neighborhood_query.service import review_publish_dictionary
from civic_facilities.neighborhood_query.formulation import lex


class TestQueryIntake(CatalogCase):

    def test_query_normalizes_to_search_terms(self):
        packet = self.parse_site_query()
        self.assertIn('accessible', packet.site_terms)
        self.assertEqual(packet.site_area, 'harbor')

    def test_request_limits_reject_boolean_values(self):
        with self.assertRaises(Rejected) as fault:
            self.parse_site_query(limit=True)
        self.assertEqual(fault.exception.code, 'invalid-integer')

    def test_area_scope_is_validated(self):
        with self.assertRaises(Rejected) as fault:
            self.parse_site_query(options={'borough': 'outside-registry'})
        self.assertIn(fault.exception.code, ('unknown-area', 'conflicting-area'))

    def test_measurement_request_contract(self):
        packet = self.parse_site_query(options={'public_access_need': {'approach_m': 10}})
        self.assertEqual(packet.site_constraints, {'approach_m': 10.0})
        with self.assertRaises(Rejected):
            self.parse_site_query(options={'public_access_need': {'unpublished_dimension': 10}})

    def test_offsets_point_back_to_original_input(self):
        # TRAP-45: Unicode normalization may change glyphs without moving the original span.
        raw = '🔥 Ｂirch cáfe ﬁttings'
        parsed = lex(raw)
        self.assertEqual(parsed[0].text, 'birch')
        self.assertEqual(raw[parsed[0].start:parsed[0].end], 'Ｂirch')
        self.assertEqual(parsed[-1].text, 'fittings')

    def test_numeric_identifier_cannot_be_normalized_away(self):
        with self.assertRaises(Rejected) as fault:
            review_publish_dictionary(self.site_edition.site_rules | {'public_access_need_aliases': {'case 110': 'case'}})
        self.assertEqual(fault.exception.code, 'protected-model-code')

    def test_repeated_inline_facet_cannot_change_explicit_scope(self):
        with self.assertRaises(Rejected) as fault:
            self.parse_site_query(site_query_value=self.request['query'] + ' ' + 'borough' + ':' + 'hills')
        self.assertEqual(fault.exception.code, 'conflicting-area')
