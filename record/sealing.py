from dataclasses import asdict

from chair.requests import has_pending_chair_requests
from output.airlog import list_air_actions
from output.routing import get_source
from record.repository import ClosedRecord, find_seal_receipt, save_closed_record
from record.segments import project_segments
from relay.repository import active_relay_as_observer, has_pending_relay_receipts
from session.lifecycle import close_room, require_open_room
from session.store import BusinessError, control_transaction, scoped_id
from turn.receipts import has_pending_turn_receipts


def seal_room(service, room, request_id):
    with service.control() as db, control_transaction(db):
        previous = find_seal_receipt(db, room, request_id)
        if previous is not None:
            return previous.body
        registration = require_open_room(db, room)
        if (has_pending_turn_receipts(db, room) or has_pending_chair_requests(db, room)
                or has_pending_relay_receipts(db, room)):
            raise BusinessError('unsettled')
        with service.air() as air:
            if get_source(air, room) is not None:
                raise BusinessError('unsettled')
            if active_relay_as_observer(air, room) is not None:
                # 仍在旁听接入中：须先 /relay_off 退出并结清，才能封册。
                raise BusinessError('relay_active', 409)
            try:
                segments = project_segments(db, room, list_air_actions(air, room))
            except ValueError as error:
                raise BusinessError('unsettled') from error
        record_id = scoped_id('seal', room, request_id)
        result = {
            'status': 'sealed', 'room': room, 'record_id': record_id,
            'agenda': registration.agenda.title, 'segments': [asdict(segment) for segment in segments],
        }
        save_closed_record(db, ClosedRecord(room, record_id, request_id, result))
        close_room(db, room)
        return result
