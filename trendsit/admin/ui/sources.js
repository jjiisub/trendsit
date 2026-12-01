// 소스: 주소 → 시험 수집 → 유형 판별 → 등록, 수집 중인 소스 사용·사용 안 함
(async () => {
const { api, esc, $, n, dot, saveFlow, toast, loadWhen, motion } = window.ADM;
const TYPE = { feed_full: 'RSS 전문', feed_summary: 'RSS + 원문 추출', feed_title: 'RSS 제목 + 원문 추출', list_origin: '전용 수집기', arxiv: 'arXiv',
  hackernews: 'Hacker News', youtube_channel: '유튜브 채널', github_trending: 'GitHub 트렌딩', github_releases: 'GitHub 릴리스' };
let D, C;
try { [D, C] = await Promise.all([api('sources'), api('sources/candidates'), loadWhen()]); }
catch (e) { $('#srcs').innerHTML = `<li><p class="bp err">불러오기 실패: ${esc(e.message)}</p></li>`; return; }
$('#s-k').textContent = D.week ? '지난주 건수' : '';
const srcs = D.sources.filter((s) => !s.fixed).map((s) => ({ ...s, on: s.enabled, saved: s.enabled, pr: s.priority || 'normal', prSaved: s.priority || 'normal' }));
const PR = [['low', '낮음'], ['normal', '보통'], ['high', '높음']], PRN = Object.fromEntries(PR);
const fixed = D.sources.filter((s) => s.fixed);
const last = (s) => s.last_fetch ? `${s.last_fetch.day.slice(5).replace('-', '/')} ${s.last_fetch.status === 'ok' ? '정상' : '오류'}` : '';
const cnt = (s) => s.week ? `${s.week.n}건${s.week.late ? ` · 발행 후 수집 ${s.week.late}` : ''} · 통과 ${s.week.pass}` : '0건';
function draw() {
  $('#s-n').textContent = srcs.filter((s) => s.on).length;
  $('#srcs').innerHTML = srcs.map((s, i) => `<li class="${s.on !== s.saved || s.pr !== s.prSaved ? 'held' : ''}"><div class="srow${s.on ? '' : ' off'}"><div><div class="n">${esc(s.name)}</div>
      <div class="m">${esc(TYPE[s.type] || s.type)}${dot}${cnt(s)}${last(s) ? dot + last(s) : ''}</div></div>
      <button class="sw" type="button" role="switch" data-i="${i}" aria-checked="${s.on}" aria-label="${esc(s.name)}"><span class="t">${s.on ? '사용' : '사용 안 함'}</span><i></i></button>
      <div class="prio" role="group" aria-label="${esc(s.name)} 우선순위"><span class="lbl">우선순위</span>${PR.map(([v, l]) => `<button type="button" data-p="${i}" data-v="${v}" aria-pressed="${s.pr === v}">${l}</button>`).join('')}</div></div></li>`).join('')
    + fixed.map((s) => `<li><div class="srow"><div><div class="n">${esc(s.name)}</div><div class="m">${[s.tracked ? `레포 ${s.tracked.length}개` : '', s.week ? `${s.week.n}건` : '', last(s)].filter(Boolean).join(' · ') || '기본 소스'}</div></div></div></li>`).join('');
  const off = srcs.filter((s) => !s.on && s.saved), lost = off.reduce((a, s) => a + (s.week?.n || 0), 0);
  $('#s-eff').textContent = off.length ? `지난주 기준 −${lost}건` : '';
  render?.();
}
$('#srcs').addEventListener('click', (e) => { const p = e.target.closest('[data-p]'); if (p) { srcs[+p.dataset.p].pr = p.dataset.v; draw(); return; }
  const s = e.target.closest('.sw'); if (!s) return; const x = srcs[+s.dataset.i]; x.on = !x.on; draw(); });

// ── 시험 수집: POST /admin/api/sources/probe → 등록: POST /admin/api/sources {probe_id}
let probe = null;
$('#pf').addEventListener('submit', async (e) => {
  e.preventDefault(); const u = $('#u').value.trim(); if (!u) { $('#u').focus(); return; }
  $('#pr').innerHTML = '<p class="busy"><i aria-hidden="true"></i>시험 수집 중</p>';
  try { probe = await api('sources/probe', { method: 'POST', body: { url: u } }); card(); }
  catch (err) { probe = null; $('#pr').innerHTML = `<p class="err">${esc(err.message)}</p>`; }
});
function card() {
  const r = probe.result, ok = r.registrable, items = (r.items || []).slice(0, 5);
  const sug = r.suggested?.video || r.suggested || {}, name = sug.name || '';
  const facts = [r.feed_entries ? `글 ${r.feed_entries}` : '', r.est_per_day_capped != null ? `하루 약 ${r.est_per_day_capped.toFixed(1)}건` : '',
    r.keyword_pass_rate != null ? `키워드 통과 ${Math.round(r.keyword_pass_rate * 100)}%` : ''].filter(Boolean);
  $('#pr').innerHTML = `<div class="pc"><div class="pc-h"><span class="pc-t">${esc(TYPE[r.type] || r.type || '판별 불가')}</span><span class="pc-v${ok ? '' : ' no'}">${ok ? '등록 가능' : '등록 불가'}</span></div>
    <p class="pc-u">${esc(r.feed_url || r.final_url || r.input_url)}</p>
    ${ok ? '' : `<p class="pc-w">${esc((r.reasons || []).join(' · '))}</p>`}
    ${facts.length ? `<p class="pc-f">${facts.map(esc).join(dot)}</p>` : ''}${(r.warnings || []).length ? `<p class="pc-warn">${esc(r.warnings.join(' · '))}</p>` : ''}
    ${items.length ? `<ul class="pc-r">${items.map((x) => `<li><span class="d">${esc((x.published || '').slice(5, 10).replace('-', '/'))}</span><span>${esc(x.title || x.url)}</span><span class="${x.keyword_pass ? 'ok' : 'no'}">${x.keyword_pass ? '통과' : '제외'}</span></li>`).join('')}</ul>` : ''}
    ${ok ? `<div class="pc-k"><label>이름<input class="inp" id="p-name" value="${esc(name)}" maxlength="80"></label></div>` : ''}
    <div class="pc-a">${ok ? '<button class="btn pri" type="button" id="reg">등록</button><button class="btn quiet" type="button" id="cancel">취소</button>' : '<button class="btn" type="button" id="cancel">닫기</button>'}</div></div>`;
  $('#cancel').addEventListener('click', () => { $('#pr').innerHTML = ''; probe = null; $('#u').focus(); });
  $('#reg')?.addEventListener('click', async (e) => {
    e.currentTarget.disabled = true;
    try { const body = { probe_id: probe.probe_id }; const nm = $('#p-name')?.value.trim(); if (nm && nm !== name) body.name = nm;
      await api('sources', { method: 'POST', body }); toast(`등록 완료 · ${window.ADM.WHEN.night}`); setTimeout(() => location.reload(), 700); }
    catch (err) { toast(`등록 실패: ${err.message}`); e.currentTarget.disabled = false; }
  });
}

// ── 추천 소스(config/sources.candidates.yaml): 누르면 주소가 입력칸에
$('#c-n').textContent = C.candidates.length;
$('#cl').innerHTML = C.candidates.map((c, i) => `<li><div class="srow"><div><div class="n">${esc(c.name)}</div><div class="m">${esc(TYPE[c.fetch] || c.fetch)}</div></div>
  ${c.url ? `<button class="btn sm" type="button" data-c="${i}">시험 수집</button>` : ''}</div></li>`).join('');
$('#cl').addEventListener('click', (e) => { const b = e.target.closest('[data-c]'); if (!b) return; $('#u').value = C.candidates[+b.dataset.c].url;
  $('#pf').requestSubmit(); $('#pf').scrollIntoView({ behavior: motion ? 'smooth' : 'auto', block: 'center' }); });

const list = () => [...srcs.filter((s) => s.on !== s.saved).map((s) => ({ key: 'src:' + s.id, k: `소스 '${s.name}'`, v: s.on ? '사용' : '사용 안 함', e: !s.on && s.week?.n ? `지난주 기준 −${s.week.n}건` : '', when: 'night' })),
  ...srcs.filter((s) => s.pr !== s.prSaved).map((s) => ({ key: 'pr:' + s.id, k: `소스 '${s.name}' 우선순위`, v: `${PRN[s.prSaved]} → ${PRN[s.pr]}`, e: '가중치 정렬에 반영', when: 'week' }))];
let render = null;
render = saveFlow({ list, onSave: async () => {
  for (const s of srcs.filter((x) => x.on !== x.saved || x.pr !== x.prSaved)) {
    const body = {}; if (s.on !== s.saved) body.enabled = s.on; if (s.pr !== s.prSaved) body.priority = s.pr;
    await api(`sources/${encodeURIComponent(s.id)}`, { method: 'PATCH', body }); s.saved = s.on; s.prSaved = s.pr; }
  draw();
} });
draw();
const qs = new URLSearchParams(location.search);
if (qs.get('u')) { $('#u').value = qs.get('u'); $('#pf').requestSubmit(); }
if (qs.get('c') === '1') $('#cands').open = true;
})();
