// 소개(/about/) 관문(A-1·A-2, 2026-12-01 랜딩 이식). gate.js가 aboutAll(pw.webkit, base, list)로 부르고, 판정은 check_public.judge_about.
// 재는 것: 장면 1 → 5를 입력(밀기·휠·키·단추)으로 넘기기, 연타에 한 장면씩, 끝에서 목록 문서로(문서 간 전환), 목록에서 위로 굴려도 소개 없음,
// 뒤로 = 장면 5, 목록의 '소개' 링크, 액자 안 = 같은 출처의 실제 목록, 끝 상태와 목록 첫 화면의 픽셀 차이, 넘침·조작 줄 겹침, 스크립트 끔, 움직임 줄임.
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
  r.prevented = await swipe(p, 120); await sleep(2300); r.seq = [(await st(p)).cur];   // 1 → 2
  for (let i = 0; i < 3; i++) { await swipe(p, 120); await sleep(2300); r.seq.push((await st(p)).cur); }   // → 3 → 4 → 5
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
  await p.goForward(); await sleep(1200); await p.click('a.intro'); await p.waitForURL(/\/about\/$/, { timeout: 5000 }).catch(() => {}); await sleep(600); r.intro = await st(p);
  await ctx.close();
  return r;
}

async function deskFlow(wk, base, about) {
  const ctx = await wk.newContext(desk(1280, 800)), p = await ctx.newPage(), errs = [], r = { errs };
  p.on('pageerror', (e) => errs.push(e.message));
  await p.goto(base + about); await sleep(1500);
  await wheel(p, 60, 16); r.inertia = (await st(p)).cur; await sleep(2300);   // 관성 꼬리 1초 = 한 장면
  await wheel(p, 1, 0, 100); r.notch = (await st(p)).cur; await sleep(1600);
  await p.keyboard.press('ArrowDown'); r.key = (await st(p)).cur; await sleep(1600);
  await p.click('.nx'); r.btn = (await st(p)).cur; await sleep(1600);
  await p.keyboard.press('Home'); await sleep(900); r.home = (await st(p)).cur;
  for (let i = 0; i < 3; i++) await p.keyboard.press('ArrowDown');
  await sleep(150); r.keys3Now = (await st(p)).cur; await sleep(3500); r.keys3After = (await st(p)).cur;   // 키는 하나만 줄 세운다: 셋 = 두 장면
  await p.keyboard.press('End'); await sleep(2000); await p.mouse.click(640, 400); await p.waitForURL((u) => !u.pathname.endsWith('/about/'), { timeout: 5000 }).catch(() => {}); await sleep(800);
  r.screenClick = await st(p);   // 장면 5의 액자를 누르면 바깥 문서가 목록으로
  await ctx.close();
  return r;
}

async function layout(wk, base, about, list) {
  const out = {};
  for (const [W, H] of SIZES) {
    const ctx = await wk.newContext(dev(W, H)), p = await ctx.newPage(), r = out[`${W}x${H}`] = { scenes: [] };
    await p.goto(base + about); await sleep(2400);
    for (const n of [1, 2, 3, 4, 5]) {
      if (n > 1) { await p.evaluate((n) => window.__h.show(n), n); await sleep(n === 2 ? 3000 : 2500); }
      r.scenes.push(await p.evaluate((n) => {
        const vis = (e) => { const c = getComputedStyle(e); return c.display !== 'none' && c.visibility !== 'hidden' && +c.opacity > .15; };
        let els = n <= 2 ? [...document.querySelectorAll('.bits .p')].filter((e) => vis(e) && (n === 1 || e.classList.contains('k'))) : n === 3 ? [...document.querySelectorAll('.p.k, .str')].filter(vis) : [document.querySelector('.ph')];
        if (n === 2) els.push(...[...document.querySelectorAll('.fx>*')].filter(vis));
        const rs = els.map((e) => e.getBoundingClientRect()).filter((q) => q.width > 0 && q.bottom > 0 && q.top < innerHeight);
        const ctl = document.querySelector('.ctl').getBoundingClientRect(), kids = [...document.querySelector('.sc.on .tx').children].map((e) => e.getBoundingClientRect());
        const fig = Math.max(...rs.map((q) => q.bottom)), txt = Math.max(...kids.map((q) => q.bottom));
        return { n, over: document.documentElement.scrollWidth - document.documentElement.clientWidth, figBot: Math.round(fig), txtBot: Math.round(txt), ctlTop: Math.round(ctl.top),
          overlap: n < 5 && (fig > ctl.top + 2 || txt > ctl.top + 2) };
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
  for (const n of [2, 3, 4, 5]) {
    await p.evaluate((n) => window.__h.show(n), n); await sleep(120);
    const a = await p.screenshot(); await sleep(1200); const b = await p.screenshot();
    r.rm[n] = { still: a.equals(b), cur: (await st(p)).cur };
  }
  await swipe(p, 120); await p.waitForURL((u) => !u.pathname.endsWith('/about/'), { timeout: 3000 }).catch(() => {}); await sleep(300); r.rmLeave = await st(p);
  await ctx.close();
  return r;
}

async function aboutAll(wk, base, list) {
  const about = list + 'about/', b = await wk.launch(), out = { list };
  try {
    out.touch = await touchFlow(b, base, about);
    out.desk = await deskFlow(b, base, about);
    out.layout = await layout(b, base, about, list);
    out.edge = await edge(b, base, about);
  } finally { await b.close(); }
  return out;
}
module.exports = { aboutAll };
