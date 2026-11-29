"""패킷 감시 테스트 — 캡처 없이 만든 TCP 조각으로 스트림 재조립과 상태 대기를 본다."""
import socket
import struct
import threading
import time
import unittest
from unittest import mock

from mabi.bot import Bot
from mabi.session import GameSession
from mabi.packet_monitor import PacketMonitor
from mabi.packet_monitor.appearing import appearing_is_mine, appearing_name
from mabi.packet_monitor.stream import HOLE_WAIT, Stream, parse_tcp
from mabi.tasks.space import wait_dungeon

KNOWN = frozenset({0x4f6e, 0x5026, 0x272fa, 0x30d4b})


def msg(proto: int, body: bytes, flag: int = 0) -> bytes:
    return struct.pack("<IIB", proto, len(body), flag) + body


def chop(data: bytes, size: int, seq: int = 1000) -> list[tuple[int, bytes]]:
    return [(seq + i, data[i:i + size]) for i in range(0, len(data), size)]


class StreamTest(unittest.TestCase):
    def setUp(self):
        self.desync = []
        self.s = Stream(KNOWN, self.desync.append)
        self.s.feed(999, 0x02, b"")  # SYN — 처음부터 받음

    def feed_all(self, parts) -> list:
        out = []
        for seq, p in parts:
            out += self.s.feed(seq, 0x18, p)
        return out

    def test_split_across_segments(self):
        data = msg(0x4f6e, b"\x01\x02\x03\x04") + msg(0x272fa, b"\x02\x00\x00\x00")
        got = self.feed_all(chop(data, 5))
        self.assertEqual(got, [(0x4f6e, 0, b"\x01\x02\x03\x04"), (0x272fa, 0, b"\x02\x00\x00\x00")])

    def test_hello_block_skipped(self):
        # 새 연결은 'MMCG' + 길이 + 내용으로 시작한다 (실제 캡처에서 4·4·296 바이트로 나뉘어 옴)
        hello = b"MMCG" + struct.pack("<I", 296) + bytes(range(256)) + b"\x00" * 40
        data = hello + msg(0x4f6e, b"abcd")
        got = self.feed_all([(1000, data[:4]), (1004, data[4:8]), (1008, data[8:304]), (1304, data[304:])])
        self.assertEqual(got, [(0x4f6e, 0, b"abcd")])
        self.assertEqual(self.desync, [])

    def test_retransmit_and_out_of_order(self):
        data = msg(0x4f6e, b"abcd") + msg(0x5026, b"") + msg(0x272fa, b"\x03\x00\x00\x00")
        parts = chop(data, 7)
        # 순서 뒤바꿈 + 앞 조각 재전송 + 겹치는 재전송
        order = [parts[0], parts[2], parts[1], parts[0], (parts[1][0] + 3, data[10:20]), *parts[3:]]
        got = self.feed_all(order)
        self.assertEqual([p for p, _, _ in got], [0x4f6e, 0x5026, 0x272fa])
        self.assertEqual(self.desync, [])

    def test_mid_stream_sync(self):
        s = Stream(KNOWN)  # SYN 없이 중간부터
        junk = b"\x99" * 13  # 앞 메시지의 꼬리
        data = junk + msg(0x30d4b, b"") + msg(0x30d4b, b"x") + msg(0x4f6e, b"abcd")
        got = s.feed(5000, 0x18, data)
        self.assertEqual([p for p, _, _ in got], [0x30d4b, 0x30d4b, 0x4f6e])

    def test_bad_header_resyncs(self):
        good = msg(0x4f6e, b"abcd")
        self.feed_all([(1000, good + struct.pack("<IIB", 0x4f6e, 4, 7) + b"zzzz")])
        self.assertEqual(self.desync, ["header"])
        self.assertFalse(self.s.synced)

    def test_lost_segment_gives_up(self):
        for i in range(600):
            self.s.feed(2000 + i * 10, 0x18, b"x" * 10)  # 1000~2000 이 끝내 안 옴
        self.assertIn("gap", self.desync)

    def test_hole_skipped_after_wait_keeps_later_messages(self):
        """캡처에서 잃은 조각은 다시 안 온다 — HOLE_WAIT 뒤 건너뛰고, 들고 있던 뒤 조각의 메시지는 살린다."""
        lost = msg(0x4f6e, b"abcd")  # 1000~1013 을 못 받음
        later = msg(0x5026, b"") + msg(0x272fa, b"\x01\x00\x00\x00") + msg(0x30d4b, b"x")
        last = msg(0x4f6e, b"wxyz")
        self.assertEqual(self.s.feed(1000 + len(lost), 0x18, later, now=10.0), [])
        got = self.s.feed(1000 + len(lost) + len(later), 0x18, last, now=10.0 + HOLE_WAIT + 0.1)
        self.assertEqual(self.desync, ["gap"])
        self.assertEqual([p for p, _, _ in got], [0x5026, 0x272fa, 0x30d4b, 0x4f6e])
        self.assertEqual(self.s.pending, {})

    def test_hole_filled_by_retransmit_in_time(self):
        """네트워크에서 잃은 것은 서버가 다시 보낸다 — 기다리는 동안 메워지면 끊김이 아니다."""
        a, b = msg(0x4f6e, b"abcd"), msg(0x5026, b"")
        self.assertEqual(self.s.feed(1000 + len(a), 0x18, b, now=10.0), [])
        got = self.s.feed(1000, 0x18, a, now=10.0 + HOLE_WAIT - 0.2)
        self.assertEqual([p for p, _, _ in got], [0x4f6e, 0x5026])
        self.assertEqual(self.desync, [])
        self.assertIsNone(self.s.hole_at)


class ParseTest(unittest.TestCase):
    def test_ethernet_ipv4_tcp(self):
        payload = b"hello"
        tcp = struct.pack("!HHIIBBHHH", 16000, 50123, 77, 0, 5 << 4, 0x18, 1024, 0, 0)
        ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp) + len(payload), 0, 0, 64, 6, 0,
                         socket.inet_aton("3.34.1.2"), socket.inet_aton("192.168.0.5"))
        frame = b"\x00" * 12 + b"\x08\x00" + ip + tcp + payload + b"\x00" * 6  # 이더넷 패딩
        self.assertEqual(parse_tcp(frame), ("3.34.1.2", 16000, 50123, 77, 0x18, b"hello"))

    def test_not_tcp(self):
        self.assertIsNone(parse_tcp(b"\x00" * 12 + b"\x86\xdd" + b"\x00" * 60))


class WaitTest(unittest.TestCase):
    def setUp(self):
        self.m = PacketMonitor(None)
        self.m.status = "running"

    def test_wait_after_mark(self):
        self.m.apply("dungeon.state", {"state_name": "InProgress"})
        mark = self.m.mark()
        self.assertIsNone(self.m.wait("dungeon.state", 0.05, after=mark))  # 앞의 것은 안 센다
        threading.Timer(0.05, self.m.apply, ("dungeon.state", {"state_name": "Cleared"})).start()
        got = self.m.wait("dungeon.state", 2, after=mark, check=lambda v: v["state_name"] == "Cleared")
        self.assertEqual(got.vals["state_name"], "Cleared")
        self.assertEqual(self.m.state.dungeon_state, "Cleared")

    def test_channel_state(self):
        self.m.apply("channel.leaving", {})
        self.assertTrue(self.m.state.loading)
        self.m.apply("channel.entering", {"channel": 5, "channel_type": "InstanceDungeon", "channel_name": "던전"})
        self.assertFalse(self.m.state.loading)
        self.assertEqual((self.m.state.channel, self.m.state.channel_type), (5, "InstanceDungeon"))
        self.assertEqual(self.m.last("channel.leaving").key, "channel.leaving")

    def test_matching_cleared_by_raid_entry(self):
        """우연한 만남 매칭은 레이드도 같이 쓴다 — 출항선에 들어가면 끝 (2026-11-07: '잡힘' 이 남아 어비스가 입장을 기다림)."""
        self.m.apply("abyss.matching_update", {"state": 3})
        self.m.apply("channel.entering", {"channel": 7, "channel_type": "InstanceRaidLobby", "channel_name": ""})
        self.assertEqual(self.m.state.abyss_matching, 0)

    def test_matching_kept_while_searching_across_fields(self):
        self.m.apply("abyss.matching_update", {"state": 2})
        self.m.apply("channel.entering", {"channel": 2, "channel_type": "Field", "channel_name": ""})
        self.assertEqual(self.m.state.abyss_matching, 2)

    def test_dungeon_state_cleared_on_field(self):
        """던전을 나가는 패킷을 놓쳐도 마을에 들어오면 던전 밖 (2026-10-30: 지난밤 Cleared 가 남아 접속이 헛돎)."""
        self.m.apply("dungeon.state", {"state_name": "Cleared"})
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "InstanceDungeon", "channel_name": ""})
        self.assertEqual(self.m.state.dungeon_state, "Cleared")  # 던전 맵이면 그대로
        self.m.apply("channel.entering", {"channel": 2, "channel_type": "Field", "channel_name": ""})
        self.assertEqual(self.m.state.dungeon_state, "NotInDungeon")

    def test_reconcile_drops_stale_moment_states(self):
        """시작 점검: CLI 가 모르는 순간 상태(매칭·연출)는 시작 전에 오래된 것이면 지운다 (2026-11-07 레이드 매칭이 남음)."""
        from mabi.packet_monitor import cli_sync as pm
        act = {"Dungeon": {"State": "NotInDungeon"}, "Battlefield": {"IsInBattleField": False}, "IsDead": False}
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "Field", "channel_name": "마을"})
        s = self.m.state
        s.abyss_matching, s.cutscene, s.revives_used, s.revives_max = 3, True, 3, 3
        changed = self.m.reconcile(act)
        self.assertEqual((s.abyss_matching, s.revives_used, s.revives_max), (0, None, None))
        self.assertIn("매칭 3 → 0", changed)
        # 막 건 매칭(찾는 중)은 남긴다 — 매칭을 걸고 일시정지했다 이어 하기
        self.m.apply("abyss.matching_update", {"state": 2})
        self.m.reconcile(act)
        self.assertEqual(s.abyss_matching, 2)
        s.changed_at["abyss_matching"] -= pm.MATCH_KEEP + 1
        s.changed_at["cutscene"] = s.changed_at.get("cutscene", 0.0) - pm.CUTSCENE_KEEP - 1
        self.m.reconcile(act)
        self.assertEqual((s.abyss_matching, s.cutscene), (0, False))

    def test_reconcile_with_cli(self):
        """시작 점검: 지난 상태를 CLI 답으로 맞춘다."""
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "Field", "channel_name": "마을"})
        s = self.m.state
        s.dungeon_state, s.dead, s.raid_state, s.raid_result = "Cleared", True, "Cleared", 7
        act = {"Dungeon": {"State": "NotInDungeon"}, "Battlefield": {"IsInBattleField": False}, "IsDead": False}
        changed = self.m.reconcile(act)
        self.assertEqual((s.dungeon_state, s.field_state, s.dead), ("NotInDungeon", "NotInBattlefield", False))
        self.assertEqual((s.raid_state, s.raid_result), (None, 0))  # 레이드 맵이 아니다
        self.assertEqual(s.channel_type, "Field")
        self.assertIn("던전 Cleared → NotInDungeon", changed)

    def test_reconcile_map_disagrees(self):
        """패킷은 마을이라는데 CLI 는 던전 안 → 맵도 모름."""
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "Field", "channel_name": "마을"})
        self.m.reconcile({"Dungeon": {"State": "InProgress"}, "Battlefield": {"IsInBattleField": False}})
        self.assertEqual((self.m.state.channel_type, self.m.state.dungeon_state), ("", "InProgress"))

    def test_forget_on_gap(self):
        """패킷 흐름이 끊기면 놓쳤을 수 있는 상태를 모름으로 — 맵도 모름이라 map_loading 이 None (CLI·화면으로)."""
        from types import SimpleNamespace
        self.m.diag = SimpleNamespace(record=lambda *a, **k: None)
        self.m.apply("channel.entering", {"channel": 3, "channel_type": "InstanceDungeon", "channel_name": "던전"})
        self.m.apply("dungeon.state", {"state_name": "Cleared"})
        self.m._desync("gap", ("1.2.3.4", 1))
        s = self.m.state
        self.assertEqual((s.channel, s.channel_type, s.dungeon_state, s.traveling), (None, "", None, None))
        self.assertFalse(s.fresh)

    def test_fast_travel_restricted_is_usable(self):
        """빠른 이동 가능 상태 — Restricted* 는 T 가 된다 (2026-11-16 필드 보스 이동: RestrictedByBattleZone), Disabled* 는 안 된다."""
        for name, ok in (("Enabled", True), ("RestrictedByBattleZone", True), ("RestrictedByBattlefieldExit", True),
                         ("DisabledByDistance", False), ("None", False)):
            self.m.apply("fast_travel.state", {"available_name": name})
            self.assertIs(self.m.state.fast_travel_ok, ok, name)

    def test_reconcile_travel_combat(self):
        s = self.m.state
        s.traveling, s.combat, s.fast_travel_ok = True, "InCombat", True
        self.m.reconcile({"IsAutoTraveling": False, "IsInCombat": False, "Dungeon": {"State": "NotInDungeon"}})
        self.assertEqual((s.traveling, s.in_combat, s.fast_travel_ok), (False, False, None))

    def test_merge_cli_fixes_stale(self):
        """CLI 답이 오면 오래 남은 패킷 상태를 그 답으로 (가장 믿을 정보는 CLI)."""
        self.m.apply("dungeon.state", {"state_name": "Cleared"})
        self.m.state.changed_at["dungeon_state"] = time.monotonic() - 60  # 오래전에 바뀜
        self.m.merge_cli({"Dungeon": {"State": "NotInDungeon"}}, time.monotonic())
        self.assertEqual(self.m.state.dungeon_state, "NotInDungeon")

    def test_merge_cli_fixes_wrong_map(self):
        """맵 종류가 CLI 와 어긋나면 맵을 모름으로 — 맵 진입 패킷을 놓쳐 틀린 맵에 머물지 않게 (2026-11-03).
        막 들어온 맵은 CLI 가 늦으니 둔다."""
        s = self.m.state
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "Field"})
        in_dungeon = {"Dungeon": {"State": "InProgress"}}
        self.m.merge_cli(in_dungeon, time.monotonic())
        self.assertEqual(s.channel_type, "Field")  # 방금 들어옴
        s.entered_at -= 60
        self.m.merge_cli(in_dungeon, time.monotonic())
        self.assertEqual(s.channel_type, "")

    def test_merge_cli_keeps_fresh_packet(self):
        """패킷이 방금 바꾼 값은 둔다 — CLI 가 늦다 (쓰러짐은 패킷이 약 3초 빠름)."""
        asked = time.monotonic()
        self.m.apply("char.dead", {"dead": True})  # 물은 뒤 패킷이 쓰러짐을 알림
        self.m.state.dead = True
        self.m.state.changed_at["dead"] = time.monotonic()
        self.m.merge_cli({"IsDead": False}, asked)
        self.assertTrue(self.m.state.dead)

    def test_reconcile_without_cli(self):
        """CLI 가 답하지 않으면 (캐릭터 선택·로딩) 모름으로 — 지난 상태를 믿지 않는다."""
        s = self.m.state
        s.dungeon_state, s.field_state, s.dead = "Cleared", "InProgress", True
        self.m.reconcile(None)
        self.assertEqual((s.dungeon_state, s.field_state, s.dead), (None, None, None))

    def test_dialogue(self):
        # 실제 캡처 순서: 대상 지정 → 진행 … → active 0 + 대상 없음 → 닫힘
        self.m.apply("dialogue.target", {"target": 0xA2A9})
        self.assertTrue(self.m.state.in_dialogue)
        self.m.apply("dialogue.update", {"active": True, "step": 4})
        self.assertTrue(self.m.state.in_dialogue)
        self.m.apply("dialogue.update", {"active": False, "step": 5})
        self.assertFalse(self.m.state.in_dialogue)
        self.m.apply("dialogue.target", {"target": 0xA2A9})
        self.m.apply("dialogue.target", {"target": 0xFFFFFFFFFFFFFFFF})
        self.assertFalse(self.m.state.in_dialogue)

    def test_rare_event_not_pushed_out(self):
        """잦은 이벤트가 쏟아져도 드문 이벤트는 종류별 기억에 남는다 (11-05 요일 던전: 500개가 27초 만에 참)."""
        mark = self.m.mark()
        self.m.apply("revive.item_ok", {})
        for _ in range(800):
            self.m.apply("field.enter_ok", {})
        self.assertIsNotNone(self.m.find("revive.item_ok", mark))
        self.assertIsNotNone(self.m.wait(("drill.enter", "revive.item_ok"), 0.01, after=mark))
        self.assertEqual(self.m.last("field.enter_ok").seq, self.m.mark())
        self.assertIsNone(self.m.last("revive.item_ok", after=self.m.mark()))

    def test_history_only_on_change(self):
        """상태가 안 바뀐 이벤트는 사본을 쌓지 않는다 — 그래도 누르기 전부터 그 상태였으면 '이 뒤에 그랬나' 는 참."""
        self.m.apply("channel.leaving", {})
        n = len(self.m.history)
        for _ in range(50):
            self.m.apply("field.enter_ok", {})
        self.assertEqual(len(self.m.history), n)
        mark = self.m.mark()
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "Field"})
        self.assertFalse(self.m.state.loading)
        self.assertTrue(self.m.saw(lambda s: s.loading, mark))

    def test_saw_passing_state(self):
        """금방 지나간 로딩도 '누른 뒤 한 번이라도' 로는 보인다 — 지금 값만 보면 놓친다 (2026-10-28)."""
        self.m.apply("channel.leaving", {})  # 누르기 전의 로딩은 세지 않는다
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "Field"})
        mark = self.m.mark()
        self.assertFalse(self.m.saw(lambda s: s.loading, mark))
        self.m.apply("channel.leaving", {})
        self.m.apply("channel.entering", {"channel": 2, "channel_type": "Field"})
        self.assertFalse(self.m.state.loading)
        self.assertTrue(self.m.saw(lambda s: s.loading, mark))

    def test_off_returns_at_once(self):
        self.m.status = "no_npcap"
        t = time.monotonic()
        self.assertIsNone(self.m.wait("dungeon.state", 5))
        self.assertLess(time.monotonic() - t, 0.5)
        self.assertFalse(self.m.ok)


class FakeCli:
    def __init__(self, states):
        self.states = list(states)

    def available(self, refresh=False):
        return bool(self.states)

    def activity(self):
        return {"Dungeon": {"State": self.states.pop(0)}} if self.states else None


class FakeBot:
    wait_packet = Bot.wait_packet
    map_loading = GameSession.map_loading
    is_loading = GameSession.is_loading
    wait_loaded = Bot.wait_loaded
    activity = GameSession.activity
    _act_cache, cli_checked = None, 0.0

    def __init__(self, packets, cli=()):
        self.packets, self.state = packets, FakeCli(cli)

    def check_stop(self):
        pass

    def sleep(self, a, b=None):
        pass


class WaitDungeonTest(unittest.TestCase):
    def running(self) -> PacketMonitor:
        m = PacketMonitor(None)
        m.status, m.last_rx = "running", time.monotonic()
        return m

    def test_packet_first(self):
        m = self.running()
        m.apply("dungeon.state", {"state_name": "Entering"})
        threading.Timer(0.1, m.apply, ("dungeon.state", {"state_name": "InProgress"})).start()
        bot = FakeBot(m, cli=["Entering"] * 100)  # CLI 는 아직 모름 — 패킷이 먼저
        self.assertEqual(wait_dungeon(bot, lambda s: s == "InProgress", 3), "InProgress")
        self.assertEqual(len(bot.state.states), 100)

    def test_unknown_packet_state_uses_cli(self):
        bot = FakeBot(self.running(), cli=["Entering", "InProgress"])  # 감시가 던전 안에서 시작됨
        self.assertEqual(wait_dungeon(bot, lambda s: s == "InProgress", 3), "InProgress")

    def test_timeout_and_nothing(self):
        m = self.running()
        m.apply("dungeon.state", {"state_name": "InProgress"})
        self.assertEqual(wait_dungeon(FakeBot(m), lambda s: s != "InProgress", 0.2), "")
        self.assertIsNone(wait_dungeon(FakeBot(PacketMonitor(None)), lambda s: True, 1))



class MapWaitTest(unittest.TestCase):
    def setUp(self):
        self.m = PacketMonitor(None)
        self.m.status, self.m.last_rx = "running", time.monotonic()
        self.bot = FakeBot(self.m)

    def later(self, key, vals, after=0.1):
        threading.Timer(after, self.m.apply, (key, vals)).start()

    def test_unknown_until_first_map_change(self):
        self.assertIsNone(self.bot.map_loading())  # 감시를 켠 뒤 아직 맵을 옮긴 적이 없다
        self.assertIsNone(self.bot.wait_loaded(1))
        self.assertFalse(self.bot.is_loading())   # CLI 도 없으면 로딩 아님으로

    def test_wait_loaded(self):
        self.m.apply("channel.leaving", {})
        self.assertTrue(self.bot.map_loading())
        self.later("channel.entering", {"channel": 1, "channel_type": "Field"})
        t = time.monotonic()
        self.assertTrue(self.bot.wait_loaded(3))
        self.assertLess(time.monotonic() - t, 1)
        self.assertIs(self.bot.map_loading(), False)

    def test_long_loading_looks_for_network_popup(self):
        # 로딩이 길면 화면에서 '네트워크가 불안정' 창을 찾아 다시 시도 (2026-11-29 로딩 화면 위 창을 10분 동안 못 봄)
        from unittest import mock
        self.m.apply("channel.leaving", {})
        looked = []
        self.bot.network_retry = lambda: looked.append(1) or len(looked) == 2   # 두 번째에 창이 있어 누름
        self.later("channel.entering", {"channel": 1, "channel_type": "Field"}, after=0.5)
        import mabi.bot
        with mock.patch.object(mabi.bot, "LOAD_LOOK_AFTER", 0.1), mock.patch.object(mabi.bot, "LOAD_LOOK_EVERY", 0.15):
            self.assertTrue(self.bot.wait_loaded(3))
        self.assertGreaterEqual(len(looked), 2)

    def test_short_loading_does_not_look(self):
        self.m.apply("channel.leaving", {})
        self.bot.network_retry = lambda: self.fail("짧은 로딩엔 화면을 보지 않는다")
        self.later("channel.entering", {"channel": 1, "channel_type": "Field"})
        self.assertTrue(self.bot.wait_loaded(3))

    def test_find_after_mark(self):
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "Field"})
        mark = self.m.mark()
        self.assertIsNone(self.m.find("channel.entering", mark))
        self.m.apply("channel.entering", {"channel": 2, "channel_type": "InstanceAbyssDungeon"})
        self.m.apply("channel.entering", {"channel": 3, "channel_type": "Field"})
        got = self.m.find("channel.entering", mark, lambda v: v["channel_type"] == "Field")
        self.assertEqual(got.vals["channel"], 3)

    def test_long_loading_checked_with_cli(self):
        """로딩이 오래 가면 CLI 와 맞춘다 — 흐름이 끊겨 맵 진입을 놓치면 로딩 중이 남는다 (2026-11-03)."""
        from unittest import mock
        self.bot.log = mock.MagicMock()
        self.m.apply("channel.leaving", {})
        self.m.state.loading_at -= 30
        self.assertTrue(self.bot.map_loading())  # CLI 도 답하지 않는다 → 정말 로딩 중
        self.bot.state, self.bot._act_cache = FakeCli(["NotInDungeon"] * 3), None
        self.assertIsNone(self.bot.map_loading())  # CLI 가 답한다 → 게임 안, 패킷은 모르는 것으로
        self.bot.log.info.assert_called()
        # 상태도 풀린다 — 상태를 바로 읽는 곳(끊는 자리·궁극기 …)도 다음 맵 이동까지 로딩 중으로 보지 않게 (점검 2026-11-22)
        self.assertEqual((self.m.state.loading, self.m.state.channel, self.m.state.channel_type), (False, None, ""))
        self.assertIsNone(self.bot.wait_loaded(1))  # 모름 → 부르는 쪽이 CLI·화면으로 (오래 기다리지 않는다)

    def test_stale_signal_is_unknown(self):
        self.m.apply("channel.leaving", {})
        self.m.last_rx = time.monotonic() - 60  # 서버 패킷이 끊김
        self.assertIsNone(self.bot.map_loading())
        self.assertIsNone(self.bot.wait_packet(lambda s: True, 1))


def _s16(t: str) -> bytes:
    e = t.encode("utf-16le")
    return struct.pack("<I", len(e)) + e


class AppearingNameTest(unittest.TestCase):
    """등장 캐릭터 메시지 모양 (실제 캡처에서 본 배치, 이름은 지어낸 것)."""

    def body(self, name="시험이름"):
        tools = (_s16("Weapon") + struct.pack("<IIII", 1, 1, 0x1234, 0)
                 + _s16("Instrument") + struct.pack("<III", 9, 2, 7) + struct.pack("<I", 8)
                 + struct.pack("<II", 1, 0xFF112233))  # 칸 9, n=2 (7, 8), 색 1개
        return (b"\x01" * 40 + tools + struct.pack("<II", 100, 0) + b"\x5f" * 21
                + bytes.fromhex("0000803f00000000") + _s16(name) + b"\x00" * 30)

    def test_reads_name_after_tool_list(self):
        self.assertEqual(appearing_name(self.body()), "시험이름")

    def test_other_shapes_are_none(self):
        self.assertIsNone(appearing_name(b"\x00" * 200))
        self.assertIsNone(appearing_name(self.body()[:-60]))  # 잘림

    def test_mine_by_own_record_not_party_list(self):
        """파티원 등장의 파티 명단에도 내 고유 번호가 있다 — 뒤가 3(자기 기록)일 때만 나 (11-03 party4)."""
        cid = 0x174ADF70
        own = b"\x00" * 20 + struct.pack("<QII", cid, 3, 4) + "가나".encode("utf-16le")
        party = (b"\x00" * 20 + struct.pack("<QII", 0x178AF7E0, 3, 4) + "다라".encode("utf-16le")
                 + struct.pack("<QI", cid, 2))
        self.assertTrue(appearing_is_mine(own + struct.pack("<QI", cid, 2), cid))  # 내 등장에도 명단이 붙는다
        self.assertFalse(appearing_is_mine(party, cid))
        self.assertFalse(appearing_is_mine(own, None))


class SessionTest(unittest.TestCase):
    def test_charselect_and_back(self):
        m = PacketMonitor(None)
        m.status = "running"
        self.assertIsNone(m.at_charselect())  # 감시를 켠 뒤 아직 모름
        m.apply("char.appearing", {"actor": 9, "mine": True, "name": "A"})
        m.apply("channel.leaving", {})
        m.apply("session.logout_ok", {})
        self.assertTrue(m.at_charselect())
        self.assertFalse(m.state.loading)
        self.assertIsNone(m.state.my_name)
        m.apply("session.entered", {})
        self.assertFalse(m.at_charselect())
        self.assertTrue(m.state.loading)  # 맵 진입은 몇 초 뒤
        m.apply("channel.entering", {"channel": 1, "channel_type": "Field"})
        self.assertFalse(m.state.loading)

    def test_next_character_starts_without_content_state(self):
        """로그아웃·다른 캐릭터로 접속하면 앞 캐릭터의 던전·사냥터 상태를 버린다. 마을·집에 들어오면 사냥터 밖,
        사냥터 안에서 들어가는 검은 구멍은 사냥터 상태가 이어진다 (2026-11-16·11-20: CLI 가 몇 초 뒤 바로잡음)."""
        m = PacketMonitor(None)
        s = m.state
        m.apply("field.context", {"state_name": "InProgress"})
        m.apply("dungeon.state", {"state_name": "Cleared"})
        m.apply("session.logout_ok", {})
        self.assertEqual((s.field_state, s.dungeon_state), (None, None))
        m.apply("channel.entering", {"channel": 1, "channel_type": "BattleField"})
        self.assertEqual((s.field_state, s.dungeon_state), (None, "NotInDungeon"))  # 사냥터 상태는 알림·CLI 로
        m.apply("field.context", {"state_name": "InProgress"})
        m.apply("channel.entering", {"channel": 2, "channel_type": "InstanceDimension"})
        self.assertEqual(s.field_state, "InProgress")
        m.apply("channel.entering", {"channel": 3, "channel_type": "Field"})
        self.assertEqual(s.field_state, "NotInBattlefield")
        m.apply("char.personal_data", {"char_id": 5})
        m.apply("field.context", {"state_name": "InProgress"})
        m.apply("char.personal_data", {"char_id": 6})  # 다른 캐릭터
        self.assertIsNone(s.field_state)


class DeathTest(unittest.TestCase):
    def setUp(self):
        self.m = PacketMonitor(None)

    def test_my_actor_from_appearing(self):
        self.m.apply("char.personal_data", {"char_id": 77})
        self.m.apply("char.appearing", {"actor": 5, "mine": False})  # 다른 사람
        self.assertIsNone(self.m.state.me)
        self.m.apply("char.appearing", {"actor": 9, "mine": True})
        self.assertEqual(self.m.state.me, 9)

    def test_my_actor_once_per_map(self):
        """한 맵에서 내 번호는 한 번만 — 다른 캐릭터 등장에도 내 고유 번호가 들어 있을 때가 있다 (11-03 21:36)."""
        self.m.apply("channel.entering", {"channel": 1, "channel_type": "Field"})
        self.m.apply("char.appearing", {"actor": 9, "mine": True, "name": "A"})
        self.m.apply("char.appearing", {"actor": 12, "mine": True, "name": "B"})
        self.assertEqual((self.m.state.me, self.m.state.my_name), (9, "A"))
        self.m.apply("channel.entering", {"channel": 2, "channel_type": "Field"})
        self.m.apply("char.appearing", {"actor": 30, "mine": True, "name": "A"})  # 새 맵에선 새 번호
        self.assertEqual(self.m.state.me, 30)

    def test_party_death_by_my_actor(self):
        # 파티 판에서는 부활 창 신호 없이 내 액터 사망만 온다 (death1 03:10:24)
        self.m.apply("char.appearing", {"actor": 9, "mine": True})
        self.m.apply("actor.dead", {"actor": 5, "dead": True, "reason": 2})  # 몬스터
        self.assertIsNone(self.m.state.dead)
        self.m.apply("actor.dead", {"actor": 9, "dead": True, "reason": 2})
        self.assertTrue(self.m.state.dead)
        self.m.apply("revive.item_ok", {})
        self.assertFalse(self.m.state.dead)

    def test_party_death_ignores_no_revive_window(self):
        """파티 판은 쓰러짐 알림 바로 뒤 부활 가능 0 이 온다 (부활 창이 없음) — 그것으로 풀지 않는다. 예전엔 풀려 CLI 가
        5~8초 뒤 다시 잡았다 (11-19 12:45:31). 일어남 알림으로 푼다."""
        m, s = self.m, self.m.state
        m.apply("char.appearing", {"actor": 9, "mine": True})
        m.apply("actor.dead", {"actor": 9, "dead": True, "reason": 2})
        m.apply("revive.availability", {"available": False})
        self.assertTrue(s.dead)
        m.apply("actor.dead", {"actor": 9, "dead": False, "reason": 0})
        self.assertFalse(s.dead)
        m.apply("revive.availability", {"available": True})  # 혼자 판: 부활 창으로 쓰러짐 → 0 이 풀어 준다
        m.apply("revive.availability", {"available": False})
        self.assertFalse(s.dead)

    def test_solo_death_and_revive_count(self):
        self.m.apply("revive.availability", {"available": True})
        self.assertTrue(self.m.state.dead)
        self.m.apply("revive.count", {"used": 1, "max": 3})
        self.m.apply("revive.availability", {"available": False})
        self.assertFalse(self.m.state.dead)
        self.assertEqual((self.m.state.revives_used, self.m.state.revives_max), (1, 3))

    def test_durability_lowest_until_repair(self):
        # 깎임 알림은 깎인 장비의 현재/최대 비율뿐 (무기 153/175 → 0.87429) — 어느 장비인지 몰라 가장 낮은 것을 쓴다
        self.assertIsNone(self.m.state.durability)
        self.m.apply("equip.durability", {"ratio": 153 / 175})
        self.m.apply("equip.durability", {"ratio": 0.95})
        self.assertAlmostEqual(self.m.state.durability, 153 / 175)
        self.m.apply("equip.repair_ok", {})
        self.assertIsNone(self.m.state.durability)
        self.m.apply("equip.durability", {"ratio": 0.99})
        self.m.apply("char.personal_data", {"char_id": 77})  # 다른 캐릭터
        self.assertIsNone(self.m.state.durability)

    def test_dialogue_action_and_menu(self):
        # 대장간: 메뉴(SelectKeyword + 선택지) → '수리' 뒤 대사(OpenNPCRepair) → 작별 인사(EndDialogue) → 끝 (repair2)
        self.m.apply("dialogue.update", {"active": True, "step": 7, "action": "SelectKeyword"})
        self.m.apply("dialogue.prompt", {"step": 7, "type": 1, "choices": 9})
        self.m.apply("dialogue.target", {"target": 36280})
        s = self.m.state
        self.assertEqual((s.dialogue_action, s.dialogue_step, s.dialogue_menu), ("SelectKeyword", 7, True))
        self.m.apply("dialogue.prompt", {"step": 8, "type": 0, "choices": 0})
        self.m.apply("dialogue.update", {"active": True, "step": 8, "action": "OpenNPCRepair"})
        self.assertEqual((s.dialogue_action, s.dialogue_step, s.dialogue_menu), ("OpenNPCRepair", 8, False))
        self.m.apply("dialogue.update", {"active": False, "step": 8, "action": ""})
        self.assertEqual((s.dialogue_action, s.dialogue_menu, s.in_dialogue), ("", False, False))

    def test_menu_needs_choices(self):
        # 아르바이트 (arbeit1 11-05): 선택지 알림은 늘 그 덩어리 대사 진행 바로 앞에 온다. 수락 메뉴 종류 2·선택지 2 →
        # 작별 대사 → 결과 보고 메뉴 종류 1·선택지 4 → 보고 뒤 대사 종류 3·선택지 0. 마지막은 눌러서 넘기는 대사다 —
        # 종류만 보고 메뉴로 읽어 13분 멈췄다 (2026-11-22 문게이트 정찰)
        m, s = self.m, self.m.state
        for step, kind, n, menu in ((1, 2, 2, True), (2, 0, 0, False), (3, 1, 4, True), (4, 3, 0, False)):
            m.apply("dialogue.prompt", {"step": step, "type": kind, "choices": n})
            m.apply("dialogue.update", {"active": True, "step": step, "action": ""})
            self.assertEqual(s.dialogue_menu, menu, (step, kind, n))

    def test_dialogue_node(self):
        """덩어리 하나: 쪽 수(쪽 경계 + 1)·조건·선택지 글자를 한꺼번에. 선택지 알림을 못 받은 덩어리는 메뉴를 모름 —
        지난 덩어리 메뉴가 남지 않게. 끝나면 모두 처음 값으로."""
        m, s = self.m, self.m.state
        m.apply("dialogue.prompt", {"step": 3, "type": 1, "choices": 4, "labels": ("결과 보고", "상점", "아무말", "대화 종료")})
        m.apply("dialogue.update", {"active": True, "step": 3, "action": "SelectKeyword", "breaks": 1, "why": ("RevisitedDialogue",)})
        m.apply("dialogue.target", {"target": 7})
        self.assertEqual((s.dialogue_menu, s.dialogue_pages, s.dialogue_why, s.dialogue_type), (True, 2, ("RevisitedDialogue",), 1))
        self.assertEqual(s.dialogue_choices, ("결과 보고", "상점", "아무말", "대화 종료"))
        first = s.changed_at["dialogue"]
        m.apply("dialogue.update", {"active": True, "step": 4, "action": "AchieveQuestObjective", "breaks": 0, "why": ()})
        self.assertEqual((s.dialogue_menu, s.dialogue_choices, s.dialogue_pages), (None, None, 1))  # 알림을 못 받음
        self.assertGreaterEqual(s.changed_at["dialogue"], first)
        m.apply("dialogue.prompt", {"step": 4, "type": 3, "choices": 0, "labels": ()})  # 늦게 온 알림은 바로
        self.assertEqual((s.dialogue_menu, s.dialogue_choices), (False, ()))
        m.apply("dialogue.prompt", {"step": 2, "type": 1, "choices": 2, "labels": ("수락",)})  # 글자 수가 안 맞으면 모름
        m.apply("dialogue.update", {"active": True, "step": 2, "action": "", "breaks": None})
        self.assertEqual((s.dialogue_menu, s.dialogue_choices, s.dialogue_pages), (True, None, None))
        m.apply("dialogue.update", {"active": False, "step": 2})
        self.assertEqual((s.dialogue_npc, s.dialogue_menu, s.dialogue_choices, s.dialogue_pages, s.dialogue_why),
                         (None, False, None, None, ()))


class LinkLogTest(unittest.TestCase):
    """서버 연결 끊김 단서는 로그로만 남긴다 (점검 등 — 판단에 쓰기 전에 무엇이 오는지 본다, 2026-11-12)."""

    def setUp(self):
        self.m = PacketMonitor(None)
        self.m.state.in_game = True

    def test_silence_once_with_server_close(self):
        m = self.m
        m._link("10.0.0.1", 0x12)  # 새 연결 (SYN·ACK)
        m.last_rx = time.monotonic()
        m._link("10.0.0.1", 0x11)  # 서버가 닫음 (FIN·ACK)
        m.last_rx = time.monotonic() - 31
        with self.assertLogs("mabi", "INFO") as cm:
            m._watch_silence()
            m._watch_silence()  # 한 번만
        self.assertEqual(len(cm.output), 1)
        self.assertIn("31초째 안 옴", cm.output[0])
        self.assertIn("연결을 닫음 (FIN · 10.0.0.1), 그 뒤 새 연결 없음", cm.output[0])
        with self.assertLogs("mabi", "INFO") as cm:
            m._link("10.0.0.2", 0x12)  # 다시 받음
        self.assertIn("다시 옴", cm.output[0])

    def test_open_connection(self):
        m = self.m
        m._link("10.0.0.1", 0x14)  # RST
        m._link("10.0.0.2", 0x12)  # 그 뒤 다른 서버와 새 연결 (맵 이동)
        m.last_rx = time.monotonic() - 40
        with self.assertLogs("mabi", "INFO") as cm:
            m._watch_silence()
        self.assertIn("연결은 열린 채 (마지막 새 연결", cm.output[0])

    def test_quiet_when_recent_or_outside(self):
        m = self.m
        m.last_rx = time.monotonic() - 5
        with self.assertNoLogs("mabi", "INFO"):
            m._watch_silence()  # 아직 짧다
            m.state.in_game = False  # 캐릭터 선택 화면 — 서버 패킷이 원래 안 온다
            m.last_rx = time.monotonic() - 100
            m._watch_silence()
            m.state.in_game, m.last_rx = True, 0.0  # 감시를 켠 뒤 아직 받은 적 없음
            m._watch_silence()

    def test_server_notice_logged_and_recorded(self):
        from unittest import mock
        from mabi.packet_table import Event
        m = self.m
        ev = Event("system.session_kicked", 0x33467, "candidate", "")
        m.table = mock.Mock()
        m.table.event.return_value = ev
        m.table.decode.return_value = (ev, {})
        with self.assertLogs("mabi", "WARNING") as cm:
            m._handle(0x33467, 0, b"\x01\x02")
        self.assertIn("서버 알림 system.session_kicked — 본문 2바이트 01 02", cm.output[0])
        self.assertEqual(m.recent[-1].key, "system.session_kicked")  # 블랙박스에도 남는다


class KickTest(unittest.TestCase):
    """세션 강제 종료 알림 → 서버가 연결을 닫거나 조용해지면 끊긴 것 (link_watch.kicked, 2026-11-19 06:00 점검 그대로)."""

    def setUp(self):
        self.m = PacketMonitor(None)
        self.m._link("10.0.0.1", 0x12)
        self.m.last_rx = time.monotonic()

    def kick(self, code=83):
        with self.assertLogs("mabi", "WARNING"):
            self.m._server_notice("system.session_kicked", 0, code.to_bytes(4, "little") + bytes(5))

    def test_kick_then_server_closes(self):
        m = self.m
        self.assertIsNone(m.kicked())
        self.kick()
        self.assertIsNone(m.kicked())  # 연결이 살아 있고 아직 조용하지 않다
        m._link("10.0.0.1", 0x11)  # 같은 초에 서버가 닫음
        self.assertEqual(m.kicked(), 83)
        m.kick_handled()  # 게임을 껐다 — 다시 시작해도 또 끄지 않는다
        self.assertIsNone(m.kicked())

    def test_kick_then_silence(self):
        m = self.m
        self.kick(17)
        m.last_rx = time.monotonic() - 6
        self.assertEqual(m.kicked(), 17)

    def test_reconnected(self):  # 그 뒤 새 연결(다시 접속)이면 지난 알림은 안 본다
        m = self.m
        self.kick()
        m._link("10.0.0.1", 0x11)
        time.sleep(0.01)
        m._link("10.0.0.2", 0x12)
        self.assertIsNone(m.kicked())

    def test_other_notices(self):
        m = self.m
        with self.assertLogs("mabi", "WARNING"):
            m._server_notice("system.suspend_notify", 0, (100).to_bytes(4, "little"))
        m._link("10.0.0.1", 0x11)
        self.assertIsNone(m.kicked())



class FieldWaitTest(unittest.TestCase):
    """사냥터 클리어는 패킷 '채널 옮김 대기' 만 — 밖(NotInBattlefield)은 클리어가 아니다 (2026-11-01 12:53: 사냥터를 떠난 것을
    클리어로 셈). 밖·모름이면 퀘스트 목록 방식으로 본다."""

    def run_wait(self, state):
        from unittest import mock
        from mabi.tasks import dungeon
        bot = mock.MagicMock()
        bot.packets.ok, bot.packets.state.field_state = True, state
        with mock.patch.object(dungeon, "hunt_quest", return_value="사냥 퀘스트"), \
                mock.patch.object(dungeon, "watch"), mock.patch.object(dungeon, "_in_ctx"), \
                mock.patch.object(dungeon, "after_clear", return_value=False), \
                mock.patch.object(dungeon, "cleared_now") as cleared:
            try:
                return dungeon.wait_field(bot, "어딘가", 0), cleared
            except Exception as e:  # noqa: BLE001 — 시간 초과를 돌려 보기 위해
                return e, cleared

    def test_cleared_by_packet(self):
        got, cleared = self.run_wait("WaitingForChannelTransfer")
        self.assertEqual(got, "clear")
        cleared.assert_called_once()

    def test_clear_seen_while_checking_quests(self):
        """퀘스트 목록으로 보는 동안 패킷이 클리어를 알리면 3번을 다 채우지 않는다."""
        from unittest import mock
        from mabi.tasks import dungeon
        bot = mock.MagicMock()
        bot.packets.ok, bot.packets.state.field_state = True, None
        states = iter([None, "WaitingForChannelTransfer"])

        def hunt(*a):
            bot.packets.state.field_state = next(states, "WaitingForChannelTransfer")
            return "사냥 퀘스트"

        with mock.patch.object(dungeon, "hunt_quest", side_effect=hunt) as hq, mock.patch.object(dungeon, "watch"),                 mock.patch.object(dungeon, "_in_ctx"), mock.patch.object(dungeon, "after_clear", return_value=False),                 mock.patch.object(dungeon, "cleared_now") as cleared:
            self.assertEqual(dungeon.wait_field(bot, "어딘가", 600), "clear")
        cleared.assert_called_once()
        self.assertLessEqual(hq.call_count, 2)

    def test_outside_is_not_clear(self):
        from mabi.exceptions import StepTimeout
        got, cleared = self.run_wait("NotInBattlefield")
        self.assertIsInstance(got, StepTimeout)  # 퀘스트가 남아 있다 → 기다림 (여기선 시간 0 이라 바로 시간 초과)
        cleared.assert_not_called()


class ReplyPacketTest(unittest.TestCase):
    """내 요청의 답 패킷으로 확인 — 빠른 이동 예약·아이템 사용 (점검 2026-11-22)."""

    def test_party_satiety_does_not_become_me(self):
        m = PacketMonitor(None)
        m.apply("char.satiety", {"actor": 77, "satiety": 100})  # 함께하기: 남이 먹음 (아이템 사용 답 없음)
        self.assertIsNone(m.state.me)
        m.apply("item.use_ok", {})
        m.apply("char.satiety", {"actor": 9, "satiety": 103})   # 내가 먹음 — 같은 때 온다
        self.assertEqual((m.state.me, m.state.satiety), (9, 103))
        m.apply("char.satiety", {"actor": 77, "satiety": 50})
        self.assertEqual((m.state.me, m.state.satiety), (9, 103))

    def fast_bot(self, replies, ok=True):
        from types import SimpleNamespace
        from mabi.bot import Bot
        keys, got = [], iter(replies)
        pk = SimpleNamespace(ok=ok, mark=lambda: 0, wait=lambda *a, **k: next(got, None))
        b = SimpleNamespace(packets=pk, key=keys.append, fast_travel_ok=lambda: True, log=mock.Mock(),
                            cfg={"game": {"fast_travel_key": "t"}})
        b._fast_travel_taken = lambda mark: Bot._fast_travel_taken(b, mark)
        return b, keys, Bot.fast_travel

    def test_fast_travel_checks_reply(self):
        with mock.patch("mabi.keys.of", return_value="t"):
            self._fast_travel_checks_reply()

    def _fast_travel_checks_reply(self):
        b, keys, fast = self.fast_bot([object()])
        self.assertTrue(fast(b))
        self.assertEqual(keys, ["t"])
        b, keys, fast = self.fast_bot([None, object()])   # 첫 T 가 안 먹음 → 한 번 더
        self.assertTrue(fast(b))
        self.assertEqual(keys, ["t", "t"])
        b, keys, fast = self.fast_bot([None, None])
        self.assertFalse(fast(b))                           # 안 먹었다 — 부르는 쪽(wait_arrival)이 다시 누를 수 있게
        b, keys, fast = self.fast_bot([], ok=False)         # 패킷을 못 쓰면 예전처럼 누른 것으로
        self.assertTrue(fast(b))
        self.assertEqual(keys, ["t"])

    def test_reserved_state_counts_as_taken(self):
        m = PacketMonitor(None)
        m.status = "running"
        from types import SimpleNamespace
        from mabi.bot import Bot
        b = SimpleNamespace(packets=m)
        mark = m.mark()
        m.apply("fast_travel.state", {"available_name": "None", "state_name": "ReservedToWarp"})
        self.assertTrue(Bot._fast_travel_taken(b, mark))
        mark = m.mark()
        m.apply("fast_travel.state", {"available_name": "Enabled", "state_name": "None"})
        with mock.patch("mabi.bot.FAST_TRAVEL_REPLY", 0.05):
            self.assertFalse(Bot._fast_travel_taken(b, mark))


if __name__ == "__main__":
    unittest.main()
