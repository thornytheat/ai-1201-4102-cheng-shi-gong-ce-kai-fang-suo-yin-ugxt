"""复查请求的持久化台账。

与发布簿 ``operations`` / 查询 ``decisions`` 同一套 SQLite WAL 约定：
``recheck_id`` 是复查请求的幂等键——同一标识 + 同一内容 + 同一主体只生效
一次，重试原样返回首次报告；同一标识用于不同内容或不同主体时返回 409。
"""

from contextlib import closing

from ..contracts import Rejected, decode, encode
from ..facility_releases.index_storage import Connections

RECHECK_SCHEMA = """
CREATE TABLE IF NOT EXISTS receipt_rechecks (
  recheck_id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  receipt_ref TEXT,
  response TEXT NOT NULL,
  checked_at INTEGER NOT NULL
);
"""


class RecheckLedger:
    def __init__(self, path):
        self.connections = Connections(path)
        with closing(self.connections.connect()) as db:
            db.executescript(RECHECK_SCHEMA)

    def lookup(self, recheck_id):
        with self.connections.transaction() as db:
            row = db.execute(
                'SELECT owner, fingerprint, receipt_ref, response FROM receipt_rechecks WHERE recheck_id=?',
                (recheck_id,)).fetchone()
        if row is None:
            return None
        return {'owner': row[0], 'fingerprint': row[1], 'receipt_ref': row[2], 'response': decode(row[3])}

    def find_decision(self, token):
        """Read an issued search decision (owner + canonical receipt) by request token."""
        with self.connections.transaction() as db:
            row = db.execute('SELECT owner, response FROM decisions WHERE token=?', (token,)).fetchone()
        if row is None:
            return None
        return {'owner': row[0], 'response': decode(row[1])}

    def find_receipt_by_credential(self, credential):
        """Locate an issued receipt by its 24-char receipt hash (printed receipt)."""
        with self.connections.transaction() as db:
            rows = db.execute('SELECT token, owner, response FROM decisions').fetchall()
        for token, owner, payload in rows:
            document = decode(payload)
            if document.get('receipt') == credential:
                return {'token': token, 'owner': owner, 'response': document}
        return None

    def count(self):
        with self.connections.transaction() as db:
            return db.execute('SELECT COUNT(*) FROM receipt_rechecks').fetchone()[0]

    def store(self, db, recheck_id, owner, fingerprint, receipt_ref, response, checked_at):
        db.execute(
            'INSERT INTO receipt_rechecks VALUES (?,?,?,?,?,?)',
            (recheck_id, owner, fingerprint, receipt_ref, encode(response), checked_at))
