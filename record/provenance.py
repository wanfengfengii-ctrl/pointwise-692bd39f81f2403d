from dataclasses import dataclass

from chair.requests import get_chair_request, get_interruption
from output.routing import SoundSource
from turn.receipts import get_turn_receipt
from turn.state import get_turn


@dataclass(frozen=True)
class SegmentOrigin:
    turn_id: str
    seat_id: str
    interruption_id: str | None
    request_id: str
    air_id: int


@dataclass(frozen=True)
class RelaySegmentOrigin:
    """转播段出处。

    ``air_id`` 是本旁听房实播序列中的启段序；``source_air_id`` 是该声源
    在主房的原启声序；``relay_id`` 与 ``source_room`` 标识转播关系和主房。
    """

    air_id: int
    relay_id: str
    source_room: str
    source_air_id: int


def _require(condition):
    if not condition:
        raise ValueError('air action has inconsistent provenance')


def _checked_result(request, status, action):
    return (request is not None and request.result is not None
            and request.result.get('status') == status and request.result.get('air_id') == action.air_id
            and request.result.get('turn_id') == action.turn_id)


def _turn_action(db, action, turn, resident):
    request = get_turn_receipt(db, action.room, action.request_id)
    if action.kind == 'start_turn':
        _require(action.before is None and action.after == resident)
        _require(_checked_result(request, 'started', action) and request.subject == turn.seat_id)
    else:
        _require(action.before == resident and action.after is None)
        _require(_checked_result(request, 'ended', action) and request.subject == turn.turn_id)
    _require(action.interruption_id is None and request.kind == action.kind)


def _chair_action(db, action, resident):
    interruption = get_interruption(db, action.room, action.interruption_id)
    request = get_chair_request(db, action.room, action.request_id)
    _require(interruption is not None and interruption.turn_id == action.turn_id)
    _require(request is not None and request.interruption_id == interruption.interruption_id)
    host = SoundSource('chair', interruption.interruption_id)
    if action.kind == 'interrupt':
        _require(request.kind == 'interrupt' and interruption.interrupt_request_id == action.request_id)
        _require(_checked_result(request, 'interrupted', action))
        _require(action.before == resident and action.after == host)
        return
    _require(request.kind == 'yield' and interruption.yield_request_id == action.request_id)
    if action.kind == 'restore':
        _require(_checked_result(request, 'restored', action))
        _require(action.after == resident and action.before in (None, host))
    else:
        _require(action.kind == 'release' and action.before == host and action.after is None)
        _require(request.result is not None and request.result.get('turn_id') == action.turn_id)
        _require(request.result.get('status') in ('not_restored', 'restored'))


def resolve_origin(db, action):
    if action.relay_id is not None:
        # 转播段出处直接取自旁听房实播原据上的转播落账，不依赖主房会务
        # （主持原单）是否已核实；主房待核期间退出的旁听房仍可封册。
        if action.after is None:
            return None
        _require(action.source_room is not None and action.source_air_id is not None)
        return RelaySegmentOrigin(
            air_id=action.air_id,
            relay_id=action.relay_id,
            source_room=action.source_room,
            source_air_id=action.source_air_id,
        )
    turn = get_turn(db, action.room, action.turn_id)
    _require(turn is not None)
    resident = SoundSource('resident', turn.turn_id)
    if action.kind in ('start_turn', 'end_turn'):
        _turn_action(db, action, turn, resident)
    else:
        _chair_action(db, action, resident)
    if action.after is None:
        return None
    return SegmentOrigin(turn.turn_id, turn.seat_id, action.interruption_id, action.request_id, action.air_id)
