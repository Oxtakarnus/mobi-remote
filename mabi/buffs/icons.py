"""버프·스킬 아이콘 꺼내기 — 게임 AssetPackages 에서 png 하나씩 데이터 폴더(buff_icons\\)로 (mabi.dress.assets 로 읽음).

  버프 아이콘  Assets/PatchableAssets/UI/Sprites/BuffIcon/<이름>.png   20×26 공용 그림
  스킬 아이콘  Assets/PatchableAssets/Icons/CommonIcon/Skill_Icon_Battle/<직업>_<스킬>_Textures/<직업>_<스킬>_{64,128,256}.png
              (시트 칸은 Skill_Icon_Battle/<직업>_<스킬>.asset — 크기별 png 는 _Textures 폴더에)
게임 파일은 저장소·배포본에 넣지 않는다. 꺼낸 복사본은 사용자 데이터 폴더에만 둔다.
"""
from __future__ import annotations

import io
import logging
import threading
from pathlib import Path

log = logging.getLogger("mabi")

PRE = "Assets/PatchableAssets/"
SIZES = (128, 256, 64)


def _keep(p: str) -> bool:
    return "/BuffIcon/" in p or "/Skill_Icon_Battle/" in p


def candidates(icon: str) -> list[str]:
    """시트 아이콘 칸 → 목차에서 찾아볼 png 경로들 (앞에 있는 것부터)."""
    if icon.endswith(".png"):
        return [PRE + icon]
    base = PRE + (icon[:-6] if icon.endswith(".asset") else icon)
    name = base.rsplit("/", 1)[-1]
    return [f"{base}_Textures/{name}_{s}.png" for s in SIZES] + [f"{base}_{s}.png" for s in SIZES]


def file_name(icon: str) -> str:
    return icon.rsplit("/", 1)[-1].rsplit(".", 1)[0] + ".png"


class Icons:
    """아이콘 png 를 데이터 폴더에 꺼내 둔다. path(icon) 은 있으면 바로 경로, 없으면 None 을 주고 뒤에서 꺼낸다."""

    def __init__(self, out_dir: Path, game_dir):
        self.out = Path(out_dir)
        self.game_dir = game_dir
        self._pack = None
        self._want: list[str] = []
        self._failed: set[str] = set()
        self._lock = threading.Lock()
        self._busy = False

    def path(self, icon: str | None) -> Path | None:
        if not icon or icon in self._failed:
            return None
        f = self.out / file_name(icon)
        if f.exists():
            return f
        with self._lock:
            if icon not in self._want:
                self._want.append(icon)
            if not self._busy:
                self._busy = True
                threading.Thread(target=self._work, name="buff-icons", daemon=True).start()
        return None

    def _work(self) -> None:
        try:
            while True:
                with self._lock:
                    if not self._want:
                        self._busy = False
                        return
                    icon = self._want.pop(0)
                if not self._export(icon):
                    self._failed.add(icon)
        except Exception as e:  # noqa: BLE001 — 아이콘은 덤이다. 못 꺼내면 글자로 그린다
            log.warning("버프 아이콘을 꺼내지 못함: %s", e)
            with self._lock:
                self._busy = False

    def _export(self, icon: str) -> bool:
        import UnityPy
        if self._pack is None:
            from ..dress.assets import AssetPack
            self._pack = AssetPack(self.game_dir, self.out, keep=_keep)
        b = next((self._pack.paths[p] for p in candidates(icon) if p in self._pack.paths), None)
        if b is None:
            return False
        env = UnityPy.Environment()
        env.load_file(io.BytesIO(self._pack.read(b)))
        for o in env.objects:
            if o.type.name == "Texture2D":
                self.out.mkdir(parents=True, exist_ok=True)
                o.read().image.convert("RGBA").save(self.out / file_name(icon))
                return True
        return False
