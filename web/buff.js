'use strict';
/* 버프 탭 — 버프 오버레이 설정(cfg.buff_overlay, gui_app/buff_overlay.py)과 뺄 버프(gui_app/buff_api.py).
 * 무엇을 그릴지는 오버레이 규칙이 정하고, 여기는 오버레이에 뜬 적 있는 것 중 거슬리는 것만 빼는 목록 (캐릭터 공용).
 * 바꾸는 즉시 저장하고 오버레이에 반영한다. */

const BF_FLAGS = ['on', 'mine', 'theirs', 'debuffs'];
const BF_ROWS = { mine: '내 것', theirs: '남의 것', debuffs: '해로운 것' };
const BF_ROW_TIP = {
  mine: '내가 건 버프 — 지속 시간이 있는 스킬 버프, 장판, 중첩이 쌓이는 효과',
  theirs: '파티원이 걸어 준 버프',
  debuffs: '내게 걸린 해로운 효과 (슬로우·독 등) — 늘 그린다',
};
let bfItems = [];
let bfRetry = null;
let bfWired = false;

async function loadBuff() {
  if (!bfWired) wireBuff();
  const st = await mm.buff.state();
  paintBuffCfg(st.cfg);
  await loadBuffList();
}

async function loadBuffList() {
  clearTimeout(bfRetry);
  const r = await mm.buff.list();
  if (r.loading) {
    $('#bf-list').innerHTML = '<p class="hint">버프 표 준비 중…</p>';
    bfRetry = setTimeout(loadBuffList, 1500);
    return;
  }
  bfItems = r.items || [];
  paintBuffItems();
  if (r.pending && activeTab === 'buff') bfRetry = setTimeout(loadBuffList, 3000);   // 아이콘을 꺼내는 중
}

function paintBuffCfg(o) {
  if (!o) return;
  BF_FLAGS.forEach((k) => { $('#bf-' + k).checked = !!o[k]; });
  ['size', 'x', 'y', 'per'].forEach((k) => { $('#bf-' + k).value = String(o[k]); });
}

async function saveBuffCfg() {
  const v = {};
  BF_FLAGS.forEach((k) => { v[k] = $('#bf-' + k).checked; });
  v.size = $('#bf-size').value;
  v.x = Number($('#bf-x').value);
  v.y = Number($('#bf-y').value);
  v.per = Number($('#bf-per').value);
  paintBuffCfg(await mm.buff.cfg(v));
}

function paintBuffItems() {
  const box = $('#bf-list');
  const off = bfItems.filter((i) => i.hidden).length;
  $('#bf-count').textContent = bfItems.length ? (off ? off + '개 뺌 · ' : '') + bfItems.length + '개' : '';
  if (!bfItems.length) {
    box.innerHTML = '<p class="hint" title="오버레이를 켜고 게임을 하면 아이콘으로 뜬 버프가 여기 쌓입니다">아직 오버레이에 뜬 버프가 없습니다</p>';
    return;
  }
  const groups = {};
  bfItems.forEach((i) => { (groups[i.row] = groups[i.row] || []).push(i); });
  box.innerHTML = Object.keys(BF_ROWS).filter((k) => groups[k]).map((k) =>
    '<div class="bf-group"><div class="bf-gh" title="' + esc(BF_ROW_TIP[k]) + '">'
    + BF_ROWS[k] + ' <span class="count">' + groups[k].length + '</span></div>'
    + '<div class="bf-grid">' + groups[k].map(bfChip).join('') + '</div></div>',
  ).join('');
}

function bfChip(i) {
  const img = i.icon ? '<img src="' + i.icon + '" alt="">' : '<span class="bf-noicon">' + esc(i.name.slice(0, 2)) + '</span>';
  const tip = i.name + (i.desc ? '\n' + i.desc : '') + (i.day ? '\n마지막으로 뜬 날 ' + i.day : '');
  return '<label class="bf-chip' + (i.hidden ? ' off' : '') + '" title="' + esc(tip) + '">'
    + '<input type="checkbox" data-name="' + esc(i.name) + '"' + (i.hidden ? '' : ' checked') + '>'
    + img + '<span class="bf-txt"><span class="bf-name">' + esc(i.name) + (i.job ? ' <em>' + esc(i.job) + '</em>' : '') + '</span>'
    + (i.desc ? '<span class="bf-desc">' + esc(i.desc) + '</span>' : '') + '</span></label>';
}

async function setBuffHidden(names, hide) {
  if (!names.length) return;
  const r = await mm.buff.hide(names, hide);
  if (!r.ok) return;
  const off = new Set(r.hidden);
  bfItems.forEach((i) => { i.hidden = off.has(i.name); });
  paintBuffItems();
}

function wireBuff() {
  bfWired = true;
  $$('#panel-buff .bf-cfg input, #panel-buff .bf-cfg select').forEach((el) => el.addEventListener('change', saveBuffCfg));
  $('#bf-list').addEventListener('change', (e) => {
    const c = e.target.closest('input[data-name]');
    if (c) setBuffHidden([c.dataset.name], !c.checked);
  });
  $('#bf-all-on').addEventListener('click', () => setBuffHidden(bfItems.filter((i) => i.hidden).map((i) => i.name), false));
}
