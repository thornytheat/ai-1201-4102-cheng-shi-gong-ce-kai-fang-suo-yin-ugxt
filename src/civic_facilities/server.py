from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import sqlite3
from urllib.parse import urlparse
from secrets import compare_digest

from .contracts import FacilityNoticeReader, Rejected, decode, encode, identifier, words
from .portal import SITE_LOOKUP, RECHECK_LOOKUP, RECHECK_LOOKUP_ALIAS, SITE_EXPOSURE_ENABLED

SITE_PUBLISH, SITE_REVERT, EXPOSURE_PATH = '/api/releases', '/api/rollbacks', '/api/exposures'

READER_POST_ROUTES = (SITE_LOOKUP, RECHECK_LOOKUP, RECHECK_LOOKUP_ALIAS)


class Credentials:
    def __init__(self, operator, readers):
        self.key = operator
        self.staff = readers

    @classmethod
    def from_environment(cls):
        key = os.environ.get('SERVICE_ADMIN_KEY', '')
        entries = decode(os.environ.get('SERVICE_ACCOUNTS') or '{}')
        if not isinstance(entries, dict):
            raise ValueError('SERVICE_ACCOUNTS must hold a credential map')
        staff = []
        for site_token, account in entries.items():
            if not site_token or not site_token.isascii() or site_token == key or not isinstance(account, dict):
                raise ValueError('invalid reader credentials')
            staff.append((site_token, FacilityNoticeReader(identifier(account.get('subject'), 'subject'), words(account.get('roles', []), 'roles'))))
        if not key.isascii():
            raise ValueError('operator credentials must be ASCII')
        return cls(key, tuple(staff))

    def user(self, headers):
        entries = headers.get_all('Authorization', [])
        if not entries:
            return FacilityNoticeReader()
        scheme, _, site_token = entries[0].partition(' ')
        if len(entries) == 1 and scheme.casefold() == 'bearer' and site_token and site_token.isascii():
            if self.key and compare_digest(self.key, site_token):
                return FacilityNoticeReader('catalog-publisher', ('public',), True)
            for key, person in self.staff:
                if compare_digest(site_token, key):
                    return person
        raise Rejected('invalid-token', 'Bearer credentials did not match', HTTPStatus.UNAUTHORIZED)


def routes():
    writer = [SITE_PUBLISH, SITE_REVERT]
    if SITE_EXPOSURE_ENABLED:
        writer += [EXPOSURE_PATH]
    return {'GET': ['/healthz', '/routes'], 'POST': [*READER_POST_ROUTES, *writer]}


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, engine, access, **kwargs):
        self.engine, self.access = engine, access
        super().__init__(*args, **kwargs)

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def site_request_body(self):
        lengths = self.headers.get_all('Content-Length', [])
        if len(lengths) != 1 or self.headers.get('Transfer-Encoding'):
            raise Rejected('body-length-required', 'Provide one explicit message length', 411)
        site_number = lengths[0]
        if not site_number.isascii() or not site_number.isdecimal():
            raise Rejected('invalid-body-length', 'Use an unsigned byte count', 400)
        size = int(site_number)
        if not 0 < size <= 2_097_152:
            raise Rejected('body-too-large', 'Catalog requests are limited to 2 MiB', 413)
        if self.headers.get_content_type() != 'application/json':
            raise Rejected('json-required', 'Only application/json is supported', 415)
        data = self.rfile.read(size)
        try:
            if len(data) != size:
                raise ValueError('short message')
            return decode(data.decode())
        except Rejected:
            raise
        except (ValueError, RecursionError) as invalid:
            raise Rejected('invalid-json', 'Request must be one complete UTF-8 JSON value', 400) from invalid

    def render(self, document, status):
        site_response = encode(document).encode()
        self.send_response_only(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(site_response)))
        self.end_headers()
        self.wfile.write(site_response)

    def site_response(self, actions):
        uri = urlparse(self.path).path
        try:
            action = actions.get(uri)
            if action is None:
                raise Rejected('unknown-route', 'No handler is registered for this path', 404)
            actor = self.access.user(self.headers)
            self.render(action(actor), 200)
        except Rejected as denied:
            self.render(dict(error=denied.code, message=str(denied)), denied.status)
        except TimeoutError:
            self.render(dict(error='request-timeout', message='The request took too long'), 408)
        except sqlite3.OperationalError as failure:
            if failure.sqlite_errorcode not in {sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY}:
                raise
            self.render(dict(error='database-busy', message='Retry with the previous operation identifier'), 503)

    def do_GET(self):
        self.site_response({'/healthz': lambda _: self.engine.health(), '/routes': lambda _: {'routes': routes()}})

    def do_POST(self):
        actions = {
            SITE_LOOKUP: lambda reader: self.engine.search(self.site_request_body(), reader),
            RECHECK_LOOKUP: lambda reader: self.engine.recheck(self.site_request_body(), reader),
            RECHECK_LOOKUP_ALIAS: lambda reader: self.engine.recheck(self.site_request_body(), reader),
        }
        mutations = {SITE_PUBLISH: self.engine.site_registry.publish, SITE_REVERT: self.engine.site_registry.rollback}
        if SITE_EXPOSURE_ENABLED:
            mutations[EXPOSURE_PATH] = self.engine.site_registry.exposure
        for resource, command in mutations.items():
            actions[resource] = partial(self.mutate, command)
        self.site_response(actions)

    def mutate(self, command, site_principal):
        if not site_principal.administrator:
            raise Rejected('operator-required', 'Operator access is needed to change the ledger', 403)
        return command(self.site_request_body())


def make_server(portal, host='127.0.0.1', port=0, credentials=None):
    access = Credentials.from_environment() if credentials is None else credentials
    transport = partial(Handler, engine=portal, access=access)
    return ThreadingHTTPServer((host, port), transport)
