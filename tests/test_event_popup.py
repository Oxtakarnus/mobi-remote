"""이벤트 안내 창 ('오늘 그만 보기' — 사용자 11-30): 알아보기(점검자)·닫기(Bot.close_event_popup)·메뉴 위에 뜬 창."""
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from mabi.bot import Bot

TODAY, X = "popup_today_hide", "popup_close"


def popup_bot(stays: int, x_found=True):
    """'오늘 그만 보기' 가 누른 뒤에도 stays 번 더 보이는 봇."""
    b = mock.MagicMock()
    b.cfg = {"login": {"event_today_hide": TODAY, "event_close_x": X}}
    b.vision.has.return_value = True
    seen = iter([NS(name=TODAY)] + [NS(name=TODAY)] * stays + [None] * 5)

    def find(frame, name):
        if name == X:
            return NS(name=X) if x_found else None
        return next(seen)
    b.vision.find.side_effect = find
    return b


class CloseTest(unittest.TestCase):
    def test_today_hide_closes(self):
        b = popup_bot(0)
        self.assertIn("오늘 그만 보기", Bot.close_event_popup(b))
        self.assertEqual(b.click.call_args_list[0].args[0].name, TODAY)
        self.assertEqual(b.click.call_count, 1)

    def test_x_when_it_stays(self):
        b = popup_bot(1)
        self.assertIn("→ X", Bot.close_event_popup(b))
        self.assertEqual(b.click.call_args.args[0].name, X)

    def test_esc_without_x(self):
        b = popup_bot(1, x_found=False)
        self.assertIn("→ ESC", Bot.close_event_popup(b))
        b.key.assert_called_once_with("esc")

    def test_still_there(self):
        b = popup_bot(5)
        self.assertEqual(Bot.close_event_popup(b), "")
        b.log.warning.assert_called_once()

    def test_no_popup(self):
        b = popup_bot(0)
        b.vision.find.side_effect = None
        b.vision.find.return_value = None
        self.assertEqual(Bot.close_event_popup(b), "")
        b.click.assert_not_called()

    def test_no_template(self):
        b = popup_bot(0)
        b.vision.has.return_value = False
        self.assertEqual(Bot.close_event_popup(b), "")
        b.vision.find.assert_not_called()


class HandlerTest(unittest.TestCase):
    def test_today_hide_goes_to_bot(self):
        from mabi.monitor import handlers
        b = mock.MagicMock()
        b.cfg = {"login": {"event_today_hide": TODAY}}
        b.close_event_popup.return_value = "이벤트 안내 창 닫음 (오늘 그만 보기)"
        hit = NS(name=TODAY)
        self.assertIn("이벤트 안내 창", handlers.event_popup(b, None, NS(hit=hit)))
        b.close_event_popup.assert_called_once_with(hit)

    def test_old_close_button(self):
        from mabi.monitor import handlers
        b = mock.MagicMock()
        b.cfg = {"login": {"event_today_hide": TODAY}}
        self.assertEqual(handlers.event_popup(b, None, NS(hit=NS(name="event_popup_close"))), "새 이벤트 창 닫음")
        b.close_event_popup.assert_not_called()


class MenuTest(unittest.TestCase):
    def test_open_menu_closes_popup_first(self):
        """메뉴 위에 뜬 창을 닫은 뒤 메뉴 항목을 찾는다 (11-30 '메뉴의 필드 보스' 를 못 찾음)."""
        from mabi.tasks import ui_text
        bot = mock.MagicMock()
        order = []
        bot.close_event_popup.side_effect = lambda: order.append("close") or ""
        with mock.patch.object(ui_text, "find", side_effect=lambda *a, **k: order.append("find") or True), \
                mock.patch.object(ui_text, "click"), mock.patch.object(ui_text.gd, "text", return_value="필드 보스"), \
                mock.patch.object(ui_text.gd, "region", return_value=(0, 0, 1, 1)):
            ui_text.open_menu(bot, "menu_field_boss", "필드 보스", "fb")
        self.assertEqual(order[:2], ["close", "find"])


class TemplateTest(unittest.TestCase):
    def test_templates_exist(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent / "templates"
        for n in (TODAY, X):
            self.assertTrue((root / f"{n}.png").exists(), n)


if __name__ == "__main__":
    unittest.main()
