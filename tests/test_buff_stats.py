"""버프 설명 → 능력치 줄 (mabi/buffs/stats — 2026-12-24)."""
import unittest

from mabi.buffs import stats as S


class ParseTest(unittest.TestCase):
    def test_trailing_direction(self):
        """증감이 맨 뒤에 하나만 있으면 앞 줄들도 그 증감 ('멍해짐' 설명)."""
        lines, special = S.parse_desc("공격 속도 35%, 이동 속도 80%, 캐스팅 속도 35% 감소")
        self.assertEqual([(s, d, v) for s, d, v, _ in lines],
                         [("공격 속도", "-", 35.0), ("이동 속도", "-", 80.0), ("캐스팅 속도", "-", 35.0)])
        self.assertFalse(special)

    def test_bare_names_and_special(self):
        lines, special = S.parse_desc("공격력, 방어도, 이동 속도 증가")
        self.assertEqual([s for s, *_ in lines], ["공격력", "방어력", "이동 속도"])
        self.assertFalse(special)
        lines, special = S.parse_desc("슈퍼아머, 공격력 200% 증가")   # '슈퍼아머 공격력' 으로 붙이지 않는다
        self.assertEqual([s for s, *_ in lines], ["공격력"])
        self.assertTrue(special)
        self.assertTrue(S.parse_desc("피격 시 공격력 10% 증가")[1])   # 조건 붙은 능력치
        self.assertEqual(S.parse_desc("치명타 확률 추가 증가"), ([("치명타 확률", "+", None, "")], False))
        self.assertEqual(S.parse_desc("추가타 확률 증가")[0][0][0], "추가타 확률")

    def test_effect_value_and_pure(self):
        me = {1: {"type": "ModifyParameter", "args": ["AttackPowerMultiplier", "0.15"]},
              2: {"type": "ModifyParameter", "args": ["AttackPower", "500"]}}
        st, sp = S.stat_lines("공격력 증가", [1], me)
        self.assertEqual(S.pure(st, sp), [["공격력", 15.0, "%"]])
        st, sp = S.stat_lines("", [1, 2], me)   # 설명이 비면 효과 목록 그대로
        self.assertEqual(S.pure(st, sp), [["공격력", 15.0, "%"], ["공격력", 500, ""]])
        self.assertIsNone(S.pure(*S.stat_lines("공격력 증가", [], me)))   # 값 모름

    def test_resolve(self):
        me = {S.dev_id("X"): {"type": "ModifyParameter", "args": ["CriticalRate", "0.05"]}}
        self.assertEqual(S.resolve("치명타 확률 $#MagicEffect@개발명(X)!액션 인자{0}[%]$ 증가", me), "치명타 확률 5% 증가")

    def test_total_and_good(self):
        self.assertEqual(S.total([([["공격력", 2.5, "%"]], 3, True), ([["공격력", 2.5, "%"]], 3, False),
                                  ([["방어력", 5.0, "%"], ["방어력", -5.0, "%"]], 1, False)]),
                         [("공격력", [(10.0, "%")])])
        self.assertTrue(S.good("받는 대미지", -40.0))
        self.assertFalse(S.good("이동 속도", -30.0))


if __name__ == "__main__":
    unittest.main()
