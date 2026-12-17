"""메인 퀘스트 진행 (mabi/tasks/mainquest): 스토리 퀘스트 알아보기, 화면별로 누를 것 고르기, 끝 알아보기.
화면 글자는 Walk.texts 를 가짜로 바꿔 넣는다 (자리 이름 → [(글자, x, y)])."""
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from mabi.exceptions import CannotProceed, NotSeen, StepTimeout
from mabi.tasks import mainquest as mq

ROOT = Path(__file__).resolve().parent.parent
CFG = tomllib.loads((ROOT / "config.default.toml").read_text(encoding="utf-8"))
C = CFG["mainquest"]
WEEKLY = {"Source": "main", "QuestTitle": "[주간 목표] 모험가 길드의 정기 의뢰 (2)",
          "Objectives": [{"Description": "<color=orange>심층 던전</color> 클리어 1/3", "IsCompleted": False}]}


def quest(title, *goals, source="main"):
    return {"Source": source, "QuestTitle": title, "Objectives": [{"Description": g, "IsCompleted": d} for g, d in goals]}


def fake_bot(quests=None, act=None):
    bot = mock.MagicMock()
    bot.cfg = CFG
    answers = {"get_quests": quests, "get_activity": act if act is not None else {}}
    bot.state.query.side_effect = lambda cmd, timeout=30: answers.get(cmd)
    bot.is_loading.return_value = False
    bot.fast_travel.return_value = True
    bot.read_counter.return_value = 50
    bot.snapshot.return_value = Path("shot.png")
    return bot


def walk(bot, screen=None, act=None, state=mq.IDLE):
    w = mq.Walk(bot, C)
    w.act, w.state = act or {}, state
    screen = screen or {}
    w.texts = lambda key: [(mq.nospace(t), x, y) for t, x, y in screen.get(key, [])]
    return w


class TestStory(unittest.TestCase):
    def test_story_from_list_only(self):
        b = fake_bot([WEEKLY, quest("눈보라 치는 계곡", ("<color=orange>티이</color>와 대화", False), ("이동", True))])
        self.assertEqual(mq.story(b, C), (6, "눈보라 치는 계곡", "티이와 대화"))

    def test_weekly_goal_is_not_story(self):
        # 스토리가 끝나면 메인 칸에 주간 목표만 남는다 — 이것을 스토리로 읽어 던전을 돌았다 (2026-12-17)
        self.assertIs(mq.story(fake_bot([WEEKLY, quest("빛이 닿지 않는 고분 (2)", ("에반과 대화", False))]), C), False)

    def test_unknown_when_no_answer_or_empty(self):
        self.assertIsNone(mq.story(fake_bot(None), C))
        self.assertIsNone(mq.story(fake_bot([]), C))  # 못 넘기는 영상 중에는 빈 목록이 온다

    def test_other_sources_ignored(self):
        self.assertIs(mq.story(fake_bot([quest("용의 저주", ("이동", False), source="event")]), C), False)

    def test_same_title(self):
        self.assertTrue(mq.same("두개의성벽", "두 개의 성벽"))
        self.assertTrue(mq.same("가장날카로운 검", "가장 날카로운 검"))
        self.assertFalse(mq.same("[주간 목표] 모험가 길드의 정기 의뢰", "두 개의 성벽"))
        self.assertFalse(mq.same("", "용의 저주"))

    def test_state(self):
        self.assertEqual(mq.state_of({"IsDialoguePlaying": True, "IsInCombat": True}), mq.TALK)
        self.assertEqual(mq.state_of({"Scenario": {"IsSequencePlaying": True}}), mq.SCENE)
        self.assertEqual(mq.state_of({"IsAutoPlaying": True}), mq.AUTO)
        self.assertEqual(mq.state_of({}), mq.IDLE)

    def test_verify_looks_at_quest_window(self):
        weekly = [("[주간목표]모험가길드의정기의뢰(2)", 1500, 260), ("진행하기", 1756, 569)]
        unstarted = [("모래속에묻힌기억", 1439, 262), ("진행하기", 1758, 569)]
        with mock.patch.object(mq.questwin, "open_tab", return_value=(1380, 180)):
            with mock.patch.object(mq, "find_texts", return_value=weekly):
                self.assertTrue(mq.verify(fake_bot([WEEKLY]), CFG))
            # 시작 전 퀘스트는 CLI 목록에 없다 — 퀘스트 창에 카드가 있으면 끝난 것이 아니다
            with mock.patch.object(mq, "find_texts", return_value=unstarted):
                self.assertFalse(mq.verify(fake_bot([WEEKLY]), CFG))
        self.assertFalse(mq.verify(fake_bot([quest("용의 저주", ("이동", False))]), CFG))

    def test_registered_as_extra_task(self):
        from mabi import tasks
        self.assertIn("mainquest", tasks.TASKS)
        self.assertNotIn("mainquest", CFG["run"]["order"])
        self.assertEqual(tasks.timeout_min("mainquest", CFG), C["task_timeout_min"])


class TestScreens(unittest.TestCase):
    def test_clear_by_title_or_reward_line(self):
        b = fake_bot()
        self.assertTrue(walk(b, {"mq_clear_head": [("퀘스트 클리어!!!", 960, 230)]}).clear_screen())
        b.key.assert_called_with("space")
        # 채팅 풍선이 제목을 덮음 — '받았습니다' 줄 + 아래 확인 버튼
        self.assertTrue(walk(fake_bot(), {"mq_clear_head": [("샤디라에게 답례를 받았습니다.", 960, 300)],
                                          "mq_confirm": [("확인", 960, 1010)]}).clear_screen())
        self.assertFalse(walk(fake_bot(), {"mq_clear_head": [("샤디라에게 답례를 받았습니다.", 960, 300)]}).clear_screen())

    def test_loot_follows_tip(self):
        foot = [("나가기", 755, 1010), ("다시 하기", 960, 1010), ("다음 구역으로", 1165, 1010)]
        b = fake_bot()
        self.assertTrue(walk(b, {"mq_foot": foot, "mq_tip": [("거인의 후예들을 진행해 봐요.", 1165, 936)]}).loot())
        b.click.assert_called_with((1165, 1010))
        b = fake_bot()
        self.assertTrue(walk(b, {"mq_foot": foot, "mq_tip": [("아이템을 누르면 상세 정보를 볼 수 있습니다", 960, 930)]}).loot())
        b.click.assert_called_with((755, 1010))  # 풍선이 없으면 나가기
        self.assertFalse(walk(fake_bot(), {"mq_foot": [("확인", 960, 1010)]}).loot())

    def test_enter_turns_double_loot_off_first(self):
        scr = {"mq_enter_button": [("입장하기", 1480, 1010)],
               "mq_screen": [("더블 루팅", 215, 505), ("선택됨", 565, 656), ("선택됨", 580, 398)]}
        b = fake_bot()
        self.assertTrue(walk(b, scr).enter())
        b.click.assert_called_with((565, 656))
        b.key.assert_not_called()
        scr["mq_screen"][1] = ("도전", 565, 656)
        b = fake_bot()
        self.assertTrue(walk(b, scr).enter())
        b.key.assert_called_with("space")

    def test_enter_stops_without_silver_or_button(self):
        scr = {"mq_enter_button": [("입장하기", 1480, 1010)], "mq_screen": [("더블 루팅", 215, 505), ("도전", 565, 656)]}
        b = fake_bot()
        b.read_counter.return_value = 3
        with self.assertRaises(CannotProceed):
            walk(b, scr).enter()
        b.key.assert_not_called()
        scr["mq_screen"] = [("더블 루팅", 215, 505)]
        with self.assertRaises(NotSeen):
            walk(fake_bot(), scr).enter()

    def test_enter_dungeon_floor_and_free_field(self):
        b = fake_bot()
        self.assertTrue(walk(b, {"mq_enter_button": [("서리 계곡 진입", 1320, 1010)]}).enter())
        b.key.assert_called_with("space")
        b.read_counter.assert_not_called()  # 더블 루팅 칸이 없는 입장 창은 은동전을 안 본다
        self.assertFalse(walk(fake_bot(), {"mq_enter_button": [("파티 찾기", 1135, 1010)]}).enter())

    def test_popup_buttons(self):
        b = fake_bot()
        self.assertTrue(walk(b, {"mq_popup": [("이야기 넘기기", 960, 440), ("취소", 800, 630), ("넘기기", 1095, 630)]}).popup())
        b.click.assert_called_with((1095, 630))
        b = fake_bot()
        low = [("쌍둥이 나무 구역 안으로 들어갑니다.", 960, 440), ("ESC", 703, 633), ("조금 더 준비하기", 825, 633),
               ("Space", 983, 601), ("들어가기", 1095, 633)]
        self.assertTrue(walk(b, {"mq_dialog": low}).popup())
        b.click.assert_called_with((1095, 633))
        b = fake_bot()
        self.assertTrue(walk(b, {"mq_dialog": [("거인의 무덤 입구로 이동하시겠습니까?", 960, 800), ("취소", 825, 962), ("확인", 1095, 962)]}).popup())
        b.click.assert_called_with((1095, 962))
        b = fake_bot()
        self.assertTrue(walk(b, {"mq_dialog": [("이 퍼즐을 건너뛸까요?", 960, 848), ("취소", 825, 962), ("건너뛰기", 1095, 962)]}).popup())
        b.click.assert_called_with((1095, 962))
        self.assertFalse(walk(fake_bot(), {"mq_dialog": [("취소", 825, 962), ("확인", 1095, 962)]}).popup())

    def test_menu_quest_item_and_choice(self):
        row = [("Space", 660, 972), ("용의 저주에 대해", 775, 997), ("상점", 965, 997), ("아무말", 1078, 997), ("ESC", 1155, 972), ("대화 종료", 1210, 997)]
        b = fake_bot()
        self.assertTrue(walk(b, {"mq_npc_menu": row}, act={"IsWaitingForSelection": True}, state=mq.TALK).menu())
        b.click.assert_called_with((775, 997))
        # 퀘스트 항목이 없는 NPC 메뉴는 건드리지 않는다
        self.assertFalse(walk(fake_bot(), {"mq_npc_menu": row[2:]}, act={"IsWaitingForSelection": True}, state=mq.TALK).menu())
        b = fake_bot()
        pick = [("Space", 730, 972), ("루에리의 잘못이 아니다", 842, 997), ("사과를 받지 않는다", 1097, 997)]
        self.assertTrue(walk(b, {"mq_npc_menu": pick}, act={"IsWaitingForSelection": True}, state=mq.TALK).menu())
        b.key.assert_called_with("space")
        self.assertFalse(walk(fake_bot(), {"mq_npc_menu": row}).menu())  # 대화 중이 아니면 안 본다

    def test_craft_steps(self):
        b = fake_bot()
        w = walk(b, {"mq_craft_title": [("다목적 제작대", 180, 45)]})
        self.assertTrue(w.craft())
        b.click.assert_called_once()
        b = fake_bot()
        w = walk(b, {"mq_craft_title": [("음식 제작대", 165, 45)], "mq_craft_button": [("제작하러 가기", 1688, 1010)]})
        self.assertTrue(w.craft())
        b.key.assert_called_with("space")
        b = fake_bot()
        w = walk(b, {"mq_craft_done": [("제작 완료", 960, 225)]})
        self.assertTrue(w.craft())
        self.assertTrue(w.crafted)
        w.texts = lambda key: [("음식제작대", 165, 45)] if key == "mq_craft_title" else []
        self.assertTrue(w.craft())
        b.key.assert_called_with("esc")  # 제작을 마친 뒤 남은 제작대는 닫는다

    def test_same_action_repeated_stops(self):
        w = walk(fake_bot(), {"mq_skip": [("건너뛰기", 1765, 45)]})
        with self.assertRaises(StepTimeout):
            for _ in range(C["repeat"] + 2):
                w.skip()


class TestProceed(unittest.TestCase):
    def cards(self, *rows):
        return mock.patch.object(mq, "find_texts", return_value=list(rows))

    def test_clicks_story_card_only(self):
        b = fake_bot()
        w = walk(b)
        w.now = (8, "두 개의 성벽", "구름 쿠키 제작")
        with mock.patch.object(mq.questwin, "open_tab", return_value=(1380, 180)), \
                self.cards(("두개의성벽", 1400, 260), ("진행하기", 1756, 569), ("[주간 목표] 모험가 길드의 정기 의뢰", 1500, 700), ("진행하기", 1756, 900)):
            self.assertTrue(w.proceed())
        b.click.assert_called_once_with((1756, 569))
        self.assertTrue(w.want_fast)

    def test_starts_quest_not_in_cli_list(self):
        # 아직 시작하지 않은 퀘스트는 추적 칸에 없어 CLI 목록에 없다 (2026-12-17 세 캐릭터가 '없음' 으로 넘어감)
        b = fake_bot()
        w = walk(b)
        with mock.patch.object(mq.questwin, "open_tab", return_value=(1380, 180)),                 self.cards(("모래속에묻힌기억", 1439, 262), ("에반과대화", 1338, 445), ("진행하기", 1758, 569),
                           ("모험가길드의고난도심층공략", 1503, 686)):
            self.assertTrue(w.proceed())
        b.click.assert_called_once_with((1758, 569))
        self.assertEqual(w.now[:2], (1, "모래 속에 묻힌 기억"))
        self.assertTrue(w.started)

    def test_clicks_main_tab_text_again(self):
        # 탭 그림 클릭이 먹히지 않아 '전체' 탭에 머문 적이 있다 — 탭 글자를 한 번 더 누른다
        b = fake_bot()
        w = walk(b)
        with mock.patch.object(mq.questwin, "open_tab", return_value=(1380, 180)),                 self.cards(("전체", 1285, 179), ("메인", 1380, 179), ("사이드", 1485, 179)):
            w.cards()
        b.click.assert_called_once_with((1380, 179))

    def test_never_clicks_weekly_card(self):
        # 메인 탭 첫 카드가 주간 목표뿐이면 누르지 않는다
        b = fake_bot()
        w = walk(b)
        w.now = (26, "눈이 녹기 전에", "캠프파이어 회고")
        with mock.patch.object(mq.questwin, "open_tab", return_value=(1380, 180)), \
                self.cards(("[주간 목표] 모험가 길드의 정기 의뢰 (2)", 1500, 260), ("진행하기", 1756, 569)):
            self.assertFalse(w.proceed())
        b.click.assert_not_called()
        b.to_main.assert_called_once()

    def test_stuck_after_tries(self):
        w = walk(fake_bot())
        w.now, w.clicks = (4, "용의 저주", "이동"), C["stuck"]
        with self.assertRaises(StepTimeout):
            w.proceed()


class TestTick(unittest.TestCase):
    HUD = {"mq_tracker_head": [("퀘스트 +", 1870, 108)]}

    def tick(self, bot, screen, **kw):
        w = mq.Walk(bot, C)
        for k, v in kw.items():
            setattr(w, k, v)
        w.texts = lambda key: [(mq.nospace(t), x, y) for t, x, y in screen.get(key, [])]
        return w, w.tick()

    def test_done_when_no_story_card_twice(self):
        b = fake_bot([WEEKLY])
        long_ago = mq.time.monotonic() - C["end_wait"] - 1
        with mock.patch.object(mq.questwin, "open_tab", return_value=(1380, 180)),                 mock.patch.object(mq, "find_texts", return_value=[("[주간목표]모험가길드의정기의뢰(2)", 1500, 260), ("진행하기", 1756, 569)]):
            w, r = self.tick(b, self.HUD)
            self.assertIsNone(r)  # 조금 두고 본다
            b.key.assert_not_called()
            w.idle_since = long_ago
            self.assertIsNone(w.tick())  # 한 번 안 보인 것으로 끝내지 않는다
            w.idle_since = long_ago
            self.assertIn("할 메인 퀘스트 없음", w.tick())
        b.click.assert_not_called()

    def test_no_click_when_cli_silent(self):
        b = fake_bot([quest("용의 저주", ("이동", False))])
        b.state.query.side_effect = lambda cmd, timeout=30: None
        w, r = self.tick(b, self.HUD)
        self.assertIsNone(r)
        b.click.assert_not_called()

    def test_waits_while_quest_list_unknown(self):
        b = fake_bot([])  # 영상 중 빈 목록
        w, r = self.tick(b, self.HUD, now=(25, "저주받은 피", "시비엘과 대화"))
        self.assertIsNone(r)
        b.click.assert_not_called()

    def test_dialogue_next_clicks_left_side(self):
        b = fake_bot([quest("용의 저주", ("대화", False))], act={"IsDialoguePlaying": True, "IsDialogueNextAvailable": True})
        self.tick(b, {})
        b.click.assert_called_once_with(mq.gd.point("mq_dialog_next"))

    def test_dialogue_without_next_signal_is_clicked_after_wait(self):
        # 신호가 안 오는 한마디 대사 — 조금 두고 누른다
        b = fake_bot([quest("일족의 수호자", ("시비엘에게 감염체의 핵 전달", False))], act={"IsDialoguePlaying": True})
        w, _ = self.tick(b, {})
        b.click.assert_not_called()
        w.talk_since = mq.time.monotonic() - C["talk_wait"] - 1
        w.tick()
        b.click.assert_called_once_with(mq.gd.point("mq_dialog_next"))

    def test_fast_travel_after_proceed(self):
        b = fake_bot([quest("용의 저주", ("이동", False))], act={"IsAutoPlaying": True, "IsAutoTraveling": True})
        w, _ = self.tick(b, self.HUD, want_fast=True)
        b.fast_travel.assert_called_once()
        self.assertFalse(w.want_fast)

    def test_open_map_is_closed(self):
        b = fake_bot([quest("용의 저주", ("이동", False))])
        self.tick(b, {"mq_map_tabs": [("지도", 1330, 1030), ("아르바이트", 1615, 1030)]})
        b.click.assert_called_once_with(mq.gd.point("mq_map_close"))

    def test_run_returns_summary(self):
        b = fake_bot([WEEKLY])
        with mock.patch.object(mq.Walk, "tick", side_effect=[None, None, "메인 퀘스트 완료 — 3개 진행, 남은 스토리 퀘스트 없음"]):
            self.assertIn("완료", mq.run(b, CFG))
        self.assertTrue(b.verified)

    def test_run_owns_npc_talk(self):
        # NPC 대화를 끼어들기에 맡기면 퀘스트 항목 대신 '대화 종료' 를 누른다
        b = fake_bot([WEEKLY])
        owned = []
        b.npc_talk.return_value.__enter__.side_effect = lambda: owned.append(True)
        with mock.patch.object(mq.Walk, "tick", side_effect=lambda: "끝" if owned else self.fail("npc_talk 밖에서 돎")):
            mq.run(b, CFG)


if __name__ == "__main__":
    unittest.main()
