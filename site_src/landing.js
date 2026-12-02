/* 소개(/about/)의 유일한 스크립트. 빌드가 소개 문서에만 인라인으로 넣는다(원본 landing/protos/H5 v3 h.js, 2026-12-01 확정).
   꺼져 있으면 시작 화면과 장면 다섯이 세로 문서로 놓이고 스냅만 걸린다(모든 길은 링크). 외부 요청 없음.
   시작 화면(장면 0) = 큰 로고와 로고 아래 한 더미. 한 번 밀면 로고는 머리 워드마크 자리로 줄어 들어가고 더미는 장면 1의 흩어진 조각이 된다.
   밀기·휠·키·화살표 한 번 = 한 장면, 연출은 시간으로 재생. 마지막 장면은 폰 테두리 액자 안의 실제 최신 목록(iframe), 한 번 더 = 액자가 걷히며 목록 문서로. */
(() => {
  const R = document.documentElement, $ = (s) => document.querySelector(s), LIST = $('.go5').href;   // 이어질 목록 = 최신 주차 목록(기본 주소)
  const secs = [...document.querySelectorAll('.sc')], N = secs.length - 1, rm = matchMedia('(prefers-reduced-motion: reduce)');
  // 장면별 연출 시간. 4·5는 경유 상태를 먼저 거친다: 더미가 다발 가운데로 모인 뒤(3b) 알림으로, 알림이 눌린 뒤(4p, 0.2초) 잠금 화면이 위로 걷힌다
  const T = { 1: 1900, 2: 2100, 3: 1300, 4: 1400, 5: 1300 }, VIA = { 4: ['3b', 430], 5: ['4p', 200] }, LIFT = 520;
  const fr = $('.screen iframe'), nx = $('.nx');
  let cur = 0, busy = 0, t0 = 0, dur = 0, queued = 0, tm = [], seq = 0;
  R.classList.add('js', 'step'); R.dataset.s = R.dataset.n = 0;   // 장면 0 = 시작 화면(큰 로고), 1~5 = 소개
  const nv = new URLSearchParams(location.search).get('nav'); if (/^[123bcde]$/.test(nv || '')) R.dataset.nav = nv;   // 진행 표시 비교용(12/2 fix-about2)
  const tl = new URLSearchParams(location.search).get('ttl');   // 제목 비교용(12/2): b = 조금 긴 제목, c = 제목 작게·덧붙임 크게
  if (tl === 'b') document.querySelectorAll('h2[data-b]').forEach((h) => { h.innerHTML = h.dataset.b; }); if (/^[bc]$/.test(tl || '')) R.dataset.ttl = tl;
  const later = (f, ms) => tm.push(setTimeout(f, ms));
  const load = () => { if (!fr.getAttribute('src')) fr.src = LIST; };   // 액자 안: 같은 출처의 실제 목록(누를 수 없음, 누르면 바깥이 목록으로)
  addEventListener('load', () => setTimeout(load, 1500));
  // 폰 화면 자리(4)와 미리 보기 틀 자리(5). 폰 화면은 실제 아이폰 비율(폭:높이 = 9:19.5, 모서리 = 폭의 14%, 2026-12-02 fix-about).
  // 좁으면 글 아래 ~ 조작 줄 위 사이 가운데(높이가 모자라면 폭을 줄여 비율을 지킨다), 넓으면 오른쪽에 세로 폰
  const PR = 9 / 19.5;
  // 조작 줄 윗변. 진행 표시 비교 e(쌓인 꺾쇠를 장면 1~4에도)는 꺾쇠 단추가 점 줄보다 16px 높아 그 윗변(12/2)
  const ctlTop = () => (R.dataset.nav === 'e' ? $('.ctl').offsetTop - 16 : $('.ctl').offsetTop);
  function fit() {
    const W = innerWidth, H = secs[0].firstElementChild.offsetHeight, tx = $('#s4 .tx'), wide = W >= 900;
    let x, y, w, h;
    if (wide) { const av = H - 72 - 100; h = Math.min(H * .74, av); w = h * PR; x = Math.max(0, W / 2 - 800) + Math.min(W, 1600) * .72 - w / 2;   // 가운데 1600px 안의 72%(CSS --o·--v와 같은 식)
      y = 72 + (av - h) / 2 + 6; }   // 머리와 조작 줄 사이 가운데
    else { const top = tx.offsetTop + tx.offsetHeight + 24, av = ctlTop() - 24 - top; w = Math.min(av * PR, W * .62); h = w / PR; x = (W - w) / 2; y = top + (av - h) / 2; }
    const s = Math.max(w / W, h / H), v = { sx: x, sy: y, sw: w, sh: h, sr: w * .14, ix: x + w / 2 - W * s / 2, iy: y, nx: x + w / 2, ny: y + h * .31 };
    // 틀: 위·옆 여백 m, 아래는 안내 한 줄 자리 b. 목록은 폭에 맞춰 줄인다(아래는 잘림)
    const m = +getComputedStyle(R).getPropertyValue('--fm') || 0, b = +getComputedStyle(R).getPropertyValue('--fb') || 0;
    Object.assign(v, { fx: m, fy: m, fw: W - 2 * m, fh: H - m - b, fr: m ? Math.min(28, m * 1.6) : 0 });
    // 좁은 화면: 문구가 길어져 줄이 늘어도 그림이 글 아래로 비켜 서게(장면 2 빛의 띠 --L, 장면 3 다발 가운데 --oy). 조작 줄 위는 넘지 않는다
    if (!wide) { const bot = (id) => { const t = $(id + ' .tx'); return t.offsetTop + t.offsetHeight; }, ct = ctlTop();
      v.L = Math.min(Math.max(H * .5 + 70, bot('#s2') + 116), ct - 152); v.oy = Math.min(Math.max(H * .56, bot('#s3') + 92), ct - 100); }
    else { R.style.removeProperty('--L'); R.style.removeProperty('--oy'); }
    // 큰 로고 → 머리 워드마크: 큰 로고의 놓인 자리(변형 전)에서 워드마크 자리·비율까지
    const wm = $('.wm'), lg = $('.lg'), lc = getComputedStyle(lg), wc = getComputedStyle(wm);
    // 로고는 글꼴 크기를 워드마크 크기(--wmF)까지 줄인다(12/2 fix-about2). 자리는 워드마크 글자 상자의 가운데(소수점까지)
    if (lc.display !== 'none') { const ly = parseFloat(lc.top), wq = wm.getBoundingClientRect();
      Object.assign(v, { lgdx: wq.left + wq.width / 2 - lg.offsetWidth / 2, lgdy: wq.top + wq.height / 2 - ly });   // 로고 줄은 화면 폭 전체(left 0·right 0)라 가운데 = 폭/2
      R.style.setProperty('--wmF', wc.fontSize); }
    for (const k in v) R.style.setProperty('--' + k, v[k].toFixed(1) + 'px');
    R.style.setProperty('--ss', s.toFixed(4)); R.style.setProperty('--fs', ((W - 2 * m) / W).toFixed(4));
  }
  requestAnimationFrame(fit); addEventListener('resize', fit);
  // 시작 화면 → 장면 1: 조각마다 출발 지연을 고른다(2026-12-02 fix-about). 로고 이동과 흩어짐이 같이 시작하되,
  // 20ms마다 로고 글자 상자(가운데 → 워드마크, 같은 곡선으로 줄며 이동)와 조각 상자(출발 → 끝 자리, 조각 곡선)가 겹치지 않는 가장 이른 지연
  const bez = (s) => { const [a, b, c, d] = (s.match(/[\d.]+/g) || [0, 0, 1, 1]).map(Number), f = (t, p, q) => 3 * p * t * (1 - t) ** 2 + 3 * q * t * t * (1 - t) + t ** 3;
    return (x) => { if (x <= 0) return 0; if (x >= 1) return 1; let lo = 0, hi = 1; for (let i = 0; i < 24; i++) { const m = (lo + hi) / 2; if (f(m, a, c) < x) lo = m; else hi = m; } return f((lo + hi) / 2, b, d); }; };
  function scatter() {
    const P = [...document.querySelectorAll('.bits .p')].filter((e) => e.offsetWidth), box = (q) => [q.left, q.top, q.right, q.bottom];
    const a = P.map((e) => box(e.getBoundingClientRect()));
    R.classList.add('meas'); R.dataset.s = 1; const z = P.map((e) => box(e.getBoundingClientRect())); R.dataset.s = 0; void R.offsetHeight; R.classList.remove('meas');
    const cs = getComputedStyle(R), LE = bez(cs.getPropertyValue('--arr')), PE = bez(cs.getPropertyValue('--swing'));
    const L = [...document.querySelectorAll('.lg span:not(.gw), .lg b, .lg .gr')].map((e) => box(e.getBoundingClientRect())).reduce((u, q) => [Math.min(u[0], q[0]), Math.min(u[1], q[1]), Math.max(u[2], q[2]), Math.max(u[3], q[3])]);
    const dx = parseFloat(R.style.getPropertyValue('--lgdx')) || 0, dy = parseFloat(R.style.getPropertyValue('--lgdy')) || 0, k = parseFloat(getComputedStyle($('.wm')).fontSize) / parseFloat(getComputedStyle($('.lg')).fontSize);   // 장면 0에서 재므로 로고는 큰 크기
    const cx = (L[0] + L[2]) / 2, cy = (L[1] + L[3]) / 2, hw = (L[2] - L[0]) / 2 + 6, hh = (L[3] - L[1]) / 2 + 6, G = 12;   // 여유: 로고 6px, 조각 12px(안의 흔들림)
    // 로고 도착 = 마지막 조각이 자리 잡는 때(12/2 fix-about2, "로고 도착이 더 오래 걸려 어색"): 로고는 1.4초 그대로("로고가 너무 빠름"), 조각 쪽을 늦춰
    // 조각 길이 TD를 (로고 길이 - 가장 늦은 출발)로 맞춘다(0.7~1.3초). 길이가 바뀌면 겹치지 않는 지연도 바뀌므로 몇 번 되풀이한다
    const hit = (A, Z, dl, td, T) => { for (let t = 0; t <= T; t += 20) { const p = LE(t / T), s = 1 + (k - 1) * p, x = cx + dx * p, y = cy + dy * p, q = PE((t - dl) / td);
      const l = A[0] + (Z[0] - A[0]) * q - G, tp = A[1] + (Z[1] - A[1]) * q - G, r = A[2] + (Z[2] - A[2]) * q + G, b = A[3] + (Z[3] - A[3]) * q + G;
      if (l < x + hw * s && r > x - hw * s && tp < y + hh * s && b > y - hh * s) return true; } return false; };
    const d0 = P.map((e) => parseFloat(getComputedStyle(e).getPropertyValue('--d')) * 200 || 0);
    const plan = (T, td) => P.map((e, i) => { let dl = d0[i]; while (dl < 1200 && hit(a[i], z[i], dl, td, T)) dl += 20; return dl; });
    let T = 1400, TD = 800, D = plan(T, TD);
    for (let n = 0; n < 5; n++) { const td = Math.min(1300, Math.max(700, T - Math.max(...D))); if (td === TD) break; TD = td; D = plan(T, TD); }
    T = Math.min(1400, Math.max(T, Math.max(...D) + TD));
    P.forEach((e, i) => e.style.setProperty('--tl0', D[i] + 'ms'));
    R.style.setProperty('--lgT', T + 'ms'); R.style.setProperty('--td0', TD + 'ms');
    R.style.setProperty('--tx1', Math.max(600, T - 300) + 'ms');
  }   // 첫 그림 뒤에 잰다(배치 강제가 글꼴 기다림을 앞당기지 않게)
  function show(n, how) {
    if (n === cur || n < 0 || n > N) return;
    const back = n < cur;
    tm.forEach(clearTimeout); tm = [];
    document.getAnimations().forEach((a) => a.animationName === 'land' && a.finish()); R.classList.add('landed');   // 첫 진입 연출은 한 번만(중이면 끝 상태에서 이어 간다)
    if (n >= 3) load();
    // 시작 화면의 톱니: 떠날 때 0.4초 동안 감속해 멈추고, 돌아오면 다시 돈다
    const spins = document.getAnimations().filter((a) => a.animationName === 'spin');
    if (cur === 0 && spins.length) { const s0 = performance.now(), slow = () => { const k = Math.max(0, 1 - (performance.now() - s0) / 400); spins.forEach((a) => a.updatePlaybackRate(k)); if (k > 0 && R.dataset.n !== '0') requestAnimationFrame(slow); }; requestAnimationFrame(slow); }
    if (n === 0) spins.forEach((a) => a.updatePlaybackRate(1));
    if (cur === 0 && n === 1 && !rm.matches) scatter();
    // 방향·출발 장면은 상태(data-s)와 같은 순간에 바꾼다(2026-12-02 fix-about): 사이에 스타일을 읽으면(톱니 getAnimations·scatter)
    // 옛 상태 + 새 방향 조합(장면 2 + data-dir=f = 경로 키프레임)이 한 번 계산되어, 2 → 3에서 더미가 전환 없이 다발 자리로 순간 이동했다
    R.dataset.dir = back ? 'b' : 'f'; R.dataset.from = cur;
    if (!back && !rm.matches && VIA[n] && n - cur === 1) { R.dataset.s = VIA[n][0]; later(() => { R.dataset.s = n; }, VIA[n][1]); } else R.dataset.s = n;
    cur = n; R.dataset.n = n;
    secs.forEach((s, i) => { s.classList.toggle('on', i === n); s.inert = i !== n; });
    $('#live').textContent = n ? `소개 ${n}/${N}: ${secs[n].querySelector('h2').textContent}` : 'trends:IT 소개';
    if (how === 'kbd') secs[n].querySelector('h1,h2').focus({ preventScroll: true });
    busy = 1; t0 = performance.now(); dur = rm.matches ? 60 : back ? 700 : T[n] || 1000;
    const id = ++seq, done = () => { if (id !== seq) return; busy = 0; if (R.dataset.dir === 'f') R.dataset.dir = 'd';   // 경로 키프레임을 떼어 다음 전환이 끝 자리에서 출발하게
      if (queued) { const q = queued; queued = 0; step(q); } };
    later(() => { const run = document.getAnimations().filter((a) => a.animationName === 'k-beam' && a.playState !== 'finished');   // 느린 기기: 경로가 덜 끝났으면 끝난 뒤에 뗀다(날던 종이가 튀지 않게)
      run.length ? Promise.all(run.map((a) => a.finished)).then(done, done) : done(); }, dur);
  }
  // 틀이 걷힌다(= 도착) → 목록 문서. 걷힌 끝 그림이 목록 첫 화면과 같다
  function leave() {
    if (R.classList.contains('out')) return;
    R.classList.add('out'); R.dataset.s = 6;
    setTimeout(() => { location.href = LIST; }, rm.matches ? 0 : LIFT);
  }
  // 연출 중 입력: 키·단추는 하나 줄 세우고, 밀기·휠은 연출이 60% 지난 뒤에만 줄 세운다(빠른 두 번 밀기 = 한 장면)
  function step(d, how) {
    if (busy) { if (how || performance.now() - t0 > dur * .6) queued = d; return; }
    if (cur + d > N) leave(); else show(cur + d, how);
  }
  nx.addEventListener('click', () => step(1, 'btn'));
  $('.screen').addEventListener('click', () => { if (cur === N) leave(); });
  // 장면 5의 알약도 같은 길(틀이 걷힌 뒤 목록). 새 탭·수정 키는 링크 그대로
  $('.go5').addEventListener('click', (e) => { if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return; e.preventDefault(); leave(); });
  $('.wm').addEventListener('click', (e) => { e.preventDefault(); show(0); });
  // 목록에서 뒤로 왔으면(기록 캐시가 없어 새로 읽혀도) 미리 보기 장면에서 다시 시작한다: 위로 밀면 되감긴다
  const instant = (n) => { R.classList.add('inst'); show(n); setTimeout(() => R.classList.remove('inst'), 80); };
  addEventListener('pageshow', (e) => {
    if (R.classList.contains('out')) { R.classList.remove('out'); R.dataset.s = cur; }
    if (!e.persisted && (performance.getEntriesByType('navigation')[0] || {}).type === 'back_forward') { load(); instant(N); }
  });
  let y0 = 0, x0 = 0, fired = 0, lastW = -1e4, acc = 0, lock = 0;
  addEventListener('touchstart', (e) => { y0 = e.touches[0].clientY; x0 = e.touches[0].clientX; fired = 0; }, { passive: true });
  addEventListener('touchmove', (e) => {
    if (e.touches.length > 1 || (window.visualViewport && visualViewport.scale > 1.01)) return;   // 확대해 둔 상태면 손대지 않는다
    e.preventDefault();
    const dy = y0 - e.touches[0].clientY, dx = x0 - e.touches[0].clientX;
    if (!fired && Math.abs(dy) > 32 && Math.abs(dy) > Math.abs(dx)) { fired = 1; step(dy > 0 ? 1 : -1); }
  }, { passive: false });
  addEventListener('wheel', (e) => {
    if (e.ctrlKey) return;
    e.preventDefault();
    const gap = e.timeStamp - lastW; lastW = e.timeStamp;
    if (gap > 220) { lock = 0; acc = 0; }               // 손을 떼고 새로 굴린 것만 다음 장면으로(관성 꼬리는 버린다)
    if (lock || busy) return;
    acc += e.deltaY;
    if (Math.abs(acc) >= 40) { step(acc > 0 ? 1 : -1); lock = 1; acc = 0; }
  }, { passive: false });
  addEventListener('keydown', (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey || (e.key === ' ' && e.target.closest('a,button'))) return;
    const k = e.key, d = ['ArrowDown', 'PageDown'].includes(k) || (k === ' ' && !e.shiftKey) ? 1 : ['ArrowUp', 'PageUp'].includes(k) || k === ' ' ? -1 : 0;
    if (k === 'Home' || k === 'End') { e.preventDefault(); show(k === 'Home' ? 0 : N, 'kbd'); return; }
    if (d) { e.preventDefault(); step(d, 'kbd'); }
  });
  window.__h = { show, step, fit, leave, get cur() { return cur; }, get busy() { return busy; } };   // 관문(gate_about.js) 실측용
})();
