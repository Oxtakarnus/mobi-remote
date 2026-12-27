"""캐릭터별 버프 고르기 (mabi/buffs/prefs, 표 catalog, gui_app/buff_api — 2026-12-24, 12-27 표 기준 목록)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from mabi.buffs import prefs, table


def item(name, kind="Buff", skill=True):
    return {"name": name, "kind": kind, "skill": skill, "icon": "i/" + name}


SK = table.SKILL_ICON
DATA = {
    "1": {"name": "밤의 축복", "kind": "Buff", "skill_icon": SK + "S2_Common_Awakening.asset", "job": "시즌 2",
          "desc": "공격력 15% 증가", "stats": [["공격력", 15.0, "%"]]},
    "2": {"name": "지휘관", "kind": "Buff", "skill_icon": SK + "Knight_Commander.asset", "job": "기사", "party": True,
          "desc": "대미지 10% 증가"},
    "3": {"name": "서먼 링커", "kind": "Buff", "skill_icon": SK + "Priest_Linker.asset", "job": "사제", "party": True,
          "desc": "대미지 25% 증가"},
    "4": {"name": "서먼 링커", "kind": "Debuff", "skill_icon": SK + "Priest_Linker.asset", "job": "사제", "party": True,
          "desc": "받는 대미지 10% 증가, 디버프를 부여한 사제에게 받는 대미지 20% 추가 증가"},
    "5": {"name": "중독", "kind": "Debuff", "skill_icon": SK + "ExpertThief_Poison.asset", "job": "도적"},
    "6": {"name": "몬스터 강타", "kind": "Buff", "skill_icon": SK + "Ect_x.asset"},   # 직업 없음 → 목록에 없다
    "7": {"name": "붉은 달", "kind": "Buff", "stats": [["공격력", 500.0, ""]]},          # 순수 능력치
    "8": {"name": "침식", "kind": "Buff", "icon": "UI/Sprites/BuffIcon/Buff_Damage.png"},  # 특수 (본 것만)
    "9": {"name": "표시안됨", "kind": "Buff", "hidden": True, "skill_icon": SK + "Monk_x.asset", "job": "수도사"},
}


class PrefsTest(unittest.TestCase):
    def test_see_hide_persist(self):
        with tempfile.TemporaryDirectory() as d:
            p = prefs.BuffPrefs(Path(d))
            p.see(1, {"mine": [item("화신")], "theirs": [item("지휘관")], "debuffs": [item("오염", "Debuff", False)]})
            self.assertEqual(sorted(p.seen(1)), ["오염", "지휘관", "화신"])
            self.assertEqual(p.seen(1)["지휘관"]["row"], "theirs")
            self.assertEqual(p.set_hidden(1, ["지휘관", "오염"], True), ["오염", "지휘관"])
            self.assertEqual(p.set_hidden(1, ["오염"], False), ["지휘관"])
            self.assertEqual(p.hidden(2), frozenset())
            p.flush()
            q = prefs.BuffPrefs(Path(d))   # 다시 읽어도 같다
            self.assertEqual(q.hidden(1), frozenset({"지휘관"}))
            self.assertIn("화신", q.seen(1))

    def test_drops_old_scouter_seed(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / prefs.FILE).write_text(json.dumps({"slots": {"1": {"hide": ["가"], "seen": {
                "가": {"src": "scouter"}, "나": {"src": "seen", "row": "mine"}}}}}), encoding="utf-8")
            p = prefs.BuffPrefs(Path(d))
            self.assertEqual(list(p.seen(1)), ["나"])
            self.assertEqual(p.hidden(1), frozenset({"가"}))   # 숨김은 그대로

    def test_broken_file(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / prefs.FILE).write_text("{깨짐", encoding="utf-8")
            self.assertEqual(prefs.BuffPrefs(Path(d)).seen(1), {})


class CatalogTest(unittest.TestCase):
    def test_rows(self):
        c = table.catalog(DATA)
        self.assertEqual({n: v["row"] for n, v in c.items()},
                         {"밤의 축복": "mine", "지휘관": "theirs", "서먼 링커": "theirs", "중독": "debuffs"})
        self.assertEqual(c["서먼 링커"]["desc"], "대미지 25% 증가")   # 버프 줄이면 버프 쪽 설명


class ApiTest(unittest.TestCase):
    def test_list_hide(self):
        from gui_app.buff_api import BuffApi
        with tempfile.TemporaryDirectory() as d:
            bov = SimpleNamespace(prefs=prefs.BuffPrefs(Path(d)), ready=lambda: True, current_slot=lambda: 1,
                                  table=table.Table(DATA), icons=None)
            bov.prefs.see(1, {"mine": [item("침식", skill=False), item("붉은 달", skill=False)],
                              "debuffs": [item("오염", "Debuff", False)]})   # 오염은 표에 없음 → 빠짐

            class A(BuffApi):
                pass
            a = A()
            a._buff_init()
            a.bov, a.paths = bov, SimpleNamespace()
            a.cfg_buff_overlay = lambda v=None: {"on": True}
            chars = [{"slot": 1, "name": "가"}, {"slot": 2, "name": "나"}]
            with mock.patch("gui_app.buff_api.prof.chars", return_value=chars):
                r = a.buff_list(1)
                self.assertEqual([(i["name"], i["row"], i["job"]) for i in r["items"]],
                                 [("밤의 축복", "mine", "시즌 2"), ("침식", "mine", "기타"), ("지휘관", "theirs", "기사"),
                                  ("서먼 링커", "theirs", "사제"), ("중독", "debuffs", "도적")])   # 묶음 → 직업 → 이름
                self.assertEqual(a.buff_hide(1, ["지휘관"], True), {"ok": True, "hidden": ["지휘관"]})
                self.assertEqual([i["name"] for i in a.buff_list(1)["items"] if i["hidden"]], ["지휘관"])
                self.assertEqual([i["name"] for i in a.buff_list(2)["items"]],   # 다른 캐릭터는 본 것만 다르다
                                 ["밤의 축복", "지휘관", "서먼 링커", "중독"])
                st = a.buff_state()
                self.assertEqual((st["current"], st["chars"][0]["hidden"], st["chars"][1]["hidden"]), (1, 1, 0))


if __name__ == "__main__":
    unittest.main()
