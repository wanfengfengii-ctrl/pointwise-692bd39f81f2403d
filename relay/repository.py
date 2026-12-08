import json
from dataclasses import dataclass

from session.store import BusinessError, encode


@dataclass(frozen=True)
class RelayReceipt:
    """按旁听房划分的接退请求原单。

    ``kind`` 为 ``relay_on`` 或 ``relay_off``，``input`` 是该操作除
    ``room``（即分区键）外的规范化参数，用于同号异参判定。
    """

    room: str
    request_id: str
    kind: str
    input: str
    result: dict | None = None

    def require_input(self, kind, input_value):
        if (self.kind, self.input) != (kind, input_value):
            raise BusinessError('request_conflict')

    def reply(self):
        if self.result is None:
            return {'status': 'pending', 'room': self.room, 'request_id': self.request_id}
        if 'error' in self.result:
            raise BusinessError(self.result['error'])
        return self.result


@dataclass(frozen=True)
class RelayLink:
    relay_id: str
    observer_room: str
    source_room: str
    request_id: str
    state: str
    attach_source_air_id: int
    detach_source_air_id: int | None = None


def initialize_relay_receipt_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS relay_receipts (
            room TEXT NOT NULL REFERENCES rooms(room), request_id TEXT NOT NULL,
            kind TEXT NOT NULL, input TEXT NOT NULL, result TEXT,
            PRIMARY KEY(room, request_id)
        )
    ''')


def initialize_relay_link_schema(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS relay_links (
            relay_id TEXT PRIMARY KEY,
            observer_room TEXT NOT NULL,
            source_room TEXT NOT NULL,
            request_id TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('attached', 'detached')),
            attach_source_air_id INTEGER NOT NULL,
            detach_source_air_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_relay_links_source_active
            ON relay_links(source_room, state);
        CREATE INDEX IF NOT EXISTS idx_relay_links_observer
            ON relay_links(observer_room);
    ''')


def get_relay_receipt(db, room, request_id):
    row = db.execute(
        'SELECT * FROM relay_receipts WHERE room = ? AND request_id = ?',
        (room, request_id),
    ).fetchone()
    if row is None:
        return None
    result = json.loads(row['result']) if row['result'] is not None else None
    return RelayReceipt(room, request_id, row['kind'], row['input'], result)


def save_relay_receipt(db, receipt):
    result = encode(receipt.result) if receipt.result is not None else None
    db.execute('''
        INSERT INTO relay_receipts(room, request_id, kind, input, result)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(room, request_id) DO UPDATE SET result = excluded.result
        WHERE relay_receipts.result IS NULL
    ''', (receipt.room, receipt.request_id, receipt.kind, receipt.input, result))


def has_pending_relay_receipts(db, room):
    return db.execute(
        'SELECT 1 FROM relay_receipts WHERE room = ? AND result IS NULL LIMIT 1',
        (room,),
    ).fetchone() is not None


def get_relay_link(db, relay_id):
    row = db.execute('SELECT * FROM relay_links WHERE relay_id = ?', (relay_id,)).fetchone()
    return RelayLink(**dict(row)) if row is not None else None


def insert_relay_link(db, link):
    db.execute('''
        INSERT INTO relay_links(relay_id, observer_room, source_room, request_id,
                                state, attach_source_air_id, detach_source_air_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (link.relay_id, link.observer_room, link.source_room, link.request_id,
          link.state, link.attach_source_air_id, link.detach_source_air_id))


def mark_relay_detached(db, relay_id, source_air_id):
    db.execute(
        "UPDATE relay_links SET state = 'detached', detach_source_air_id = ? WHERE relay_id = ?",
        (source_air_id, relay_id),
    )


def active_relay_as_observer(db, room):
    """该房是否仍作为旁听房处于接入中（即使本房当前静音）。"""
    return db.execute(
        "SELECT relay_id FROM relay_links WHERE observer_room = ? AND state = 'attached' LIMIT 1",
        (room,),
    ).fetchone()
