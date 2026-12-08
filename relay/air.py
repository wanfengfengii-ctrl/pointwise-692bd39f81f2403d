"""转播关系在空气库中的落账与实播跟随。

主房每次真实声源切换都经过 ``output.switching._switch``，其中调用
:func:`propagate_relay_change`，把同一次前后声源变化按本房 ``air_id``
镜像到所有以该房为主房且仍接入的旁听房。镜像动作携带转播号、主房号和
该声源在主房的原启声序（主房被镜像动作自身的 ``air_id``）。
"""

from dataclasses import dataclass

from output.airlog import append_air_action, latest_air_id
from output.routing import get_source, replace_source
from output.store import air_transaction
from relay.repository import (
    RelayLink, get_relay_link, insert_relay_link, mark_relay_detached,
)

RELAY_ON = 'relay_on'
RELAY_FOLLOW = 'relay'
RELAY_OFF = 'relay_off'


@dataclass(frozen=True)
class RelayOutcome:
    status: str
    relay_id: str | None = None
    source_air_id: int | None = None
    error: str | None = None


def _upstream_provenance(db, room):
    row = db.execute(
        'SELECT turn_id, interruption_id FROM air_actions WHERE room = ? '
        'ORDER BY air_id DESC LIMIT 1',
        (room,),
    ).fetchone()
    if row is None:
        return '', None
    return row['turn_id'], row['interruption_id']


def propagate_relay_change(db, source_room, upstream_air_id, request_id,
                           before, after, turn_id, interruption_id):
    """在主房切换的同一空气事务内，把切换镜像给在听的旁听房。"""
    rows = db.execute(
        "SELECT relay_id, observer_room FROM relay_links "
        "WHERE source_room = ? AND state = 'attached'",
        (source_room,),
    ).fetchall()
    for row in rows:
        observer_room = row['observer_room']
        relay_id = row['relay_id']
        append_air_action(
            db, observer_room, RELAY_FOLLOW, request_id, before, after,
            turn_id or '', interruption_id,
            relay_id=relay_id, source_room=source_room, source_air_id=upstream_air_id,
        )
        replace_source(db, observer_room, before, after)


def attach_relay(db, room, source_room, request_id, relay_id):
    with air_transaction(db):
        existing = get_relay_link(db, relay_id)
        if existing is not None:
            # 原单续办：空气效果已落账，复领首次生效时记下的主房实播序。
            return RelayOutcome('attached', relay_id, existing.attach_source_air_id)

        # 每个旁听房至多成功接入一次（含已退出的旧关系）。
        if db.execute(
            'SELECT 1 FROM relay_links WHERE observer_room = ? LIMIT 1', (room,)
        ).fetchone() is not None:
            return RelayOutcome('rejected', relay_id, error='relay_observer_once')

        # 接入期间两房均不得参与其他转播关系（任一方已在某条接入关系中）。
        occupied = db.execute(
            "SELECT 1 FROM relay_links WHERE state = 'attached' "
            'AND (observer_room IN (?, ?) OR source_room IN (?, ?)) LIMIT 1',
            (room, source_room, room, source_room),
        ).fetchone()
        if occupied is not None:
            return RelayOutcome('rejected', relay_id, error='relay_participation')

        # 旁听房须在本房静音时接入；本房仍有本地声源即音路占用。
        if get_source(db, room) is not None:
            return RelayOutcome('rejected', relay_id, error='source_busy')

        source_air_id = latest_air_id(db, source_room)
        upstream = get_source(db, source_room)
        insert_relay_link(db, RelayLink(
            relay_id=relay_id,
            observer_room=room,
            source_room=source_room,
            request_id=request_id,
            state='attached',
            attach_source_air_id=source_air_id,
        ))

        if upstream is not None:
            # 接入即听到主房当时的声源：在旁听房实播序列中落第一条转播动作，
            # 其 source_air_id 即主房当前声源的原启声序（最新主房动作序号）。
            turn_id, interruption_id = _upstream_provenance(db, source_room)
            append_air_action(
                db, room, RELAY_ON, request_id, None, upstream,
                turn_id, interruption_id,
                relay_id=relay_id, source_room=source_room, source_air_id=source_air_id,
            )
            replace_source(db, room, None, upstream)
        # 主房当时静音时不产生无变化动作；关系有效，随后的主房切换照常镜像。
        return RelayOutcome('attached', relay_id, source_air_id)


def detach_relay(db, room, relay_id, request_id):
    with air_transaction(db):
        link = get_relay_link(db, relay_id)
        if link is None or link.observer_room != room:
            return RelayOutcome('rejected', relay_id, error='unknown_relay')
        if link.state == 'detached':
            return RelayOutcome('detached', relay_id, link.detach_source_air_id)

        source_air_id = latest_air_id(db, link.source_room)
        current = get_source(db, room)
        if current is not None:
            # 退出立即停听：用本房动作把当前转播声源闭到静音。
            turn_id, interruption_id = _upstream_provenance(db, room)
            append_air_action(
                db, room, RELAY_OFF, request_id, current, None,
                turn_id, interruption_id,
                relay_id=relay_id, source_room=link.source_room, source_air_id=source_air_id,
            )
            replace_source(db, room, current, None)
        # 本房已随主房静音（例如主房先返麦前释放）时不追加无变化动作，
        # 本房后续本地开麦的 air_id 因此继续顺延。
        mark_relay_detached(db, relay_id, source_air_id)
        return RelayOutcome('detached', relay_id, source_air_id)
