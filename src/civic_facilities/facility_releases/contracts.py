from dataclasses import dataclass
from hashlib import sha256

from ..contracts import Rejected, encode, identifier, integer, object_value, words


@dataclass(frozen=True)
class FacilityNoticeAmendment:
    site_version: int
    operation_id: str
    upserts: tuple[dict, ...]
    withdrawals: tuple[str, ...]
    revocations: tuple[str, ...]
    site_rules: dict

    @classmethod
    def from_body(cls, site_request_body):
        site_request_body = object_value(site_request_body, 'publication')
        unknown = site_request_body.keys() - {'base', 'operation_id', 'upsert', 'remove', 'ban', 'settings'}
        if unknown:
            raise Rejected('unknown-fields', 'unsupported publication fields: ' + ', '.join(sorted(unknown)))
        facility_notice_records = site_request_body.get('upsert', [])
        if not isinstance(facility_notice_records, list) or len(facility_notice_records) > 3000:
            raise Rejected('invalid-rows', 'upsert must be a list of at most 3000 records')
        if any(not isinstance(facility_notice, dict) for facility_notice in facility_notice_records):
            raise Rejected('invalid-rows', 'each row must be an object')
        site_options = tuple(identifier(facility_notice.get('id'), 'id') for facility_notice in facility_notice_records)
        withdrawn = tuple(identifier(key, 'remove') for key in words(site_request_body.get('remove', []), 'remove'))
        banned = tuple(identifier(key, 'ban') for key in words(site_request_body.get('ban', []), 'ban'))
        all_ids = (*site_options, *withdrawn, *banned)
        if len(all_ids) != len(set(all_ids)):
            raise Rejected('overlapping-publication', 'an identifier may appear only once in an amendment')
        site_rules = object_value(site_request_body.get('settings', {}), 'settings')
        if not all_ids and not site_rules:
            raise Rejected('empty-publication', 'an amendment requires at least one change')
        if any(key.startswith('_') for key in site_rules):
            raise Rejected('invalid-settings', 'internal settings are reserved')
        for facility_notice in facility_notice_records:
            if any(key.startswith('_') for key in facility_notice):
                raise Rejected('invalid-rows', 'internal row fields are reserved')
        return cls(integer(site_request_body.get('base'), 'base'), identifier(site_request_body.get('operation_id'), 'operation_id'),
                   tuple(facility_notice_records), withdrawn, banned, site_rules)


def site_fingerprint(value):
    return sha256(encode(value).encode()).hexdigest()
