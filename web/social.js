'use strict';
/* 소셜 탭 — 표정·행동. 같은 전역을 쓴다 (index.html 의 script 순서 참고). */

let socialCache = null;

async function loadSocial(refresh) {
  const r = await mm.query('socialActions', { refresh: !!refresh });
  if (!r.error) { socialCache = r; renderSocial(); }
}

function renderSocial() {
  if (!socialCache) return;
  const q = normSearch($('#social-search').value);

  // 표정과 행동은 카드가 따로 있으니 정렬도 카드마다 따로 고른다.
  const facials = sortRows('facial', socialCache.facials.filter((x) => hit(x.name, q)));
  const behaviours = sortRows('behaviour', socialCache.behaviours.filter((x) => hit(x.name, q)));

  $('#facial-count').textContent = q
    ? facials.length + ' / ' + socialCache.facials.length
    : facials.length + '개';
  $('#behaviour-count').textContent = q
    ? behaviours.length + ' / ' + socialCache.behaviours.length
    : behaviours.length + '개';

  // 이모지가 없는 표정은 보낼 방법이 없으므로 버튼으로 만들지 않는다
  const facialChip = (x) => x.emoji
    ? '<span class="chip chip-btn" data-social-emoji="' + esc(x.emoji) + '" data-social-name="' + esc(x.name) + '">' +
      starBtn('facial', x) + esc(x.emoji) + ' ' + esc(x.name) + '</span>'
    : '<span class="chip" title="이모지가 없어 실행할 수 없습니다">' +
      starBtn('facial', x) + esc(x.name) + '</span>';

  $('#social-facials').innerHTML = favChips('facial', facials, facialChip);
  const behaviourChip = (x) => {
    // 일어서기만 채팅이 아니라 전용 명령으로 나간다. 목록에서는 같은 줄에 둔다.
    const star = starBtn('behaviour', x);
    if (x.via === 'command') {
      return '<span class="chip chip-btn" data-social-run="' + esc(x.command) + '" ' +
        'data-social-name="' + esc(x.name) + '" title="전용 명령 ' + esc(x.command) + '">' +
        star + esc(x.name) + '</span>';
    }
    const cmd = (x.commands && x.commands[0]) || '';
    return cmd
      ? '<span class="chip chip-btn" data-social-cmd="' + esc(cmd) + '" title="' + esc(x.commands.join(' ')) + '">' + star + esc(x.name) + '</span>'
      : '<span class="chip" title="채팅 명령이 없어 실행할 수 없습니다">' + star + esc(x.name) + '</span>';
  };

  $('#social-list').innerHTML = favChips('behaviour', behaviours, behaviourChip);
}

