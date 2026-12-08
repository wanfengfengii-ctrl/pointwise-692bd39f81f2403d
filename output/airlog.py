from dataclasses import dataclass

from output.routing import SoundSource


@dataclass(frozen=True)
class AirAction:
    room: str
    air_id: int
    kind: str
    request_id: str
    before: SoundSource | None
    after: SoundSource | None
    turn_id: str
    interruption_id: str | None
    relay_id: str | None = None
    source_room: str | None = None
    source_air_id: int | None = None


def latest_air_id(db, room):
    return db.execute('SELECT COALESCE(MAX(air_id), 0) FROM air_actions WHERE room = ?', (room,)).fetchone()[0]


def _source_parts(source):
    return (source.kind, source.source_id) if source is not None else (None, None)


def _read_source(kind, source_id):
    if kind is None and source_id is None:
        return None
    if kind not in ('resident', 'chair') or source_id is None:
        raise ValueError('incomplete air-log source')
    return SoundSource(kind, source_id)


def append_air_action(db, room, kind, request_id, before, after, turn_id, interruption_id=None,
                      relay_id=None, source_room=None, source_air_id=None):
    air_id = latest_air_id(db, room) + 1
    db.execute('''
        INSERT INTO air_actions(room, air_id, kind, request_id, before_kind, before_id,
                                after_kind, after_id, turn_id, interruption_id,
                                relay_id, source_room, source_air_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (room, air_id, kind, request_id, *_source_parts(before), *_source_parts(after),
          turn_id, interruption_id, relay_id, source_room, source_air_id))
    return air_id


def list_air_actions(db, room):
    rows = db.execute('SELECT * FROM air_actions WHERE room = ? ORDER BY air_id', (room,))
    return [
        AirAction(room, row['air_id'], row['kind'], row['request_id'],
                  _read_source(row['before_kind'], row['before_id']),
                  _read_source(row['after_kind'], row['after_id']),
                  row['turn_id'], row['interruption_id'],
                  row['relay_id'] if 'relay_id' in row.keys() else None,
                  row['source_room'] if 'source_room' in row.keys() else None,
                  row['source_air_id'] if 'source_air_id' in row.keys() else None)
        for row in rows
    ]
