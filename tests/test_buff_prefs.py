"""캐릭터별 버프 고르기 (mabi/buffs/prefs·scouter, gui_app/buff_api — 2026-12-24)."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from mabi.buffs import prefs, scouter


def item(name, kind="Buff", skill=True):
    return {"name": name, "kind": kind, "skill": skill, "icon": "i/" + name}


class PrefsTest(unittest.TestCase):
    def test_see_hide_seed_persist(self):
        with tempfile.TemporaryDirectory() as d:
            p = prefs.BuffPrefs(Path(d))
            p.see(1, {"mine": [item("화신")], "theirs": [item("지휘관")], "debuffs": [item("오염", "Debuff", False)]})
            self.assertEqual(sorted(p.seen(1)), ["오염", "지휘관", "화신"])
            self.assertEqual(p.seen(1)["지휘관"]["row"], "theirs")
            self.assertEqual(p.set_hidden(1, ["지휘관", "오염"], True), ["오염", "지휘관"])
            self.assertEqual(p.set_hidden(1, ["오염"], False), ["지휘관"])
            self.assertEqual(p.seed(1, {"화신": {"icon": "x"}, "밤의 축복": {"icon": "y", "skill": True}}), 1)  # 있는 건 그대로
            self.assertEqual(p.seen(1)["밤의 축복"]["src"], "scouter")
            self.assertEqual(p.hidden(2), frozenset())
            p.flush()
            q = prefs.BuffPrefs(Path(d))   # 다시 읽어도 같다
            self.assertEqual(q.hidden(1), frozenset({"지휘관"}))
            self.assertIn("밤의 축복", q.seen(1))

    def test_broken_file(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / prefs.FILE).write_text("{깨짐", encoding="utf-8")
            self.assertEqual(prefs.BuffPrefs(Path(d)).seen(1), {})


class ScouterTest(unittest.TestCase):
    def test_ids_by_name(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "combat_records.db"
            con = sqlite3.connect(db)
            con.execute("create table combat_records (character_name text, data text)")
            con.execute("insert into combat_records values (?, ?)", ("가", json.dumps({"buffStats": [{"sheetId": 1}, {"sheetId": 2}]})))
            con.execute("insert into combat_records values (?, ?)", ("가", json.dumps({"buffStats": [{"sheetId": 3}]})))
            con.execute("insert into combat_records values (?, ?)", ("나", "깨진 json"))
            con.commit()
            con.close()
            self.assertEqual(scouter.buff_ids_by_name(db), {"가": {1, 2, 3}})   # 깨진 줄은 건너뜀
            self.assertEqual(scouter.buff_ids_by_name(Path(d) / "없음.db"), {})


class ApiTest(unittest.TestCase):
    def test_list_hide(self):
        from gui_app.buff_api import BuffApi
        with tempfile.TemporaryDirectory() as d:
            table = {10: {"name": "밤의 축복", "kind": "Buff", "skill_icon": "s/n.asset"},
                     11: {"name": "지휘관(비표시)", "kind": "Buff", "hidden": True}}
            bov = SimpleNamespace(prefs=prefs.BuffPrefs(Path(d)), ready=lambda: True, current_slot=lambda: 1,
                                  table=SimpleNamespace(get=lambda b: table.get(b, {})), icons=None)
            bov.prefs.see(1, {"mine": [item("화신")], "debuffs": [item("오염", "Debuff", False)]})

            class A(BuffApi):
                pass
            a = A()
            a._buff_init()
            a.bov, a.paths = bov, SimpleNamespace()
            a.cfg_buff_overlay = lambda v=None: {"on": True}
            chars = [{"slot": 1, "name": "가"}, {"slot": 2, "name": "나"}]
            with mock.patch("gui_app.buff_api.prof.chars", return_value=chars), \
                    mock.patch("mabi.buffs.scouter.buff_ids_by_name", return_value={"가": {10, 11}}):
                r = a.buff_list(1)
                self.assertEqual([(i["name"], i["row"]) for i in r["items"]],
                                 [("화신", "mine"), ("오염", "debuffs"), ("밤의 축복", "scouter")])
                r = a.buff_hide(1, ["화신"], True)
                self.assertEqual([i["name"] for i in r["items"] if i["hidden"]], ["화신"])
                st = a.buff_state()
                self.assertEqual((st["current"], st["chars"][0]["hidden"], st["chars"][1]["seen"]), (1, 1, 0))


if __name__ == "__main__":
    unittest.main()
