// 기준 설정: 키워드·제외어(+지난주 기준 미리보기), 정렬 기준(항목별 독립 가중치 + 정렬 미리보기), 토픽 수(+예상 시간·비용)
(async () => {
const { api, esc, $, n, motion, paint, saveFlow, toast, debounce, loadWhen, stepper } = window.ADM;
const qs = new URLSearchParams(location.search);
let K, S, R, T;
try { [K, S, R, T] = await Promise.all([api('keywords'), api('keywords/stats'), api('rank'), api('topics'), loadWhen()]); }
catch (e) { $('#pv-b').innerHTML = `<p class="err">불러오기 실패: ${esc(e.message)}</p>`; return; }

// ── 넣을 말·뺄 말: 저장된 상태 + 바꾼 것(draft)
const ST = Object.fromEntries(S.keywords.map((x) => [x.id, x]));
const kws = K.keywords.map((k) => ({ id: k.id, name: k.name, note: k.note, on: k.enabled, saved: k.enabled, aliases: k.managed.aliases,
  source: k.managed.source, st: ST[k.id] || { matched: 0, only: 0, aliasHits: [] } }));
const added = [];            // 새 키워드 이름(저장 전)
const exBase = K.exclude.base, exUser = { add: [...K.exclude.add], remove: [...K.exclude.remove] };
const exEff = () => [...exBase.filter((w) => !exUser.remove.some((r) => r.toLowerCase() === w.toLowerCase())), ...exUser.add];
const exSaved = exEff();
const exs = exSaved.map((w) => ({ w, on: true, added: false }));
let open = null, cur = null;
function draftBody() {
  const b = {};
  const ch = kws.filter((k) => k.on !== k.saved); if (ch.length) b.keywords = Object.fromEntries(ch.map((k) => [k.id, k.on]));
  if (added.length) b.add = [...added];
  const exAdd = exs.filter((x) => x.added && x.on).map((x) => x.w), exRem = exs.filter((x) => !x.added && !x.on).map((x) => x.w);
  if (exAdd.length) b.exclude_add = exAdd;
  if (exRem.length) b.exclude_remove = exRem;
  return b;
}
const changedKw = () => Object.keys(draftBody()).length > 0;

function drawK() {
  const on = kws.filter((k) => k.on).length + added.length, all = kws.length + added.length;
  $('#k-n').textContent = on === all ? all : `${on}/${all}`;
  const rows = [...added.map((nm, j) => ({ add: true, nm, j })), ...kws.map((k, i) => ({ k, i }))];
  $('#kws').innerHTML = rows.map((r) => {
    if (r.add) return `<li class="held"><div class="kw"><span class="kw-b"><span class="kw-n">${esc(r.nm)}</span><span class="kw-m">추가 예정</span></span>
      <button class="btn sm quiet" type="button" data-del="${r.j}">취소</button></div></li>`;
    const k = r.k, i = r.i, ch = k.on !== k.saved;
    const meta = k.source === 'pending' ? '별칭 생성 대기' : `지난주 일치 ${k.st.matched}건${k.st.only ? ` · 단독 ${k.st.only}건` : ''}`;
    const al = k.st.aliasHits?.length ? `<details class="fold"><summary><span class="chev" aria-hidden="true"></span>별칭 ${k.aliases.length}개</summary>
        <ul class="al">${k.st.aliasHits.map(([a, c]) => `<li>${esc(a)}<span class="num">${c}</span></li>`).join('')}</ul></details>` : '';
    return `<li class="${open === i || ch ? 'held' : ''}"><div class="kw${k.on ? '' : ' off'}">
      <button class="kw-b" type="button" data-o="${i}" aria-expanded="${open === i}"><span class="kw-n">${esc(k.name)}</span><span class="kw-m">${meta}</span></button>
      <button class="sw" type="button" role="switch" data-i="${i}" aria-checked="${k.on}" aria-label="${esc(k.name)} ${k.on ? '켜짐' : '꺼짐'}"><span class="t">${k.on ? '켜짐' : '꺼짐'}</span><i></i></button>
      <div class="kw-x" ${open === i ? '' : 'hidden'}>${k.note ? `<p class="note">${esc(k.note)}</p>` : ''}${al}</div></div></li>`;
  }).join('');
  $('#e-n').textContent = exs.filter((e) => e.on).length;
  $('#exs').innerHTML = exs.map((e, i) => `<li class="${!e.on ? 'gone' : e.added ? 'add' : ''}">${esc(e.w)}${S.exclude[e.w] ? `<span class="num">${S.exclude[e.w]}</span>` : ''}
    <button type="button" data-e="${i}" aria-label="${esc(e.w)} ${e.on ? '빼기' : '되살리기'}"><span class="xi${e.on ? '' : ' pi'}"></span></button></li>`).join('');
  preview();
}
$('#p-k').textContent = '';
let seq = 0;
const preview = debounce(async () => {
  const body = draftBody(), my = ++seq;
  if (!changedKw()) { cur = null; showPv(null); render?.(); return; }
  $('#pvw').classList.add('pend');
  try { const p = await api('keywords/preview', { method: 'POST', body }); if (my === seq) { cur = p; showPv(p); render?.(); } }
  catch (e) { if (my === seq) $('#pv-b').innerHTML = `<p class="err">계산 실패: ${esc(e.message)}</p>`; }
}, 250);
function showPv(p) {
  $('#pvw').classList.toggle('pend', !!p);
  if (!p) { $('#pv-b').innerHTML = '<dl class="dl idle"><div class="in"><dt>추가</dt><dd>+0</dd></div><div><dt>제외</dt><dd>&minus;0</dd></div></dl><p class="note mt10">변경 없음</p>'; return; }
  $('#p-k').textContent = `${n(p.scanned)}건 기준`;
  $('#pv-b').innerHTML = `<dl class="dl"><div class="in"><dt>추가</dt><dd>+${p.gain}</dd></div><div><dt>제외</dt><dd>&minus;${p.lose}</dd></div></dl>
    <p class="note mt10">키워드 통과 ${n(p.pass_before)} → ${n(p.pass_after)}건${p.lose_reached_editor ? ` · 편집 후보였던 글 ${p.lose_reached_editor}건 제외` : ''}</p>
    ${p.examples.length ? `<ul class="exl">${p.examples.map((x) => `<li><span class="d">${x.d}</span><span><span class="tag${x.gain ? '' : ' o'}">${x.gain ? '추가' : '제외'}</span>${esc(x.t)}<span class="s">${esc(x.s)}</span></span></li>`).join('')}</ul>` : ''}`;
}
$('#kws').addEventListener('click', (e) => {
  const s = e.target.closest('.sw'), o = e.target.closest('.kw-b'), d = e.target.closest('[data-del]');
  if (s) { const k = kws[+s.dataset.i]; k.on = !k.on; drawK(); return; }
  if (d) { added.splice(+d.dataset.del, 1); drawK(); return; }
  if (o) { open = open === +o.dataset.o ? null : +o.dataset.o; drawK(); }
});
$('#exs').addEventListener('click', (e) => { const b = e.target.closest('[data-e]'); if (!b) return; const x = exs[+b.dataset.e];
  if (x.added) exs.splice(+b.dataset.e, 1); else x.on = !x.on; drawK(); });
$('#add').addEventListener('submit', (e) => { e.preventDefault(); const nm = $('#kn').value.trim(); if (!nm) return;
  if ([...kws.map((k) => k.name), ...added].some((x) => x.toLowerCase() === nm.toLowerCase())) { toast('이미 있는 키워드'); return; }
  added.unshift(nm); $('#kn').value = ''; drawK(); });
$('#exadd').addEventListener('submit', (e) => { e.preventDefault(); const w = $('#en').value.trim(); if (!w || exs.some((x) => x.w === w)) return;
  exs.push({ w, on: true, added: true }); $('#en').value = ''; drawK(); });

// ── 정렬 기준: 항목마다 독립 가중치(0~100, 5 단위). 하나를 바꾸면 그 값만 바뀜. 비율(가중치 ÷ 합)은 계산해서 보여 줌
const RK = R.has_features ? window.RK.make(R) : null, KEYS = window.RK.KEYS, CUT = R.limit;
const NAME = Object.fromEntries(R.criteria.map((c) => [c[0], c[1]]));
const sw = { ...R.weights };
let savedMode = R.mode, w = { ...sw };
const hl = qs.get('hl') ? +qs.get('hl') : null;
const moved = () => KEYS.some((k) => w[k] !== sw[k]);
const total = () => KEYS.reduce((a, k) => a + w[k], 0);
const pct = (k) => total() ? Math.round(w[k] / total() * 100) : 0;
function setW(k, v) { const nv = Math.max(0, Math.min(100, Math.round(v / 5) * 5)); if (nv === w[k]) return false; if (!nv && total() - w[k] <= 0) return false; w[k] = nv; return true; }
$('#r-k').textContent = savedMode === 'weighted' ? '가중치 정렬' : '기본 정렬';
function drawW() {
  $('#wts').innerHTML = R.criteria.map(([k, nm, h]) => `<li data-k="${k}"><span class="t">${nm}<small>${h}</small></span>
    <span class="v num"></span>
    <div class="ctl"><button class="btn" type="button" data-d="-1" aria-label="${nm} 낮추기">&minus;</button>
    <div class="trk" role="slider" tabindex="0" aria-label="${nm}" aria-valuemin="0" aria-valuemax="100"><span class="fill"></span><span class="was" data-l="${sw[k]}"></span><span class="hd"></span></div>
    <button class="btn" type="button" data-d="1" aria-label="${nm} 높이기">+</button></div></li>`).join('');
  paint($('#rank'));
  $('#wts').querySelectorAll('button[data-d]').forEach((b) => stepper(b, +b.dataset.d, (d) => { const k = b.closest('li').dataset.k; if (setW(k, w[k] + d * 5)) { updW(); render(); } }));
  updW();
}
function updW() {
  KEYS.forEach((x) => { const li = $(`#wts li[data-k="${x}"]`); li.classList.toggle('moved', w[x] !== sw[x]);
    li.querySelector('.v').innerHTML = `${w[x]}<small>${pct(x)}%${w[x] !== sw[x] ? ` · 저장 ${sw[x]}` : ''}</small>`;
    li.querySelector('.fill').style.width = w[x] + '%'; li.querySelector('.hd').style.left = w[x] + '%';
    const t = li.querySelector('.trk'); t.setAttribute('aria-valuenow', w[x]); t.setAttribute('aria-valuetext', `${w[x]}, 비율 ${pct(x)}%`);
    li.querySelector('[data-d="-1"]').disabled = w[x] <= 0 || total() - w[x] <= 0; li.querySelector('[data-d="1"]').disabled = w[x] >= 100; });
  $('#ratio').innerHTML = KEYS.map((k) => `<i class="${w[k] !== sw[k] ? 'on' : ''}" data-flex="${w[k]}">${pct(k) >= 12 ? `${NAME[k]} ${pct(k)}%` : ''}</i>`).join('');
  paint($('#ratio'));
  preview2();
}
const held = (k, on) => document.querySelectorAll('#wts li').forEach((li) => li.classList.toggle('held', on && li.dataset.k === k));
let dr = null;
const move = (e) => { const r = dr.t.getBoundingClientRect(); if (setW(dr.k, (e.clientX - r.left) / r.width * 100)) updW(); };
$('#wts').addEventListener('pointerdown', (e) => { const t = e.target.closest('.trk'); if (!t) return; dr = { k: t.closest('li').dataset.k, t, x0: e.clientX, y0: e.clientY, go: e.pointerType !== 'touch' };
  if (dr.go) { t.setPointerCapture(e.pointerId); held(dr.k, true); move(e); } });
$('#wts').addEventListener('pointermove', (e) => { if (!dr) return;
  if (!dr.go) { const dx = Math.abs(e.clientX - dr.x0), dy = Math.abs(e.clientY - dr.y0); if (dy > 10 && dy > dx) { dr = null; return; } if (dx > 6) { dr.go = true; dr.t.setPointerCapture(e.pointerId); held(dr.k, true); } else return; }
  move(e); });
$('#wts').addEventListener('pointerup', (e) => { if (dr && !dr.go) { dr.go = true; move(e); } if (dr) { dr = null; held(null, false); render(); } });
$('#wts').addEventListener('pointercancel', () => { dr = null; held(null, false); });
$('#wts').addEventListener('keydown', (e) => { const t = e.target.closest('.trk'); if (!t) return; const d = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5 }[e.key]; if (!d) return;
  e.preventDefault(); const k = t.closest('li').dataset.k; if (setW(k, w[k] + d)) { updW(); render(); } });
$('#w-reset').addEventListener('click', () => { w = { ...sw }; updW(); render(); });

$('#v-k').textContent = R.has_features ? `지난주 묶음 ${R.clusters.length}` : '';
function preview2() {
  if (!RK) { $('#pv-s').innerHTML = '<span>정렬 데이터 없음</span>'; $('#pv').innerHTML = ''; return; }
  const before = RK.rank(savedMode === 'weighted' ? sw : null), b = before.pos, r = RK.rank(moved() || savedMode === 'weighted' ? w : null), first = {};
  if (motion) document.querySelectorAll('#pv li[data-id]').forEach((li) => { first[li.dataset.id] = li.getBoundingClientRect().top; });
  const show = (c, i) => c.id === hl || (b[c.id] <= CUT) !== (i + 1 <= CUT);
  const out = []; let grp = [];
  const flush = () => { if (grp.length) out.push(`<li class="grp"><span class="r num">${grp[0]}${grp.length > 1 ? '~' + grp[grp.length - 1] : ''}</span><span>그대로 ${grp.length}개</span></li>`); grp = []; };
  r.order.forEach((c, i) => {
    const k = i + 1;
    if (k > CUT + 20 && c.id !== hl) { grp.push(k); return; }
    if (show(c, i)) { flush(); const was = b[c.id], dir = was <= CUT && k > CUT ? '<b class="out">후보 제외</b>' : was > CUT && k <= CUT ? '<b>후보 포함</b>' : k <= CUT ? '후보' : '후보 밖';
      out.push(`<li data-id="${c.id}"${c.id === hl ? ' class="me"' : ''}><span class="r num">${k}</span><div><div class="t">${esc(c.topic || c.label)}</div>
        <div class="m">${c.id === hl ? '선택한 글 · ' : ''}${was}위 → ${dir}${c.pub ? ' · 지난주 토픽' : ''}</div></div></li>`); }
    else grp.push(k);
    if (k === CUT) { flush(); out.push(`<li class="cut">편집 후보 ${CUT}위까지</li>`); }
  });
  flush();
  $('#pv').innerHTML = out.join('');
  const into = r.order.filter((c, i) => i < CUT && b[c.id] > CUT).length, pubs = RK.C.filter((c) => c.pub), kept = pubs.filter((c) => r.pos[c.id] <= CUT).length;
  $('#pv-s').innerHTML = !moved() ? `<span>변경 없음 · 지난주 토픽 ${pubs.filter((c) => b[c.id] <= CUT).length}/${pubs.length} 후보 포함</span>`
    : `<span>후보 변경 <b>+${into} / −${into}</b></span><span>지난주 토픽 <b>${kept}/${pubs.length}</b> 유지</span>`;
  if (motion) document.querySelectorAll('#pv li[data-id]').forEach((li) => { const f = first[li.dataset.id]; if (f === undefined) return;
    const dy = f - li.getBoundingClientRect().top; if (Math.abs(dy) > 1) li.animate([{ transform: `translateY(${dy}px)` }, { transform: 'none' }], { duration: 300, easing: 'cubic-bezier(.22,1,.36,1)' }); });
}

// ── 토픽 수 → 예상 시간·비용·도착(최근 주간 발행의 토픽당 실측 × 개수)
let savedTc = T.max, tc = savedTc;
const t7 = (m) => { const t = 7 * 60 + Math.round(m); return `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`; };
$('#t-k').textContent = `최대 ${T.hard_max}`;
const est = (x) => ({ min: T.per_topic.min.map((v) => v * x), usd: T.per_topic.usd.map((v) => v * x) });
function estD() {
  const e = est(tc), wr = T.weekly_runs;
  $('#tc').innerHTML = `${tc}<small>${tc !== savedTc ? `저장 ${savedTc}` : '&nbsp;'}</small>`;
  $('#est').innerHTML = `<div><dt>발행 시간</dt><dd>${Math.round(e.min[0])}~${Math.round(e.min[1])}분</dd></div><div><dt>비용</dt><dd>$${e.usd[0].toFixed(2)}~${e.usd[1].toFixed(2)}</dd></div><div><dt>도착</dt><dd>월 ${t7(e.min[0])}~${t7(e.min[1])}</dd></div>`;
  $('#est-k').textContent = wr.length ? `최근 발행 ${wr.length}회 기준 예상치` : '예상치 없음';
  $('#tc-m').disabled = tc <= T.min; $('#tc-p').disabled = tc >= T.hard_max;
}
stepper($('#tc-m'), -1, (d) => { if (tc + d < T.min) return; tc += d; estD(); render(); });
stepper($('#tc-p'), 1, (d) => { if (tc + d > T.hard_max) return; tc += d; estD(); render(); });

// ── 저장: 바꾼 것만 API로
const list = () => {
  const l = [];
  added.forEach((nm) => l.push({ key: 'kw:' + nm, k: `키워드 '${nm}'`, v: '추가', when: 'night' }));
  kws.filter((k) => k.on !== k.saved).forEach((k) => l.push({ key: 'kwon:' + k.id, k: `키워드 '${k.name}'`, v: k.on ? '사용' : '사용 안 함', e: !k.on && k.st.only ? `단독 일치 ${k.st.only}건 제외` : '', when: 'night' }));
  exs.forEach((x) => { if (x.added && x.on) l.push({ key: 'exadd:' + x.w, k: `제외어 '${x.w}'`, v: '추가', when: 'night' });
    else if (!x.added && !x.on) l.push({ key: 'ex:' + x.w, k: `제외어 '${x.w}'`, v: '삭제', e: S.exclude[x.w] ? `지난주 기준 +${S.exclude[x.w]}건` : '', when: 'night' }); });
  if (moved()) l.push({ key: 'weights', k: '정렬 기준', v: KEYS.filter((k) => w[k] !== sw[k]).map((k) => `${NAME[k]} ${w[k]}`).join(', '), e: savedMode === 'weighted' ? '' : '기본 정렬 → 가중치 정렬', when: 'week' });
  if (tc !== savedTc) { const e = est(tc); l.push({ key: 'tc', k: '토픽 수', v: `${savedTc} → ${tc}`, e: `예상 ${Math.round(e.min[0])}~${Math.round(e.min[1])}분 · $${e.usd[0].toFixed(2)}~${e.usd[1].toFixed(2)}`, when: 'week' }); }
  return l;
};
const sum = () => { const l = list(); if (!cur || !l.some((x) => x.when === 'night')) return ''; return `지난주 기준 +${cur.gain} / −${cur.lose}건`; };
const note = (l) => {
  const out = [];
  if (cur?.definitions_changed?.length) out.push('관련성 판정 기준 변경 포함 · 추가 비용 없음');
  if (l.some((x) => x.key === 'weights') && savedMode !== 'weighted') out.push('가중치 정렬로 전환');
  return out.join(' · ');
};
let render = null;
render = saveFlow({ list, sum, note, onSave: async (l) => {
  for (const k of kws.filter((x) => x.on !== x.saved)) { await api(`keywords/${k.id}`, { method: 'PATCH', body: { enabled: k.on } }); k.saved = k.on; }
  for (const nm of [...added].reverse()) { await api('keywords', { method: 'POST', body: { name: nm } }); }
  if (l.some((x) => x.key.startsWith('ex'))) {
    const rem = exs.filter((x) => !x.added && !x.on).map((x) => x.w), add = exs.filter((x) => x.added && x.on).map((x) => x.w);
    await api('exclude', { method: 'PUT', body: { add: [...new Set([...exUser.add.filter((w2) => !rem.includes(w2)), ...add])], remove: [...new Set([...exUser.remove, ...rem.filter((w2) => exBase.includes(w2))])] } });
  }
  if (moved()) { await api('rank', { method: 'PUT', body: { mode: 'weighted', weights: w } }); Object.assign(sw, w); savedMode = 'weighted'; }
  if (tc !== savedTc) { await api('topics', { method: 'PUT', body: { max: tc } }); savedTc = tc; }
  setTimeout(() => location.reload(), 900);   // 저장된 상태로 다시 읽기(새 키워드의 id·건수 등)
} });

// 바로가기 칩: 지금 보고 있는 구역에 표시
const secs = [['k-h', 's-k'], ['e-h', 's-e'], ['r-h', 'rank'], ['t-h', 'topics']];
let ticking = false;
const spot = () => { ticking = false;
  const mid = innerHeight * 0.35; let curId = secs[0][0];
  secs.forEach(([h, sid]) => { if (document.getElementById(sid).getBoundingClientRect().top <= mid) curId = h; });
  document.querySelectorAll('#jump a').forEach((a) => a.setAttribute('aria-current', a.getAttribute('href') === '#' + curId ? 'true' : 'false')); };
addEventListener('scroll', () => { if (!ticking) { ticking = true; requestAnimationFrame(spot); } }, { passive: true });
spot();

// 확인용 상태(주소 뒤): ?off=키워드id&ex=제외어&add=이름&w=a,b,c,d,e&tc=n
if (qs.get('off')) { const k = kws.find((x) => x.id === qs.get('off')); if (k) k.on = false; }
if (qs.get('ex')) { const x = exs.find((e) => e.w === qs.get('ex')); if (x) x.on = false; }
if (qs.get('add')) added.push(qs.get('add'));
if (qs.get('w')) { const v = qs.get('w').split(',').map(Number); if (v.length === 5 && v.every((x) => x >= 0 && x <= 100)) KEYS.forEach((k, i) => { w[k] = v[i]; }); }
if (qs.get('tc')) tc = Math.max(T.min, Math.min(T.hard_max, +qs.get('tc')));
drawK(); drawW(); estD(); render();
if (location.hash) document.querySelector(location.hash)?.scrollIntoView({ block: 'start' });
})();
