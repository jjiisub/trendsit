// 소스: 주소 → 시험 수집 → 유형 판별 → 등록, 수집 중인 소스 사용·사용 안 함
(async () => {
const { api, esc, $, n, dot, saveFlow, toast, loadWhen, motion, failed, keepFocus, failMsg } = window.ADM;
const TYPE = { feed_full: '피드', feed_summary: '피드', feed_title: '피드', list_origin: '사이트', arxiv: 'arXiv',
  hackernews: 'Hacker News', youtube_channel: '유튜브 채널', github_trending: 'GitHub 트렌딩', github_releases: 'GitHub 릴리스' };
const typeName = (t) => TYPE[t] || '기타';
// 시험 수집 등록 불가 사유: 원문(내부 설명)을 짧은 라벨로
const reason = (rs) => { const t = (rs || []).join(' ');
  return /이미|duplicate|중복/.test(t) ? '이미 등록됨' : /403|401|robots|차단/.test(t) ? '접근 차단' : /피드|feed|rss/i.test(t) ? '피드 없음'
    : /글 0|항목 0|비어/.test(t) ? '글 없음' : '지원하지 않는 주소'; };
let D, C;
try { [D, C] = await Promise.all([api('sources'), api('sources/candidates'), loadWhen()]); }
catch (e) { failed(e); return; }
$('#s-k').textContent = '';
const srcs = D.sources.filter((s) => !s.fixed).map((s) => ({ ...s, on: s.enabled, saved: s.enabled, pr: s.priority || 'normal', prSaved: s.priority || 'normal' }));
const PR = [['low', '낮음'], ['normal', '보통'], ['high', '높음']], PRN = Object.fromEntries(PR);
const fixed = D.sources.filter((s) => s.fixed);
const last = (s) => s.last_fetch ? `<span class="nb">${+s.last_fetch.day.slice(5, 7)}/${+s.last_fetch.day.slice(8, 10)} ${s.last_fetch.status === 'ok' ? '정상' : '오류'}</span>` : '';
const cnt = (s) => s.week ? `지난주 ${s.week.n}건${s.week.late ? `${dot}발행 후 수집 ${s.week.late}건` : ''}${dot}통과 ${s.week.pass}건` : s.last_fetch ? '지난주 0건' : '수집 전';
// 갈래(설정 kind): 화면이 길어지지 않게 갈래마다 접음. 세 폭 같은 모양, 바꾼 줄이 있는 갈래는 펼침
const GR = [['primary', '공식 블로그'], ['curation', '큐레이션·커뮤니티'], ['news', '뉴스'], ['video', '영상'], ['etc', '기타']];
const gOf = (s) => s.channel === 'video' ? 'video' : GR.some(([k]) => k === s.kind) ? s.kind : 'etc';
const opened = new Set();
const grp = (k, l, sum, body, open) => `<li class="grp"><details class="fold sg" data-g="${k}"${open ? ' open' : ''}><summary><span class="sg-t"><span class="n">${l}</span><span class="m">${sum}</span></span><span class="chev" aria-hidden="true"></span></summary><ul class="lst">${body}</ul></details></li>`;
function draw() {
  const on = srcs.filter((s) => s.on).length;
  $('#s-n').textContent = on === srcs.length ? `${on}곳` : `사용 ${on}곳 / ${srcs.length}곳`;
  const row = (s, i) => `<li class="${s.on !== s.saved || s.pr !== s.prSaved ? 'held' : ''}"><div class="srow${s.on ? '' : ' off'}"><div><div class="n">${esc(s.name)}</div>
      <div class="m">${esc(typeName(s.type))}${dot}${cnt(s)}${last(s) ? dot + last(s) : ''}</div></div>
      <button class="sw" type="button" role="switch" data-i="${i}" aria-checked="${s.on}" aria-label="${esc(s.name)}"><span class="t">${s.on ? '사용' : '사용 안 함'}</span><i></i></button>
      <div class="prio" role="group" aria-label="${esc(s.name)} 우선순위"><span class="lbl">우선순위</span>${PR.map(([v, l]) => `<button type="button" data-p="${i}" data-v="${v}" aria-pressed="${s.pr === v}">${l}</button>`).join('')}</div></div></li>`;
  const groups = GR.map(([k, l]) => [k, l, srcs.map((s, i) => [s, i]).filter(([s]) => gOf(s) === k)]).filter((g) => g[2].length);
  keepFocus($('#srcs'), () => { $('#srcs').innerHTML = groups.map(([k, l, xs]) => {
    const off = xs.filter(([s]) => !s.on).length, wk = xs.reduce((a, [s]) => a + (s.week?.n || 0), 0), fresh = xs.every(([s]) => !s.week && !s.last_fetch);
    const sum = [`${xs.length}곳`, off ? `사용 안 함 ${off}곳` : '', fresh ? '수집 전' : `지난주 ${wk}건`].filter(Boolean).join(dot);
    return grp(k, l, sum, xs.map(([s, i]) => row(s, i)).join(''), opened.has(k) || xs.some(([s]) => s.on !== s.saved || s.pr !== s.prSaved));
  }).join('') + (fixed.length ? grp('github', 'GitHub', `${fixed.length}곳`, fixed.map((s) => `<li><div class="srow"><div><div class="n">${esc(s.name)}</div><div class="m">${[s.tracked ? `추적 레포 ${s.tracked.length}개` : '', s.week ? `지난주 ${s.week.n}건` : '', last(s)].filter(Boolean).join(dot) || '고정 소스'}</div></div></div></li>`).join(''), opened.has('github')) : ''); });
  const off = srcs.filter((s) => !s.on && s.saved), lost = off.reduce((a, s) => a + (s.week?.n || 0), 0);
  $('#s-eff').textContent = off.length ? `지난주 기준 −${lost}건` : '';
  render?.();
}
$('#srcs').addEventListener('toggle', (e) => { const g = e.target.dataset?.g; if (g) { if (e.target.open) opened.add(g); else opened.delete(g); } }, true);
$('#srcs').addEventListener('click', (e) => { const p = e.target.closest('[data-p]'); if (p) { srcs[+p.dataset.p].pr = p.dataset.v; draw(); return; }
  const s = e.target.closest('.sw'); if (!s) return; const x = srcs[+s.dataset.i]; x.on = !x.on; draw(); });

// ── 시험 수집: POST /admin/api/sources/probe → 등록: POST /admin/api/sources {probe_id}
let probe = null, pseq = 0;
$('#pf').addEventListener('submit', async (e) => {
  e.preventDefault(); const u = $('#u').value.trim(), btn = $('#pf button');
  if (!u) { $('#pr').innerHTML = ''; $('#u').focus(); return; }
  if (btn.disabled) return; btn.disabled = true; const my = ++pseq;
  $('#pr').innerHTML = '<p class="busy"><i aria-hidden="true"></i>시험 수집 중</p>';
  try { const r = await api('sources/probe', { method: 'POST', body: { url: u } }); if (my === pseq) { probe = r; card(); } }
  catch (err) { if (my === pseq) { probe = null; $('#pr').innerHTML = `<p class="err">${esc(err.status === 422 || err.status === 429 ? err.message : '시험 수집 실패')}</p>`; } }
  finally { btn.disabled = false; }
});
function card() {
  const r = probe.result, ok = r.registrable, items = (r.items || []).slice(0, 5);
  const sug = r.suggested?.video || r.suggested || {}, name = sug.name || '';
  const facts = [r.feed_entries ? `글 ${r.feed_entries}건` : '', r.est_per_day_capped != null ? `하루 약 ${r.est_per_day_capped.toFixed(1)}건` : '',
    r.keyword_pass_rate != null ? `키워드 통과 ${Math.round(r.keyword_pass_rate * 100)}%` : ''].filter(Boolean);
  $('#pr').innerHTML = `<div class="pc"><div class="pc-h"><span class="pc-t">${esc(r.type ? typeName(r.type) : '판별 불가')}</span><span class="pc-v${ok ? '' : ' no'}">${ok ? '등록 가능' : '등록 불가'}</span></div>
    <p class="pc-u">${esc(r.feed_url || r.final_url || r.input_url)}</p>
    ${ok ? '' : `<p class="pc-w">${esc(reason(r.reasons))}</p>`}
    ${facts.length ? `<p class="pc-f">${facts.map(esc).join(dot)}</p>` : ''}
    ${items.length ? `<ul class="pc-r">${items.map((x) => `<li><span class="d">${esc((x.published || '').slice(5, 10).replace('-', '/'))}</span><span>${esc(x.title || x.url)}</span><span class="${x.keyword_pass ? 'ok' : 'no'}">${x.keyword_pass ? '통과' : '제외'}</span></li>`).join('')}</ul>` : ''}
    ${ok ? `<div class="pc-k"><label>이름<input class="inp" id="p-name" value="${esc(name)}" maxlength="80"></label></div>` : ''}
    <div class="pc-a">${ok ? '<button class="btn pri" type="button" id="reg">등록</button><button class="btn quiet" type="button" id="cancel">취소</button>' : '<button class="btn" type="button" id="cancel">닫기</button>'}</div></div>`;
  $('#cancel').addEventListener('click', () => { $('#pr').innerHTML = ''; probe = null; $('#u').focus(); });
  $('#reg')?.addEventListener('click', async (e) => {
    e.currentTarget.disabled = true;
    try { const body = { probe_id: probe.probe_id }; const nm = $('#p-name')?.value.trim(); if (nm && nm !== name) body.name = nm;
      await api('sources', { method: 'POST', body }); toast(`등록 완료 · ${window.ADM.WHEN.night}`); setTimeout(() => location.reload(), 700); }
    catch (err) { toast(failMsg(err).replace('저장', '등록')); e.currentTarget.disabled = false; }
  });
}

// ── 추천 소스(config/sources.candidates.yaml): 누르면 주소가 입력칸에
$('#c-n').textContent = C.candidates.length;
$('#cl').innerHTML = C.candidates.map((c, i) => `<li><div class="srow"><div><div class="n">${esc(c.name)}</div><div class="m">${esc(typeName(c.fetch))}</div></div>
  ${c.url ? `<button class="btn sm" type="button" data-c="${i}">시험 수집</button>` : ''}</div></li>`).join('');
$('#cl').addEventListener('click', (e) => { const b = e.target.closest('[data-c]'); if (!b) return; $('#u').value = C.candidates[+b.dataset.c].url;
  $('#pf').requestSubmit(); $('#pf').scrollIntoView({ behavior: motion ? 'smooth' : 'auto', block: 'center' }); });

const list = () => [...srcs.filter((s) => s.on !== s.saved).map((s) => ({ key: 'src:' + s.id, k: `소스 '${s.name}'`, v: s.on ? '사용' : '사용 안 함', e: !s.on && s.week?.n ? `지난주 기준 −${s.week.n}건` : '', when: 'night' })),
  ...srcs.filter((s) => s.pr !== s.prSaved).map((s) => ({ key: 'pr:' + s.id, k: `소스 '${s.name}' 우선순위`, v: `${PRN[s.prSaved]} → ${PRN[s.pr]}`, e: '정렬 직접 설정일 때 반영', when: 'week' }))];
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
