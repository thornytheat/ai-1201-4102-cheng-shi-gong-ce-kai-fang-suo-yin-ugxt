from collections import defaultdict
from contextlib import contextmanager, closing
from pathlib import Path
import sqlite3

from ..contracts import Rejected, FacilityNoticeEdition, decode, encode


SCHEMA = """
CREATE TABLE IF NOT EXISTS revisions (
  number INTEGER PRIMARY KEY, parent INTEGER, settings TEXT NOT NULL, action TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS index_rows (
  revision INTEGER NOT NULL, item TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(revision,item)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS postings (
  revision INTEGER NOT NULL, term TEXT NOT NULL, item TEXT NOT NULL, occurrences INTEGER NOT NULL,
  PRIMARY KEY(revision,term,item)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS postings_by_item ON postings(revision,item);
CREATE TABLE IF NOT EXISTS revoked (item TEXT PRIMARY KEY, revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS authority (item TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS operations (
  token TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, response TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
  token TEXT PRIMARY KEY, owner TEXT NOT NULL, fingerprint TEXT NOT NULL,
  revision INTEGER NOT NULL, head INTEGER NOT NULL, response TEXT NOT NULL
);
INSERT OR IGNORE INTO revisions VALUES (0, NULL, '{}', 'initial');
"""


class Connections:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)

    def connect(self):
        return sqlite3.connect(self.path, timeout=5, isolation_level=None)

    @contextmanager
    def transaction(self, write=False):
        with closing(self.connect()) as db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise


def tip(db):
    return db.execute('SELECT MAX(number) FROM revisions').fetchone()[0]


def site_policy_at(db, site_number):
    facility_notice = db.execute('SELECT settings FROM revisions WHERE number=?', (site_number,)).fetchone()
    if facility_notice is None:
        raise Rejected('unknown-revision', 'The requested revision does not exist', 404)
    return decode(facility_notice[0])


def copy_site_index(db, source, site_target):
    db.execute('INSERT INTO index_rows SELECT ?,item,payload FROM index_rows WHERE revision=?', (site_target, source))
    db.execute('INSERT INTO postings SELECT ?,term,item,occurrences FROM postings WHERE revision=?', (site_target, source))


def replace_record(db, site_version, site_record, site_tokenizer):
    key = site_record['id']
    drop_record(db, site_version, key)
    site_request_body = site_record | {'_revision': site_version}
    db.execute('INSERT INTO index_rows VALUES (?,?,?)', (site_version, key, encode(site_request_body)))
    db.execute('INSERT OR REPLACE INTO authority VALUES (?,?)', (key, encode(site_request_body)))
    db.executemany('INSERT INTO postings VALUES (?,?,?,?)',
                   ((site_version, word, key, count) for word, count in site_tokenizer(site_request_body).items()))


def drop_record(db, site_version, key):
    db.execute('DELETE FROM index_rows WHERE revision=? AND item=?', (site_version, key))
    db.execute('DELETE FROM postings WHERE revision=? AND item=?', (site_version, key))


def open_site_release(db, site_requested=None):
    site_head_version = tip(db)
    site_number = site_head_version if site_requested is None else site_requested
    site_rules = site_policy_at(db, site_number)
    records = db.execute("""
        SELECT item,payload FROM index_rows
        WHERE revision=? AND item NOT IN (SELECT item FROM revoked)
        ORDER BY item
    """, (site_number,))
    facility_notice_records = tuple(decode(site_request_body) for _, site_request_body in records)
    site_terms = defaultdict(dict)
    for word, key, count in db.execute("""
        SELECT term,item,occurrences FROM postings
        WHERE revision=? AND item NOT IN (SELECT item FROM revoked)
        ORDER BY term,item
    """, (site_number,)):
        site_terms[word][key] = count
    owners = {key: decode(site_request_body) for key, site_request_body in db.execute('SELECT item,payload FROM authority')}
    return FacilityNoticeEdition(site_number, site_head_version, site_rules, facility_notice_records, dict(site_terms), owners, site_rules if site_number == site_head_version else site_policy_at(db, site_head_version))
