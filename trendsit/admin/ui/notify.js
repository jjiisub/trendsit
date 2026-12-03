// 알림: 이 기기 상태(등록됨·등록 안 됨·권한 차단·미지원), 등록 기기(해제·마지막 발송), 알림 항목, 시험 알림
(async () => {
const { api, esc, $, dot, saveFlow, toast, loadWhen, failed, keepFocus, failMsg } = window.ADM;
const P = '/admin/push';
let N, subs = [], removed = [], mine = null;   // mine = 이 기기 구독의 id(서버와 같은 sha256 앞 12자)
try { const n = api('notify'); [N] = await Promise.all([n, loadWhen(n)]); } catch (e) { failed(e); return; }
// 미리보기 = 시험 알림 = 실제 발행 알림(가장 최근 발행 주). 아이폰 모양: 제목 / from 앱 이름 / 본문
if (N.preview) { $('#nt-t').textContent = N.preview.title; $('#nt-b').textContent = N.preview.body; }
const supported = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const standalone = () => navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;
const ios = /iPhone|iPad/.test(navigator.userAgent);
const u8 = (b64) => { const s = (b64 + '==='.slice((b64.length + 3) % 4)).replace(/-/g, '+').replace(/_/g, '/'); const r = atob(s); return Uint8Array.from(r, (c) => c.charCodeAt(0)); };
const sid = async (ep) => [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(ep)))].map((b) => b.toString(16).padStart(2, '0')).join('').slice(0, 12);
const ymd = (s) => s ? `${+s.slice(5, 7)}/${+s.slice(8, 10)}` : '';
async function browserSub() {
  if (!supported()) return null;
  const reg = await navigator.serviceWorker.getRegistration('/'); if (!reg) return null;
  return reg.pushManager.getSubscription();
}

// ── 이 기기
async function drawMe() {
  let st, acts = '';
  if (!supported()) st = ios && !standalone() ? ['미지원', '홈 화면 앱 전용'] : ['미지원', ''];
  else if (Notification.permission === 'denied') st = ['권한 차단', '브라우저 설정 필요'];
  else if (mine && subs.some((d) => d.id === mine)) { st = ['등록됨', '']; acts = '<button class="btn" type="button" id="me-off">이 기기 해제</button>'; }
  else { st = ['등록 안 됨', '']; acts = '<button class="btn pri" type="button" id="reg">이 기기 등록</button>'; }
  $('#me').innerHTML = `<b class="${st[0] === '등록됨' ? 'on' : ''}">${st[0]}</b>${st[1] ? `<span>${esc(st[1])}</span>` : ''}`;
  $('#me-a').innerHTML = acts;
  $('#reg')?.addEventListener('click', register);
  $('#me-off')?.addEventListener('click', () => unregister(mine, true));
}
async function register() {
  if (!N.vapid_key) { toast('알림 설정 오류'); return; }
  try {
    const perm = await Notification.requestPermission();
    if (perm !== 'granted') { toast('알림 권한 거부'); drawMe(); return; }
    await navigator.serviceWorker.register('/sw.js', { scope: '/' });
    const reg = await navigator.serviceWorker.ready;
    const sub = (await reg.pushManager.getSubscription()) || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: u8(N.vapid_key) });
    await api(`${P}/api/subscribe`, { method: 'POST', body: { subscription: sub.toJSON(), label: ios ? (standalone() ? 'iPhone 홈 화면 앱' : 'iPhone Safari') : (/Edg\//.test(navigator.userAgent) ? 'Edge' : /Chrome\//.test(navigator.userAgent) ? 'Chrome' : /Firefox\//.test(navigator.userAgent) ? 'Firefox' : /Safari\//.test(navigator.userAgent) ? 'Safari' : '브라우저') } });
    mine = await sid(sub.endpoint); toast('등록 완료'); load();
  } catch (err) { toast(err.status ? failMsg(err).replace('저장', '등록') : '등록 실패'); }
}
async function unregister(id, here) {
  try {
    await api(`${P}/api/unsubscribe`, { method: 'POST', body: { id } });
    if (here) { const s = await browserSub(); if (s) await s.unsubscribe(); mine = null; }
    toast('해제 완료');
  } catch (err) { toast('해제 실패'); }
  load();
}

// ── 등록 기기
async function load() {
  try { const j = await api(`${P}/api/subscriptions`); subs = j.subscriptions || []; removed = j.removed || []; } catch { subs = []; }
  try { const s = await browserSub(); mine = s ? await sid(s.endpoint) : null; } catch { mine = null; }
  $('#d-n').textContent = subs.length;
  keepFocus($('#devs'), () => { $('#devs').innerHTML = subs.length ? subs.map((d) => `<li><div class="alr"><div><div class="n">${esc(d.label)}${d.id === mine ? ' <span class="me-tag">이 기기</span>' : ''}</div>
    <div class="m">등록 ${ymd(d.created_at)}${dot}${d.last_ok_at ? `마지막 발송 ${ymd(d.last_ok_at)}` : '발송 기록 없음'}${d.last_error ? `${dot}발송 실패 ${ymd(d.last_error.at)}` : ''}</div></div>
    <button class="btn sm quiet" type="button" data-rm="${esc(d.id)}">해제</button></div></li>`).join('') : '<li><p class="bp note pt2">등록 기기 없음</p></li>'; });
  $('#rm-log').hidden = !removed.length;
  $('#rm-log').textContent = removed.length ? `만료 정리 ${removed.length}대` : '';
  $('#test').disabled = !subs.length;
  $('#test-n').textContent = subs.length ? `등록 기기 ${subs.length}대` : '';
  drawMe(); draw();
}
$('#devs').addEventListener('click', (e) => { const b = e.target.closest('[data-rm]'); if (!b) return; b.disabled = true; unregister(b.dataset.rm, b.dataset.rm === mine); });
$('#code').addEventListener('click', async (e) => {
  const b = e.currentTarget; if (b.disabled) return; b.disabled = true;
  try { const j = await api(`${P}/api/code`, { method: 'POST', body: {} });
    $('#code-v').hidden = false; $('#code-v').innerHTML = `코드 ${esc(j.code)}${dot}${new Date(j.expires * 1000).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })}까지`; }
  catch (err) { toast('발급 실패'); }
  finally { b.disabled = false; }
});
$('#test').addEventListener('click', async (e) => {
  const b = e.currentTarget; if (b.disabled) return; b.disabled = true;
  try { const j = await api(`${P}/api/test`, { method: 'POST', body: {} });
    toast(j.sent ? `시험 알림 ${j.sent}대 발송${j.removed ? ` · 만료 ${j.removed}대 정리` : ''}` : `발송 실패${j.removed ? ` · 만료 ${j.removed}대 정리` : ''}`);
    await load(); if (j.sent) $('#test-n').textContent = `시험 알림 보냄 · ${j.sent}대`; }
  catch (err) { toast('발송 실패'); }
  finally { b.disabled = !subs.length; }
});

// ── 알림 항목
const AL = [['on_publish', '브리핑 도착', '매주 월요일 발행 후'], ['on_nightly_failure', '실행 실패', '밤 실행 실패']];
const val = { on_publish: N.on_publish, on_nightly_failure: N.on_nightly_failure }, saved = { ...val };
function draw() {
  const none = !subs.length;
  keepFocus($('#al'), () => { $('#al').innerHTML = AL.map(([k, l, h]) => `<li><div class="alr"><div><div class="n">${l}</div><div class="m">${none && !val[k] ? '등록 기기 없음' : h}</div></div>
    <button class="sw" type="button" role="switch" data-k="${k}" aria-checked="${val[k]}" aria-label="${l}"${none && !val[k] ? ' disabled' : ''}><span class="t">${val[k] ? '사용' : '사용 안 함'}</span><i></i></button></div></li>`).join(''); });
  $('#all-off').hidden = !AL.some(([k]) => val[k]);
  render?.();
}
$('#al').addEventListener('click', (e) => { const s = e.target.closest('.sw'); if (!s || s.disabled) return; val[s.dataset.k] = !val[s.dataset.k]; draw(); });
$('#all-off').addEventListener('click', () => { AL.forEach(([k]) => { val[k] = false; }); draw(); });
const list = () => AL.filter(([k]) => saved[k] !== val[k]).map(([k, l]) => ({ key: 'push:' + k, k: `알림 '${l}'`, v: val[k] ? '사용' : '사용 안 함', when: 'night' }));
let render = null;
render = saveFlow({ list, onSave: async () => {
  const body = Object.fromEntries(AL.filter(([k]) => saved[k] !== val[k]).map(([k]) => [k, val[k]]));
  await api('notify', { method: 'PUT', body }); Object.assign(saved, val); draw();
} });
load();
})();
