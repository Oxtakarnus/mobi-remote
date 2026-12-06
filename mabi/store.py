"""데이터 폴더의 작은 JSON 저장소들 (재생목록·즐겨찾기 등).

처음 열 때 파일이 없으면 리모콘(%LOCALAPPDATA%\\mobi-remote\\)의 같은 파일을 복사해 온다 (원본은 건드리지 않음).
"""
import json
import os
import shutil
from pathlib import Path

REMOTE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "mobi-remote"


class JsonStore:
    def __init__(self, path: Path, default: dict, import_from: str | None = None):
        self.path, self.default = path, default
        if not path.exists() and import_from and (REMOTE / import_from).exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REMOTE / import_from, path)

    def load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else json.loads(json.dumps(self.default))
        except (OSError, ValueError):
            return json.loads(json.dumps(self.default))

    def save(self, data: dict) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass  # 저장 실패해도 화면은 계속 동작해야 한다



class Favorites(JsonStore):
    """{목록 종류: [name_raw, ...]} — 키는 게임 원문 이름."""

    def __init__(self, path: Path):
        super().__init__(path, {}, "favorites.json")

    def get(self, kind: str) -> set[str]:
        return set(self.load().get(kind, []))
