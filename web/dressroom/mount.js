// 탈것 — 펫 모델을 따로 뼈대에 세우고 대기 동작을 틀며, 사람 뼈대 뿌리를 앉는 뼈(_Seat1)에 앉힌다 (mabi/dress/mounts.py).
// 사람 탑승 동작은 뿌리에서 똑바로 선 방향이고(_COM 은 뿌리 6.7cm 위) 탈것 대기 동작과 짝으로 만든 것이라(프레임 수가 같다)
// 뿌리는 앉는 뼈 자리에 두고 방향은 똑바로 둔다. 앉는 뼈의 방향은 탈것마다 기본 자세와 동작 사이가 크게 달라(곰은 90도 남짓)
// 따라가면 사람이 눕는다 (2026-12-29 실측). 고삐 끝 뼈는 사람 손 소켓으로 옮긴다.
import * as THREE from './vendor/three.module.min.js';
import { Rig, loadModel } from './viewer.js';
import { loadClip } from './anim.js';
import { ClothSet } from './cloth.js';

const _p = new THREE.Vector3();
const _w = new THREE.Vector3();

export class Mount {
  /** entry: 탈것 표 한 줄 (mounts.public — id·seat·reins·clip·rider). url(id) → 모델 주소. */
  static async load(entry, url) {
    const rig = new Rig();
    const [model, clip] = await Promise.all([
      (async () => loadModel('mount:' + entry.id, await url('mount:' + entry.id), rig))(),
      (async () => loadClip(await url('clip:' + entry.clip)))(),
    ]);
    return new Mount(entry, rig, model, clip);
  }

  constructor(entry, rig, model, clip) {
    this.entry = entry;
    this.rig = rig;
    this.model = model;
    this.clip = clip;
    this.cloth = new ClothSet();   // 꼬리·갈기 흔들림 (모델 json cloth)
    this.seat = rig.find(entry.seat);
    this.reins = entry.reins.map(([bone, hand]) => [rig.find(bone), hand]).filter(([b]) => b);
    rig.rest();
  }

  /** 사람 체형 폴더의 탑승 대기 줄기 (Female·Male·Infant — 없으면 null). */
  riderStem(folder) {
    return (this.entry.rider || {})[folder] || null;
  }

  /** time(초) 탈것 자세 — 사람 탑승 동작과 같은 시간을 줘야 들썩임이 맞는다. move 가 거짓이면 기본 자세. */
  pose(time, move = true) {
    this.rig.rest(false);
    if (move && this.clip) this.clip.apply(this.rig, time);
    this.rig.root.updateMatrixWorld(true);
  }

  /** 사람 뼈대 뿌리(root — x 뒤집기 scale·방향 그대로)를 앉는 뼈 자리에 앉힌다. pose 뒤에. */
  sit(root) {
    if (!this.seat) return;
    root.position.copy(this.seat.getWorldPosition(_p));
    root.updateMatrixWorld(true);
  }

  /** 고삐 끝 뼈를 사람 손 소켓 자리로 (사람 자세가 다 정해진 뒤). 손 소켓이 없는 체형이면 그대로. */
  holdReins(riderRig) {
    for (const [bone, hand] of this.reins) {
      const h = riderRig.find(hand);
      if (!h || !bone.parent) continue;
      h.getWorldPosition(_w);
      bone.parent.updateWorldMatrix(true, false);
      bone.position.copy(bone.parent.worldToLocal(_w));
      bone.updateMatrixWorld(true);
    }
  }

  physics(dt) {
    return this.cloth.update(dt, this.rig, [this.model]);
  }

  dispose() {
    this.model.dispose();
  }
}
