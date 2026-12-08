import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from http.client import RemoteDisconnected
from threading import Lock, Thread

from session.http import LiveRequestHandler, make_server
from tests.fixture import LiveFixture


class ReplyLosses:
    def __init__(self):
        self.lock = Lock()
        self.armed = set()

    def arm(self, operation, room, request_id):
        with self.lock:
            self.armed.add((f"/{operation}", room, request_id))

    def take(self, path, room, request_id):
        key = (path, room, request_id)
        with self.lock:
            if key not in self.armed:
                return False
            self.armed.remove(key)
            return True


class LossHandler(LiveRequestHandler):
    def _read_json(self):
        self.payload = super()._read_json()
        return self.payload

    def _send_result(self, status_code, result):
        if status_code == 200 and self.server.reply_losses.take(
            self.path, self.payload.get("room"), self.payload.get("request_id")
        ):
            self.close_connection = True
            return
        super()._send_result(status_code, result)


class RelayFixture(LiveFixture):
    def start(self):
        self.server = make_server(
            self.root / "control.sqlite3", self.root / "air.sqlite3", transport=self.controls
        )
        self.server.reply_losses = ReplyLosses()
        self.server.RequestHandlerClass = LossHandler
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02})
        self.thread.start()

    def drop_success(self, operation, room, request_id):
        self.server.reply_losses.arm(operation, room, request_id)


def post(live, operation, expected=200, **payload):
    reply = live.call(operation, **payload)
    if reply.status != expected:
        raise AssertionError((operation, expected, reply.status, reply.body))
    return reply.body


def lost(live, operation, **payload):
    try:
        live.call(operation, **payload)
    except RemoteDisconnected:
        return
    raise AssertionError(f"{operation} returned a response that should have been dropped")


def open_room(live, room):
    return post(live, "open_room", room=room, request_id=f"register-{room}",
                agenda="河岸步道", seats=[{"seat_id": "a", "name": "甲"}])


def fixture_check():
    with RelayFixture() as live:
        open_room(live, "m")
        opening = {"room": "m", "request_id": "start", "seat_id": "a"}
        live.drop_success("start_turn", "m", "start")
        lost(live, "start_turn", **opening)
        air = post(live, "air", room="m")
        assert [item["air_id"] for item in air["actions"]] == [1], air
        live.reopen()
        turn = post(live, "start_turn", **opening)
        assert turn["air_id"] == 1 and turn["turn_id"] == air["source"]["source_id"], turn
        assert post(live, "air", room="m") == air
        post(live, "end_turn", room="m", request_id="end", turn_id=turn["turn_id"])
        record = post(live, "seal_room", room="m", request_id="seal")
        assert [(s["start"], s["end"]) for s in record["segments"]] == [(1, 2)], record
        return {"replayed": turn, "record": record}


def order_case(return_first):
    with RelayFixture() as live:
        open_room(live, "m")
        open_room(live, "l")
        turn = post(live, "start_turn", room="m", request_id="start", seat_id="a")
        attached = post(live, "relay_on", room="l", source_room="m", request_id="join")
        assert attached["status"] == "attached" and attached["source_air_id"] == 1, attached
        assert post(live, "air", room="l")["source"]["source_id"] == turn["turn_id"]
        host = post(live, "interrupt", room="m", request_id="host", turn_id=turn["turn_id"])
        assert post(live, "air", room="l")["source"]["source_id"] == host["interruption_id"]
        back = {"room": "m", "request_id": "back", "interruption_id": host["interruption_id"]}
        leave = {"room": "l", "request_id": "leave", "relay_id": attached["relay_id"]}
        live.controls.pause_evidence("m")
        live.controls.drop_reply("m", "back")
        live.drop_success("relay_off", "l", "leave")
        if return_first:
            lost(live, "yield", **back)
            assert post(live, "air", room="l")["source"]["source_id"] == turn["turn_id"]
            lost(live, "relay_off", **leave)
        else:
            gate = live.controls.hold("m", "back", "yield")
            with ThreadPoolExecutor(max_workers=1) as worker:
                waiting = worker.submit(lost, live, "yield", **back)
                try:
                    gate.wait()
                    lost(live, "relay_off", **leave)
                finally:
                    gate.release.set()
                waiting.result()
        assert post(live, "air", room="l")["source"] is None
        pending = post(live, "status", 202, room="m", request_id="back")
        assert pending["status"] == "pending", pending
        assert post(live, "air", room="m")["actions"][-1]["air_id"] == 3
        sealed = post(live, "seal_room", room="l", request_id="seal")
        cut = 3 if return_first else 2
        segments = [(s["start"], s["end"], s["origin"]["source_air_id"]) for s in sealed["segments"]]
        assert segments == [(i, i + 1, i) for i in range(1, cut + 1)], sealed
        assert all((s["origin"]["source_room"], s["origin"]["relay_id"]) == ("m", attached["relay_id"])
                   for s in sealed["segments"]), sealed
        live.reopen()
        detached = post(live, "relay_off", **leave)
        assert detached == {"status": "detached", "relay_id": attached["relay_id"], "source_air_id": cut}, detached
        assert post(live, "read_record", room="l", record_id=sealed["record_id"]) == sealed
        assert post(live, "status", room="m", request_id="back")["air_id"] == 3
        post(live, "end_turn", room="m", request_id="end", turn_id=turn["turn_id"])
        main_record = post(live, "seal_room", room="m", request_id="seal")
        assert [(s["kind"], s["start"], s["end"]) for s in main_record["segments"]] == [
            ("resident", 1, 2), ("chair", 2, 3), ("resident", 3, 4)
        ], main_record
        return {"exit": detached, "listener_record": sealed, "main_record": main_record}


def silence_case():
    with RelayFixture() as live:
        open_room(live, "m")
        open_room(live, "l")
        old = post(live, "start_turn", room="l", request_id="old", seat_id="a")
        post(live, "end_turn", room="l", request_id="old-end", turn_id=old["turn_id"])
        turn = post(live, "start_turn", room="m", request_id="start", seat_id="a")
        relay = post(live, "relay_on", room="l", source_room="m", request_id="join")
        host = post(live, "interrupt", room="m", request_id="host", turn_id=turn["turn_id"])
        gate = live.controls.hold("m", "back", "restore")
        with ThreadPoolExecutor(max_workers=1) as worker:
            waiting = worker.submit(post, live, "yield", room="m", request_id="back",
                                    interruption_id=host["interruption_id"])
            try:
                gate.wait()
                assert post(live, "air", room="m")["source"] is None
                assert post(live, "air", room="l")["source"] is None
                post(live, "start_turn", 409, room="l", request_id="blocked", seat_id="a")
                post(live, "seal_room", 409, room="l", request_id="seal")
                detached = post(live, "relay_off", room="l", relay_id=relay["relay_id"], request_id="leave")
                assert detached["source_air_id"] == 3, detached
                local = post(live, "start_turn", room="l", request_id="local", seat_id="a")
                assert local["air_id"] == 6, local
            finally:
                gate.release.set()
            assert waiting.result()["air_id"] == 4
        assert post(live, "air", room="l")["source"]["source_id"] == local["turn_id"]
        post(live, "end_turn", room="l", request_id="local-end", turn_id=local["turn_id"])
        sealed = post(live, "seal_room", room="l", request_id="seal")
        actual = [(s["start"], s["end"], s["origin"].get("source_air_id")) for s in sealed["segments"]]
        assert actual == [(1, 2, None), (3, 4, 1), (4, 5, 2), (6, 7, None)], sealed
        return {"local_start": local, "record": sealed}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("fixture", "relay"))
    args = parser.parse_args()
    if args.mode == "fixture":
        payload = fixture_check()
    else:
        payload = {"exit_first": order_case(False), "return_first": order_case(True), "silence": silence_case()}
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
