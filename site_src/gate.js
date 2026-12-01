// 관문 9 측정 + 동작 검사(S6a, 2026-12-01 종이 디자인 이식으로 개정). check.py가 부른다. 사이트에는 나가지 않음(측정 전용).
// 사용: node gate.js <playwright-core 경로> <기준 URL> <페이지 JSON: [{name, path, topic}]> <tokens.css>
// 출력(stdout): JSON {gates: [...], touch: {...}, behavior: {...}, paper: {...}, about: {...}, external: [...]}. 판정은 check.py(+check_public.py)가 한다.
// 소개(/about/) 관문은 gate_about.js(장면 넘김·끝에서 목록·끝 상태 픽셀 차이 등).
const fs = require('fs');
const pw = require(process.argv[2]);
const base = process.argv[3];
const pages = JSON.parse(process.argv[4]);
const tokenCss = fs.readFileSync(process.argv[5], 'utf8');

const hex2rgb = (h) => `rgb(${parseInt(h.slice(1, 3), 16)}, ${parseInt(h.slice(3, 5), 16)}, ${parseInt(h.slice(5, 7), 16)})`;
// 토큰 색: tokens.css의 #rrggbb 전부 + 그림자·어둠막의 rgb(r g b / a)(계산값 rgba(r, g, b, a)로). 종이 테마는 그림자도 토큰 색만 쓴다
const rgba = (m) => { const [r, g, b, a] = m.match(/[\d.]+/g); return a === undefined ? `rgb(${r}, ${g}, ${b})` : `rgba(${r}, ${g}, ${b}, ${+a})`; };
const TOKENS = [...new Set([...tokenCss.matchAll(/--[a-z0-9-]+:\s*(#[0-9a-fA-F]{6})/g)].map((m) => hex2rgb(m[1]))
  .concat((tokenCss.match(/rgb\(\d+ \d+ \d+ \/ [\d.]+\)/g) || []).map(rgba)))];
const WEIGHTS = ['400', '500'];

// 관문 9의 9항목 측정(drafts/shoot.py의 GATE_JS, 이 사이트의 토큰·클래스에 맞게). 브라우저 안에서 실행
async function gateInBrowser([weights, tokens]) {
  const vw = document.documentElement.clientWidth;
  const g = {};
  g.overflow = document.documentElement.scrollWidth - vw;
  const parse = (c) => { const m = c.match(/[\d.]+/g); return m ? m.map(Number) : null; };
  const lum = (rgb) => { const a = rgb.slice(0, 3).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }); return 0.2126 * a[0] + 0.7152 * a[1] + 0.0722 * a[2]; };
  const bgOf = (el) => { while (el) { const c = parse(getComputedStyle(el).backgroundColor); if (c && (c.length < 4 || c[3] > 0.5)) return c; el = el.parentElement; } return [255, 255, 255]; };
  const low = [];
  const wt = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  while (wt.nextNode()) {
    const t = wt.currentNode;
    if (!t.textContent.trim()) continue;
    const el = t.parentElement;
    if (seen.has(el)) continue;
    seen.add(el);
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    if (r.width === 0 || cs.visibility === 'hidden' || el.closest('.sr, .tip')) continue;
    const fs = parseFloat(cs.fontSize);
    const fw = parseInt(cs.fontWeight);
    const L1 = lum(parse(cs.color));
    const L2 = lum(bgOf(el));
    const ratio = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
    const large = fs >= 24 || (fs >= 18.66 && fw >= 700);
    if (ratio < (large ? 3 : 4.5)) low.push({ sel: el.className || el.tagName, ratio: +ratio.toFixed(2), text: t.textContent.trim().slice(0, 20) });
  }
  g.lowContrast = low.slice(0, 10);
  g.lowContrastN = low.length;
  const bodySel = '.t-s, .dp';  // 읽는 글(상세 요약·본문). 목록 행의 요약 두 줄(.row-s)은 미리보기 글이라 뺀다(DESIGN 4.2)
  const bad = [];
  for (const el of document.querySelectorAll(bodySel)) {
    const cs = getComputedStyle(el);
    const fs = parseFloat(cs.fontSize);
    const lh = parseFloat(cs.lineHeight) / fs;
    if (fs < 16 || lh < 1.5) bad.push({ sel: el.className, fs, lh: +lh.toFixed(2) });
  }
  g.bodyTextBadN = bad.length;
  g.bodyTextBad = bad.slice(0, 5);
  // 형광 구절이 단어 중간에서 끊긴 곳
  const midBreaks = (root) => {
    const res = [];
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const chars = [];
    while (w.nextNode()) {
      const n = w.currentNode;
      if (n.parentElement.closest('.tip')) continue;
      for (let i = 0; i < n.textContent.length; i++) {
        const r = document.createRange();
        r.setStart(n, i);
        r.setEnd(n, i + 1);
        const rc = r.getClientRects()[0];
        chars.push({ ch: n.textContent[i], top: rc && rc.width > 0 ? Math.round(rc.top) : null });
      }
    }
    let last = -1;
    for (let i = 0; i < chars.length; i++) {
      if (chars[i].top === null) continue;
      if (last >= 0 && chars[i].top > chars[last].top + 4) {
        let gap = false;
        for (let j = last + 1; j < i; j++) if (/\s/.test(chars[j].ch)) gap = true;
        const a = chars[last].ch;
        const b = chars[i].ch;
        if (!gap && !/\s/.test(a) && !/\s/.test(b) && !/[\-\/,.)\]·]/.test(a) && !/[(\[]/.test(b)) {
          res.push(chars.slice(Math.max(0, last - 3), last + 1).map((c) => c.ch).join('') + '|' + chars.slice(i, i + 3).map((c) => c.ch).join(''));
        }
      }
      last = i;
    }
    return res;
  };
  g.hlMidBreaks = [];
  for (const m of document.querySelectorAll('mark.hl')) g.hlMidBreaks.push(...midBreaks(m));
  const pt = document.querySelector('.paper-head ~ * .figs, .sec');  // 본문 시작 = 핵심 수치 또는 첫 절(문서 순서 첫 것)
  g.pointsTop = pt ? Math.round(pt.getBoundingClientRect().top + window.scrollY) : null;
  const small = [];
  for (const a of document.querySelectorAll('a.ref')) {
    const r = a.getBoundingClientRect();
    if (r.width < 24 || r.height < 24) small.push([Math.round(r.width), Math.round(r.height)]);
  }
  g.smallRefs = small.length;
  const used = new Set();
  for (const el of document.querySelectorAll('body, body *')) {
    const cs = getComputedStyle(el);
    for (const p of ['color', 'backgroundColor', 'borderTopColor', 'borderRightColor', 'borderBottomColor', 'borderLeftColor', 'outlineColor', 'textDecorationColor']) {
      const v = cs[p];
      if (!v || v === 'rgba(0, 0, 0, 0)') continue;
      if (p.startsWith('border') && cs[p.replace('Color', 'Width')] === '0px') continue;
      if (p === 'outlineColor' && (cs.outlineStyle === 'none' || cs.outlineWidth === '0px')) continue;
      if (p === 'textDecorationColor' && cs.textDecorationLine === 'none') continue;
      used.add(v);
    }
    // box-shadow 색(밑줄 역할). 검정 + 투명도(툴팁 그림자)는 색이 아니라 깊이 표현이라 뺀다
    for (const m of (cs.boxShadow === 'none' ? [] : cs.boxShadow.match(/rgba?\([^)]*\)/g) || [])) if (!/^rgba\(0, 0, 0, 0\)$/.test(m)) used.add(m);
  }
  g.colorsOff = [...used].filter((c) => !tokens.includes(c));
  g.fonts = weights.map((w) => [w, [...document.fonts].some((ff) => ff.family.replace(/["']/g, '') === 'Pretendard' && String(ff.weight) === w && ff.status === 'loaded')]);
  const hs = [...document.querySelectorAll('h1, h2, h3, h4')].map((h) => +h.tagName[1]);
  let skip = 0;
  for (let i = 1; i < hs.length; i++) if (hs[i] > hs[i - 1] + 1) skip++;
  g.headingSkips = skip + (hs[0] === 1 ? 0 : 1);
  g.titleAttrs = document.querySelectorAll('[title]:not(link)').length;
  // S6-1 5.9: 표는 자신만 가로로 스크롤(overflow-x), 이미지는 로드됨, 375에서 타일 글자 안 잘림
  g.cmptOverflowBad = [...document.querySelectorAll('.cmpt-wrap')].filter((el) => !['auto', 'scroll'].includes(getComputedStyle(el).overflowX)).length;
  // 006-C1-15: loading="lazy"인 슬라이드 img는 화면 밖이면 아직 요청 전이라 complete가 false라 위 판정에서 늘 빠진다.
  // 화면으로 스크롤해 decode()까지 기다린 뒤에 봐야 실제 로드 실패를 잡는다
  for (const img of document.querySelectorAll('img')) {
    if (!img.complete) {
      img.scrollIntoView();
      await img.decode().catch(() => {});
    }
  }
  g.imgBad = [...document.querySelectorAll('img')].filter((img) => img.complete && img.naturalWidth === 0).length;
  // S7a: 1024 이상에서 run 표 셀(③ steps 줄의 긴 결과 칸 제외)은 한 줄(줄 높이 × 1.5 이하)
  g.rtWrapBad = [...document.querySelectorAll('.rt tbody tr:not(.rt-day):not(.tr-steps) td')].filter((td) => {
    const cs = getComputedStyle(td);
    return vw >= 1024 && td.scrollHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom) > parseFloat(cs.lineHeight) * 1.5;
  }).length;
  // S7a: 375에서 run 표 한 줄 안의 셀끼리 글자가 겹치면 안 된다
  const rg = (el) => { const r = document.createRange(); r.selectNodeContents(el); return [...r.getClientRects()].filter((x) => x.width > 0); };
  const hit = (a, b) => a.some((x) => b.some((y) => x.left < y.right - 0.5 && y.left < x.right - 0.5 && x.top < y.bottom - 0.5 && y.top < x.bottom - 0.5));
  g.rtOverlapBad = vw !== 375 ? 0 : [...document.querySelectorAll('.rt tbody tr:not(.rt-day)')].reduce((n, tr) => {
    const c = [...tr.cells].map(rg);
    for (let i = 0; i < c.length; i++) for (let j = i + 1; j < c.length; j++) if (hit(c[i], c[j])) n++;
    return n;
  }, 0);
  g.tileOverflowBad = [...document.querySelectorAll('.figs .fig-v, .figs .fig-l, .figs .fig-s')].filter((el) => el.scrollWidth > el.clientWidth + 1).length;
  return g;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const tipOn = (page, idx) => page.evaluate((i) => { const t = document.querySelectorAll('.cite > .tip')[i]; const cs = getComputedStyle(t); return cs.visibility === 'visible' && parseFloat(cs.opacity) > 0.5; }, idx);

async function open(ctx, path, external) {
  const page = await ctx.newPage();
  page.on('request', (r) => { if (!r.url().startsWith(base) && !r.url().startsWith('data:')) external.push(r.url()); });
  await page.goto(base + path, { waitUntil: 'networkidle' });
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(100);
  return page;
}

async function gates(browser, name, viewports, out, external) {
  for (const [w, h, mobile] of viewports) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, isMobile: mobile, hasTouch: mobile });
    for (const p of pages) {
      const page = await open(ctx, p.path, external);
      out.push({ browser: name, vw: w, page: p.name, topic: !!p.topic, gate: await page.evaluate(gateInBrowser, [WEIGHTS, TOKENS]) });
      await page.close();
    }
    await ctx.close();
  }
}

async function touch(browser, topicPath) {
  const ctx = await browser.newContext({ viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true });
  const page = await ctx.newPage();
  await page.goto(base + topicPath, { waitUntil: 'networkidle' });
  const first = page.locator('.dp a.ref').first();
  const href = await first.getAttribute('href');
  await first.tap();
  await page.waitForTimeout(200);
  const res = await page.evaluate((h) => ({ hash: location.hash, target: !!document.querySelector(h) && document.querySelector(h).classList.contains('src') }), href);
  await ctx.close();
  return { href, ...res };
}

async function behavior(browser, longTopic) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const b = {};
  let page = await ctx.newPage();
  await page.goto(base + longTopic, { waitUntil: 'networkidle' });
  const nCites = await page.locator('.cite > .tip').count();
  b.cites = nCites;
  if (nCites >= 2) {
    // 화면 안에 함께 보이는 인용 번호들(마우스가 정확히 올라간 시각부터 재려고 좌표로 움직임)
    await page.evaluate(() => { const r = document.querySelector('.dp .cite > .ref').getBoundingClientRect(); window.scrollTo(0, window.scrollY + r.top - 150); });
    await sleep(100);
    const pos = await page.evaluate(() => [...document.querySelectorAll('.cite > .ref')].map((a, i) => { const r = a.getBoundingClientRect(); const x = r.x + r.width / 2, y = r.y + r.height / 2; return { i, x, y, ok: r.top > 0 && r.bottom < innerHeight && a.contains(document.elementFromPoint(x, y)) }; }).filter((p) => p.ok)); // 미니 바에 가린 번호는 뺌
    const A = pos[0];
    await page.mouse.move(2, 2);
    await sleep(300);
    await page.mouse.move(A.x, A.y);
    await sleep(60);
    b.early = await tipOn(page, A.i); // 0.15초 전에는 숨김
    await sleep(340);
    b.shown = await tipOn(page, A.i);
    const rect = await page.evaluate((i) => { const r = document.querySelectorAll('.cite > .tip')[i].getBoundingClientRect(); return { l: r.left - 8, r: r.right + 8, t: r.top - 8, b: r.bottom + 8 }; }, A.i);
    const B = pos.find((p) => p.i !== A.i && !(p.x > rect.l && p.x < rect.r && p.y > rect.t && p.y < rect.b));
    await page.mouse.move(2, 2);
    await sleep(300);
    b.lingers = await tipOn(page, A.i); // 벗어나도 0.6초 유지
    await sleep(800);
    b.closed = !(await tipOn(page, A.i)); // 1초 뒤 닫힘
    if (B) {
      await page.mouse.move(A.x, A.y);
      await sleep(400);
      await page.mouse.move(B.x, B.y);
      await sleep(400);
      b.expectOnly = B.i;
      b.only = await page.evaluate(() => [...document.querySelectorAll('.cite > .tip')].map((t, i) => { const cs = getComputedStyle(t); return cs.visibility === 'visible' && parseFloat(cs.opacity) > 0.5 ? i : -1; }).filter((i) => i >= 0));
    }
  }
  await ctx.close();
  return b;
}

// 색인 탭(600 미만에서만 있음, :target + :has): 기본은 토픽, #repos면 레포, 탭을 누르면 레포. 넓은 화면은 두 판이 함께 보임
async function tabs(browser, homePath) {
  const panel = (pg) => pg.evaluate(() => Object.fromEntries(['topics', 'repos'].map((k) => { const cs = getComputedStyle(document.getElementById(k)); return [k, cs.display === 'none' ? 'hidden' : cs.visibility]; })));
  const r = {};
  let ctx = await browser.newContext({ viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true });
  const page = await ctx.newPage();
  await page.goto(base + homePath, { waitUntil: 'networkidle' });
  r.tabDefault = await panel(page);
  await page.goto(base + homePath + '#repos', { waitUntil: 'networkidle' });
  r.tabRepos = await panel(page);
  await page.goto(base + homePath, { waitUntil: 'networkidle' });
  await page.click('.t-repos');
  r.tabClick = await panel(page);
  await ctx.close();
  ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const wide = await ctx.newPage();
  await wide.goto(base + homePath, { waitUntil: 'networkidle' });
  r.wide = await panel(wide);
  await ctx.close();
  return r;
}

// 상세 PC(1280): 한참 스크롤해도 목록으로 가는 머리(.top)와 옆 열(핵심 수치·출처, sticky)이 화면 안. v1의 미니 바(제목이 빠지면 내려오는 바)를 대신하는 같은 보장
async function sideSticky(browser, longTopic) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.goto(base + longTopic, { waitUntil: 'networkidle' });
  await page.evaluate(() => window.scrollTo(0, 1400));
  await sleep(300);
  const res = await page.evaluate(() => { const t = document.querySelector('.top').getBoundingClientRect(), s = document.querySelector('.paper-side').getBoundingClientRect(), b = document.querySelector('.back');
    return { scrollY: Math.round(scrollY), topTop: Math.round(t.top), sideTop: Math.round(s.top), sideBottom: Math.round(s.bottom), backVisible: b.getBoundingClientRect().height > 0, h: innerHeight }; });
  await ctx.close();
  return res;
}

// D-1·D-40·C-10: 두 탭을 실제로 눌렀을 때 스크롤 위치가 거의 같고 머리(.top)가 가려지지 않음(375, 탭이 있는 폭)
async function tabAnchorScroll(browser, homePath, viewport) {
  const ctx = await browser.newContext({ viewport, isMobile: true, hasTouch: true });
  const page = await ctx.newPage();
  const scrollState = () => ({ y: Math.round(window.scrollY), navTop: Math.round(document.querySelector('.top').getBoundingClientRect().top) });
  await page.goto(base + homePath, { waitUntil: 'networkidle' });
  await page.click('.t-topics');
  await sleep(50);
  const topics = await page.evaluate(scrollState);
  await page.click('.t-repos');
  await sleep(50);
  const repos = await page.evaluate(scrollState);
  await ctx.close();
  return { topics, repos, diff: Math.abs(topics.y - repos.y) };
}

// ── 목록 위에 뜨는 종이(paper.js, WebKit 390·834·1280). 판정은 check_public.judge_paper ──
// 탭은 좌표로 누른다(locator.tap은 누르기 전에 화면을 스크롤해 "전" scrollY를 틀어서). 끌기는 touches를 붙인 합성 이벤트(WebKit이 Touch 생성자를 막음)
const DEV = { 390: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true }, 834: { viewport: { width: 834, height: 1194 }, isMobile: true, hasTouch: true },
  1280: { viewport: { width: 1280, height: 800 } } };
const fire = (pg, type, x, y, sel) => pg.evaluate(([type, x, y, sel]) => {
  const el = document.querySelector(sel), e = new Event(type, { bubbles: true, cancelable: true }), t = [{ clientX: x, clientY: y, identifier: 1, target: el }];
  Object.defineProperty(e, 'touches', { value: type === 'touchend' ? [] : t }); Object.defineProperty(e, 'changedTouches', { value: t }); el.dispatchEvent(e);
}, [type, x, y, sel]);
const dragDown = async (pg, sel, step = 25) => { await fire(pg, 'touchstart', 200, 300, sel); for (let i = 1; i <= 8; i++) { await sleep(16); await fire(pg, 'touchmove', 200, 300 + step * i, sel); } await fire(pg, 'touchend', 200, 300 + step * 8, sel); await sleep(700); };
const state = (pg) => pg.evaluate(() => ({ path: location.pathname, y: Math.round(scrollY), ov: !!document.querySelector('.ov'), fly: !!document.querySelector('.ov.fly'),
  title: (document.querySelector('.ov .t-t') || {}).textContent || null, sk: !!document.querySelector('.ov .paper.sk'), up: document.documentElement.classList.contains('up'),
  overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth }));
// 화면 안에 다 보이는 행 중 마지막(머리에 가리지 않은 것)을 좌표로 누른다
const pressRow = async (pg, w, first = false) => {
  const r = await pg.evaluate((first) => { const hd = document.querySelector('.top').getBoundingClientRect().bottom, rows = [...document.querySelectorAll('#topics .row')];
    const v = rows.filter((a) => { const q = a.getBoundingClientRect(); return q.top > hd + 4 && q.bottom < innerHeight - 4; })[first ? 'shift' : 'pop']() || rows[0], q = v.getBoundingClientRect();
    return { x: q.left + 40, y: q.top + 16, href: v.getAttribute('href'), title: v.querySelector('.row-t').textContent }; }, first);
  if (w === 1280) await pg.mouse.click(r.x, r.y); else await pg.touchscreen.tap(r.x, r.y);
  await sleep(1100);
  return r;
};
const pressSel = async (pg, w, sel) => {
  await pg.evaluate((s) => document.querySelector(s).scrollIntoView({ block: 'center' }), sel); await sleep(100);
  const [x, y] = await pg.evaluate((s) => { const q = document.querySelector(s).getBoundingClientRect(); return [q.left + 20, q.top + q.height / 2]; }, sel);
  if (w === 1280) await pg.mouse.click(x, y); else await pg.touchscreen.tap(x, y);
  await sleep(800);
};
async function paperFlow(wk, home, topic, w) {
  const ctx = await wk.newContext(DEV[w]), pg = await ctx.newPage(), errs = [], r = { errs };
  pg.on('pageerror', (e) => errs.push(e.message));
  const go = async () => { await pg.goto(base + home, { waitUntil: 'networkidle' }); await pg.evaluate(() => document.fonts.ready); };
  await go(); r.home0 = await state(pg);
  // 1. 맨 위에서 열고 뒤로
  r.row = await pressRow(pg, w); r.open = await state(pg); r.openWide = r.open.overflow;
  // 넓은 화면(종이가 화면보다 좁음): 종이를 스크롤해도 종이 바깥(양옆·아래 모서리)은 어둠막 + 뒤 목록 그대로
  const bg = () => pg.evaluate(() => { const L = document.getElementById('list').getBoundingClientRect(), pts = [[6, 120], [6, innerHeight - 8], [innerWidth - 6, innerHeight - 8]];
    return { y: Math.round(scrollY), scrim: pts.map(([x, y]) => (document.elementFromPoint(x, y) || {}).className === 'ov-s'), listCovers: L.top <= 0 && L.bottom >= innerHeight - 1 }; });
  if (w !== 390) { r.bg = [await bg()]; for (const y of [600, 1e6]) { await pg.evaluate((y) => scrollTo(0, y), y); await sleep(200); r.bg.push(await bg()); } await pg.evaluate(() => scrollTo(0, 0)); await sleep(100); }
  await pg.goBack(); await sleep(800); r.back = await state(pg);
  // 2. 스크롤한 뒤 열고 손으로 닫기(터치: 끌어내리기, PC: Esc)
  await pg.evaluate(() => scrollTo(0, 140)); await sleep(150); r.before = await state(pg);
  r.row2 = await pressRow(pg, w); r.open2 = await state(pg);
  if (w === 1280) { await pg.keyboard.press('Escape'); await sleep(800); } else { await pg.evaluate(() => scrollTo(0, 0)); await sleep(60); await dragDown(pg, '.ov'); }
  r.closed2 = await state(pg);
  // 3. 다음 2번(제자리 교체, 기록 바꿔 쓰기) 뒤 뒤로 한 번 = 목록
  await pg.evaluate(() => scrollTo(0, 0)); await sleep(100); r.row3 = await pressRow(pg, w, true); r.open3 = await state(pg);
  const nexts = [];
  for (let i = 0; i < 2; i++) { if (!(await pg.$('.ov .pn-next'))) break; await pressSel(pg, w, '.ov .pn-next'); nexts.push(await state(pg)); }
  r.nexts = nexts;
  await pg.goBack(); await sleep(800); r.afterNextBack = await state(pg);
  // 4. PC: 바깥 누르기·작은 × / 터치: 손잡이 탭으로는 안 닫힘
  await pg.evaluate(() => scrollTo(0, 0)); await sleep(100); await pressRow(pg, w);
  if (w === 1280) { await pg.mouse.click(16, 400); await sleep(800); r.outside = await state(pg); await pressRow(pg, w); await pressSel(pg, w, '.ov .x'); r.xClose = await state(pg); }
  else { await pressSel(pg, w, '.ov .grip'); r.gripTap = await state(pg); await pg.goBack(); await sleep(800); r.gripBack = await state(pg); }
  // 5. 뒤로 → 앞으로(다시 뜸) → 새로고침(온전한 상세)
  await pressRow(pg, w); await pg.goBack(); await sleep(800); await pg.goForward(); await sleep(1200); r.forward = await state(pg);
  await pg.reload({ waitUntil: 'networkidle' }); r.reload = await pg.evaluate(() => ({ path: location.pathname, direct: !!document.querySelector('.topic-desk .paper'), srcs: !!document.querySelector('.srcs'), ov: !!document.querySelector('.ov') }));
  // 6. 주차 시트(터치: 끌어내려 닫기, PC: Esc)
  await go(); await pg.evaluate(() => scrollTo(0, 200)); await sleep(100); r.sheetBefore = await pg.evaluate(() => Math.round(scrollY));
  await pg.evaluate(() => document.getElementById('weeks').showPopover()); await sleep(450);
  r.sheetOpen = await pg.evaluate(() => document.getElementById('weeks').matches(':popover-open'));
  if (w === 1280) { await pg.keyboard.press('Escape'); await sleep(450); } else { await fire(pg, 'touchstart', 200, 700, '#weeks'); for (let i = 1; i <= 8; i++) { await sleep(16); await fire(pg, 'touchmove', 200, 700 + 25 * i, '#weeks'); } await fire(pg, 'touchend', 200, 900, '#weeks'); await sleep(600); }
  r.sheetClosed = await pg.evaluate(() => ({ open: document.getElementById('weeks').matches(':popover-open'), y: Math.round(scrollY) }));
  // 7. 상세 주소를 바로 열기: 온전한 문서, 닫으면(Esc) 그 주 목록의 그 행으로
  await pg.goto(base + topic, { waitUntil: 'networkidle' });
  r.direct = await pg.evaluate(() => ({ paper: !!document.querySelector('.topic-desk .paper .t-t'), back: document.querySelector('.back').getAttribute('href'), overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth }));
  await pg.keyboard.press('Escape'); await sleep(1200); r.directEsc = await pg.evaluate(() => location.pathname + location.hash);
  await ctx.close();
  return r;
}
async function paperEdge(wk, home) {
  const r = {};
  // 느린 망: 상세 가져오기를 1.5초 늦추면 제목만 얹은 빈 종이가 먼저 뜨고, 오면 채운다
  let ctx = await wk.newContext(DEV[390]), pg = await ctx.newPage();
  await pg.route(/\/topic\/[\w-]+\/$/, async (route) => { await sleep(1500); await route.continue(); });
  await pg.goto(base + home, { waitUntil: 'networkidle' }); const row = await pressRow(pg, 390);
  r.slowEarly = await state(pg); await sleep(1500); r.slowLate = await state(pg); r.slowRow = row.title;
  await ctx.close();
  // 가져오기 실패: 그 문서로 그냥 이동
  ctx = await wk.newContext(DEV[390]); pg = await ctx.newPage();
  await pg.goto(base + home, { waitUntil: 'networkidle' });
  await pg.route(/\/topic\/[\w-]+\/$/, (route, req) => (req.resourceType() === 'fetch' ? route.abort() : route.continue()));
  const row2 = await pressRow(pg, 390); await sleep(800); r.fail = { path: await pg.evaluate(() => location.pathname), want: row2.href, paper: await pg.evaluate(() => !!document.querySelector('.topic-desk .paper')) };
  await ctx.close();
  // 움직임 줄임: 열고 닫아도 scrollY 그대로
  ctx = await wk.newContext({ ...DEV[390], reducedMotion: 'reduce' }); pg = await ctx.newPage();
  await pg.goto(base + home, { waitUntil: 'networkidle' }); await pg.evaluate(() => scrollTo(0, 140)); await sleep(100); r.rmBefore = await pg.evaluate(() => Math.round(scrollY));
  await pressRow(pg, 390); r.rmOpen = await state(pg); await pg.goBack(); await sleep(800); r.rmBack = await state(pg);
  await ctx.close();
  // 스크립트 끔: 행 한 번 탭 = 그 상세 문서, 시트는 popover로 열림
  ctx = await wk.newContext({ ...DEV[390], javaScriptEnabled: false }); pg = await ctx.newPage();
  await pg.goto(base + home, { waitUntil: 'networkidle' });
  const row3 = await pg.evaluate(() => { const a = document.querySelectorAll('#topics .row')[1], q = a.getBoundingClientRect(); return { x: q.left + 40, y: q.top + 16, href: a.getAttribute('href') }; });
  await pg.touchscreen.tap(row3.x, row3.y); await pg.waitForLoadState('networkidle'); await sleep(300);
  r.nojs = { path: await pg.evaluate(() => location.pathname), want: row3.href, paper: await pg.evaluate(() => !!document.querySelector('.topic-desk .paper')) };
  await pg.goto(base + home, { waitUntil: 'networkidle' });
  r.nojs.rowsAllLinks = await pg.evaluate(() => [...document.querySelectorAll('#topics .row')].every((a) => a.tagName === 'A' && /\/topic\/[\w-]+\/$/.test(a.getAttribute('href'))));
  await pg.click('.wk-b'); await sleep(400); r.nojs.sheet = await pg.evaluate(() => document.getElementById('weeks').matches(':popover-open'));
  await ctx.close();
  return r;
}
async function paperAll(wk, pages) {
  const home = pages[0].path, topic = pages.find((p) => p.topic).path, b = await wk.launch(), out = { flows: {} };
  try {
    for (const w of [390, 834, 1280]) out.flows[w] = await paperFlow(b, home, topic, w);
    out.edge = await paperEdge(b, home);
  } finally { await b.close(); }
  return out;
}

(async () => {
  const out = { gates: [], external: [] };
  const chromium = await pw.chromium.launch();
  await gates(chromium, 'chromium', [[375, 812, true], [768, 1024, false], [1280, 900, false]], out.gates, out.external);
  const longTopic = (pages.find((p) => p.longTopic) || pages.find((p) => p.topic)).path;
  out.behavior = await behavior(chromium, longTopic);
  Object.assign(out.behavior, await tabs(chromium, pages[0].path));
  out.behavior.tabScroll = await tabAnchorScroll(chromium, pages[0].path, { width: 375, height: 812 });
  out.behavior.side = await sideSticky(chromium, longTopic);
  await chromium.close();
  const webkit = await pw.webkit.launch();
  await gates(webkit, 'webkit', [[375, 812, true], [1280, 900, false]], out.gates, out.external);
  out.touch = await touch(webkit, pages.find((p) => p.topic).path);
  out.tabScrollMobile = await tabAnchorScroll(webkit, pages[0].path, { width: 375, height: 812 });
  out.paper = await paperAll(pw.webkit, pages);
  out.about = await require('./gate_about.js').aboutAll(pw.webkit, base, pages[0].path);
  await webkit.close();
  out.tokens = TOKENS;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stderr.write(String(e && e.stack || e) + '\n'); process.exit(2); });
