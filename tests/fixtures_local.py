from tempfile import TemporaryDirectory
import json
from pathlib import Path
from unittest import TestCase

from civic_facilities.contracts import FacilityNoticeReader, PublicAccessNeed
from civic_facilities.portal import FacilityNoticeDesk
from civic_facilities.neighborhood_query.service import parse_site_query

SAMPLE = Path(__file__).resolve().parents[1] / 'sample_data' / 'field_catalog.json'


class CatalogCase(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'catalog.state'
        self.portal = FacilityNoticeDesk(self.path)
        self.sample = json.loads(SAMPLE.read_text(encoding='utf-8'))
        self.request = self.sample['request']
        self.site_as_of = self.request['at']
        self.reader = FacilityNoticeReader('default-reader', ('public',))
        self.portal.seed(SAMPLE)
        self.site_edition = self.portal.site_registry.site_snapshot()
        self.first = self.sample['initial']['upsert'][0]

    def site_request_body(self, **site_changes):
        original = dict(self.request)
        for external, internal in (('query', 'site_query_value'), ('at', 'site_as_of'), ('revision', 'site_edition_id')):
            if internal in site_changes:
                site_changes[external] = site_changes.pop(internal)
        if 'options' in site_changes:
            site_changes['options'] = original['options'] | site_changes['options']
        return original | site_changes

    def parse_site_query(self, **site_changes):
        return parse_site_query(PublicAccessNeed.from_body(self.site_request_body(**site_changes), self.reader), self.site_edition.site_rules)

    def perform(self, **site_changes):
        return self.portal.search(self.site_request_body(**site_changes), self.reader)

    def amend_site(self, site_edition_id=1, **site_changes):
        if 'site_rules' in site_changes:
            site_changes['settings'] = site_changes.pop('site_rules')
        return self.portal.site_registry.publish({'base': site_edition_id, 'operation_id': f'change-{site_edition_id}'} | site_changes)

    def site_record(self, site_position=0):
        key = self.sample['initial']['upsert'][site_position]['id']
        return next(facility_notice for facility_notice in self.site_edition.facility_notice_records if facility_notice['id'] == key)
