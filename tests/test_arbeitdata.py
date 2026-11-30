import unittest
from types import SimpleNamespace
from unittest import mock

from mabi import arbeitdata as A
from mabi.bot import Marks
from mabi.tasks import arbeit

# 게임 QDBLPreloadData 의 모양 (2026-11-30 실물에서 줄임)
QUESTS = {"QuestPreloadData": [
    {"Id": 1, "UniqueName": "AB_Caitin_CraftFriedEgg", "QuestType": "Arbeit", "DisplayTitle": "그리운 맛의 재현",
     "Steps": [{"stepId": 2, "Objectives": [{"Description": "%item,FoodFriedEgg% 보유", "Goal": 1},
                                             {"Description": "%Npc,Caitin,에게% %item,FoodFriedEgg% 전달", "Goal": 1}]}]},
    {"Id": 2, "UniqueName": "AB_Wheat", "QuestType": "Arbeit", "DisplayTitle": "$Item,GrainWheat,이$ 부족해!",
     "Steps": [{"stepId": 1, "Objectives": [{"Description": "%Item,GrainWheat% 보유", "Goal": 10}]},
               {"stepId": 2, "Objectives": [{"Description": "%Item,GrainWheat% 보유", "Goal": 10}]}]},
    {"Id": 3, "UniqueName": "AB_Gate", "QuestType": "Arbeit", "DisplayTitle": "$moongate, Bangor_MoonGate$ 문게이트 정찰",
     "Steps": [{"stepId": 1, "Objectives": [{"Description": "$moongate, Bangor_MoonGate$ 문게이트로 이동", "Goal": 1}]}]},
    {"Id": 4, "UniqueName": "AB_Border_A", "QuestType": "Arbeit", "DisplayTitle": "국경 수비대 물자 보급",
     "Steps": [{"stepId": 1, "Objectives": [{"Description": "%item,OreSilver% 보유", "Goal": 100}]},
               {"stepId": 2, "Objectives": [{"Description": "%equipment,GreatSword_3% 보유", "Goal": 5}]}]},
    {"Id": 5, "UniqueName": "AB_Border_B", "QuestType": "Arbeit", "DisplayTitle": "국경 수비대 물자 보급",
     "Steps": [{"stepId": 1, "Objectives": [{"Description": "%item,OreSilver% 보유", "Goal": 100}]},
               {"stepId": 2, "Objectives": [{"Description": "%equipment,Staff_3% 보유", "Goal": 5}]}]},
    {"Id": 6, "UniqueName": "AB_Gloves", "QuestType": "Arbeit", "DisplayTitle": "질기고 튼튼한 장갑",
     "Steps": [{"stepId": 1, "Objectives": [{"Description": "%equipment, LightArmor_Hand_4% 제작", "Goal": 1},
                                             {"Description": "%equipment, LightArmor_Hand_4% 보유", "Goal": 1}]}]},
    {"Id": 7, "UniqueName": "SQ_Side", "QuestType": "Side", "DisplayTitle": "[긴급 의뢰] 뱅가드 브리치", "Steps": []},
]}
NAMES = {("item", "FoodFriedEgg"): "달걀프라이", ("item", "GrainWheat"): "밀", ("item", "OreSilver"): "은 광석",
         ("equipment", "GreatSword_3"): "그레이트 클리버", ("equipment", "Staff_3"): "홀리윙 스태프",
         ("equipment", "LightArmor_Hand_4"): "가죽 갑옷 장갑"}


class _Names(dict):
    def get(self, key, default=None):
        return super().get((key[0], key[1]), default)


def table() -> A.Table:
    with mock.patch.object(A.sjon, "load", return_value=QUESTS), mock.patch.object(A, "_Names", lambda _: _Names(NAMES)), \
            mock.patch.object(A, "_names", lambda sh: None):
        return A.Table(A.build(None, b""))


class RenderTest(unittest.TestCase):
    def test_josa_by_last_letter(self):
        self.assertEqual(A._josa("밀", "이"), "이")
        self.assertEqual(A._josa("달걀프라이", "이"), "가")
        self.assertEqual(A._josa("달걀프라이", "을"), "를")
        self.assertEqual(A._josa("물", "으로"), "로")   # ㄹ 받침
        self.assertEqual(A._josa("밥", "로"), "으로")

    def test_unknown_symbol_left_as_gap(self):
        text, goods = A.render("$moongate, Bangor_MoonGate$ 문게이트 정찰", {})
        self.assertEqual((text, goods), ("\0 문게이트 정찰", []))


class TableTest(unittest.TestCase):
    def setUp(self):
        self.t = table()

    def test_arbeit_only(self):
        self.assertEqual(len(self.t.jobs), 6)
        self.assertFalse(self.t.is_arbeit("[긴급 의뢰] 뱅가드 브리치"))

    def test_needs_from_title(self):
        self.assertEqual(self.t.needs("그리운 맛의 재현"), {"달걀프라이": 1})
        self.assertEqual(self.t.needs("밀이 부족해!"), {"밀": 10})   # 제목 속 물품 이름 + 조사
        self.assertEqual(self.t.phases("밀이 부족해!"), 1)          # 단계마다 되풀이된 같은 목표는 한 번

    def test_ocr_title_one_letter_off(self):
        self.assertEqual(self.t.needs("그리운 맛의 재혀"), {"달걀프라이": 1})
        self.assertFalse(self.t.is_arbeit("재현"))   # 짧은 글자가 표 제목에 든다고 같은 일로 보지 않는다

    def test_unknown_name_part_matches_any(self):
        self.assertTrue(self.t.is_arbeit("방고르 문게이트 정찰"))
        self.assertEqual(self.t.needs("방고르 문게이트 정찰"), {})

    def test_same_title_variants(self):
        """제목이 같은데 가져갈 장비가 다르면 모른다 — 보인 물품으로 고른다."""
        self.assertIsNone(self.t.needs("국경 수비대 물자 보급"))
        self.assertEqual(self.t.needs("국경 수비대 물자 보급", seen=["홀리윙 스태프"]),
                         {"은 광석": 100, "홀리윙 스태프": 5})
        self.assertEqual(self.t.kinds("질기고 튼튼한 장갑"), {"가죽 갑옷 장갑": "equipment"})
        self.assertEqual(self.t.phases("국경 수비대 물자 보급"), 2)


class TableShortTest(unittest.TestCase):
    """아르바이트 표로 모자란 물품·개수 채우기 (arbeit.table_short)."""

    def setUp(self):
        self.t = table()
        self.bot = mock.MagicMock()

    def _run(self, title, names, counts, cli_known=True, owned=None):
        with mock.patch.object(arbeit.arbeitdata, "table", return_value=self.t), \
                mock.patch.object(arbeit.cli_make, "owned", return_value=owned) as ow:
            return arbeit.table_short(self.bot, title, names, counts, cli_known), ow

    def test_one_piece_shown_short(self):
        """2026-11-30: 창에 '달걀프라이' 는 읽었는데 개수를 못 읽음 → 1개짜리라 1개 (가진 수를 안 묻는다)."""
        (names, counts), ow = self._run("그리운 맛의 재현", ["달걀프라이"], {})
        self.assertEqual((names, counts), (["달걀프라이"], {"달걀프라이": 1}))
        ow.assert_not_called()

    def test_goal_minus_owned(self):
        (names, counts), _ = self._run("밀이 부족해!", ["밀"], {}, owned={"밀": 3})
        self.assertEqual(counts, {"밀": 7})

    def test_read_count_kept(self):
        (_, counts), ow = self._run("밀이 부족해!", ["밀"], {"밀": 2})
        self.assertEqual(counts, {"밀": 2})
        ow.assert_not_called()

    def test_nothing_known_uses_table(self):
        """추적 칸도 창 글자도 비었을 때 — 모을 것이 한 번에 정해진 일만."""
        (names, counts), _ = self._run("그리운 맛의 재현", [], {}, cli_known=False, owned={})
        self.assertEqual((names, counts), (["달걀프라이"], {"달걀프라이": 1}))
        (names, counts), _ = self._run("그리운 맛의 재현", [], {}, cli_known=False, owned={"달걀프라이": 1})
        self.assertEqual((names, counts), ([], {}))   # 이미 가졌다
        (names, _), ow = self._run("그리운 맛의 재현", [], {}, cli_known=True, owned={})
        self.assertEqual(names, [])   # CLI 조건이 있으면 (다른 단계) 표로 정하지 않는다
        ow.assert_not_called()

    def test_owned_unknown_leaves_count(self):
        (names, counts), _ = self._run("밀이 부족해!", ["밀"], {}, owned=None)
        self.assertEqual((names, counts), (["밀"], {}))

    def test_gear_count_unknown_unless_one(self):
        """장비는 get_items 에 안 나와 가진 수를 모른다 → 1개짜리만."""
        (_, counts), _ = self._run("질기고 튼튼한 장갑", ["가죽 갑옷 장갑"], {})
        self.assertEqual(counts, {"가죽 갑옷 장갑": 1})
        (_, counts), ow = self._run("국경 수비대 물자 보급", ["홀리윙 스태프"], {}, owned={})
        self.assertEqual(counts, {})
        ow.assert_not_called()

    def test_no_table(self):
        with mock.patch.object(arbeit.arbeitdata, "table", return_value=None):
            self.assertEqual(arbeit.table_short(self.bot, "그리운 맛의 재현", ["달걀프라이"], {}), (["달걀프라이"], {}))


class ArbeitWithTableTest(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from mabi import craft
        root = Path(__file__).resolve().parent.parent
        craft.configure(root / "state", root / "data", None)
        self.t = table()

    def test_side_quest_filtered_before_panel(self):
        """탭을 아직 안 봤어도 표에 없는 고정 사이드 퀘스트는 아르바이트가 아니다."""
        bot = mock.Mock(spec=["state", "marks"])
        bot.marks = Marks()
        bot.state.query.return_value = [{"QuestTitle": "[긴급 의뢰] 뱅가드 브리치", "Source": "pinned_sub"},
                                        {"QuestTitle": "그리운 맛의 재현", "Source": "pinned_sub"}]
        with mock.patch.object(arbeit.arbeitdata, "table", return_value=self.t):
            self.assertEqual([j["title"] for j in arbeit.accepted(bot)], ["그리운 맛의 재현"])
            bot.marks = Marks(arb_titles={"다른 일"})   # 카드에서 못 읽은 제목도 표에 있으면 아르바이트
            self.assertEqual([j["title"] for j in arbeit.accepted(bot)], ["그리운 맛의 재현"])

    def test_popup_count_unread_makes(self):
        """2026-11-30 '그리운 맛의 재현': CLI 빈 목록 + 창 개수 못 읽음 → 예전엔 건너뜀, 이제 CLI 로 1개 만들러."""
        from mabi.monitor import detect as d
        bot = mock.MagicMock()
        bot.cfg = {"arbeit": {"alter_max_sec": 120}}
        ctx = arbeit._job_ctx(bot, "그리운 맛의 재현")
        with mock.patch.object(arbeit, "accepted", return_value=[]), \
                mock.patch.object(arbeit, "gatherable", return_value={"달걀"}), \
                mock.patch.object(arbeit, "popup_rows", return_value=[("달걀프라이", None)]), \
                mock.patch.object(arbeit.arbeitdata, "table", return_value=self.t):
            r = ctx.decide[d.ITEM_MISSING](bot, ctx, SimpleNamespace(frame=None))
        self.assertEqual(r.result, "make")
        self.assertEqual(bot.marks.arb_make, {"달걀프라이": 1})

    def test_made_missing_before_progress(self):
        """지원 직후 추적 칸 조건이 비어도 진행 전에 만들 것을 안다 (make_or_skip)."""
        job = {"title": "그리운 맛의 재현", "objectives": []}
        bot = mock.MagicMock()
        with mock.patch.object(arbeit.arbeitdata, "table", return_value=self.t), \
                mock.patch.object(arbeit.cli_make, "owned", return_value={}):
            short = arbeit.job_short(bot, job)
            self.assertEqual(short, {"달걀프라이": 1})
            self.assertEqual(arbeit.made_missing(job, {"달걀"}, short), {"달걀프라이": 1})


class LoadTest(unittest.TestCase):
    def test_unreadable_is_none(self):
        """리소스를 못 읽으면 표 없음 (예전 방식 그대로)."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(A.gf, "res_stamp", return_value=[1, 2]), \
                mock.patch.object(A.G, "write_json"):
            def bad(_):
                raise OSError("없음")
            self.assertIsNone(A.load(tmp, tmp, opener=lambda g: None, reader=bad))

    def test_not_configured(self):
        with mock.patch.object(A, "_cache_dir", None):
            self.assertIsNone(A.table())


class PreApplyTest(unittest.TestCase):
    """지원하기 전에 가르기 (arbeit.pre_apply) — 표의 목표·가진 수·채집 목록·레시피 표·CLI 만들기 가름."""

    def setUp(self):
        from pathlib import Path
        from mabi import craft
        root = Path(__file__).resolve().parent.parent
        craft.configure(root / "state", root / "data", None)
        self.t = table()
        self.bot = mock.MagicMock()

    def _run(self, title, can, owned, made=None):
        from mabi.craft import quick
        from mabi.tasks.cli_make import Made
        m = made or Made(True)
        with mock.patch.object(arbeit.arbeitdata, "table", return_value=self.t),                 mock.patch.object(arbeit, "gatherable", return_value=can),                 mock.patch.object(arbeit.cli_make, "owned", return_value=owned),                 mock.patch.object(arbeit.cli_make, "check", return_value=m) as ck:
            return arbeit.pre_apply(self.bot, title), ck, quick

    def test_gatherable_or_owned_goes(self):
        self.assertIsNone(self._run("밀이 부족해!", {"밀"}, {})[0])
        self.assertIsNone(self._run("밀이 부족해!", set(), {"밀": 10})[0])

    def test_not_obtainable_skips(self):
        """채집도 제작도 안 되는 물품이 모자라면 지원하지 않는다."""
        self.assertEqual(self._run("밀이 부족해!", set(), {"밀": 2})[0], "short")

    def test_make_check_decides(self):
        from mabi.craft import quick
        from mabi.tasks.cli_make import Made
        r, ck, _ = self._run("그리운 맛의 재현", {"달걀"}, {})
        self.assertIsNone(r)
        ck.assert_called_once_with(self.bot, {"달걀프라이": 1})
        self.assertEqual(self._run("그리운 맛의 재현", {"달걀"}, {}, Made(False, quick.LONG))[0], "make_long")
        self.assertEqual(self._run("그리운 맛의 재현", {"달걀"}, {}, Made(False, quick.SHORT))[0], "make_short")

    def test_unknown_goes(self):
        """모르면 늘 해 본다 — 표 없음·채집 목록·가진 수 모름·장비·제목이 같은 일들."""
        self.assertIsNone(self._run("밀이 부족해!", None, {})[0])
        self.assertIsNone(self._run("밀이 부족해!", set(), None)[0])
        self.assertIsNone(self._run("질기고 튼튼한 장갑", set(), {})[0])
        self.assertIsNone(self._run("국경 수비대 물자 보급", set(), {})[0])
        self.assertIsNone(self._run("방고르 문게이트 정찰", set(), {})[0])


class FindApplyTest(unittest.TestCase):
    def test_skips_marked_cards(self):
        """맨 위 카드가 건너뛸 일이면 그 아래 '지원하기' 를 누른다. 다 건너뛰면 SKIPPED_ALL."""
        bot = mock.MagicMock()
        bot.cfg = {"arbeit": {"list_pages": 1}}
        items = [("밀이 부족해!", 700, 300), ("3시간 남음", 700, 330), ("지원하기", 1100, 400),
                 ("그리운 맛의 재현", 700, 500), ("3시간 남음", 700, 530), ("지원하기", 1100, 600)]
        with mock.patch.object(arbeit, "_buttons", return_value=items),                 mock.patch.object(arbeit.gd, "text", side_effect=lambda k: "남음"),                 mock.patch.object(arbeit.gd, "words", return_value=["기다려주세요"]):
            self.assertEqual(arbeit._find_apply(bot, lambda t: t == "밀이 부족해!"), (1100, 600))
            self.assertEqual(arbeit._find_apply(bot, lambda t: True), arbeit.SKIPPED_ALL)
            self.assertEqual(arbeit._find_apply(bot, lambda t: False), (1100, 400))


class PreSkipTest(unittest.TestCase):
    def test_records_once_and_clears_when_doable(self):
        r = arbeit._Round.__new__(arbeit._Round)
        r.bot, r.skipped, r.verdicts, r.done, r.stuck, r.book = mock.MagicMock(), {}, {}, [], [], {}
        with mock.patch.object(arbeit, "pre_apply", return_value="make_long") as pa, mock.patch.object(arbeit, "_note"):
            self.assertTrue(r.pre_skip("밀이 부족해!"))
            self.assertTrue(r.pre_skip("밀이 부족해"))   # OCR 이 조금 달라도 같은 카드 — 다시 가르지 않는다
        pa.assert_called_once()
        self.assertEqual(r.skipped, {"밀이 부족해!": "가공이 오래 걸림"})
        r.verdicts = {}
        with mock.patch.object(arbeit, "pre_apply", return_value=None), mock.patch.object(arbeit, "_note"):
            self.assertFalse(r.pre_skip("밀이 부족해!"))
        self.assertEqual(r.skipped, {})   # 앞에서 건너뛴 일인데 지금은 할 수 있다


class SheetChannelTest(unittest.TestCase):
    def test_sheet_fills_unknown_maps_only(self):
        from mabi import packet_table as P
        t = P.Table({"meta": {}, "known": [], "enums": {}, "channels": {"1": {"type": "Town"}}, "events": []})
        with mock.patch.object(P, "_sheet_channels", {1: {"type": "X", "name": "시트"}, 2: {"type": "InstanceBattlefieldAssault",
                                                                                          "name": "뱅가드브리치 - 여신의 뜰"}}):
            self.assertEqual(t.channel(1), {"type": "Town"})   # 표에 있으면 표 그대로
            self.assertEqual(t.channel(2)["type"], "InstanceBattlefieldAssault")
            self.assertIsNone(t.channel(3))


class SheetFactsTest(unittest.TestCase):
    def test_not_configured(self):
        from mabi import sheetfacts
        with mock.patch.object(sheetfacts, "_cache_dir", None):
            self.assertIsNone(sheetfacts.get("member_missions"))


if __name__ == "__main__":
    unittest.main()
