"""드레스룸 탈것 목록 (mabi.dress.mounts) — 시트 대신 만든 행·모델 정의·동작 상태로."""
import unittest

from mabi.dress import mounts as M

PRE = M.PRE


def som_of(mid, group="DireWolf_Default", cond="Additional:WolfRiding"):
    return {"AssetPathToLoad": f"Character/Pet/{mid}.prefab",
            "MountPartInfo": {"AvatarPath": f"Character/Pet/{mid}.fbx", "AnimationGroup": group,
                              "RiderSeatBoneNames": ["_Seat1"], "RiderAnimationConditions": [cond],
                              "MountPartReinsAttachments": [{"MountPartBone": "_L Reins", "RiderBone": "_HandtoolL"},
                                                            {"MountPartBone": "", "RiderBone": "_HandtoolR"}]}}


SOM = {"Wolf_A": som_of("Wolf_A"), "Wolf_B": som_of("Wolf_B"),
       "Horse_A": som_of("Horse_A", "Horse", "Additional:HorseRiding"),
       "Odd_A": som_of("Odd_A", "Camel_Default", "Additional:CamelRiding"),
       "NoFbx": som_of("NoFbx")}

STATES = [("DireWolf_Default", "Any", "PeaceStand", "Animation/Pet/DireWolf/DireWolf@Stand.fbx"),
          ("Horse", "Any", "PeaceStand", "Animation/Pet/Horse/Horse@Stand.fbx")]
for actor in ("PlayerFemale", "PlayerMale"):
    STATES += [(actor, "Additional:WolfRiding", "PeaceStand", "Animation/Character/Female/_Rider/Wolf/HF@Rider_Wolf_Stand.fbx"),
               (actor, "Additional:HorseRiding", "PeaceStand", "Animation/Character/Female/_Rider/Horse/HF@Rider_Horse_Stand.fbx")]
STATES += [("PlayerInfant", "Additional:WolfRiding", "PeaceStand", "Animation/Character/Infant/_Rider/Wolf/HC@Rider_Wolf_Stand.fbx"),
           ("PlayerInfant", "Additional:HorseRiding", "PeaceStand", "Animation/Character/Infant/_Rider/Horse/HC@Rider_Horse_Stand.fbx")]

PATHS = {PRE + p for *_, p in STATES}
for k in ("Wolf_A", "Wolf_B", "Horse_A", "Odd_A"):
    PATHS |= {PRE + f"Character/Pet/{k}.prefab", PRE + f"Character/Pet/{k}.fbx"}
PATHS.add(PRE + "Character/Pet/NoFbx.prefab")


def row(name, model, rarity="Epic"):
    return {"name": name, "desc": "설명", "rarity": rarity, "icon": f"Icons/{model}.asset", "model": model}


ROWS = [row("늑대 전설", "Wolf_B", "Legendary"), row("늑대 일반", "Wolf_A", "Common"),
        row("말", "Horse_A", "Rare"), row("겹친 늑대", "Wolf_A", "Rare"),
        row("NPC 표본", "Sample_Wolf"), row("Wolf_C", "Wolf_C"), row("", "Wolf_A"),
        row("모르는 갈래", "Odd_A"), row("fbx 없음", "NoFbx"), row("정의 없음", "Missing")]


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.t = M.build(ROWS, SOM.get, STATES, PATHS)

    def test_filter_and_order(self):
        """표본·이름 없음·겹침·모르는 갈래·목차에 없는 것은 빼고, 갈래(말→늑대) 다음 등급 순."""
        self.assertEqual([e["id"] for e in self.t["list"]], ["Horse_A", "Wolf_A", "Wolf_B"])
        self.assertEqual(self.t["list"][1]["name"], "늑대 일반")   # 겹치면 앞 행

    def test_entry(self):
        e = next(e for e in self.t["list"] if e["id"] == "Wolf_B")
        self.assertEqual(e["kind"], "wolf")
        self.assertEqual(e["seat"], "_Seat1")
        self.assertEqual(e["reins"], [["_L Reins", "_HandtoolL"]])   # 빈 칸 짝은 뺀다
        self.assertEqual(e["clip"], "DireWolf@Stand")
        self.assertEqual(e["rider"], {"Female": "HF@Rider_Wolf_Stand", "Infant": "HC@Rider_Wolf_Stand",
                                      "Male": "HF@Rider_Wolf_Stand"})
        self.assertEqual(e["prefab"], PRE + "Character/Pet/Wolf_B.prefab")
        self.assertEqual(self.t["clips"]["DireWolf@Stand"], PRE + "Animation/Pet/DireWolf/DireWolf@Stand.fbx")

    def test_missing_rider_clip(self):
        """사람 탑승 동작이 목차에 없으면 뺀다."""
        paths = PATHS - {PRE + "Animation/Character/Infant/_Rider/Horse/HC@Rider_Horse_Stand.fbx"}
        t = M.build(ROWS, SOM.get, STATES, paths)
        self.assertNotIn("Horse_A", [e["id"] for e in t["list"]])

    def test_public(self):
        p = M.public(self.t)
        self.assertEqual([k["id"] for k in p["kinds"]], ["horse", "deer", "wolf", "bear", "donkey"])
        for e in p["list"]:
            for k in ("icon", "prefab", "fbx"):
                self.assertNotIn(k, e)
        self.assertNotIn("clips", p)


if __name__ == "__main__":
    unittest.main()
