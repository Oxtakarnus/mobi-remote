"""작업 큐 카드 저장(queue.json)·작업 기록(queue-history.jsonl) 파일. 큐 자체는 mabi/workqueue.py 다."""
import json
from pathlib import Path

# 한 항목이 가질 수 있는 필드. 화면이 주는 값을 그대로 믿지 않고 걸러 담는다
FIELDS = ["id", "via", "name", "label", "recipe", "target", "status", "note",
          "spent", "steps", "have", "startHave", "per", "runs", "wings", "partial", "base", "made",
          # 일일 숙제 카드 (kind='daily'). 빠지면 다시 켰을 때 숙제 카드인 줄 몰라 새 숙제가 바꿔 끼우지 못하고 쌓인다
          "kind", "chars", "only", "force",
          # 주간 숙제 탭에서 고른 것 (weekend: 주간 어비스·레이드, fieldBoss: 필드 보스 — queue_api.CARD_CFG). 빠지면 다시
          # 켠 뒤 이어 할 때 [weekend]·[field_boss] 기본값으로 돈다 (2026-11-23 '모든 어비스' 카드가 허상의 정박지로)
          "weekend", "fieldBoss",
          # 어비스 반복 카드 (kind='abyss'; runs 는 위 runs 를 같이 쓴다 — 판 수)
          "slot", "dungeon", "difficulty", "minutes", "revive", "mode",  # mode: solo 혼자하기 · party 함께하기
          # 레이드 반복 카드 (kind='raid' — 어비스와 같고 장소 칸만 raid). 빠지면 다시 켰을 때 '레이드 None'
          "raid",
          # 날개 매크로 카드 (kind='wing' — 어비스 카드 틀에 층·구역)
          "floor", "zone",
          # 어비스 카드의 고정 파티 역할(partyRole: leader·member)과 함께하기 파티원 퇴장 시 나감(memberLeave).
          # 빠지면 다시 켰을 때 고정 파티 카드가 우연한 만남 함께하기로 돈다
          "partyRole", "memberLeave",
          # 어비스·레이드 카드의 '연출은 항상 스킵' (게임을 앞에 두고 돈다). 빠지면 다시 켰을 때 연출을 기다린다
          "skipScenes",
          # 한 번 하는 행동 카드 (kind='action' — 제작·채집·가공·수령·연주 버튼)
          "act", "command", "body", "detail", "skipConfirm",
          # 제작·채집·가공 카드가 처음 집을 때 기억한 캐릭터 (queue_api.card_character). 빠지면 다시 켰을 때 잊어
          # 다른 캐릭터로 이어 할 수 있다
          "pin",
          # 가공 완료를 기다리는 동안 다른 카드에 비켜 준 카드가 돌아올 때 (epoch ms — queue_api.GoalKind.ready)
          "resumeAt",
          "doneRuns", "doneSecs", "fit",
          # 다시(force) 숙제 카드가 이미 끝낸 캐릭터·숙제 (queue_api.card_did). 빠지면 다시 켠 뒤 실패·일시정지 카드를
          # 이어 할 때 끝낸 캐릭터부터 다시 한다
          "did",
          "errors"]  # 오류로 실패한 횟수 (mabi/workqueue — 1 이면 맨 아래에서 한 번 더 하는 중)  # 어비스 카드가 멈췄다 다시 돌 때 이미 한 판·초

# 작업 기록 (끝난 항목 한 줄씩, queue-history.jsonl). 화면의 '기록' 창이 읽는다
HISTORY_FIELDS = ["start", "end", "kind", "label", "result", "detail", "note"]
HISTORY_KEEP = 1000


def record(file: Path, entry: dict) -> None:
    """끝난 항목 하나를 기록 끝에 붙인다. 오래된 것은 HISTORY_KEEP 줄만 남기고 버린다."""
    row = {k: entry[k] for k in HISTORY_FIELDS if isinstance(entry, dict) and k in entry}
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
        lines = (lines + [json.dumps(row, ensure_ascii=False)])[-HISTORY_KEEP:]
        file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass  # 기록에 실패해도 큐는 계속 돈다


def history(file: Path, limit: int = 300) -> list[dict]:
    """최근 기록부터 limit 개."""
    try:
        lines = file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
        if len(out) >= limit:
            break
    return out


def load(file: Path) -> dict:
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        return {"items": d["items"] if isinstance(d.get("items"), list) else []}
    except (OSError, ValueError, AttributeError):
        return {"items": []}


def _kept(state: dict) -> dict:
    items = [{k: x[k] for k in FIELDS if k in x}
             for x in (state.get("items") if isinstance(state, dict) and isinstance(state.get("items"), list) else [])]
    return {"items": items}


def encode(state: dict) -> str:
    """파일에 쓸 글자 (FIELDS 만 거른 것). 같은 글자면 쓸 필요가 없다 — WorkQueue 가 바뀐 것만 쓴다."""
    return json.dumps(_kept(state), ensure_ascii=False, indent=2)


def write(file: Path, text: str) -> bool:
    """encode 한 글자를 쓴다. 실패하면 False (진행 중인 큐는 계속 돌아야 한다)."""
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        return True
    except OSError:
        return False


def save(file: Path, state: dict) -> dict:
    kept = _kept(state)
    write(file, json.dumps(kept, ensure_ascii=False, indent=2))
    return kept
