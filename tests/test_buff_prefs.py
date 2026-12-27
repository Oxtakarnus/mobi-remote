"""뺄 버프 (mabi/buffs/prefs, gui_app/buff_api — 2026-12-24, 12-27 규칙 + 캐릭터 공용 예외 목록)."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mabi.buffs import prefs, table


def item(name, kind="Buff", buff=None):
    return {"name": name, "kind": kind, "icon": "i/" + name, "buff": buff}


class PrefsTest(unittest.TestCase):
    def test_see_hide_persist(self):
        with tempfile.TemporaryDirectory() as d:
            p = prefs.BuffPrefs(Path(d))
            p.see({"mine": [item("화신", buff=1)], "theirs": [item("지휘관")], "debuffs": [item("오염", "Debuff")]})
            self.assertEqual(sorted(p.seen()), ["오염", "지휘관", "화신"])
            self.assertEqual((p.seen()["지휘관"]["row"], p.seen()["화신"]["buff"]), ("theirs", 1))
            self.assertEqual(p.set_hidden(["지휘관", "오염"], True), ["오염", "지휘관"])
            self.assertEqual(p.set_hidden(["오염"], False), ["지휘관"])
            p.flush()
            q = prefs.BuffPrefs(Path(d))   # 다시 읽어도 같다
            self.assertEqual(q.hidden(), frozenset({"지휘관"}))
            self.assertIn("화신", q.seen())

    def test_old_slots_merge(self):
        """예전 캐릭터별 꼴은 합치고, 스카우터 기록으로 채운 것은 버린다."""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / prefs.FILE).write_text(json.dumps({"slots": {
                "1": {"hide": ["가"], "seen": {"가": {"src": "scouter"}, "나": {"src": "seen", "row": "mine", "day": "2026-12-24"}}},
                "2": {"hide": ["다"], "seen": {"나": {"src": "seen", "row": "theirs", "day": "2026-12-25"}}}}}), encoding="utf-8")
            p = prefs.BuffPrefs(Path(d))
            self.assertEqual(p.hidden(), frozenset({"가", "다"}))
            self.assertEqual({k: v["row"] for k, v in p.seen().items()}, {"나": "theirs"})   # 늦게 본 쪽

    def test_broken_file(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / prefs.FILE).write_text("{깨짐", encoding="utf-8")
            self.assertEqual(prefs.BuffPrefs(Path(d)).seen(), {})


class ApiTest(unittest.TestCase):
    def test_list_hide(self):
        from gui_app.buff_api import BuffApi
        data = {"1": {"name": "밤의 축복", "skill_icon": "s", "job": "시즌 2", "desc": "공격력 15% 증가"},
                "2": {"name": "곰_잔존", "hidden": True}}
        with tempfile.TemporaryDirectory() as d:
            bov = SimpleNamespace(prefs=prefs.BuffPrefs(Path(d)), ready=lambda: True, table=table.Table(data), icons=None)
            bov.prefs.see({"mine": [item("밤의 축복", buff=1), item("곰_잔존", buff=2)], "debuffs": [item("슬로우", "Debuff")]})

            class A(BuffApi):
                pass
            a = A()
            a._buff_init()
            a.bov = bov
            a.cfg_buff_overlay = lambda v=None: {"on": True}
            r = a.buff_list()
            self.assertEqual([(i["name"], i["row"], i["job"], i["desc"]) for i in r["items"]],
                             [("밤의 축복", "mine", "시즌 2", "공격력 15% 증가"), ("슬로우", "debuffs", "", "")])
            self.assertEqual(a.buff_hide(["슬로우"], True), {"ok": True, "hidden": ["슬로우"]})
            self.assertEqual([i["name"] for i in a.buff_list()["items"] if i["hidden"]], ["슬로우"])
            self.assertEqual(a.buff_state(), {"cfg": {"on": True}, "ok": True})


if __name__ == "__main__":
    unittest.main()
