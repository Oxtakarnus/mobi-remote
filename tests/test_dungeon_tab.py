"""던전 창 탭 고르기 (dungeon.open_window) — 창이 다 뜬 뒤 탭을 다시 보고, 누른 뒤 커서를 치운다."""
import unittest
from types import SimpleNamespace
from unittest import mock

from mabi.tasks import dungeon

UI = {"dungeon_tab_normal": "dungeon_tab_normal_on", "dungeon_tab_deep": "dungeon_tab_deep_on",
      "dungeon_tab_normal_off": "dungeon_tab_normal_off"}


def fake_bot():
    bot = mock.Mock()
    bot.ui = UI
    return bot


def run(bot, arrived, tab_now, deep, texts=()):
    with mock.patch.object(dungeon, "go_to_place", return_value=SimpleNamespace(name=arrived)), \
            mock.patch.object(dungeon.situation, "dungeon_tab", return_value=tab_now), \
            mock.patch("mabi.ocr.find_texts", return_value=list(texts)):
        dungeon.open_window(bot, "페론 고분", deep=deep, timeout=60)


class TestOpenWindow(unittest.TestCase):
    def test_fade_in_mistake(self):
        """떠오르는 중엔 '던전' 탭으로 보였어도 다 뜬 뒤 심층 탭이면 누르지 않는다."""
        bot = fake_bot()
        run(bot, "dungeon_tab_normal_on", "deep", deep=True)
        bot.click.assert_not_called()
        bot.wait.assert_not_called()

    def test_click_deep_then_hover_off(self):
        bot = fake_bot()
        bot.click.side_effect = lambda *a, **k: calls.append("click")
        bot.hover_off.side_effect = lambda *a, **k: calls.append("hover_off")
        bot.wait.side_effect = lambda *a, **k: calls.append("wait")
        calls = []
        run(bot, "dungeon_tab_normal_on", "normal", deep=True, texts=[("심층 던전", 185, 122)])
        self.assertEqual(calls, ["click", "hover_off", "wait"])
        bot.click.assert_called_once_with((185, 122))
        bot.wait.assert_called_once_with("dungeon_tab_deep_on", timeout=5)

    def test_unknown_tab_uses_arrival(self):
        """다 뜬 뒤 탭을 못 알아보면 도착 때 본 것으로 — 심층 탭으로 열렸으면 '던전' 탭을 누른다."""
        bot = fake_bot()
        run(bot, "dungeon_tab_deep_on", None, deep=False)
        bot.click.assert_called_once_with("dungeon_tab_normal_off", timeout=5)
        bot.hover_off.assert_called_once()
        bot.wait.assert_called_once_with("dungeon_tab_normal_on", timeout=5)


if __name__ == "__main__":
    unittest.main()
