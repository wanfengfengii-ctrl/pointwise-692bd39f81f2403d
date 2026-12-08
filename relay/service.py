from dataclasses import replace

from relay.air import attach_relay, detach_relay
from relay.repository import (
    RelayReceipt, get_relay_link, get_relay_receipt, save_relay_receipt,
)
from session.lifecycle import require_open_room
from session.store import BusinessError, control_transaction, encode, scoped_id


def _on_input(source_room):
    return encode({'source_room': source_room})


def _off_input(relay_id):
    return encode({'relay_id': relay_id})


def _finalize_receipt(service, room, request_id, result):
    with service.control() as db, control_transaction(db):
        receipt = get_relay_receipt(db, room, request_id)
        if receipt is not None and receipt.result is None:
            receipt = replace(receipt, result=result)
            save_relay_receipt(db, receipt)
    return receipt.reply()


def relay_on(service, room, source_room, request_id):
    kind = 'relay_on'
    input_value = _on_input(source_room)
    relay_id = scoped_id('relay', room, request_id)

    with service.control() as db, control_transaction(db):
        receipt = get_relay_receipt(db, room, request_id)
        if receipt is not None:
            receipt.require_input(kind, input_value)
            if receipt.result is not None:
                # 已成功的同号同参请求复领完整原回执，不受后续退出/封场影响。
                return receipt.reply()
        else:
            # 两房须已开：未知房间 404，已关房 409。
            require_open_room(db, room)
            require_open_room(db, source_room)
            if room == source_room:
                raise BusinessError('relay_self', 409)
            save_relay_receipt(db, RelayReceipt(room, request_id, kind, input_value))

    with service.air() as db:
        outcome = attach_relay(db, room, source_room, request_id, relay_id)

    if outcome.error is None:
        result = {
            'status': 'attached',
            'relay_id': relay_id,
            'source_air_id': outcome.source_air_id,
        }
    else:
        result = {'error': outcome.error}
    return _finalize_receipt(service, room, request_id, result)


def relay_off(service, room, relay_id, request_id):
    kind = 'relay_off'
    input_value = _off_input(relay_id)

    with service.control() as db, control_transaction(db):
        receipt = get_relay_receipt(db, room, request_id)
        if receipt is not None:
            receipt.require_input(kind, input_value)
            if receipt.result is not None:
                # 失答重发或重开后原号同参复领，仍回首次生效时的主房实播序。
                return receipt.reply()
        else:
            require_open_room(db, room)
            with service.air() as air:
                link = get_relay_link(air, relay_id)
            if link is None or link.observer_room != room:
                raise BusinessError('unknown_relay', 404)
            if link.state == 'detached':
                raise BusinessError('relay_state_conflict', 409)
            save_relay_receipt(db, RelayReceipt(room, request_id, kind, input_value))

    with service.air() as db:
        outcome = detach_relay(db, room, relay_id, request_id)

    if outcome.error is None:
        result = {
            'status': 'detached',
            'relay_id': relay_id,
            'source_air_id': outcome.source_air_id,
        }
    else:
        result = {'error': outcome.error}
    return _finalize_receipt(service, room, request_id, result)
