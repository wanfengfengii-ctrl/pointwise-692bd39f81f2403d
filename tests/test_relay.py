"""旁听转播 /relay_on、/relay_off 的契约回归。

环回演练的三个原语场景直接复用仓库根的 relay_fixture（与 RELAY.md
的请求演练一致），其余用例覆盖两房已开、一次性接入、排他、同号同参
复领、改参 409、未知号 404、静音禁开麦、待核主单仍可封册等口径。
"""

import unittest

import relay_fixture
from tests.fixture import ApiCase


class RelayContractTests(ApiCase):
    def _two_rooms(self):
        self.register('m', request_id='open-m')
        self.register('l', request_id='open-l')

    def test_relay_attach_follow_detach_and_record(self):
        self._two_rooms()
        turn = self.open_turn('m', request_id='start')
        attached = self.post('relay_on', room='l', source_room='m', request_id='join')
        self.assertEqual(attached, {
            'status': 'attached', 'relay_id': 'relay:1:l:join', 'source_air_id': 1,
        })
        self.assertEqual(self.air('l')['source'], {'kind': 'resident', 'source_id': turn['turn_id']})

        host = self.post('interrupt', room='m', request_id='host', turn_id=turn['turn_id'])
        self.assertEqual(self.air('l')['source'], {'kind': 'chair', 'source_id': host['interruption_id']})

        detached = self.post('relay_off', room='l', relay_id=attached['relay_id'], request_id='leave')
        self.assertEqual(detached, {
            'status': 'detached', 'relay_id': attached['relay_id'], 'source_air_id': 2,
        })
        self.assertIsNone(self.air('l')['source'])

        # 退出后主房再返麦，旁听房不再跟随（退出立即停听）。
        returned = self.yield_mic(host['interruption_id'], room='m', request_id='back')
        self.assertEqual(returned['air_id'], 3)
        self.assertIsNone(self.air('l')['source'])
        self.assertEqual([row['air_id'] for row in self.air('l')['actions']], [1, 2, 3])

        sealed = self.post('seal_room', room='l', request_id='seal')
        self.assertEqual(
            [(s['kind'], s['start'], s['end'], s['origin']['source_air_id']) for s in sealed['segments']],
            [('resident', 1, 2, 1), ('chair', 2, 3, 2)],
        )
        for segment in sealed['segments']:
            self.assertEqual(segment['origin']['source_room'], 'm')
            self.assertEqual(segment['origin']['relay_id'], attached['relay_id'])
            self.assertIn('air_id', segment['origin'])
        self.assertEqual(self.post('read_record', room='l', record_id=sealed['record_id']), sealed)

    def test_relay_attach_to_silent_main_reports_zero(self):
        self._two_rooms()
        attached = self.post('relay_on', room='l', source_room='m', request_id='join')
        self.assertEqual(attached['source_air_id'], 0)
        self.assertIsNone(self.air('l')['source'])
        self.assertEqual(self.air('l')['actions'], [])

        turn = self.open_turn('m', request_id='start')
        self.assertEqual(self.air('l')['source']['source_id'], turn['turn_id'])
        detached = self.post('relay_off', room='l', relay_id=attached['relay_id'], request_id='leave')
        self.assertEqual(detached['source_air_id'], 1)
        sealed = self.post('seal_room', room='l', request_id='seal')
        self.assertEqual(
            [(s['start'], s['end'], s['origin']['source_air_id']) for s in sealed['segments']],
            [(1, 2, 1)],
        )

    def test_relay_room_and_relay_id_errors(self):
        self.register('l', request_id='open-l')
        self.assertEqual(
            self.post('relay_on', 404, room='l', source_room='m', request_id='join'),
            {'error': 'unknown_room'},
        )
        self.register('m', request_id='open-m')
        self.assertEqual(
            self.post('relay_on', 404, room='missing', source_room='m', request_id='join'),
            {'error': 'unknown_room'},
        )
        self.assertEqual(
            self.post('relay_on', 409, room='l', source_room='l', request_id='self'),
            {'error': 'relay_self'},
        )

        # 主房封场（关闭）后不能再接入。
        self.post('seal_room', room='m', request_id='seal-m')
        self.assertEqual(
            self.post('relay_on', 409, room='l', source_room='m', request_id='join'),
            {'error': 'room_closed'},
        )

        self.register('m2', request_id='open-m2')
        attached = self.post('relay_on', room='l', source_room='m2', request_id='join')
        self.assertEqual(
            self.post('relay_off', 404, room='l', relay_id='relay:1:l:nope', request_id='leave'),
            {'error': 'unknown_relay'},
        )
        self.register('l2', request_id='open-l2')
        self.assertEqual(
            self.post('relay_off', 404, room='l2', relay_id=attached['relay_id'], request_id='leave2'),
            {'error': 'unknown_relay'},
        )

    def test_relay_receipt_replay_conflict_and_state(self):
        self._two_rooms()
        self.register('m2', request_id='open-m2')
        attached = self.post('relay_on', room='l', source_room='m', request_id='join')
        # 原号同参复领完整原回执。
        self.assertEqual(
            self.post('relay_on', room='l', source_room='m', request_id='join'), attached,
        )
        # 同号异参（改主房）返回 409 request_conflict。
        self.assertEqual(
            self.post('relay_on', 409, room='l', source_room='m2', request_id='join'),
            {'error': 'request_conflict'},
        )
        # 接退共用按旁听房划分的请求号：同号改操作为异参。
        self.assertEqual(
            self.post('relay_off', 409, room='l', relay_id=attached['relay_id'], request_id='join'),
            {'error': 'request_conflict'},
        )

        detached = self.post('relay_off', room='l', relay_id=attached['relay_id'], request_id='leave')
        self.assertEqual(detached, {
            'status': 'detached', 'relay_id': attached['relay_id'], 'source_air_id': 0,
        })
        # 原退出号同参复领原回执（source_air_id 仍为首次生效时的 0）。
        self.assertEqual(
            self.post('relay_off', room='l', relay_id=attached['relay_id'], request_id='leave'),
            detached,
        )
        # 新号退已退出的转播：接退状态冲突。
        self.assertEqual(
            self.post('relay_off', 409, room='l', relay_id=attached['relay_id'], request_id='leave2'),
            {'error': 'relay_state_conflict'},
        )
        # 每个旁听房至多接入成功一次。
        self.assertEqual(
            self.post('relay_on', 409, room='l', source_room='m', request_id='join2'),
            {'error': 'relay_observer_once'},
        )

    def test_relay_exclusivity_between_two_rooms(self):
        self.register('m', request_id='open-m')
        self.register('l', request_id='open-l')
        self.register('l2', request_id='open-l2')
        self.register('m2', request_id='open-m2')
        attached = self.post('relay_on', room='l', source_room='m', request_id='join')
        relay_id = attached['relay_id']

        # 主房 m 已作为主房参与转播：其他旁听房不能再接 m。
        self.assertEqual(
            self.post('relay_on', 409, room='l2', source_room='m', request_id='join2'),
            {'error': 'relay_participation'},
        )
        # m 自身不能同时做别的房的旁听房。
        self.assertEqual(
            self.post('relay_on', 409, room='m', source_room='m2', request_id='join3'),
            {'error': 'relay_participation'},
        )
        # l 已作为旁听房参与，也不能成为其他转播的主房。
        self.assertEqual(
            self.post('relay_on', 409, room='m2', source_room='l', request_id='join4'),
            {'error': 'relay_participation'},
        )

        self.post('relay_off', room='l', relay_id=relay_id, request_id='leave')
        # 退出后关系解除：m 可接待新的旁听房 l2。
        second = self.post('relay_on', room='l2', source_room='m', request_id='join6')
        self.assertEqual(second['status'], 'attached')
        self.assertEqual(second['relay_id'], 'relay:2:l2:join6')

    def test_relay_blocks_local_mic_and_seal_even_when_silent(self):
        self._two_rooms()
        old = self.open_turn('l', request_id='old')
        self.end(old['turn_id'], room='l', request_id='old-end')

        turn = self.open_turn('m', request_id='start')
        attached = self.post('relay_on', room='l', source_room='m', request_id='join')
        host = self.post('interrupt', room='m', request_id='host', turn_id=turn['turn_id'])
        self.yield_mic(host['interruption_id'], room='m', request_id='back')
        self.end(turn['turn_id'], room='m', request_id='end')
        # 主房已结束回到静音，跟随镜像也把旁听房带到静音，但关系仍在。
        self.assertIsNone(self.air('l')['source'])

        self.assertEqual(
            self.post('start_turn', 409, room='l', request_id='blocked', seat_id='a'),
            {'error': 'relay_active'},
        )
        self.assertEqual(
            self.post('seal_room', 409, room='l', request_id='seal'),
            {'error': 'relay_active'},
        )

        detached = self.post('relay_off', room='l', relay_id=attached['relay_id'], request_id='leave')
        self.assertEqual(detached['source_air_id'], 4)

        local = self.open_turn('l', request_id='local')
        self.assertEqual(local['air_id'], 7)
        self.end(local['turn_id'], room='l', request_id='local-end')

        saved = self.post('seal_room', room='l', request_id='seal')
        actual = [
            (s['start'], s['end'], s['origin'].get('source_air_id'), s['kind'])
            for s in saved['segments']
        ]
        self.assertEqual(actual, [
            (1, 2, None, 'resident'),
            (3, 4, 1, 'resident'),
            (4, 5, 2, 'chair'),
            (5, 6, 3, 'resident'),
            (7, 8, None, 'resident'),
        ])
        relay_origins = saved['segments'][1:4]
        self.assertEqual([o['origin']['air_id'] if 'air_id' in o['origin'] else None
                          for o in relay_origins], [3, 4, 5])
        for segment in relay_origins:
            self.assertEqual(segment['origin']['source_room'], 'm')
            self.assertEqual(segment['origin']['relay_id'], attached['relay_id'])


class RelayDrillOracleTests(unittest.TestCase):
    """relay_fixture.py 中 RELAY.md 演练的环回实现，纳入统一回归。"""

    def test_fixture_reply_loss_check(self):
        payload = relay_fixture.fixture_check()
        self.assertEqual(payload['record']['room'], 'm')
        self.assertEqual(payload['replayed']['air_id'], 1)

    def test_exit_first_drill(self):
        payload = relay_fixture.order_case(False)
        self.assertEqual(payload['exit'], {
            'status': 'detached',
            'relay_id': payload['listener_record']['segments'][0]['origin']['relay_id'],
            'source_air_id': 2,
        })
        segments = [(s['start'], s['end'], s['origin']['source_air_id'])
                    for s in payload['listener_record']['segments']]
        self.assertEqual(segments, [(1, 2, 1), (2, 3, 2)])

    def test_return_first_drill(self):
        payload = relay_fixture.order_case(True)
        self.assertEqual(payload['exit']['source_air_id'], 3)
        segments = [(s['start'], s['end'], s['origin']['source_air_id'])
                    for s in payload['listener_record']['segments']]
        self.assertEqual(segments, [(1, 2, 1), (2, 3, 2), (3, 4, 3)])
        self.assertEqual(
            [(s['kind'], s['start'], s['end']) for s in payload['main_record']['segments']],
            [('resident', 1, 2), ('chair', 2, 3), ('resident', 3, 4)],
        )

    def test_silence_drill(self):
        payload = relay_fixture.silence_case()
        self.assertEqual(payload['local_start']['air_id'], 6)
        actual = [(s['start'], s['end'], s['origin'].get('source_air_id'))
                  for s in payload['record']['segments']]
        self.assertEqual(actual, [(1, 2, None), (3, 4, 1), (4, 5, 2), (6, 7, None)])


if __name__ == '__main__':
    unittest.main()
