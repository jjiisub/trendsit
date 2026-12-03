// 글 찾기: 지난주 글 검색 → 제외 단계 → 추천 조정 → 적용 목록 → 저장
(async () => {
const { api, esc, $, n, dot, dots, motion, saveFlow, toast, debounce, loadWhen, failed, keepFocus } = window.ADM;
const qs = new URLSearchParams(location.search);
let D, R;
try { [D, R] = await Promise.all([api('week/items'), api('rank'), loadWhen()]); }
catch (e) { failed(e); return; }
const IT = D.items, CUT = D.limit, RK = R.has_features ? window.RK.make(R) : null;
const NAME = Object.fromEntries(R.criteria.map((c) => [c[0], c[1]]));
let w = { articles: 0, ...R.weights };   // 저장된 가중치(없으면 기본값)
const savedMode = R.mode;
$('#f-k').textContent = `${n(IT.length)}건`;

const extra = new Map();   // 담은 조정(제외어 빼기, 키워드 더하기, 순서 기준)
let sel = null, filt = 'all', showAll = false;
const STAGE = { kw: 1, ex: 1, rel: 1, none: 1, late: 1, tier: 2, rank: 2, cand: 2, pub: 3 };
const FL = { kw: '키워드 미일치', ex: '제외어', rel: '관련성 낮음', none: '미분류', late: '발행 후 수집', tier: '상위 밖', rank: '상위 밖', cand: '미선정', pub: '토픽' };
const label = (o) => o.f === 'ex' ? `제외어 '${o.w}'` : o.f === 'rank' ? `정렬 ${o.n}위` : o.f === 'tier' ? `정렬 ${o.n[0]}~${o.n[1]}위` : o.f === 'cand' ? (o.n ? `${o.n}위 · 미선정` : '미선정') : o.f === 'pub' ? `${o.p}번째 토픽` : FL[o.f];
const FILT = [['all', '전체', () => true], ['s1', '기준 제외', (o) => STAGE[o.f] === 1], ['s2', `지난주 상위 ${CUT} 밖`, (o) => o.f === 'rank' || o.f === 'tier'], ['s3', '토픽에 든 글', (o) => o.f === 'pub']];
$('#chips').innerHTML = FILT.map(([k, l, fn]) => `<button class="chip" type="button" data-f="${k}" aria-pressed="${k === filt}">${l}<span class="num">${IT.filter(fn).length}건</span></button>`).join('');
$('#chips').addEventListener('click', (e) => { const b = e.target.closest('.chip'); if (!b) return; filt = b.dataset.f; showAll = false;
  document.querySelectorAll('.chip').forEach((c) => c.setAttribute('aria-pressed', c.dataset.f === filt)); search(); });

function search() {
  const q = $('#q').value.trim().toLowerCase(), fn = FILT.find((x) => x[0] === filt)[2];
  const hits = IT.map((o, i) => ({ o, i })).filter(({ o }) => fn(o) && (!q || o.t.toLowerCase().includes(q)));
  if (!hits.some((h) => h.i === sel)) sel = q || filt !== 'all' ? hits[0]?.i ?? null : sel;
  const vis = showAll ? hits : hits.slice(0, 6);
  keepFocus($('#res'), () => { $('#res').innerHTML = hits.length ? vis.map(({ o, i }) => `<li><button class="fr" type="button" data-i="${i}" aria-pressed="${i === sel}"><span class="d">${o.d}</span>
      <span><span class="t">${esc(o.t)}</span><span class="m">${esc(o.s)}${o.ch === 'video' ? dot + '영상' : ''}${dot}<span class="f${o.f === 'pub' ? ' in' : ''}">${dots(label(o))}</span></span></span></button></li>`).join('')
      + (hits.length > vis.length ? `<li><div class="more"><button class="btn sm" type="button" id="all">${hits.length - vis.length}건 더 보기</button></div></li>` : '')
    : `<li><p class="bp note">${q ? '검색 결과 없음' : '해당 글 없음'}</p></li>`; });
  why();
}
$('#q').addEventListener('input', () => { showAll = false; search(); });
$('#res').addEventListener('click', (e) => { if (e.target.closest('#all')) { showAll = true; search(); return; }
  const b = e.target.closest('.fr'); if (!b) return; sel = +b.dataset.i; search();
  if (innerWidth < 1024) $('#why').scrollIntoView({ behavior: motion ? 'smooth' : 'auto', block: 'start' }); });

const kwCount = debounce(async (name, el) => {
  if (!name) { el.textContent = ''; return; }
  try { const j = await api(`find/keyword-count?name=${encodeURIComponent(name)}`); if ($('#kw-n')?.value.trim() === name) el.innerHTML = `지난주 +${j.count}건 일치`; } catch { el.textContent = ''; }
}, 300);
function sugLater(o) {   // 추천 계산(묶음 250개, 약 1초)은 화면을 먼저 그린 뒤
  const box = $('#why-b');
  setTimeout(() => { box._cache ??= {}; if (!(o.c in box._cache)) box._cache[o.c] = RK.suggest(o.c, w) || false; if (IT[sel] === o) why(); }, 30);
}
function why() {
  const box = $('#why-b'), o = IT[sel];
  if (!o) { box.innerHTML = '<p class="note">선택한 글 없음</p>'; return; }
  const at = STAGE[o.f], words = ['모으고', '내 기준으로 추리고', '한 묶음으로', '도착'];
  const here = { kw: '키워드 미일치', ex: `제외어 '${esc(o.w)}'`, rel: '관련성 낮음', none: '미분류', late: '발행 후 수집', tier: `${o.n?.[0]}~${o.n?.[1]}위`, rank: `${o.n}위`, cand: '미선정', pub: `${o.p}번째 토픽` }[o.f];
  const stops = words.map((wd, i) => `<li class="${o.f === 'pub' ? 'ok' + (i === 3 ? ' pub' : '') : i < at ? 'ok' : i === at ? 'here' : ''}"><i></i><span>${wd}${i === at && o.f !== 'pub' ? `<b>${here}</b>` : ''}</span></li>`).join('');
  const line = { kw: '키워드 미일치', ex: `제외어 '${esc(o.w)}'`, rel: o.rw ? `관련성 낮음${dot}사유: ${esc(o.rw)}` : '관련성 낮음', none: '미분류', late: '발행 후 수집',
    tier: `정렬 ${o.n?.[0]}~${o.n?.[1]}위${dot}지난주 상위 ${CUT} 밖`, rank: `정렬 ${o.n}위${dot}지난주 상위 ${CUT} 밖`, cand: `지난주 상위 ${CUT} 중 미선정`,
    pub: `토픽: ${esc(D.topics[o.c] || '')}` }[o.f];
  let sug = '';
  if ((o.f === 'rank' || o.f === 'tier') && o.c) {
    if (!RK) sug = '<div class="sug"><span class="k">조정 제안</span><p>미리보기 없음</p></div>';
    else {
      const now = RK.rank(savedMode === 'weighted' ? w : null).pos[o.c], on = extra.has('weights');
      if (now <= RK.CUT) sug = `<div class="sug on"><span class="k">다음 발행 상위 ${RK.CUT} 안</span><p>정렬 ${now}위</p></div>`;
      else {
        const s = box._cache?.[o.c] ?? (box._pending = o.c, null); if (s === null && box._pending === o.c) { sugLater(o); }
        box._s = s;
        sug = s === null ? '<div class="sug"><span class="k">조정 제안</span><p class="calc">계산 중</p></div>' : s ? `<div class="sug${on ? ' on' : ''}"><span class="k">조정 제안${dot}정렬 기준</span><p>${RK.KEYS.filter((k) => s.w[k] !== w[k]).map((k) => `${NAME[k]} <b>${w[k]} → ${s.w[k]}</b>`).join(', ')}<br>정렬 ${now}위 → <b>${s.at}위</b>(상위 ${RK.CUT} 안)${dot}지난주 토픽 ${RK.C.filter((c) => c.pub).length}개 중 ${s.kept}개 유지</p>
          <div class="acts"><button class="btn${on ? '' : ' pri'}" type="button" id="w-add">${on ? '빼기' : '변경에 추가'}</button><a class="btn quiet" href="/admin/rules?w=${RK.KEYS.map((k) => s.w[k]).join(',')}&hl=${o.c}#r-h">정렬 보기</a></div></div>`
          : '<div class="sug"><span class="k">조정 제안 없음</span></div>';
      }
    }
  } else if (o.f === 'ex' || o.f === 'kw') {
    if (o.ks === 'pass') sug = '<div class="sug on"><span class="k">현재 설정으로 통과</span></div>';
    else if ((o.ks || '').startsWith('excluded:')) {
      const word = o.ks.split(':')[1], key = 'ex:' + word, on = extra.has(key), same = IT.filter((x) => x.ks === o.ks).length;
      sug = `<div class="sug${on ? ' on' : ''}"><span class="k">조정 제안${dot}제외어 '${esc(word)}' 삭제</span><p>지난주 +<b>${same}건</b> 통과</p>
        <div class="acts"><button class="btn${on ? '' : ' pri'}" type="button" id="ex-tg" data-w="${esc(word)}" data-c="${same}">${on ? '빼기' : '변경에 추가'}</button><a class="btn quiet" href="/admin/rules#e-h">제외어 보기</a></div></div>`;
    } else {
      const q = $('#q').value.trim(), on = [...extra.values()].find((v) => v.src === sel), name = on?.name || q;
      sug = `<div class="sug${on ? ' on' : ''}"><span class="k">조정 제안${dot}키워드 추가</span><p id="kw-c"></p>
        <div class="acts ib w100"><label class="sr" for="kw-n">키워드 이름</label><input class="inp" id="kw-n" value="${esc(name)}" placeholder="키워드 이름"><button class="btn${on ? '' : ' pri'}" type="button" id="kw-add">${on ? '빼기' : '변경에 추가'}</button></div></div>`;
    }
  } else if (o.f === 'cand') sug = `<div class="sug"><span class="k">조정 제안${dot}토픽 수</span><div class="acts"><a class="btn" href="/admin/rules#t-h">토픽 수 늘리기</a></div></div>`;
  else if (o.f === 'rel') sug = `<div class="sug"><span class="k">조정 제안${dot}키워드 추가</span><div class="acts"><a class="btn" href="/admin/rules">키워드 설정</a></div></div>`;
  else if (o.f === 'none') sug = '<div class="sug"><span class="k">조정 제안 없음</span></div>';
  else if (o.f === 'late') sug = '<div class="sug"><span class="k">조정 제안 없음</span></div>';
  else sug = `<div class="sug on"><span class="k">포함됨${dot}${o.p}번째 토픽</span></div>`;
  box.innerHTML = `<ol class="stops" aria-label="${words[Math.min(at, 3)]}에서 ${o.f === 'pub' ? '도착' : '멈춤'}">${stops}</ol><p class="why-t">${esc(o.t)}</p><p class="why-l">${line}</p>${sug}`;
  $('#w-add')?.addEventListener('click', () => { if (extra.has('weights')) extra.delete('weights'); else { const s = box._s;
    extra.set('weights', { k: '정렬 기준', v: RK.KEYS.filter((k) => s.w[k] !== w[k]).map((k) => `${NAME[k]} ${s.w[k]}`).join(', '), e: savedMode !== 'weighted' ? '정렬 기본값 → 직접 설정' : '', when: 'week', w: s.w }); }
    why(); render(); });
  $('#ex-tg')?.addEventListener('click', (e) => { const word = e.currentTarget.dataset.w, k = 'ex:' + word; extra.has(k) ? extra.delete(k)
    : extra.set(k, { k: `제외어 '${word}'`, v: '삭제', e: `지난주 기준 +${e.currentTarget.dataset.c}건`, when: 'night', word }); why(); render(); });
  const kn = $('#kw-n'); if (kn) { kwCount(kn.value.trim(), $('#kw-c')); kn.addEventListener('input', () => kwCount(kn.value.trim(), $('#kw-c'))); }
  $('#kw-add')?.addEventListener('click', () => { const on = [...extra.entries()].find(([, v]) => v.src === sel);
    if (on) extra.delete(on[0]); else { const nm = $('#kw-n').value.trim(); if (!nm) { $('#kw-n').focus(); return; }
      extra.set('kw:' + nm, { k: `키워드 '${nm}'`, v: '추가', e: '', when: 'night', src: sel, name: nm }); }
    why(); render(); });
}

const list = () => [...extra.entries()].map(([key, v]) => ({ key, ...v }));
const render = saveFlow({ list, onSave: async (l) => {
  for (const x of l) {
    if (x.key === 'weights') await api('rank', { method: 'PUT', body: { mode: 'weighted', weights: x.w } });
    else if (x.word) { const k = await api('keywords'); await api('exclude', { method: 'PUT', body: { add: k.exclude.add, remove: [...new Set([...k.exclude.remove, x.word])] } }); }
    else if (x.name) await api('keywords', { method: 'POST', body: { name: x.name } });
  }
  const wt = extra.get("weights")?.w; if (wt) { w = { ...wt }; $("#why-b")._cache = {}; }
  extra.clear(); why();
}, });

$('#q').value = qs.get('q') ?? '';
if (qs.get('f')) filt = qs.get('f');
search();
})();
