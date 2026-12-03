// 소개(/about/) 관문(A-1·A-2, 2026-12-01 랜딩 이식). gate.js가 aboutAll(pw.webkit, base, list)로 부르고, 판정은 check_public.judge_about.
// 재는 것: 시작 화면(장면 0, 큰 로고) → 장면 1 → 5를 입력(밀기·휠·키·다음 화살표)으로 넘기기, ↑로 되돌아가기, 연타에 한 장면씩, 끝에서 목록 문서로(문서 간 전환), 목록에서 위로 굴려도 소개 없음,
// 뒤로 = 장면 5, 목록의 '소개' 링크, 액자 안 = 같은 출처의 실제 목록, 끝 상태와 목록 첫 화면의 픽셀 차이, 넘침·조작 줄 겹침, 단추 = 시작 화면과 장면 1~4에 보이는 꺾쇠(다음 장면) 하나(하단 가운데, 누름 영역 44)·장면 5는 0, 스크립트 끔, 움직임 줄임.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const phone = (h, o = {}) => ({ viewport: { width: 390, height: h }, isMobile: true, hasTouch: true, ...o });
const desk = (w, h, o = {}) => ({ viewport: { width: w, height: h }, ...o });
const SIZES = [[390, 844], [390, 664], [1280, 800], [2000, 1284]];
const dev = (w, h, o) => (w < 900 ? phone(h, o) : desk(w, h, o));
const st = (p) => p.evaluate(() => ({ cur: window.__h ? window.__h.cur : null, s: document.documentElement.dataset.s || null, path: location.pathname,
  list: !!document.querySelector('.home-desk'), about: !!document.querySelector('.sc') }));
// 밀기: 장면 글 위에서 터치 이벤트(위로 dy px, n번, 사이 gap ms). 기본 스크롤을 막았는지도 돌려준다
const swipe = (p, dy, n = 1, gap = 0) => p.evaluate(async ([dy, n, gap]) => {
  const ev = (type, y) => { const e = new Event(type, { bubbles: true, cancelable: true }); Object.defineProperty(e, 'touches', { value: type === 'touchend' ? [] : [{ clientX: 200, clientY: y }] });
    document.querySelector('.sc.on .tx').dispatchEvent(e); return e.defaultPrevented; };
  const prevented = [];
  for (let i = 0; i < n; i++) { ev('touchstart', 500); for (let k = 1; k <= 6; k++) prevented.push(ev('touchmove', 500 - dy * k / 6)); ev('touchend'); if (gap) await new Promise((r) => setTimeout(r, gap)); }
  return prevented.every(Boolean);
}, [dy, n, gap]);
const wheel = (p, count, every, dy = 30) => p.evaluate(async ([count, every, dy]) => {
  for (let i = 0; i < count; i++) { window.dispatchEvent(new WheelEvent('wheel', { deltaY: dy, bubbles: true, cancelable: true })); await new Promise((r) => setTimeout(r, every)); }
}, [count, every, dy]);
// 두 PNG의 픽셀 차이(채널 차 24 넘는 점 수): 브라우저 캔버스로 센다(의존성 없음)
const pixDiff = (p, a, b) => p.evaluate(async ([a, b]) => {
  const img = (s) => new Promise((ok) => { const i = new Image(); i.onload = () => ok(i); i.src = 'data:image/png;base64,' + s; });
  const [x, y] = await Promise.all([img(a), img(b)]), c = document.createElement('canvas'); c.width = x.width; c.height = x.height;
  const g = c.getContext('2d'); g.drawImage(x, 0, 0); const A = g.getImageData(0, 0, c.width, c.height).data; g.clearRect(0, 0, c.width, c.height); g.drawImage(y, 0, 0);
  const B = g.getImageData(0, 0, c.width, c.height).data; let n = 0;
  for (let i = 0; i < A.length; i += 4) if (Math.max(Math.abs(A[i] - B[i]), Math.abs(A[i + 1] - B[i + 1]), Math.abs(A[i + 2] - B[i + 2])) > 24) n++;
  return { n, size: [x.width, x.height], same: x.width === y.width && x.height === y.height };
}, [a.toString('base64'), b.toString('base64')]);

async function touchFlow(wk, base, about) {
  const ctx = await wk.newContext(phone(844)), p = await ctx.newPage(), errs = [], r = { errs };
  await ctx.addInitScript(() => addEventListener('pagereveal', (e) => { window.__vt = !!e.viewTransition; }));
  p.on('pageerror', (e) => errs.push(e.message));
  await p.goto(base + about); await sleep(1500);
  r.start = await st(p);   // 시작 화면 = 장면 0
  r.prevented = await swipe(p, 120); await sleep(1500); r.seq = [(await st(p)).cur];   // 0 → 1
  for (let i = 0; i < 4; i++) { await swipe(p, 120); await sleep(2300); r.seq.push((await st(p)).cur); }   // → 2 → 3 → 4 → 5
  r.frame = await p.evaluate(() => { const f = document.querySelector('.screen iframe'); let d = null; try { d = f.contentDocument; } catch (e) { /* 다른 출처면 못 읽음 */ }
    return { src: f.getAttribute('src'), path: d && d.location.pathname, list: !!(d && d.querySelector('.home-desk')), pe: getComputedStyle(f).pointerEvents }; });
  await p.evaluate(() => window.__h.show(1)); await sleep(900);
  await swipe(p, 120, 4, 40); await sleep(80); r.fastNow = (await st(p)).cur; await sleep(3200); r.fastAfter = (await st(p)).cur;   // 빠른 네 번 = 한 장면
  await swipe(p, 120); await sleep(1400); await swipe(p, 120); await sleep(80); r.at70 = (await st(p)).cur; await sleep(3000); r.at70After = (await st(p)).cur;   // 70%에서 한 번 더 = 줄 세움
  await swipe(p, -120); await sleep(1200); r.up = (await st(p)).cur;
  await swipe(p, 14); await sleep(600); r.tiny = (await st(p)).cur;
  // 끝: 5에서 한 번 더 = 목록 문서(문서 간 전환), 목록에서 위로 굴려도 소개 없음, 뒤로 = 장면 5
  await p.evaluate(() => window.__h.show(5)); await sleep(3000);
  await swipe(p, 120); await p.waitForURL((u) => !u.pathname.endsWith('/about/'), { timeout: 5000 }).catch(() => {}); await sleep(1200);
  r.end = await st(p); r.vt = await p.evaluate(() => window.__vt);
  await p.evaluate(() => scrollTo(0, 500)); await sleep(150); await swipe(p, -300).catch(() => null); await p.evaluate(() => scrollTo(0, -999)); await sleep(300);
  r.listTop = await st(p);
  await p.goBack(); await sleep(1500); r.back = await st(p);
  await p.goForward(); await sleep(1200); await p.click('a.intro:not(.to-adm)'); await p.waitForURL(/\/about\/$/, { timeout: 5000 }).catch(() => {}); await sleep(600); r.intro = await st(p);
  await ctx.close();
  return r;
}

async function deskFlow(wk, base, about) {
  const ctx = await wk.newContext(desk(1280, 800)), p = await ctx.newPage(), errs = [], r = { errs };
  p.on('pageerror', (e) => errs.push(e.message));
  await p.goto(base + about); await sleep(1500);
  await wheel(p, 60, 16); r.inertia = (await st(p)).cur; await sleep(2300);   // 관성 꼬리 1초 = 한 장면(시작 화면 → 1)
  await wheel(p, 1, 0, 100); r.notch = (await st(p)).cur; await sleep(2300);   // 장면 2 연출 2.1초
  await p.keyboard.press('ArrowDown'); r.key = (await st(p)).cur; await sleep(1600);
  // 장면 1~4의 다음 장면 단추(12/2 e): 늘 보이는 꺾쇠(시작 화면보다 옅게), 누를 수 있고 키보드 포커스도 됨 → Enter = 다음 장면
  r.btnHidden = await p.evaluate(() => { const b = document.querySelector('.nx'), c = getComputedStyle(b), q = b.getBoundingClientRect(); return c.clipPath === 'none' && c.pointerEvents !== 'none' && +c.opacity > .3 && q.width >= 44 && q.height >= 44; });
  await p.focus('.nx'); await sleep(400); r.btnFocus = await p.evaluate(() => { const b = document.querySelector('.nx'), c = getComputedStyle(b), q = b.getBoundingClientRect();
    return b.matches(':focus-visible') && c.clipPath === 'none' && +c.opacity > .5 && q.width >= 44 && q.height >= 44; });
  await p.keyboard.press('Enter'); r.btn = (await st(p)).cur; await sleep(1600);
  await p.keyboard.press('Home'); await sleep(1200); r.home = (await st(p)).cur;   // Home = 시작 화면
  for (let i = 0; i < 3; i++) await p.keyboard.press('ArrowDown');
  await sleep(150); r.keys3Now = (await st(p)).cur; await sleep(3500); r.keys3After = (await st(p)).cur;   // 키는 하나만 줄 세운다: 셋 = 두 장면
  await p.keyboard.press('ArrowUp'); await sleep(900); r.keyUp = (await st(p)).cur;   // 이전 장면 단추가 없으니 ↑가 되돌아가는 길
  await p.keyboard.press('End'); await sleep(2000); await p.mouse.click(640, 400); await p.waitForURL((u) => !u.pathname.endsWith('/about/'), { timeout: 5000 }).catch(() => {}); await sleep(800);
  r.screenClick = await st(p);   // 장면 5의 액자를 누르면 바깥 문서가 목록으로
  // 시작 화면의 스크롤 안내(보이는 단추)를 마우스로 누르면 장면 1
  const q = await ctx.newPage(); await q.goto(base + about); await sleep(1200); await q.click('.nx'); r.cue0 = (await st(q)).cur;
  await ctx.close();
  return r;
}

async function layout(wk, base, about, list) {
  const out = {};
  for (const [W, H] of SIZES) {
    const ctx = await wk.newContext(dev(W, H)), p = await ctx.newPage(), r = out[`${W}x${H}`] = { scenes: [] };
    await p.goto(base + about); await sleep(2400);
    for (const n of [0, 1, 2, 3, 4, 5]) {
      if (n > 0) { await p.evaluate((n) => window.__h.show(n), n); await sleep(n === 2 ? 3000 : 2500); }
      r.scenes.push(await p.evaluate((n) => {
        const vis = (e) => { const c = getComputedStyle(e); return c.display !== 'none' && c.visibility !== 'hidden' && +c.opacity > .15; };
        let els = n === 0 ? [...document.querySelectorAll('.bits .p, .lg')].filter(vis) : n <= 2 ? [...document.querySelectorAll('.bits .p')].filter((e) => vis(e) && (n === 1 || e.classList.contains('k'))) : n === 3 ? [...document.querySelectorAll('.p.k, .str')].filter(vis) : [document.querySelector('.ph')];
        if (n === 2) els.push(...[...document.querySelectorAll('.fx>*')].filter(vis));
        const rs = els.map((e) => e.getBoundingClientRect()).filter((q) => q.width > 0 && q.bottom > 0 && q.top < innerHeight);
        const btns = [...document.querySelectorAll('button')].filter((e) => vis(e) && getComputedStyle(e).clipPath === 'none').map((e) => { const q = e.getBoundingClientRect(); return { w: Math.round(q.width), h: Math.round(q.height), cx: Math.round(q.left + q.width / 2 - innerWidth / 2), b: Math.round(innerHeight - q.bottom) }; });
        const ctl = document.querySelector('.ctl').getBoundingClientRect(), kids = n === 0 ? [] : [...document.querySelector('.sc.on .tx').children].map((e) => e.getBoundingClientRect());
        const fig = Math.max(...rs.map((q) => q.bottom)), txt = Math.max(0, ...kids.map((q) => q.bottom));
        const big = [...document.querySelectorAll('.sc.on .big')].map((e) => parseFloat(getComputedStyle(e).fontSize)), sub = [...document.querySelectorAll('.sc.on .sub')].map((e) => parseFloat(getComputedStyle(e).fontSize));
        return { n, over: document.documentElement.scrollWidth - document.documentElement.clientWidth, figBot: Math.round(fig), txtBot: Math.round(txt), ctlTop: Math.round(ctl.top), btns,
          nbtn: document.querySelectorAll('button').length, overlap: n < 5 && (fig > ctl.top + 2 || txt > ctl.top + 2), big: big[0] || null, sub: sub[0] || null };
      }, n));
    }
    // 끝 상태(액자가 걷힌 그림)와 목록 첫 화면
    await p.evaluate(() => { document.documentElement.classList.add('out'); document.documentElement.dataset.s = 6; }); await sleep(1000);
    const a = await p.screenshot();
    const q = await ctx.newPage(); await q.goto(base + list, { waitUntil: 'networkidle' }); await q.evaluate(() => document.fonts.ready); await sleep(400);
    r.endDiff = await pixDiff(q, a, await q.screenshot());
    await ctx.close();
  }
  return out;
}

async function edge(wk, base, about) {
  const r = { nojs: {} };
  for (const W of [390, 1280]) {
    const ctx = await wk.newContext(dev(W, W < 900 ? 844 : 800, { javaScriptEnabled: false })), p = await ctx.newPage();
    await p.goto(base + about); await sleep(800);
    r.nojs[W] = await p.evaluate(() => ({ snap: getComputedStyle(document.documentElement).scrollSnapType, vh: innerHeight, secs: [...document.querySelectorAll('.sc')].map((s) => s.offsetTop),
      over: document.documentElement.scrollWidth - document.documentElement.clientWidth, links: [...new Set([...document.querySelectorAll('a[href]')].map((a) => a.getAttribute('href')))],
      frame: document.querySelector('.screen iframe').getAttribute('src') }));
    await ctx.close();
  }
  const ctx = await wk.newContext(phone(844, { reducedMotion: 'reduce' })), p = await ctx.newPage();
  await p.goto(base + about); await sleep(800);
  r.rm = {};
  { const a = await p.screenshot(); await sleep(1200); r.rm[0] = { still: a.equals(await p.screenshot()), cur: (await st(p)).cur }; }   // 시작 화면도 멈춘 그림
  for (const n of [1, 2, 3, 4, 5]) {
    await p.evaluate((n) => window.__h.show(n), n); await sleep(120);
    const a = await p.screenshot(); await sleep(1200); const b = await p.screenshot();
    r.rm[n] = { still: a.equals(b), cur: (await st(p)).cur };
  }
  await swipe(p, 120); await p.waitForURL((u) => !u.pathname.endsWith('/about/'), { timeout: 3000 }).catch(() => {}); await sleep(300); r.rmLeave = await st(p);
  await ctx.close();
  return r;
}

// A-3 소개 움직임(2026-12-01 회귀 목록): 390·834·1280·2000에서
// ① 장면 2 더미 끝 튐 0 — 경로 키프레임이 끝난 자리(data-dir=f, 애니메이션 끝) = 머무는 자리(data-dir=d), 조각마다 1px 안
// ② 조각 안 표시 가운데 — 글 조각의 줄 세 개(::before top + 그림자 두 줄)의 가운데가 상자 높이의 50% ± 4%
// ③ 장면 2 빛의 띠 세로 자리 — 넓은 화면(900 이상)은 화면 높이의 50% ± 12%, 좁은 화면은 머리(72) 아래·조작 줄 위
// ④ 다발 → 알림(3 → 3b → 4)이 덜컹하지 않음 — 시간축 40ms마다 묶음(통과한 조각들)의 테두리 상자가 한 걸음에 화면 짧은 변의 20% 넘게 옮겨지거나 크기가 1.6배 넘게 바뀌지 않음, 단계 경계에서 2px 안
// ⑦ 2 → 3(12/2 fix-about): 실제 넘기기로 들어가 40ms마다 묶음 상자 한 걸음 ≤ 짧은 변 10%·크기 1.6배 안
// ⑥ 시작 화면 → 장면 1(12/2 fix-about): 로고 이동과 흩어짐이 같이 시작 — 시간축 40ms마다 로고 글자 상자와 모든 조각 상자 겹침 0, 전환 전체 2초 이하
const MSIZES = [[390, 844, true], [834, 1194, true], [1280, 800, false], [2000, 1284, false], [3440, 1440, false]];   // 3440: 아주 넓은 화면(12/2 fix-about2)
const union = (p) => p.evaluate(() => { const rs = [...document.querySelectorAll('.p.k')].map((e) => e.getBoundingClientRect()).filter((q) => q.width > 0);
  const l = Math.min(...rs.map((q) => q.left)), t = Math.min(...rs.map((q) => q.top)), r = Math.max(...rs.map((q) => q.right)), b = Math.max(...rs.map((q) => q.bottom)); return { cx: (l + r) / 2, cy: (t + b) / 2, w: r - l, h: b - t }; });
async function scrubState(p, state, out) {   // 상태를 바꾸고 생긴 전환을 멈춰 40ms씩 옮기며 묶음 상자를 잰다. 바꾸기 직전 모습도 한 장(전환 없이 바뀌면 그 사이가 한 걸음)
  if (!out.length) out.push({ state: 'before', t: 0, ...(await union(p)) });
  await p.evaluate((s) => { document.documentElement.dataset.s = s; }, state);
  await p.evaluate(() => new Promise((r) => requestAnimationFrame(() => r())));
  const end = await p.evaluate(() => { window.__A = document.getAnimations().filter((a) => typeof a.effect.getComputedTiming().endTime === 'number' && a.effect.target && a.effect.target.closest && a.effect.target.closest('.p.k')); for (const a of window.__A) a.pause();
    return Math.max(0, ...window.__A.map((a) => a.effect.getComputedTiming().endTime)); });
  for (let t = 0; t <= end + 40; t += 40) { await p.evaluate((t) => { for (const a of window.__A) a.currentTime = t; }, t); out.push({ state, t, ...(await union(p)) }); }
  await p.evaluate(() => { for (const a of window.__A) a.finish(); });
}
async function aboutMotion(wk, base, about) {
  const out = {};
  for (const [W, H, touch] of MSIZES) {
    const ctx = await wk.newContext({ viewport: { width: W, height: H }, isMobile: touch, hasTouch: touch }), p = await ctx.newPage(), r = out[`${W}x${H}`] = { bad: [] };
    await p.goto(base + about); await sleep(2400);
    // ② 장면 1의 글 조각 안 줄 가운데
    r.inner = await p.evaluate(() => [...document.querySelectorAll('.p:not(.v)>b')].map((b) => { const q = b.getBoundingClientRect(), c = getComputedStyle(b, '::before');
      const offs = (c.boxShadow.match(/(-?[\d.]+)px (-?[\d.]+)px/g) || []).map((m) => parseFloat(m.split(' ')[1])), top = parseFloat(c.top), lh = parseFloat(c.height) || 0;
      const H = b.offsetHeight;   // 변형 전 높이(::before 값도 변형 전)
      return q.height > 4 && H > 4 && offs.length ? +(((top + top + Math.max(...offs) + lh) / 2) / H).toFixed(3) : null; }).filter((v) => v !== null));
    const off = r.inner.filter((v) => Math.abs(v - 0.5) > 0.04);   // 지금 0.489~0.504, 옛 식(원래 높이 기준)은 약 0.42
    if (!r.inner.length || off.length) r.bad.push(`조각 안 줄 가운데 ${off.slice(0, 3)}(조각 ${r.inner.length})`);
    // ⑤ 시작 화면 → 장면 1: 큰 로고가 도착하는 순간(바꿔 끼우기 직전) 머리 워드마크와 글자 자리가 같다(왼쪽·세로 가운데·오른쪽 끝 1px 안)
    // ⑥ 시작 화면 → 장면 1(2026-12-02 fix-about): 로고 이동과 흩어짐이 같이 — 시간축 40ms마다 로고 글자 상자와 조각 상자 겹침 0, 전체 길이 2초 이하
    await p.evaluate(() => { window.__B = new Set(document.getAnimations()); window.__h.show(1); window.__A = document.getAnimations().filter((a) => !window.__B.has(a)); window.__A.forEach((a) => a.pause()); });
    const end01 = await p.evaluate(() => Math.max(0, ...window.__A.map((a) => { const e = a.effect.getComputedTiming().endTime; return Number.isFinite(e) ? e : 0; })));
    r.s01 = { end: Math.round(end01), hits: 0, worst: 0, first: null };
    for (let t = 0; t <= end01; t += 40) {
      const o = await p.evaluate((t) => { window.__A.forEach((a) => { a.currentTime = t; });
        const vis = (e) => { for (let x = e; x && x.nodeType === 1; x = x.parentElement) { const c = getComputedStyle(x); if (c.display === 'none' || c.visibility === 'hidden' || +c.opacity < .05) return false; } return true; };
        const L = [...document.querySelectorAll('.lg span:not(.gw), .lg b, .lg .gr')].filter(vis).map((e) => e.getBoundingClientRect()).filter((q) => q.width > 0);
        const P = [...document.querySelectorAll('.bits .p>b')].filter(vis).map((e) => e.getBoundingClientRect()).filter((q) => q.width > 0);
        let n = 0, w = 0; for (const l of L) for (const q of P) { const ox = Math.min(l.right, q.right) - Math.max(l.left, q.left), oy = Math.min(l.bottom, q.bottom) - Math.max(l.top, q.top); if (ox > 0 && oy > 0) { n++; w = Math.max(w, Math.min(ox, oy)); } }
        return { n, w }; }, t);
      if (o.n) { r.s01.hits++; r.s01.worst = Math.max(r.s01.worst, +o.w.toFixed(1)); r.s01.first = r.s01.first ?? t; }
    }
    if (r.s01.hits || r.s01.end > 2000) r.bad.push(`시작 화면 → 장면 1 로고·조각 겹침 ${r.s01.hits}걸음(처음 ${r.s01.first}ms, 최대 ${r.s01.worst}px)·길이 ${r.s01.end}ms`);
    // ⑥-2(12/2 fix-about2): 로고 도착 = 마지막 조각이 자리 잡는 때(±60ms)
    r.s01.sync = await p.evaluate(() => { const end = (f) => Math.max(0, ...window.__A.filter(f).map((a) => a.effect.getComputedTiming().endTime));
      const isLg = (a) => a.effect.target.classList && a.effect.target.classList.contains('lg') && /translate|scale/.test(a.transitionProperty || '');
      const isP = (a) => a.effect.target.classList && a.effect.target.classList.contains('p') && a.transitionProperty === 'translate';
      return { logo: Math.round(end(isLg)), last: Math.round(end(isP)) }; });
    if (!r.s01.sync.logo || Math.abs(r.s01.sync.logo - r.s01.sync.last) > 60) r.bad.push(`로고 도착 ${r.s01.sync.logo}ms ≠ 마지막 조각 ${r.s01.sync.last}ms`);
    // ⑤(12/2 fix-about2 강화): 로고가 멈춘 순간 큰 로고와 머리 워드마크의 글자 상자(글자 범위: trends·IT의 왼·오른·위·아래, ":"의 가운데)가 0.5px 안, 굵기 같음.
    // 워드마크는 로고가 멈춘 순간에 바꿔 낀다(움직이는 동안 두 겹 없음, 끝에는 워드마크만)
    r.logo = await p.evaluate(async () => { const A = window.__A.filter((a) => a.effect.target && a.effect.target.classList && a.effect.target.classList.contains('lg') && /translate|scale/.test(a.transitionProperty || ''));
      const end = Math.max(...A.map((a) => a.effect.getComputedTiming().endTime));
      const rg = (e) => { const x = document.createRange(); x.selectNodeContents(e); return x.getBoundingClientRect(); };
      const gl = (root) => { const s = rg(root.querySelector('span:not(.gw)')), b = rg(root.querySelector('b')), i = root.querySelector('i').getBoundingClientRect();
        return [s.left, s.top, s.right, s.bottom, b.left, b.top, b.right, b.bottom, (i.left + i.right) / 2]; };
      const set = (t) => window.__A.forEach((a) => { a.pause(); a.currentTime = t; });
      const op = (e) => (getComputedStyle(e).visibility === 'hidden' ? 0 : +getComputedStyle(e).opacity);
      const lg = document.querySelector('.lg'), wm = document.querySelector('.wm');
      set(end - 20); const wPre = op(wm); set(end); const g1 = gl(lg), w = gl(wm); const fin = null;   // 끝 상태(로고 숨김·워드마크 보임) 읽기는 WebKit에서 멈춘 전환을 끝낸 뒤 가끔 옛 값을 돌려줘(12/2) 판정에서 뺌 — 끝 화면은 A-1·A-2가 본다
      const fw = (root) => [...root.querySelectorAll('span:not(.gw), i, b')].map((e) => getComputedStyle(e).fontWeight).join();
      const mx = (u, v) => +Math.max(...u.map((x, k) => Math.abs(x - v[k]))).toFixed(2);
      return { n: A.length, box: mx(g1, w), wt: fw(lg) === fw(wm), wPre, fin }; });
    await p.evaluate(() => window.__A.forEach((a) => { try { a.finish(); } catch (e) { /* 무시 */ } }));
    // ⑧(12/2 fix-about2): 아주 넓은 화면(1600 초과)은 가운데 1600px 안 — 머리 워드마크 왼쪽 = (폭 - 1600) / 2 + 88, 장면 1 글 왼쪽도 같은 자리(1px 안)
    if (W > 1600) { r.wide = await p.evaluate(() => ({ wm: document.querySelector('.wm').getBoundingClientRect().left, tx: document.querySelector('#s1 .tx').getBoundingClientRect().left, W: innerWidth }));
      const want = (r.wide.W - 1600) / 2 + 88; if (Math.abs(r.wide.wm - want) > 1 || Math.abs(r.wide.tx - want) > 1) r.bad.push(`넓은 화면 가운데 1600 ${JSON.stringify(r.wide)} 기대 ${want}`); }
    if (!r.logo.n || r.logo.box > .5 || !r.logo.wt || r.logo.wPre > 0) r.bad.push(`로고 → 워드마크 도착 ${JSON.stringify(r.logo)}`);
    await sleep(1400);
    // ⑨(12/2 fix-about2, "'내 기준으로' 글과 조각이 겹침"): 모든 폭 1 → 2와 2 → 1 — 40ms마다 보이는 장면 글(줄 상자)과 조각 상자 겹침 0
    { r.txOv = [];   // 넓은 화면도(장면 1을 장면 2~4와 같은 배치로 바꾼 뒤, 12/2)
      for (const n of [2, 1]) {
        await p.evaluate((n) => { window.__B = new Set(document.getAnimations()); window.__h.show(n); window.__A = document.getAnimations().filter((a) => !window.__B.has(a)); window.__A.forEach((a) => a.pause()); }, n);
        const end = await p.evaluate(() => Math.max(0, ...window.__A.map((a) => { const e = a.effect.getComputedTiming().endTime; return Number.isFinite(e) ? e : 0; })));
        for (let t = 0; t <= end; t += 40) {
          const o = await p.evaluate((t) => { window.__A.forEach((a) => { a.currentTime = t; });
            const op = (e) => { let v = 1; for (let x = e; x && x.nodeType === 1; x = x.parentElement) { const c = getComputedStyle(x); if (c.display === 'none' || c.visibility === 'hidden') return 0; v *= +c.opacity; } return v; };
            const T = []; for (const tx of document.querySelectorAll('.sc .tx')) { if (op(tx) < .05) continue; const w = document.createTreeWalker(tx, NodeFilter.SHOW_TEXT); let x; while ((x = w.nextNode())) { if (!x.textContent.trim()) continue; const rg = document.createRange(); rg.selectNodeContents(x); T.push(...rg.getClientRects()); } }
            const P = [...document.querySelectorAll('.bits .p>b, .flow .fl>b')].filter((e) => op(e) > .05).map((e) => e.getBoundingClientRect());
            let w = 0; for (const l of T) for (const q of P) { const ox = Math.min(l.right, q.right) - Math.max(l.left, q.left), oy = Math.min(l.bottom, q.bottom) - Math.max(l.top, q.top); if (ox > 0 && oy > 0) w = Math.max(w, Math.min(ox, oy)); }
            return w; }, t);
          if (o) r.txOv.push(`${n === 2 ? '1→2' : '2→1'} ${t}ms ${o.toFixed(1)}px`);
        }
        await p.evaluate(() => window.__A.forEach((a) => { try { a.finish(); } catch (e) { /* 무시 */ } })); await sleep(2600);
      }
      if (r.txOv.length) r.bad.push(`장면 글·조각 겹침 ${r.txOv.length}걸음: ${r.txOv.slice(0, 3).join(', ')}`);
    }
    // ① ③ 장면 2
    await p.evaluate(() => window.__h.show(2)); await sleep(3600);
    const rest = await p.evaluate(() => [...document.querySelectorAll('.p.k')].map((e) => { const q = e.getBoundingClientRect(); return [q.left, q.top]; }));
    const pathEnd = await p.evaluate(async () => { document.documentElement.dataset.dir = 'f'; await new Promise((r) => requestAnimationFrame(() => r()));
      for (const a of document.getAnimations()) if (a.animationName === 'k-beam') a.finish();
      return [...document.querySelectorAll('.p.k')].map((e) => { const q = e.getBoundingClientRect(); return [q.left, q.top]; }); });
    r.pileJump = +Math.max(0, ...rest.map((q, i) => Math.hypot(q[0] - pathEnd[i][0], q[1] - pathEnd[i][1]))).toFixed(1);
    if (r.pileJump > 1) r.bad.push(`더미 끝 튐 ${r.pileJump}px`);
    await p.evaluate(() => { document.documentElement.dataset.dir = 'd'; }); await sleep(300);
    const beam = await p.evaluate(() => { const b = document.querySelector('.beam2').getBoundingClientRect(), c = document.querySelector('.ctl').getBoundingClientRect(); return { y: (b.top + b.bottom) / 2, ctl: c.top, h: innerHeight }; });
    r.beamY = +(beam.y / beam.h).toFixed(3);
    if (W >= 900 ? Math.abs(r.beamY - 0.5) > 0.12 : !(beam.y > 72 && beam.y < beam.ctl)) r.bad.push(`빛의 띠 세로 ${Math.round(beam.y)}/${beam.h}`);
    // ⑦ 2 → 3(12/2 fix-about): 실제 넘기기(__h.show)로 들어가 새로 생긴 전환을 멈추고 40ms씩 — 더미 → 다발 묶음 상자가 한 걸음에 화면 짧은 변의 10% 넘게 옮겨지거나 1.6배 넘게 바뀌지 않음
    // (상태 값만 바꾸는 ④ 방식으로는 넘기기 함수 안의 순서 문제 — 방향을 먼저 바꾸고 스타일을 읽어 더미가 전환 없이 순간 이동 — 를 못 잡았다)
    { const seq = [{ t: -40, ...(await union(p)) }];
      await p.evaluate(() => { const B = new Set(document.getAnimations()); window.__h.show(3); window.__A = document.getAnimations().filter((a) => !B.has(a)); window.__A.forEach((a) => a.pause()); });
      const end = await p.evaluate(() => Math.max(0, ...window.__A.map((a) => { const e = a.effect.getComputedTiming().endTime; return Number.isFinite(e) ? e : 0; })));
      for (let t = 0; t <= end; t += 40) { await p.evaluate((t) => window.__A.forEach((a) => { a.currentTime = t; }), t); seq.push({ t, ...(await union(p)) }); }
      await p.evaluate(() => window.__A.forEach((a) => { try { a.finish(); } catch (e) { /* 무시 */ } }));
      const vmin = Math.min(W, H); let w23 = 0;
      for (let i = 1; i < seq.length; i++) { const a = seq[i - 1], b = seq[i], mv = Math.hypot(b.cx - a.cx, b.cy - a.cy) / vmin, sz = Math.max(b.w / a.w, a.w / b.w, b.h / a.h, a.h / b.h); w23 = Math.max(w23, mv);
        if (mv > 0.1 || sz > 1.6) { r.bad.push(`2→3 ${b.t}ms 더미가 한 걸음에 ${Math.round(mv * 100)}%·${sz.toFixed(2)}배`); break; } }
      r.s23 = { steps: seq.length, worst: +w23.toFixed(3) }; }
    await sleep(2400);
    // ④ 3 → 3b → 4
    const seq = []; await scrubState(p, '3b', seq); await scrubState(p, '4', seq);
    const vmin = Math.min(W, H); let worst = 0;
    for (let i = 1; i < seq.length; i++) {
      const a = seq[i - 1], b = seq[i], mv = Math.hypot(b.cx - a.cx, b.cy - a.cy) / vmin, sz = Math.max(b.w / a.w, a.w / b.w, b.h / a.h, a.h / b.h);
      worst = Math.max(worst, mv);
      if (mv > 0.2 || (a.w > 8 && b.w > 8 && sz > 1.6)) r.bad.push(`${a.state}→${b.state} ${b.t}ms 묶음이 한 걸음에 ${Math.round(mv * 100)}%·${sz.toFixed(2)}배`);
    }
    r.bundleSteps = seq.length; r.bundleWorst = +worst.toFixed(3);
    r.bad = r.bad.slice(0, 4);
    await ctx.close();
  }
  return out;
}

// A-4 조작 줄 간격(2026-12-02): 여러 폭·높이에서 장면 0~5마다, 진행 점·다음 화살표(장면 5는 끝 안내 글)와
// (가) 글(실제 글자 줄) (나) 무대 그림(조각·빛의 띠·더미·다발·끈·밤길(사다리꼴 모양 그대로)·등불·흐르는 조각·폰·알림·액자)의 최소 간격.
// 움직이는 것(등불·흐르는 조각·조각 흔들림)은 애니메이션을 멈추고 한 주기를 8번 옮겨 가며 모두 잰다. 겹침 = 음수
// 셋째 값 = 아래 safe-area(px, 12/4 fix-about3): 홈 화면 앱·막대가 접힌 사파리는 env(safe-area-inset-bottom)가 34인데 에뮬레이터는 늘 0이라, 소개 CSS의 env 값을 바꿔 끼워 흉내 낸다
const GRID = [[320, 568], [360, 640], [390, 844], [390, 664], [430, 932], [844, 500], [667, 560], [768, 1024], [834, 1194], [1194, 834], [1024, 600], [1280, 560], [1280, 800], [1440, 900], [1920, 1080], [2560, 1400], [3440, 1440], [3840, 2160],
  [320, 568, 34], [375, 667, 34], [390, 745, 34], [393, 852, 34], [402, 874, 34], [430, 932, 34], [852, 393, 21], [667, 375, 21], [1024, 1366, 20]];
const measureCtl = (p) => p.evaluate(() => {
  const R = document.documentElement, n = +R.dataset.n;
  const op = (e) => { let o = 1; for (let x = e; x && x.nodeType === 1; x = x.parentElement) { const c = getComputedStyle(x); if (c.display === 'none' || c.visibility === 'hidden') return 0; o *= +c.opacity; } return o; };
  const box = (q) => ({ l: q.left, t: q.top, r: q.right, b: q.bottom });
  const inView = (q) => q.r - q.l > 0.5 && q.b - q.t > 0.5 && q.b > 0 && q.t < innerHeight && q.r > 0 && q.l < innerWidth;
  // 조작: 점 상자, 시작 화면은 스크롤 안내의 꺾쇠 셋(돌린 상자 그대로), 장면 5는 끝 안내 글자
  const ctl = [];
  if (n < 5) {
    for (const i of document.querySelectorAll('.nx .chv i')) if (op(i) > .1 && getComputedStyle(document.querySelector('.nx')).clipPath === 'none') ctl.push({ k: '스크롤 안내', ...box(i.getBoundingClientRect()) });
  } else { const g = document.querySelector('.go5'), rg = document.createRange(); rg.selectNodeContents(g); for (const q of rg.getClientRects()) ctl.push({ k: '끝 안내', ...box(q) });
    ctl.push({ k: '끝 안내 단추', ...box(g.getBoundingClientRect()) }); }   // 누르는 상자 전체(꺾쇠 포함)도 그림과 12px 떨어지게(12/4 fix-about3)
  // 글: 지금 장면의 글자 줄(Range의 줄 상자)
  const txt = [];
  const tx = document.querySelector('.sc.on .tx');
  if (tx && n > 0 && n < 5 && op(tx) > .15) { const w = document.createTreeWalker(tx, NodeFilter.SHOW_TEXT); let t; while ((t = w.nextNode())) { if (!t.textContent.trim()) continue; const rg = document.createRange(); rg.selectNodeContents(t); for (const q of rg.getClientRects()) txt.push({ k: '글', ...box(q) }); } }
  // 그림
  const sel = n === 0 ? '.bits .p>b, .lg span, .lg i, .lg b' : n === 1 ? '.bits .p>b' : n === 2 ? '.p.k>b, .p.o>b, .beam2, .fl>b' : n === 3 ? '.p.k>b, .str, .lamp' : n === 4 ? '.ph, .nt, .lock' : '.frm, .ph';
  const fig = [...document.querySelectorAll(sel)].filter((e) => op(e) > .1).map((e) => ({ k: e.className || e.parentElement.className, ...box(e.getBoundingClientRect()) })).filter(inView);
  const poly = [];
  if (n === 3) { const r = document.querySelector('.road'); if (op(r) > .1) { const q = r.getBoundingClientRect(), w = q.width; poly.push([[q.left + .44 * w, q.top], [q.left + .56 * w, q.top], [q.right, q.bottom], [q.left, q.bottom]]); } }
  return { n, ctl, txt, fig, poly };
});
function gapRR(a, b) { const dx = Math.max(0, a.l - b.r, b.l - a.r), dy = Math.max(0, a.t - b.b, b.t - a.b); return dx === 0 && dy === 0 ? -1 : Math.hypot(dx, dy); }
function gapRP(a, P) {   // 사각형과 볼록 다각형: 겹치면 -1, 아니면 가장 가까운 거리
  const pts = [[a.l, a.t], [a.r, a.t], [a.r, a.b], [a.l, a.b]];
  const inside = (x, y, Q) => { let s = 0; for (let i = 0; i < Q.length; i++) { const [x1, y1] = Q[i], [x2, y2] = Q[(i + 1) % Q.length], c = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1); if (c !== 0) { if (s && Math.sign(c) !== s) return false; s = Math.sign(c); } } return true; };
  if (pts.some(([x, y]) => inside(x, y, P)) || P.some(([x, y]) => x >= a.l && x <= a.r && y >= a.t && y <= a.b)) return -1;
  const seg = (px, py, [x1, y1], [x2, y2]) => { const dx = x2 - x1, dy = y2 - y1, t = Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy || 1))); return Math.hypot(px - x1 - t * dx, py - y1 - t * dy); };
  let m = Infinity;
  for (let i = 0; i < P.length; i++) { const A = P[i], B = P[(i + 1) % P.length]; for (const [x, y] of pts) m = Math.min(m, seg(x, y, A, B)); for (const [x, y] of [A]) m = Math.min(m, gapRR({ l: x, r: x, t: y, b: y }, a)); }
  for (let i = 0; i < 4; i++) for (const Q of P) m = Math.min(m, seg(Q[0], Q[1], pts[i], pts[(i + 1) % 4]));
  return m;
}
async function ctlGrid(wk, base, about, sizes = GRID) {
  const out = {};
  for (const [W, H, sab] of sizes) {
    const touch = W < 900 && H > W * .9 || W < 600;
    const ctx = await wk.newContext({ viewport: { width: W, height: H }, isMobile: touch, hasTouch: touch }), r = out[`${W}x${H}${sab ? ` 아래${sab}` : ''}`] = { worst: [] };
    if (sab) await ctx.route(/\/assets\/landing\.[0-9a-f]+\.css$/, async (q) => { const res = await q.fetch(); q.fulfill({ response: res, body: (await res.text()).replaceAll('env(safe-area-inset-bottom)', `${sab}px`) }); });
    const p = await ctx.newPage();
    await p.goto(base + about); await p.evaluate(() => document.fonts.ready); await sleep(700);
    for (const n of [0, 1, 2, 3, 4, 5]) {
      if (n) await p.evaluate((n) => window.__h.show(n), n);
      await sleep(n === 4 || n === 5 ? 520 : 80);   // 경유 상태(3b·4p)가 끝나 data-s = n이 되게
      // 전환·한 번짜리 경로는 끝으로, 계속 도는 것은 멈춰 두고 한 주기를 8번 옮겨 가며 잰다
      const loops = await p.evaluate(() => { const L = []; for (const a of document.getAnimations()) { const t = a.effect.getComputedTiming(); if (t.iterations === Infinity || t.iterations > 1) { a.pause(); L.push(a); } else { try { a.finish(); } catch (e) { /* 무시 */ } } } window.__L = L; return L.length; });
      let best = { d: Infinity };
      for (let k = 0; k < (loops ? 8 : 1); k++) {
        await p.evaluate((k) => { for (const a of window.__L) { const t = a.effect.getComputedTiming(); a.currentTime = (t.delay || 0) + t.duration * k / 8 + (a.currentTime < 0 ? 0 : 0); } }, k);
        const m = await measureCtl(p);
        for (const c of m.ctl) {
          for (const f of [...m.txt, ...m.fig]) { const d = gapRR(c, f); if (d < best.d) best = { d, ctl: c.k, what: f.k, k }; }
          for (const P of m.poly) { const d = gapRP(c, P); if (d < best.d) best = { d, ctl: c.k, what: '밤길', k }; }
        }
      }
      await p.evaluate(() => { for (const a of window.__L) a.play(); });
      r[n] = Math.round(best.d === Infinity ? 999 : best.d);
      if (best.d < 12) r.worst.push(`장면 ${n} ${best.ctl}↔${best.what} ${Math.round(best.d)}px`);
    }
    await ctx.close();
  }
  return out;
}

async function aboutAll(wk, base, list) {
  const about = list + 'about/', b = await wk.launch(), out = { list };
  const only = (process.env.GATE_ONLY || '').split(',').some((k) => k === 'aboutmotion' || k === 'aboutctl');   // 되돌림 시험(regress.py)에서 움직임만
  try {
    if (!only) {
      out.touch = await touchFlow(b, base, about);
      out.desk = await deskFlow(b, base, about);
      out.layout = await layout(b, base, about, list);
      out.edge = await edge(b, base, about);
    }
    out.motion = await aboutMotion(b, base, about);
    if (!only || (process.env.GATE_ONLY || '').split(',').includes('aboutctl')) out.ctl = await ctlGrid(b, base, about);
  } finally { await b.close(); }
  return out;
}
module.exports = { aboutAll, ctlGrid };
