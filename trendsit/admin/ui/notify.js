// 알림: 기기 등록(/admin/push/api/*), 알림 항목(PUT /admin/api/notify), 시험 알림
(async () => {
const { api, esc, $, dot, saveFlow, toast, loadWhen } = window.ADM;
const P = '/admin/push';
let N, subs = [];
try { [N] = await Promise.all([api('notify'), loadWhen()]); } catch (e) { $('#devs').innerHTML = `<li><p class="bp err">불러오기 실패: ${esc(e.message)}</p></li>`; return; }
$('#nt-b').textContent = `${N.when.weeklyLabel} 브리핑`;
const supported = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const standalone = () => navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;
const ios = /iPhone|iPad/.test(navigator.userAgent);
if (!supported()) $('#d-note').textContent = ios && !standalone() ? 'iPhone: 홈 화면에 추가한 앱에서 등록' : '이 브라우저는 알림 미지원';
const u8 = (b64) => { const s = (b64 + '==='.slice((b64.length + 3) % 4)).replace(/-/g, '+').replace(/_/g, '/'); const r = atob(s); return Uint8Array.from(r, (c) => c.charCodeAt(0)); };

async function loadDevs() {
  try { subs = (await api(`${P}/api/subscriptions`)).subscriptions || []; } catch { subs = []; }
  $('#d-n').textContent = subs.length;
  $('#devs').innerHTML = subs.length ? subs.map((d) => `<li><div class="alr"><div><div class="n">${esc(d.label)}</div><div class="m">${esc(d.host)}${dot}${esc((d.created_at || '').slice(0, 10))}</div></div>
    <button class="btn sm quiet" type="button" data-rm="${esc(d.id)}">삭제</button></div></li>`).join('') : '<li><p class="bp note pt2">등록 기기 없음</p></li>';
  $('#test').disabled = !subs.length;
  $('#test-n').textContent = subs.length ? `${subs.length}대` : '';
  draw();
}
$('#devs').addEventListener('click', async (e) => { const b = e.target.closest('[data-rm]'); if (!b) return; b.disabled = true;
  try { await api(`${P}/api/unsubscribe`, { method: 'POST', body: { id: b.dataset.rm } }); toast('삭제 완료'); } catch (err) { toast(`삭제 실패: ${err.message}`); }
  loadDevs(); });
$('#reg').addEventListener('click', async () => {
  if (!supported()) { toast($('#d-note').textContent || '알림 미지원'); return; }
  if (!N.vapid_key) { toast('알림 키 없음'); return; }
  try {
    const perm = await Notification.requestPermission();
    if (perm !== 'granted') { toast('알림 권한 거부됨'); return; }
    await navigator.serviceWorker.register('/sw.js', { scope: '/' });
    const reg = await navigator.serviceWorker.ready;
    const sub = (await reg.pushManager.getSubscription()) || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: u8(N.vapid_key) });
    await api(`${P}/api/subscribe`, { method: 'POST', body: { subscription: sub.toJSON(), label: ios ? 'iPhone' : '브라우저' } });
    toast('등록 완료'); loadDevs();
  } catch (err) { toast(`등록 실패: ${err.message}`); }
});
$('#code').addEventListener('click', async () => {
  try { const j = await api(`${P}/api/code`, { method: 'POST', body: {} });
    $('#code-v').hidden = false; $('#code-v').textContent = `코드 ${j.code} · ${new Date(j.expires * 1000).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })}까지 · ${location.host}${P}/claim/`; }
  catch (err) { toast(`발급 실패: ${err.message}`); }
});
$('#test').addEventListener('click', async () => {
  try { const j = await api(`${P}/api/test`, { method: 'POST', body: {} }); toast(j.sent ? `시험 알림 ${j.sent}대 발송` : `발송 실패 ${j.failed || 0}건`); } catch (err) { toast(`발송 실패: ${err.message}`); }
});

const AL = [['on_publish', '브리핑 발행', '월요일 발행 완료 시'], ['on_nightly_failure', '밤 실행 실패', '일부 실패·실패 시']];
const val = { on_publish: N.on_publish, on_nightly_failure: N.on_nightly_failure }, saved = { ...val };
function draw() {
  const none = !subs.length;
  $('#al').innerHTML = AL.map(([k, l, h]) => `<li><div class="alr"><div><div class="n">${l}</div><div class="m">${none && !val[k] ? '기기 등록 후 사용 가능' : h}</div></div>
    <button class="sw" type="button" role="switch" data-k="${k}" aria-checked="${val[k]}" aria-label="${l}"${none && !val[k] ? ' disabled' : ''}><span class="t">${val[k] ? '사용' : '사용 안 함'}</span><i></i></button></div></li>`).join('');
  render?.();
}
$('#al').addEventListener('click', (e) => { const s = e.target.closest('.sw'); if (!s || s.disabled) return; val[s.dataset.k] = !val[s.dataset.k]; draw(); });
const list = () => AL.filter(([k]) => saved[k] !== val[k]).map(([k, l]) => ({ key: 'push:' + k, k: `알림 '${l}'`, v: val[k] ? '사용' : '사용 안 함', when: 'night' }));
let render = null;
render = saveFlow({ list, onSave: async () => {
  const body = Object.fromEntries(AL.filter(([k]) => saved[k] !== val[k]).map(([k]) => [k, val[k]]));
  await api('notify', { method: 'PUT', body }); Object.assign(saved, val); draw();
} });
loadDevs();
})();
