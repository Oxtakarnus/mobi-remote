'use strict';
/* 버프 탭 — 버프 오버레이 설정(cfg.buff_overlay, gui_app/buff_overlay.py)과 캐릭터별 버프 고르기(gui_app/buff_api.py).
 * 바꾸는 즉시 저장하고 오버레이에 반영한다. 고를 목록은 버프 표의 직업 스킬·시즌 스킬 버프 전부 + 그 캐릭터에서 본 특수 버프.
 * 능력치만 오르내리는 버프는 오버레이 합계 줄로만 가서 목록에 없다. */

const BF_FLAGS = ['on', 'mine', 'theirs', 'debuffs'];
const BF_ROWS = { mine: '내 것', theirs: '남의 것', debuffs: '해로운 것' };
const BF_ROW_TIP = {
  mine: '내 스킬·시즌 스킬로 켜는 버프',
  theirs: '파티 시너지 버프 — 파티원이 걸어 준다 (내가 쓰면 내 것 줄에 뜬다)',
  debuffs: '해로운 효과',
};
let bfSlot = null;
let bfItems = [];
let bfRetry = null;
let bfWired = false;

async function loadBuff() {
  if (!bfWired) wireBuff();
  const st = await mm.buff.state();
  paintBuffCfg(st.cfg);
  if (bfSlot == null || !st.chars.some((c) => c.slot === bfSlot)) {
    bfSlot = st.current != null ? st.current : (st.chars[0] ? st.chars[0].slot : null);
  }
  $('#bf-char').innerHTML = st.chars.map((c) =>
    '<option value="' + c.slot + '">' + esc(c.name || ('슬롯 ' + c.slot)) + (c.slot === st.current ? ' · 지금' : '') + '</option>',
  ).join('');
  if (bfSlot != null) $('#bf-char').value = String(bfSlot);
  await loadBuffList();
}

async function loadBuffList() {
  clearTimeout(bfRetry);
  if (bfSlot == null) { $('#bf-list').innerHTML = '<p class="hint">캐릭터가 없습니다</p>'; return; }
  paintBuffList(await mm.buff.list(bfSlot));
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

function paintBuffList(r) {
  const box = $('#bf-list');
  if (r.loading) {
    box.innerHTML = '<p class="hint">버프 표 준비 중…</p>';
    bfRetry = setTimeout(loadBuffList, 1500);
    return;
  }
  bfItems = r.items || [];
  paintBuffItems();
  if (r.pending && activeTab === 'buff') bfRetry = setTimeout(loadBuffList, 3000);   // 아이콘을 꺼내는 중
}

function paintBuffItems() {
  const box = $('#bf-list');
  const shown = bfItems.filter((i) => !i.hidden).length;
  $('#bf-count').textContent = bfItems.length ? shown + '/' + bfItems.length : '';
  const q = ($('#bf-q').value || '').trim();
  const list = q ? bfItems.filter((i) => (i.name + ' ' + i.job + ' ' + i.desc).includes(q)) : bfItems;
  if (!list.length) {
    box.innerHTML = '<p class="hint">' + (bfItems.length ? '찾는 버프가 없습니다' : '버프 표가 비었습니다') + '</p>';
    return;
  }
  const groups = {};
  list.forEach((i) => { (groups[i.row] = groups[i.row] || []).push(i); });
  box.innerHTML = Object.keys(BF_ROWS).filter((k) => groups[k]).map((k) =>
    '<div class="bf-group"><div class="bf-gh"' + (BF_ROW_TIP[k] ? ' title="' + esc(BF_ROW_TIP[k]) + '"' : '') + '>'
    + BF_ROWS[k] + ' <span class="count">' + groups[k].length + '</span></div>'
    + '<div class="bf-grid">' + groups[k].map(bfChip).join('') + '</div></div>',
  ).join('');
}

function bfChip(i) {
  const img = i.icon ? '<img src="' + i.icon + '" alt="">' : '<span class="bf-noicon">' + esc(i.name.slice(0, 2)) + '</span>';
  const desc = i.desc || (i.job === '기타' ? '스킬이 아닌 효과 (룬·장비·던전 등) — 이 캐릭터에서 본 것' : '설명 없음');
  return '<label class="bf-chip' + (i.hidden ? ' off' : '') + '" title="' + esc(i.name + '\n' + desc) + '">'
    + '<input type="checkbox" data-name="' + esc(i.name) + '"' + (i.hidden ? '' : ' checked') + '>'
    + img + '<span class="bf-txt"><span class="bf-name">' + esc(i.name) + ' <em>' + esc(i.job) + '</em></span>'
    + '<span class="bf-desc">' + esc(desc) + '</span></span></label>';
}

async function setBuffHidden(names, hide) {
  if (bfSlot == null || !names.length) return;
  const r = await mm.buff.hide(bfSlot, names, hide);
  if (!r.ok) return;
  const off = new Set(r.hidden);
  bfItems.forEach((i) => { i.hidden = off.has(i.name); });
  paintBuffItems();
}

function wireBuff() {
  bfWired = true;
  $$('#panel-buff .bf-cfg input, #panel-buff .bf-cfg select').forEach((el) => el.addEventListener('change', saveBuffCfg));
  $('#bf-char').addEventListener('change', () => { bfSlot = Number($('#bf-char').value); loadBuffList(); });
  $('#bf-list').addEventListener('change', (e) => {
    const c = e.target.closest('input[data-name]');
    if (c) setBuffHidden([c.dataset.name], !c.checked);
  });
  $('#bf-q').addEventListener('input', paintBuffItems);
  $('#bf-all-on').addEventListener('click', () => setBuffHidden(bfItems.filter((i) => i.hidden).map((i) => i.name), false));
  $('#bf-all-off').addEventListener('click', () => setBuffHidden(bfItems.filter((i) => !i.hidden).map((i) => i.name), true));
}
