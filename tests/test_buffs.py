"""버프 추적·오버레이 줄 나누기 (mabi/buffs, gui_app/buff_overlay — 2026-12-24)."""
import unittest
from unittest import mock

from mabi.buffs import icons, tracker

ME, OTHER, MOB = 0xff_cb87, 0xff_cb58, 0xff_16d5


def add(t, inst, buff, dur=10.0, stack=1, caster=ME, actor=ME, key="buff.add", me=ME):
    t.feed(key, {"actor": actor, "inst": inst, "buff": buff, "dur": dur, "stack": stack, "caster": caster}, me)


class TrackerTest(unittest.TestCase):
    def test_add_refresh_expire(self):
        t = tracker.BuffTracker()
        add(t, 1, 100)
        add(t, 2, 200, dur=-9.46e10)
        add(t, 1, 100, stack=3, key="buff.refresh")
        add(t, 9, 300, actor=MOB)                       # 남의 버프는 안 본다
        s = t.snapshot()
        self.assertEqual([(b.buff, b.stack, b.dur) for b in s], [(100, 3, 10.0), (200, 1, None)])
        t.feed("buff.expire", {"actor": ME, "inst": 1}, ME)
        self.assertEqual([b.buff for b in t.snapshot()], [200])

    def test_new_map_resets(self):
        t = tracker.BuffTracker()
        add(t, 1, 100)
        add(t, 5, 100, actor=OTHER, me=OTHER)          # 맵을 옮겨 내 번호가 바뀜
        self.assertEqual([b.inst for b in t.snapshot()], [5])

    def test_stale_dropped(self):
        t = tracker.BuffTracker()
        add(t, 1, 100, dur=2.0)
        b = t.live[1]
        self.assertEqual(len(t.snapshot(b.at + 2 + tracker.STALE + 0.1)), 0)  # 끝남을 놓쳐도 사라진다

    def test_refresh_before_add_shows(self):
        t = tracker.BuffTracker()
        add(t, 7, 100, key="buff.refresh")              # 감시를 켜기 전에 붙은 버프
        self.assertEqual(len(t.snapshot()), 1)


class IconPathTest(unittest.TestCase):
    def test_candidates(self):
        c = icons.candidates("Icons/CommonIcon/Skill_Icon_Battle/Monk_Avatar.asset")
        self.assertEqual(c[0], "Assets/PatchableAssets/Icons/CommonIcon/Skill_Icon_Battle/Monk_Avatar_Textures/Monk_Avatar_128.png")
        self.assertEqual(icons.candidates("UI/Sprites/BuffIcon/Buff_Damage.png"),
                         ["Assets/PatchableAssets/UI/Sprites/BuffIcon/Buff_Damage.png"])


class RowsTest(unittest.TestCase):
    def test_split(self):
        from gui_app import buff_overlay as B
        table = mock.Mock()
        info = {1: {"name": "화신", "kind": "Buff", "skill_icon": "s/a.asset"},
                2: {"name": "작열", "kind": "Buff", "icon": "b.png"},
                3: {"name": "오염", "kind": "Debuff", "icon": "c.png"},
                4: {"name": "지휘관(비표시)", "kind": "Buff", "hidden": True},
                5: {"name": "깨달음", "kind": "Buff", "icon": "d.png"},       # 영구·중첩 없는 특수 효과 → 안 그림
                6: {"name": "침식", "kind": "Buff", "icon": "e.png"},         # 영구지만 중첩이 쌓임
                7: {"name": "화신", "kind": "Buff", "skill_icon": "s/a.asset"}}  # 같은 이름 다른 id → 하나로
        table.get.side_effect = lambda b: info.get(b, {})
        t = tracker.BuffTracker()
        add(t, 1, 1, dur=15, caster=OTHER)
        add(t, 2, 2)
        add(t, 3, 3)
        add(t, 4, 4)
        add(t, 5, 5, dur=-9.46e10)
        add(t, 6, 6, dur=-9.46e10, stack=40)
        add(t, 7, 7, dur=5, stack=2)
        add(t, 8, 2, caster=OTHER)                      # 남이 건 작열 → 남의 것 칸
        r = B.rows(t.snapshot(), table, ME, t.live[1].at, B.clean({}))
        self.assertEqual([i["name"] for i in r["mine"]], ["화신", "작열", "침식"])
        self.assertEqual(r["mine"][0]["stack"], 2)                # 내가 건 화신 (id 7)
        self.assertEqual([i["name"] for i in r["theirs"]], ["화신", "작열"])  # 파티원이 건 화신 (id 1)
        self.assertEqual([i["name"] for i in r["debuffs"]], ["오염"])
        r = B.rows(t.snapshot(), table, ME, t.live[1].at, B.clean({"debuffs": False, "theirs": False}))
        self.assertEqual((r["debuffs"], r["theirs"]), ([], []))

    def test_food_only_in_summary(self):
        """음식 버프는 아이콘으로 안 그리고 능력치만 합계 줄에 (사용자 2026-12-27)."""
        from gui_app import buff_overlay as B
        table = mock.Mock()
        food = "UI/Sprites/BuffIcon/Buff_Food.png"
        info = {1: {"name": "화신", "kind": "Buff", "skill_icon": "s/a.asset"},
                2: {"name": "스시", "kind": "Buff", "icon": food, "food": True, "stats": [["최대 체력", 300.0, ""]]},
                3: {"name": "물", "kind": "Buff", "icon": food, "food": True}}
        table.get.side_effect = lambda b: info.get(b, {})
        t = tracker.BuffTracker()
        add(t, 1, 1)
        add(t, 2, 2, dur=600.0)
        add(t, 3, 3, dur=600.0)
        now = t.live[1].at
        d = B.summarize(B.rows(t.snapshot(), table, ME, now, B.clean({"food": True})))   # 옛 설정 food 는 무시
        self.assertEqual([i["name"] for i in d["mine"]], ["화신"])
        self.assertEqual(d["summary"], [("최대 체력", [(300.0, "")])])
        self.assertNotIn("food", B.clean({"food": True}))

    def test_fit_keeps_ratio(self):
        from PySide6.QtCore import QRectF
        from gui_app import buff_overlay as B
        r = B.fit(QRectF(0, 0, 46, 46), 20, 26)
        self.assertAlmostEqual(r.height(), 46)
        self.assertAlmostEqual(r.width(), 46 * 20 / 26)
        self.assertAlmostEqual(r.center().x(), 23)

    def test_summary_merges_stat_buffs(self):
        """능력치만 오르내리는 버프는 아이콘 대신 합계 줄로. 지속 시간 있는 스킬 버프·내게 걸린 디버프는 아이콘도 그리고,
        합계는 걸린 것 전부 (사용자 2026-12-24·27)."""
        from gui_app import buff_overlay as B
        table = mock.Mock()
        info = {1: {"name": "밤의 축복", "kind": "Buff", "skill_icon": "s/a.asset", "stats": [["공격력", 15.0, "%"]]},
                2: {"name": "룬 효과", "kind": "Buff", "stats": [["공격력", 5.0, "%"], ["치명타 확률", 3.0, "%"]]},
                3: {"name": "룬 효과", "kind": "Buff", "stats": [["공격력", 500.0, ""]]},
                4: {"name": "전술가", "kind": "Buff", "stats": [["공격력", 2.5, "%"]], "stack_fx": True},
                5: {"name": "둔화", "kind": "Debuff", "stats": [["이동 속도", -30.0, "%"]]}}
        table.get.side_effect = lambda b: info.get(b, {})
        t = tracker.BuffTracker()
        for i, (bid, stack) in enumerate(((1, 1), (2, 1), (3, 1), (4, 3), (5, 1))):
            add(t, i + 1, bid, stack=stack)
        now = t.live[1].at
        d = B.summarize(B.rows(t.snapshot(), table, ME, now, B.clean({})))
        self.assertEqual([i["name"] for i in d["mine"]], ["밤의 축복"])
        self.assertEqual([i["name"] for i in d["debuffs"]], ["둔화"])
        self.assertEqual(d["summary"], [("공격력", [(27.5, "%"), (500.0, "")]), ("치명타 확률", [(3.0, "%")]),
                                        ("이동 속도", [(-30.0, "%")])])   # 같은 이름 다른 id 도 다 더하고, 중첩 효과는 × 중첩
        self.assertEqual(B.stat_text(*d["summary"][0]), "공격력 +27.5% +500")
        lines, h = B.layout(d, 46, 12)
        self.assertEqual(lines[0][0], "summary")   # 맨 아래

    def test_shown_rules(self):
        """아이콘 규칙 (사용자 2026-12-27)."""
        from gui_app import buff_overlay as B
        sk, st = {"skill_icon": "s"}, {"stats": [["공격력", 1.0, "%"]]}
        self.assertTrue(B.shown({"kind": "Debuff", **st}, None, 1, None))          # 내게 걸린 해로운 것은 늘
        self.assertTrue(B.shown({**sk, **st}, 10.0, 1, None))                       # 지속 시간 있는 스킬 버프
        self.assertFalse(B.shown({**sk, **st}, None, 1, None))                      # 영구 능력치 스킬 = 패시브
        self.assertTrue(B.shown(sk, None, 1, None))                                 # 영구 특수 스킬 상태
        self.assertTrue(B.shown(sk, None, 1, "in"))                                 # 장판
        self.assertFalse(B.shown(st, 10.0, 1, None))                                # 룬 능력치 발동 → 합계로만
        self.assertTrue(B.shown({}, 10.0, 1, None))                                 # 지속 시간 있는 특수 효과
        self.assertTrue(B.shown({}, None, 40, None))                                # 중첩이 쌓이는 효과 (침식)
        self.assertFalse(B.shown({}, None, 1, None))                                # 영구 특수 (궁극기 면역)

    def test_layout_wraps(self):
        """한 줄이 per 칸을 넘으면 위로 줄을 더 쌓는다 (사용자 2026-12-24)."""
        from gui_app import buff_overlay as B
        it = {"skill": True}
        lines, h = B.layout({"mine": [it] * 25, "debuffs": [it] * 2}, 40, 12)
        self.assertEqual([(k, len(c)) for k, _, c in lines], [("mine", 12), ("mine", 12), ("mine", 1), ("debuffs", 2)])
        self.assertAlmostEqual(h, 3 * B.line_height(40, [it]) + B.line_height(40 * B.SMALL, [it]))
        self.assertEqual(B.clean({"per": 99})["per"], 40)

    def test_field_split(self):
        """장판형은 두 칸: 장판 안(영구, 숫자 없음) + 장판 유지 시간 (신념의 요새, caps/fortress-1224 — 사용자 2026-12-24)."""
        from gui_app import buff_overlay as B
        table = mock.Mock()
        info = {10: {"name": "신념의 요새", "kind": "Buff", "skill_icon": "s/f.asset"},
                11: {"name": "신념의 요새", "kind": "Buff", "skill_icon": "s/f.asset"},
                12: {"name": "신념의 등불", "kind": "Buff", "skill_icon": "s/l.asset"}}
        table.get.side_effect = lambda b: info.get(b, {})
        t = tracker.BuffTracker()
        add(t, 1, 11, dur=-9.46e10, caster=OTHER)                     # 파티원 장판 안 — 내겐 영구만
        add(t, 50, 10, dur=12.0, caster=OTHER, actor=OTHER)           # 건 사람 본인의 12초짜리
        add(t, 51, 12, dur=2.0, caster=OTHER, actor=OTHER)            # 등불 2초 맥박은 유지 시간으로 안 씀
        add(t, 2, 12, dur=-9.46e10, caster=OTHER)
        now, ids = t.live[1].at, set()
        r = B.rows(t.snapshot(now), table, ME, now, B.clean({}), t.caster_timers(now), ids)
        got = [(i["name"], i["type"], None if i["left"] is None else round(i["left"])) for i in r["theirs"]]
        self.assertEqual(got, [("신념의 요새", "in", None), ("신념의 요새", "time", 12), ("신념의 등불", None, None)])
        self.assertEqual(ids, {10})
        add(t, 50, 10, key="buff.expire", actor=OTHER)
        self.assertEqual(t.caster_timers(now), [t.timers[(OTHER, 51)]])
        # 내가 건 장판에서 내가 나가면: 영구는 끝나고 12초짜리만 — 유지 시간 칸으로 남는다
        t = tracker.BuffTracker()
        add(t, 60, 10, dur=12.0)
        add(t, 61, 11, dur=-9.46e10)
        r = B.rows(t.snapshot(now), table, ME, t.live[60].at, B.clean({}), (), ids)
        self.assertEqual([i["type"] for i in r["mine"]], ["time", "in"])
        add(t, 61, 11, key="buff.expire")
        r = B.rows(t.snapshot(now), table, ME, t.live[60].at, B.clean({}), (), ids)
        self.assertEqual([(i["type"], round(i["left"])) for i in r["mine"]], [("time", 12)])

    def test_clean_and_seconds(self):
        from gui_app import buff_overlay as B
        self.assertEqual(B.clean({"x": 300, "size": "xl", "on": False})["x"], 100)
        self.assertEqual(B.clean({"size": "xl"})["size"], "m")
        self.assertEqual([B.seconds(v) for v in (None, 3.24, 12.9, 125)], ["", "3.2", "12", "2분"])


if __name__ == "__main__":
    unittest.main()
