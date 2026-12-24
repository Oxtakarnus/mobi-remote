'use strict';
/* 버프 탭 — 버프 오버레이 설정(cfg.buff_overlay, gui_app/buff_overlay.py)과 캐릭터별 버프 고르기(gui_app/buff_api.py).
 * 바꾸는 즉시 저장하고 오버레이에 반영한다. 고를 목록은 그 캐릭터에서 오버레이가 그린 버프 + 스카우터 기록에 남은 버프. */

const BF_FLAGS = ['on', 'mine', 'theirs', 'debuffs', 'food'];
const BF_ROWS = { mine: '내가 건 것', theirs: '남이 건 것', debuffs: '해로운 것', scouter: '스카우터 기록에만' };
const BF_ROW_TIP = { scouter: '딜 측정기 기록에 있지만 리모콘이 아직 못 본 버프 — 내 것·남의 것은 한 번 보면 갈린다' };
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
  loadBuffList();   // 음식을 켜고 끄면 고를 목록도 바뀐다
}

function paintBuffList(r) {
  const box = $('#bf-list');
  if (r.loading) {
    box.innerHTML = '<p class="hint">버프 표 준비 중…</p>';
    bfRetry = setTimeout(loadBuffList, 1500);
    return;
  }
  bfItems = r.items || [];
  const shown = bfItems.filter((i) => !i.hidden).length;
  $('#bf-count').textContent = bfItems.length ? shown + '/' + bfItems.length : '';
  if (!bfItems.length) {
    box.innerHTML = '<p class="hint" title="이 캐릭터로 게임을 하면서 오버레이가 버프를 그리면 여기 쌓입니다">아직 본 버프가 없습니다</p>';
    return;
  }
  const groups = {};
  bfItems.forEach((i) => { (groups[i.row] = groups[i.row] || []).push(i); });
  box.innerHTML = Object.keys(BF_ROWS).filter((k) => groups[k]).map((k) =>
    '<div class="bf-group"><div class="bf-gh"' + (BF_ROW_TIP[k] ? ' title="' + esc(BF_ROW_TIP[k]) + '"' : '') + '>'
    + BF_ROWS[k] + ' <span class="count">' + groups[k].length + '</span></div>'
    + '<div class="bf-grid">' + groups[k].map(bfChip).join('') + '</div></div>',
  ).join('');
  if (r.pending && activeTab === 'buff') bfRetry = setTimeout(loadBuffList, 3000);   // 아이콘을 꺼내는 중
}

function bfChip(i) {
  const img = i.icon ? '<img src="' + i.icon + '" alt="">' : '<span class="bf-noicon">' + esc(i.name.slice(0, 2)) + '</span>';
  const tip = i.name + (i.day ? ' · 마지막으로 본 날 ' + i.day : '');
  return '<label class="bf-chip' + (i.hidden ? ' off' : '') + '" title="' + esc(tip) + '">'
    + '<input type="checkbox" data-name="' + esc(i.name) + '"' + (i.hidden ? '' : ' checked') + '>'
    + img + '<span>' + esc(i.name) + '</span></label>';
}

async function setBuffHidden(names, hide) {
  if (bfSlot == null || !names.length) return;
  paintBuffList(await mm.buff.hide(bfSlot, names, hide));
}

function wireBuff() {
  bfWired = true;
  $$('#panel-buff .bf-cfg input, #panel-buff .bf-cfg select').forEach((el) => el.addEventListener('change', saveBuffCfg));
  $('#bf-char').addEventListener('change', () => { bfSlot = Number($('#bf-char').value); loadBuffList(); });
  $('#bf-list').addEventListener('change', (e) => {
    const c = e.target.closest('input[data-name]');
    if (c) setBuffHidden([c.dataset.name], !c.checked);
  });
  $('#bf-all-on').addEventListener('click', () => setBuffHidden(bfItems.filter((i) => i.hidden).map((i) => i.name), false));
  $('#bf-all-off').addEventListener('click', () => setBuffHidden(bfItems.filter((i) => !i.hidden).map((i) => i.name), true));
}
