// 관리 화면 공용 스크립트(의존성 없음). 저장은 /admin/api/*(다음 실행부터 적용, 화면에서 LLM 호출 없음)
(() => {
const TOKEN = document.querySelector('meta[name="admin-token"]').content;
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const $ = (s, r = document) => r.querySelector(s);
const motion = matchMedia('(prefers-reduced-motion: no-preference)').matches;
const n = (x) => Number(x).toLocaleString('ko-KR');
const dot = '<span class="dot" aria-hidden="true"></span>';
const dots = (s) => esc(s).split(' · ').join(dot);   // 서버·목록 문구의 " · "를 그린 점으로(DESIGN 5장)

class ApiErr extends Error { constructor(status, body) { super(body.error || `오류 ${status}`); this.status = status; this.body = body; } }
async function api(path, { method = 'GET', body } = {}) {
  const opt = { method, headers: { 'X-Admin-Token': TOKEN }, credentials: 'same-origin' };
  if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  let r;
  try { r = await fetch(path.startsWith('/') ? path : '/admin/api/' + path, opt); }
  catch { throw new ApiErr(0, { error: '연결 끊김 · 새로고침 필요' }); }   // Access 만료면 교차 출처 이동으로 여기로 옴
  if (r.status === 401) throw new ApiErr(401, { error: '로그인 만료 · 새로고침 필요' });
  if (!(r.headers.get('content-type') || '').includes('application/json')) throw new ApiErr(r.status, { error: '응답 오류 · 새로고침 필요' });
  const j = await r.json().catch(() => null);
  if (j === null) throw new ApiErr(r.status, { error: '응답 오류' });
  if (!r.ok) throw new ApiErr(r.status, j);
  return j;
}
// 저장 실패 문구: 규칙 위반(409·422)이면 서버의 짧은 이유, 그 밖은 일반 문구
const failMsg = (e) => (e.status === 409 || e.status === 422) ? `저장 실패 · ${e.message}` : (e.status === 0 || e.status === 401 || e.status === 200) ? e.message : '저장 실패';

// 첫 데이터를 못 받으면 본문 대신 한 줄과 다시 시도(조작 요소를 남기지 않음)
function failed(e) {
  const m = document.querySelector('main'), h = m.querySelector('h1')?.outerHTML || '';
  m.innerHTML = `<div class="ah">${h}</div><section class="bd mt0"><div class="bp"><p class="err">불러오기 실패${e && (e.status === 0 || e.status === 401) ? ` · ${esc(e.message)}` : ''}</p><button class="btn" type="button" id="retry">다시 시도</button></div></section>`;
  m.querySelector('#retry').addEventListener('click', () => location.reload());
  document.querySelector('.savebar')?.remove();
}

// 목록을 다시 그릴 때 초점 유지: 초점이 있던 요소의 data-* 로 다시 찾는다
function keepFocus(root, fn) {
  const a = document.activeElement, inside = a && root.contains(a);
  const sel = inside ? [...a.attributes].filter((x) => x.name.startsWith('data-')).map((x) => `[${x.name}="${CSS.escape(x.value)}"]`).join('') : '';
  fn();
  if (inside && sel) root.querySelector(a.tagName.toLowerCase() + sel)?.focus();
}

// CSP(style-src 'self'): HTML의 style 속성 대신 data-flex·data-w·data-l을 그린 뒤 여기서 칠한다
function paint(root = document) {
  root.querySelectorAll('[data-flex]').forEach((e) => { e.style.flex = e.dataset.flex; });
  root.querySelectorAll('[data-w]').forEach((e) => { e.style.width = e.dataset.w + '%'; });
  root.querySelectorAll('[data-l]').forEach((e) => { e.style.left = e.dataset.l + '%'; });
}

let WHEN = { night: '다음 밤 실행부터', week: '다음 발행부터' }, when = null;
async function loadWhen(got) { // got: 이미 부른 api('notify') 약속(같은 요청을 두 번 보내지 않게)
  try { const j = await (got || api('notify')); when = j.when; WHEN = { night: `${when.nightly} 실행부터`, week: `${when.weekly} 발행부터` }; } catch { /* 문구만 일반형 */ }
  return when;
}

function toast(s) {
  let t = $('.toast');
  if (!t) { t = document.createElement('div'); t.className = 'toast'; t.setAttribute('role', 'status'); document.body.append(t); }
  t.textContent = s; requestAnimationFrame(() => t.classList.add('on'));
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('on'), 2800);
}

// 시트: 손잡이에서 끌어내려 닫기(터치). 공개 화면 시트와 같은 문법
function drag(sh) {
  let y0 = null, dy = 0;
  sh.addEventListener('pointerdown', (e) => {
    if (e.pointerType !== 'touch' || sh.scrollTop > 0 || e.clientY - sh.getBoundingClientRect().top > 56) return;
    y0 = e.clientY; dy = 0; sh.style.transition = 'none';
  });
  sh.addEventListener('pointermove', (e) => { if (y0 === null) return; dy = Math.max(0, e.clientY - y0); sh.style.translate = `0 ${dy}px`; });
  const end = () => { if (y0 === null) return; y0 = null; sh.style.transition = ''; sh.style.translate = ''; if (dy > 120) sh.hidePopover(); };
  sh.addEventListener('pointerup', end); sh.addEventListener('pointercancel', end);
}

// 저장 막대 + 확인 시트. list() = [{key,k,v,e,when}], onSave(list) = API 호출(async). note() = 시트에 덧붙일 문단(선택)
function saveFlow({ list, onSave, sum = null, note = null }) {
  const bar = document.createElement('div');
  bar.className = 'savebar'; bar.hidden = true;
  bar.innerHTML = `<div class="savebar-in" role="region" aria-label="저장 전 변경"><span class="c" id="sb-c"></span><span class="w" id="sb-w"></span>
    <button class="btn pri" type="button" popovertarget="confirm">저장</button></div>`;
  document.body.append(bar);
  const sh = document.createElement('div');
  sh.className = 'sheet'; sh.id = 'confirm'; sh.setAttribute('popover', ''); sh.setAttribute('aria-labelledby', 'cf-h');
  sh.innerHTML = `<div class="sheet-h"><h2 id="cf-h">변경 내용 확인</h2><button class="sheet-x" type="button" popovertarget="confirm" popovertargetaction="hide" aria-label="닫기"><span class="x-i"></span></button></div>
    <ul class="chg" id="cf-l"></ul><p class="when" id="cf-w"></p><p class="note cf-n" id="cf-n" hidden></p>
    <div class="sheet-a"><button class="btn quiet" type="button" popovertarget="confirm" popovertargetaction="hide">취소</button><button class="btn pri" type="button" id="cf-ok">저장</button></div>`;
  document.body.append(sh);
  drag(sh);
  let saved = false;
  // 막대가 처음 나타날 때 방금 누른 조작이 막대 밑에 깔리면 그만큼 올림(− / + 연타가 "저장"을 누르지 않게)
  let hit = null;
  const downs = [];   // 최근 누름 두 번(자리·시각): 같은 자리 연타 판별
  addEventListener('pointerdown', (e) => { const t = e.target.closest?.('button, [role=slider], input, a'); hit = t && !bar.contains(t) ? { r: t.getBoundingClientRect(), at: Date.now() } : null;
    downs.push({ x: e.clientX, y: e.clientY, t: Date.now(), el: e.target }); if (downs.length > 2) downs.shift(); }, true);
  // 같은 자리 연타(1.2초 안, 24px 안)는 막대 "저장"과 시트 "저장"으로 받지 않음: 손가락이 그대로인 채 − / +를 계속 누르면
  // 나타난 막대 → 열린 시트의 저장이 차례로 눌려 저장까지 되던 것(12/2). 다른 자리에서 누르거나 잠깐 쉬면 그대로 동작
  // 손가락 누름(e.detail > 0)만 본다. 키보드로 누른 것은 그대로. box: 이 누름이 그 안에서 시작해야 함(−/+를 누르는 사이 막대가 떠서
  // 손을 뗄 때 막대가 눌리는 경우 — Chromium 터치)
  const repeatTap = (e, box) => { if (!e || e.detail === 0 || !downs.length) return false; const b = downs[downs.length - 1], a = downs[downs.length - 2];
    if (!box.contains(b.el)) return true;
    return !!a && Date.now() - b.t < 1000 && b.t - a.t < 1200 && Math.hypot(a.x - b.x, a.y - b.y) < 24; };
  const unhide = () => {
    const r = hit && Date.now() - hit.at < 1500 ? hit.r : document.activeElement && !bar.contains(document.activeElement) && document.activeElement !== document.body ? document.activeElement.getBoundingClientRect() : null;
    const top = bar.firstElementChild.getBoundingClientRect().top;
    if (r && r.bottom > top - 8 && r.top < innerHeight) scrollBy(0, r.bottom - top + 16);
  };
  bar.addEventListener('click', (e) => { if (repeatTap(e, bar)) { e.preventDefault(); e.stopPropagation(); } }, true);
  const render = () => {
    const l = list(), was = bar.hidden;
    bar.hidden = !l.length; document.body.classList.toggle('has-bar', !!l.length);
    if (was && !bar.hidden) unhide();
    $('#sb-c').textContent = `변경 ${l.length}건`;
    const ws = [...new Set(l.map((x) => x.when))];
    $('#sb-w').textContent = (sum && sum()) || ws.map((w) => WHEN[w]).join(', ') + ' 적용';
    $('#cf-l').innerHTML = l.map((x) => `<li><span class="k">${esc(x.k)}</span><span class="v">${esc(x.v)}</span>${x.e ? `<span class="e">${dots(x.e)}</span>` : ''}</li>`).join('');
    $('#cf-w').innerHTML = ws.map((w) => w === 'night' ? `<b>${esc(when?.nightly || '다음 밤')}</b> 실행부터 적용`
      : `<b>${esc(when?.weekly || '다음 월요일')}</b> 발행부터 적용`).join('<br>');
    const nt = note && note(l); $('#cf-n').hidden = !nt; $('#cf-n').textContent = nt || '';
  };
  $('#cf-ok').addEventListener('click', async (ev) => {
    const l = list(), b = $('#cf-ok'); if (b.disabled || repeatTap(ev, sh)) return; b.disabled = true;
    try { await onSave(l); saved = true; sh.hidePopover(); toast('저장 완료'); }
    catch (e) { toast(failMsg(e)); }
    finally { b.disabled = false; render(); }
  });
  sh.addEventListener('toggle', (e) => { bar.classList.toggle('under', e.newState === 'open'); if (e.newState === 'open') $('#cf-ok').focus(); });
  addEventListener('beforeunload', (e) => { if (list().length && !saved) { e.preventDefault(); e.returnValue = ''; } });
  render();
  return render;
}

// − / + 단추: 누르면 한 번, 길게 누르면 반복(떼면 멈춤). fn(+1|-1)
function stepper(btn, dir, fn) {
  let t1 = null, t2 = null;
  const stop = () => { clearTimeout(t1); clearInterval(t2); t1 = t2 = null; };
  btn.classList.add('step');
  btn.addEventListener('pointerdown', (e) => { if (btn.disabled || e.button > 0) return; e.preventDefault(); fn(dir);
    t1 = setTimeout(() => { t2 = setInterval(() => { if (btn.disabled) stop(); else fn(dir); }, 110); }, 420); });
  ['pointerup', 'pointerleave', 'pointercancel', 'blur'].forEach((ev) => btn.addEventListener(ev, stop));
  btn.addEventListener('contextmenu', (e) => e.preventDefault());
  btn.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fn(dir); } });
}
// 숫자 제한 없이 마지막 호출만 남기는 지연(입력 중 미리보기)
const debounce = (fn, ms = 250) => { let h; return (...a) => { clearTimeout(h); h = setTimeout(() => fn(...a), ms); }; };
const md = (iso) => { const d = new Date(iso); return `${d.getMonth() + 1}/${d.getDate()}(${'일월화수목금토'[d.getDay()]})`; };

window.ADM = { dots, failed, keepFocus, failMsg, stepper, api, ApiErr, esc, $, motion, n, dot, paint, toast, drag, saveFlow, debounce, md, loadWhen, get WHEN() { return WHEN; }, get when() { return when; } };
})();
