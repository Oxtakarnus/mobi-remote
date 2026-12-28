"""럭키박스 10회 개봉 반복 (기타 숙제): 열어 둔 럭키박스 화면에서 '10회 개봉'(Space)을 티켓이 10장 아래로 남을 때까지
되풀이한다 (사용자, 2026-12-28 — 일반 패션 티켓). 어디로 찾아가지 않는다 — 화면은 사람이 열어 둔다.

게임의 '연속 개봉' 은 도중 연출을 넘기지 못해 쓰지 않는다. 한 바퀴 (2026-12-28 실기):
  Space → 커튼 연출 (오른쪽 위 '장면 넘기기') → 누르면 결과 화면 (아래 '1회 개봉'·'10회 개봉', Space 배지) → 다시 Space
버튼 글자에 남은 티켓이 '1,290/10' 꼴로 같이 적혀 있다 → 한 바퀴마다 10 줄었나로 열렸는지 본다.
'장면 넘기기' 는 반투명이라 밝은 커튼 위에서는 그림(scene_skip)이 안 잡힌다 (0.48) → 글자로 찾는다.
글자도 못 읽은 채 결과 화면이 BLIND 초 넘게 안 보이면 연출 중으로 보고 그 자리(points luckybox_skip)를 그냥 누른다 (사용자).
"""
import re
import time

from .. import gamedata as gd
from ..bot import Bot
from ..exceptions import CannotProceed
from ..ocr import find_texts, nospace

PER = 10            # 한 번에 여는 수
ROUND_WAIT = 40     # Space 뒤 결과 화면이 다시 뜰 때까지 상한 (초) — 연출을 넘기면 보통 15초 안
BLIND = 4           # 넘기기 글자도 결과 화면도 안 보인 채 이만큼 지나면 넘기기 자리를 그냥 누른다 (초)
_TEN = re.compile(r"([\d,]+)/10$")


def tickets(bot: Bot, frame=None) -> int | None:
    """'10회 개봉' 버튼이 보이면 남은 티켓 수 (버튼 글자 '1,290/10'), 아니면 None."""
    texts = [nospace(t) for t, _, _ in find_texts(bot.frame() if frame is None else frame, gd.region("luckybox_buttons"))]
    if not any("10회개봉" in t for t in texts):
        return None
    for t in texts:
        if (m := _TEN.search(t)):
            return int(m.group(1).replace(",", ""))
    return None


def skip_at(bot: Bot, frame=None) -> tuple[int, int] | None:
    """연출 오른쪽 위 '장면 넘기기' 글자 자리."""
    want = nospace(gd.text("luckybox_skip"))
    for t, x, y in find_texts(bot.frame() if frame is None else frame, gd.region("luckybox_skip")):
        if want in nospace(t):
            return x, y
    return None


def open_round(bot: Bot, before: int) -> int:
    """Space 로 10회 개봉 → 연출을 넘기며 결과 화면이 다시 뜰 때까지. 남은 티켓 수를 돌려준다.
    버튼 숫자는 연출이 뜨기 전에 먼저 줄어든다 (2026-12-28 실기 — 2.5초 만에 끝난 줄 알았다) → 연출(버튼이 사라짐)을
    한 번 지난 뒤의 결과 화면만 믿는다."""
    bot.key("space")
    end = time.monotonic() + ROUND_WAIT
    since = time.monotonic()   # 마지막으로 무언가 한 때 (누름·넘김)
    passed = False             # 연출을 지났나
    while time.monotonic() < end:
        bot.sleep(0.8, 1.0)
        frame = bot.frame()
        if (at := skip_at(bot, frame)):
            bot.click(at)
            passed, since = True, time.monotonic()
            continue
        left = tickets(bot, frame)
        if left is None:
            passed = True
            if time.monotonic() - since > BLIND:
                bot.log.info("럭키박스 연출 — 넘기기 글자를 못 읽어 그 자리를 누름")
                bot.click(gd.point("luckybox_skip"))
                since = time.monotonic()
        elif passed and left <= before - PER:
            return left
        elif not passed and left > before - PER and time.monotonic() - since > BLIND:
            bot.key("space")  # 앞 결과 화면 그대로 — Space 가 안 먹었다
            since = time.monotonic()
    raise CannotProceed(f"10회 개봉 뒤 {ROUND_WAIT}초 안에 결과 화면이 다시 뜨지 않음 → {bot.snapshot('luckybox_round').name}")


def repeat(bot: Bot, on_round=None) -> dict:
    """티켓이 10장 아래로 남을 때까지 10회 개봉. {'rounds': 연 바퀴, 'left': 남은 티켓}.
    on_round(rounds, left) — 한 바퀴마다."""
    left = tickets(bot)
    if left is None:
        raise CannotProceed(f"럭키박스 '10회 개봉' 버튼이 안 보임 — 럭키박스 화면을 열어 두고 시작하세요 "
                            f"({bot.snapshot('luckybox_none').name})")
    bot.log.info(f"럭키박스 10회 개봉 반복 — 티켓 {left}장")
    rounds = 0
    while left >= PER:
        left = open_round(bot, left)
        rounds += 1
        bot.log.info(f"럭키박스 10회 개봉 {rounds}번째 — 남은 티켓 {left}장")
        if on_round:
            on_round(rounds, left)
    return {"rounds": rounds, "left": left}
