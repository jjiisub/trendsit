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
  // 6 인용 누를 영역(2026-12-01 개정): 보이는 배지는 작고 누를 영역은 보이지 않는 여백이라, 상자 크기가 아니라 실제로 눌리는 범위를 잰다.
  // 배지 가운데에서 1px씩 바깥으로 elementFromPoint가 그 번호인 끝까지 = 가로·세로 누를 폭. 24px 미만이면 작음. 배지 가운데가 다른 것이면(가려짐) 작음
  const small = [], hideTips = document.head.appendChild(document.createElement('style'));
  hideTips.textContent = '.tip{display:none!important}';   // 측정 동안만: 커서 자리에 따라 :hover로 뜬 툴팁이 번호 아래를 가리지 않게
  for (const a of document.querySelectorAll('a.ref')) {
    if (!a.getClientRects().length) continue;
    a.scrollIntoView({ block: 'center' });
    const b = (a.firstElementChild || a).getBoundingClientRect(), cx = b.left + b.width / 2, cy = b.top + b.height / 2;
    const on = (x, y) => { const e = document.elementFromPoint(x, y); return !!e && e.closest('a.ref') === a; };
    const reach = (dx, dy) => { let k = 0; while (k < 40 && on(cx + dx * (k + 1), cy + dy * (k + 1))) k++; return k; };
    const w = on(cx, cy) ? reach(-1, 0) + reach(1, 0) + 1 : 0, h = on(cx, cy) ? reach(0, -1) + reach(0, 1) + 1 : 0;
    if (w < 24 || h < 24) small.push([w, h]);
  }
  hideTips.remove(); window.scrollTo(0, 0);
  g.smallRefs = small.length;
  g.smallRefsEx = small.slice(0, 3);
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
  // 타일 글자 잘림: 글자(텍스트 줄 상자)가 칸의 내용 상자 밖으로 나간 것. 2026-12-01부터 scrollWidth 대신 글자 상자로 잰다 —
  // 인용 번호의 보이지 않는 누를 영역(::after, 칸 경계에서 overflow-x:clip으로 잘림)이 scrollWidth에는 잡혀 글자 잘림으로 오인되기 때문
  g.tileOverflowBad = [...document.querySelectorAll('.figs .fig-v, .figs .fig-l, .figs .fig-s')].filter((el) => {
    const b = el.getBoundingClientRect(), cs = getComputedStyle(el), l = b.left + parseFloat(cs.paddingLeft) - 1, r = b.right - parseFloat(cs.paddingRight) + 1;
    const tw = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (tw.nextNode()) { if (tw.currentNode.parentElement.closest('.tip')) continue; const rg = document.createRange(); rg.selectNodeContents(tw.currentNode); for (const q of rg.getClientRects()) if (q.width && (q.left < l || q.right > r)) return true; }
    return el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflowX !== 'clip';
  }).length;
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
  // 2026-12-01(사용자 지적 "탭 누르면 튐"): 조금 내려 둔 채 탭을 눌러도 scrollY 그대로, 기록이 쌓이지 않음(뒤로 = 이전 문서)
  // 목록이 짧아(픽스처) 60까지 못 내리면 아래 여백을 붙여 내릴 수 있게 한다(재는 것은 탭이 스크롤을 건드리는지)
  await page.goto(base + homePath, { waitUntil: 'networkidle' }); await page.evaluate(() => { document.body.style.paddingBottom = '1200px'; scrollTo(0, 60); }); await sleep(100);
  const h0 = await page.evaluate(() => history.length);
  await page.click('.t-repos'); await sleep(100); await page.click('.t-topics'); await sleep(100);
  const keep = await page.evaluate((h0) => ({ y: Math.round(scrollY), grew: history.length - h0, repos: getComputedStyle(document.getElementById('repos')).display }), h0);
  await ctx.close();
  return { topics, repos, diff: Math.abs(topics.y - repos.y), keep };
}

// 인용 번호(WebKit 390·834·1280, 2026-12-01): 보이는 배지 크기(글자 대비), 누를 영역(터치 44·마우스 28 목표), 넓힌 영역 안에서 다른 번호가 더 가까운데
// 이 번호가 잡히거나 이 번호가 더 가까운데 다른 번호가 잡히는 점(엉뚱한 번호), 번호가 있는 글 덩어리의 줄 간격이 벌어진 곳, 가로 넘침
async function citeHit(wk, paths) {
  const out = {};
  for (const w of [390, 834, 1280]) {
    const ctx = await wk.newContext(DEV[w]), pg = await ctx.newPage(), agg = { refs: 0, wrong: [], badgeMax: 0, ratioMax: 0, hitMin: 1e9, hitMinSolo: 1e9, widen: [], overflow: 0, hit: 0 };
    for (const path of paths) {
      await pg.goto(base + path, { waitUntil: 'networkidle' }); await pg.evaluate(() => document.fonts.ready);
      const r = await pg.evaluate(() => {
        document.head.appendChild(document.createElement('style')).textContent = '.tip{display:none!important}';
        const refs = [...document.querySelectorAll('a.ref')].filter((a) => a.getClientRects().length), o = { refs: refs.length, wrong: [], badgeMax: 0, ratioMax: 0, hitMin: 1e9, hitMinSolo: 1e9, widen: [] };
        o.hit = refs[0] ? parseFloat(getComputedStyle(refs[0]).getPropertyValue('--hit')) : 0;
        const at = (x, y) => { const e = document.elementFromPoint(x, y); return e && e.closest('a.ref'); };
        // 어느 번호가 맞는가: 줄이 다르면 세로로 가까운 번호(그 줄), 같은 줄이면 가로로 가까운 번호(배지 상자까지 거리). 2px 안쪽 차이는 경계로 본다
        const closer = (q, o, x, y) => { const vy = Math.abs(y - (q.top + q.bottom) / 2) - Math.abs(y - (o.top + o.bottom) / 2);
          if (Math.abs((q.top + q.bottom) / 2 - (o.top + o.bottom) / 2) > 4) return vy < -2;
          return Math.max(q.left - x, 0, x - q.right) < Math.max(o.left - x, 0, x - o.right) - 2; };
        for (const a of refs) {
          a.scrollIntoView({ block: 'center' });
          const s = a.firstElementChild.getBoundingClientRect(), cx = s.left + s.width / 2, cy = s.top + s.height / 2, host = a.closest('.cite').parentElement;
          o.badgeMax = Math.max(o.badgeMax, s.height); o.ratioMax = Math.max(o.ratioMax, s.height / parseFloat(getComputedStyle(host).fontSize));
          const reach = (dx, dy) => { let k = 0; while (k < 40 && at(cx + dx * (k + 1), cy + dy * (k + 1)) === a) k++; return k; };
          const cell = a.closest('.fig-l, .ev-t');   // 칸: 수치 줄의 라벨 열, 사건 흐름의 글 열. 칸 경계 바로 밖(2px)은 그 번호가 아니어야 한다
          if (cell) { const c = cell.getBoundingClientRect(); for (const x of [c.left - 2, c.right + 2]) if (at(x, cy) === a) o.outCell = (o.outCell || 0) + 1; }
          const W = reach(-1, 0) + reach(1, 0) + 1, H = reach(0, -1) + reach(0, 1) + 1, solo = !a.closest('.cite+.cite, .cite:has(+.cite)') && !cell;   // 칸 안 번호는 칸 경계에서 잘릴 수 있어 24 이상만 본다
          o.hitMin = Math.min(o.hitMin, W, H); if (solo) o.hitMinSolo = Math.min(o.hitMinSolo, W);
          for (let i = 0; i < 9; i++) for (let j = 0; j < 9; j++) {
            const x = cx - o.hit / 2 + 1 + (o.hit - 2) * i / 8, y = cy - o.hit * .34 + 1 + (o.hit - 2) * j / 8, e = at(x, y);   // 영역 안쪽 점(경계 제외, 위 34%·아래 66%)
            if (e && e !== a && closer(s, e.firstElementChild.getBoundingClientRect(), x, y)) o.wrong.push(a.textContent + '→' + e.textContent);
          }
        }
        for (const p of document.querySelectorAll('.dp, .fig-l, .dg-s, .ev-t')) {
          if (!p.querySelector('.ref')) continue;
          const lh = parseFloat(getComputedStyle(p).lineHeight), tops = new Set(), tw = document.createTreeWalker(p, NodeFilter.SHOW_TEXT);
          while (tw.nextNode()) { const n = tw.currentNode; if (n.parentElement.closest('.tip, .ref, .fig-s')) continue; const rg = document.createRange(); rg.selectNodeContents(n); for (const q of rg.getClientRects()) if (q.width) tops.add(Math.round(q.top + scrollY)); }
          const ts = [...tops].sort((x, y) => x - y); for (let i = 1; i < ts.length; i++) if (ts[i] - ts[i - 1] > 2 && ts[i] - ts[i - 1] > lh + 1.5) o.widen.push([p.className, lh, ts[i] - ts[i - 1]]);
        }
        o.overflow = document.documentElement.scrollWidth - document.documentElement.clientWidth;
        return o;
      });
      agg.outCell = (agg.outCell || 0) + (r.outCell || 0); agg.refs += r.refs; agg.wrong.push(...r.wrong); agg.widen.push(...r.widen); agg.overflow = Math.max(agg.overflow, r.overflow); agg.hit = r.hit || agg.hit;
      agg.badgeMax = Math.max(agg.badgeMax, r.badgeMax); agg.ratioMax = Math.max(agg.ratioMax, r.ratioMax); agg.hitMin = Math.min(agg.hitMin, r.hitMin); agg.hitMinSolo = Math.min(agg.hitMinSolo, r.hitMinSolo);
    }
    agg.wrong = agg.wrong.slice(0, 5); agg.widen = agg.widen.slice(0, 5); agg.ratioMax = +agg.ratioMax.toFixed(2);
    out[w] = agg; await ctx.close();
  }
  return out;
}

// ── 목록 위에 뜨는 종이(paper.js, WebKit 390·834·1280). 판정은 check_public.judge_paper ──
// 탭은 좌표로 누른다(locator.tap은 누르기 전에 화면을 스크롤해 "전" scrollY를 틀어서). 끌기는 touches를 붙인 합성 이벤트(WebKit이 Touch 생성자를 막음)
const innerHeightOf = (w) => ({ 390: 844, 834: 1194, 1280: 800 })[w];
const DEV = { 390: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true }, 834: { viewport: { width: 834, height: 1194 }, isMobile: true, hasTouch: true },
  1280: { viewport: { width: 1280, height: 800 } } };
const fire = (pg, type, x, y, sel) => pg.evaluate(([type, x, y, sel]) => {
  const el = document.querySelector(sel), e = new Event(type, { bubbles: true, cancelable: true }), t = [{ clientX: x, clientY: y, identifier: 1, target: el }];
  Object.defineProperty(e, 'touches', { value: type === 'touchend' ? [] : t }); Object.defineProperty(e, 'changedTouches', { value: t }); el.dispatchEvent(e);
}, [type, x, y, sel]);
const dragDown = async (pg, sel, step = 25) => { await fire(pg, 'touchstart', 200, 300, sel); for (let i = 1; i <= 8; i++) { await sleep(16); await fire(pg, 'touchmove', 200, 300 + step * i, sel); } await fire(pg, 'touchend', 200, 300 + step * 8, sel); await sleep(700); };
const state = (pg) => pg.evaluate(() => ({ path: location.pathname, y: Math.round(scrollY), ov: !!document.querySelector('.ov'), fly: !!document.querySelector('.ov.fly'),
  // 제목 끝의 공개 표시("원문과 다를 수 있음", .chk 링크)는 목록 행 제목에 없으므로 빼고 비교한다(2026-12-02 실제 데이터 390에서 이것만으로 실패)
  title: (() => { const t = document.querySelector('.ov .t-t'); if (!t) return null; const c = t.cloneNode(true); c.querySelectorAll('.chk').forEach((e) => e.remove()); return c.textContent.trimEnd(); })(), sk: !!document.querySelector('.ov .paper.sk'), up: document.documentElement.classList.contains('up'),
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
  // 모든 폭(2026-12-01): 종이를 스크롤해도 뒤 목록은 제자리(얼린 목록의 화면 위치가 스크롤 0·600·끝에서 같음, 종이가 올라가 덮음).
  // 넓은 화면(종이가 화면보다 좁음): 종이 바깥(양옆·아래 모서리)은 어둠막 + 뒤 목록. 폰(종이가 폭을 다 덮음): 스크롤 0에서 위 틈은 어둠막,
  // 그리고 화면 아래 가장자리에 고정 요소(얼린 목록·어둠막)가 닿지 않음(아이폰 사파리 아래 막대가 종이색을 가져가는 조건)
  const bg = () => pg.evaluate(() => { const Le = document.getElementById('list'), L = Le.getBoundingClientRect(), S = document.querySelector('.ov-s').getBoundingClientRect(), wide = innerWidth >= 600;
    const pts = wide ? [[6, 120], [6, innerHeight - 8], [innerWidth - 6, innerHeight - 8]] : [[6, 20], [innerWidth - 6, 20]];
    return { y: Math.round(scrollY), wide, listTop: Math.round(L.top), pos: getComputedStyle(Le).position, scrim: pts.map(([x, y]) => (document.elementFromPoint(x, y) || {}).className === 'ov-s'),
      listCovers: L.top <= 0 && L.bottom >= innerHeight - 1, bottomFree: L.bottom < innerHeight - 40 && S.bottom < innerHeight - 40,
      // 맨 위 고무줄(종이가 더 내려옴)에 문서 바탕이 드러나지 않게: 얼린 목록·어둠막이 종이 윗변 + 150px까지 덮음(12/2, R26)
      rubber: Math.round(Math.min(L.bottom, S.bottom) - document.querySelector('.sh-in').getBoundingClientRect().top) }; });
  r.bg = [await bg()]; for (const y of [600, 1e6]) { await pg.evaluate((y) => scrollTo(0, y), y); await sleep(200); r.bg.push(await bg()); } await pg.evaluate(() => scrollTo(0, 0)); await sleep(100);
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
  // 4. 모든 폭: 바깥(종이 위 틈·양옆) 누르기, Esc(아이패드·폰 키보드 포함)로 닫힘. PC: 작은 × / 터치: 손잡이 탭으로는 안 닫힘(일부러 다름)
  await pg.evaluate(() => scrollTo(0, 0)); await sleep(100); await pressRow(pg, w);
  if (w === 1280) await pg.mouse.click(16, 400); else await pg.touchscreen.tap(w / 2, 24);
  await sleep(800); r.outside = await state(pg);
  await pressRow(pg, w); await pg.keyboard.press('Escape'); await sleep(800); r.escClose = await state(pg);
  await pressRow(pg, w);
  if (w === 1280) { await pressSel(pg, w, '.ov .x'); r.xClose = await state(pg); }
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
  // 닫은 뒤 다시 열어도 아래에서 올라옴(인라인 transition:none이 남지 않음). 닫기(Esc·끌기)는 내려가는 전환을 거친 뒤 닫힘
  await sleep(400); r.sheetStyle = await pg.evaluate(() => document.getElementById('weeks').style.cssText);
  r.sheetReopen = await pg.evaluate(() => new Promise((res) => { const WK = document.getElementById('weeks'); WK.showPopover(); requestAnimationFrame(() => { const t = WK.getAnimations().map((a) => a.transitionProperty || a.animationName); res({ anim: t, open: WK.matches(':popover-open') }); }); }));
  await sleep(450); await pg.keyboard.press('Escape');
  r.sheetDown = await pg.evaluate(() => { const WK = document.getElementById('weeks'); return { stillOpen: WK.matches(':popover-open'), anim: WK.getAnimations().map((a) => a.transitionProperty) }; });
  await sleep(700); r.sheetDownEnd = await pg.evaluate(() => document.getElementById('weeks').matches(':popover-open'));
  // 6b. 스크롤 400(넓은 화면은 토픽 판이 붙어 있는 자리)에서 열어도 뒤 목록은 보이던 자리 그대로(0.975배 축소만). 2026-12-01 1280에서 토픽 판이 72px 튐
  // 판이 실제로 붙어 따라 내려온 자리에서 연다: 토픽 판이 레포 판보다 길면(그리드 한 줄의 높이 = 토픽 판) 붙을 틈이 없어 스크롤 400에서 판은 그냥 올라가 있고
  // 튐도 생기지 않는다((나) 판 1280: 판 윗변 -231 → 되돌림(R09)을 못 잡음, 2026-12-02). 레포 판 아래에 1600px를 더해 늘 틈을 만든다(측정 전용 스타일)
  await go(); await pg.evaluate(() => { document.head.appendChild(document.createElement('style')).textContent = '#repos{padding-bottom:1600px}'; scrollTo(0, 400); }); await sleep(150);
  r.pinStuck = await pg.evaluate(() => { const t = document.getElementById('topics'); return getComputedStyle(t).position === 'sticky' ? Math.round(t.getBoundingClientRect().top) : null; });   // 붙은 판이면 화면 위 72(머리 아래)
  const rowsAt = () => pg.evaluate(() => [...document.querySelectorAll('#topics .row')].map((a) => a.getBoundingClientRect().top));
  const b4 = await rowsAt(); await pressRow(pg, w);
  const af = await rowsAt(); r.pinJump = Math.round(Math.max(0, ...b4.map((y, i) => (y > -100 && y < innerHeightOf(w) + 100 ? Math.abs(af[i] - y * 0.975) : 0))));
  await pg.keyboard.press('Escape'); await sleep(800);
  // 7. 상세 주소를 바로 열기: 온전한 문서, 닫으면(Esc) 그 주 목록의 그 행으로
  await pg.goto(base + topic, { waitUntil: 'networkidle' });
  r.direct = await pg.evaluate(() => ({ paper: !!document.querySelector('.topic-desk .paper .t-t'), back: document.querySelector('.back').getAttribute('href'), overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth }));
  await pg.keyboard.press('Escape'); await sleep(1200); r.directEsc = await pg.evaluate(() => location.pathname + location.hash);
  await ctx.close();
  return r;
}
// 열 때 화면 아래 띠(2026-12-01 실기 녹화 "상세 누르면 아래가 잠깐 투명"): 올라오는 0.52초를 시간축으로 긁어(애니메이션을 멈추고 40ms씩) 본다.
// ① 올라오는 층은 fixed가 아니고(아이폰 사파리는 fixed 층을 아래 막대 위까지만 그려 막대 뒤 띠에 목록이 비침 — 에뮬레이션으로는 재현이 안 되어 구조로 지킨다)
//    문서 좌표로 화면 아래 150px 넘게까지 덮음 ② 화면 아래 120px 띠에서 종이 윗변(+24)보다 아래 줄은 뒤 목록·어둠막을 숨겨도 그대로(= 종이가 덮음, 모든 시점)
// ③ 시작 시점에는 종이가 아직 아래(윗변 ≥ 화면 85%) — 확 뜨지 않음, 윗변은 시간에 따라 줄곧 올라감 ④ 문서로 바뀐 뒤에도 띠가 종이색, 바탕·theme-color = 종이색
// 띠 두 장(그대로 / 뒤 목록·어둠막을 숨긴 것)의 줄별 차이 비율: 종이가 덮고 있으면 뒤를 숨겨도 그 줄은 달라지지 않는다(글·형광 등 종이 내용과 무관하게)
const bandDiff = (pg, a, b, x0, x1) => pg.evaluate(async ([a, b, x0, x1]) => {
  const img = (s) => new Promise((ok) => { const m = new Image(); m.onload = () => ok(m); m.src = 'data:image/png;base64,' + s; });
  const [i, j] = await Promise.all([img(a), img(b)]), c = document.createElement('canvas'); c.width = i.width; c.height = i.height; const g = c.getContext('2d');
  g.drawImage(i, 0, 0); const A = g.getImageData(0, 0, c.width, c.height).data; g.clearRect(0, 0, c.width, c.height); g.drawImage(j, 0, 0); const B = g.getImageData(0, 0, c.width, c.height).data, rows = [];
  for (let y = 0; y < c.height; y++) { let n = 0, k = 0; for (let x = Math.round(x0); x < Math.round(x1); x++) { const o = (y * c.width + x) * 4; k++; if (Math.max(Math.abs(A[o] - B[o]), Math.abs(A[o + 1] - B[o + 1]), Math.abs(A[o + 2] - B[o + 2])) > 12) n++; } rows.push(n / Math.max(1, k)); }
  return rows;
}, [a.toString('base64'), b.toString('base64'), x0, x1]);
const bandShots = async (pg, w, h) => {
  const clip = { x: 0, y: h - 120, width: w, height: 120 }, a = await pg.screenshot({ clip });
  await pg.evaluate(() => { for (const e of [document.getElementById('list'), document.querySelector('.ov-s')]) e.style.setProperty('visibility', 'hidden', 'important'); });
  const b = await pg.screenshot({ clip });
  await pg.evaluate(() => { for (const e of [document.getElementById('list'), document.querySelector('.ov-s')]) e.style.removeProperty('visibility'); });
  return [a, b];
};
async function paperBand(br, home, w, h, where) {
  const ctx = await br.newContext({ ...DEV[w], viewport: { width: w, height: h }, deviceScaleFactor: 1 }), pg = await ctx.newPage(), r = { w, h, where, bad: [], frames: 0 };
  await pg.goto(base + home, { waitUntil: 'networkidle' }); await pg.evaluate(() => document.fonts.ready);
  await pg.evaluate((wh) => scrollTo(0, wh === 'end' ? 1e6 : wh), where); await sleep(200);
  // 올라옴(0.52초) 끝의 교체 타이머만 늦춰 둔다(시간축을 긁는 동안 그대로). 다른 타이머는 건드리지 않는다(Playwright 내부도 setTimeout을 쓴다)
  await pg.evaluate(() => { const st = window.setTimeout; window.setTimeout = (f, ms, ...a) => st(f, ms === 520 ? 600000 : ms, ...a); });
  const row = await pg.evaluate(() => { const hd = document.querySelector('.top').getBoundingClientRect().bottom, rs = [...document.querySelectorAll('#topics .row')];
    const v = rs.find((a) => { const q = a.getBoundingClientRect(); return q.top > hd + 4 && q.bottom < innerHeight - 4; }) || rs[0], q = v.getBoundingClientRect(); return [q.left + 40, q.top + 16]; });
  if (w === 1280) await pg.mouse.click(...row); else await pg.touchscreen.tap(...row);
  await pg.waitForFunction(() => { const P = document.querySelector('.ov .sh-in'); return P && P.getAnimations().some((a) => a.transitionProperty === 'transform'); }, null, { timeout: 5000 }).catch(() => {});
  const info = await pg.evaluate(() => { window.__A = document.getAnimations().filter((a) => typeof a.effect.getComputedTiming().endTime === 'number'); for (const a of window.__A) a.pause();
    const O = document.querySelector('.ov'), P = document.querySelector('.ov .sh-in'), q = P.getBoundingClientRect();
    return { end: Math.max(0, ...window.__A.map((a) => a.effect.getComputedTiming().endTime)), pos: getComputedStyle(O).position, fly: O.classList.contains('fly'), below: Math.round(O.getBoundingClientRect().bottom - innerHeight), x0: Math.max(0, q.left + 30), x1: Math.min(innerWidth, q.right - 30) }; });
  r.flyPos = info.pos; r.below = info.below;
  if (!info.fly || info.pos === 'fixed' || info.below < 150) r.bad.push(`올라오는 층 ${info.pos}, 화면 아래로 ${info.below}px`);
  let last = 1e9;
  for (let t = 0; t <= info.end + 1; t += 40) {
    const top = await pg.evaluate((t) => { for (const a of window.__A) a.currentTime = t; return document.querySelector('.ov .sh-in').getBoundingClientRect().top; }, t);
    if (t === 0) { r.top0 = Math.round(top); if (top < h * 0.85) r.bad.push(`시작에 종이가 이미 ${Math.round(top)}(화면 ${h})`); }
    if (top > last + 1) r.bad.push(`${t}ms 종이 윗변이 내려감 ${Math.round(last)}→${Math.round(top)}`);
    last = top;
    const rows = await bandDiff(pg, ...(await bandShots(pg, w, h)), info.x0, info.x1);
    const badRows = rows.filter((f, k) => h - 120 + k >= top + 24 && f > 0.02).length;
    if (badRows) r.bad.push(`${t}ms 아래 띠 ${badRows}줄에 뒤 목록이 비침(종이 윗변 ${Math.round(top)})`);
    r.frames++;
  }
  r.topEnd = Math.round(last);
  await ctx.close();
  // 교체 뒤(타이머 그대로): 띠가 종이색, 바탕·theme-color
  const c2 = await br.newContext({ ...DEV[w], viewport: { width: w, height: h }, deviceScaleFactor: 1 }), q = await c2.newPage();
  await q.goto(base + home, { waitUntil: 'networkidle' }); await q.evaluate((wh) => scrollTo(0, wh === 'end' ? 1e6 : wh), where); await sleep(200);
  if (w === 1280) await q.mouse.click(...row); else await q.touchscreen.tap(...row);
  await sleep(1400);
  const after = await q.evaluate(() => { const P = document.querySelector('.ov .sh-in'), b = P && P.getBoundingClientRect(); return { fly: !!document.querySelector('.ov.fly'), top: b ? b.top : null, x0: b ? Math.max(0, b.left + 30) : 0, x1: b ? Math.min(innerWidth, b.right - 30) : 0,
    bg: getComputedStyle(document.documentElement).backgroundColor, tc: document.querySelector('meta[name="theme-color"]').content }; });
  const rows = await bandDiff(q, ...(await bandShots(q, w, h)), after.x0, after.x1);
  const badAfter = rows.filter((f) => f > 0.02).length;
  if (after.fly || after.top === null || badAfter) r.bad.push(`교체 뒤 아래 띠 ${badAfter}줄에 뒤 목록이 비침(fly ${after.fly})`);
  if (after.bg !== 'rgb(251, 249, 243)' || after.tc.toLowerCase() !== '#fbf9f3') r.bad.push(`뜬 동안 바탕 ${after.bg}·theme-color ${after.tc}`);
  await c2.close();
  if (process.env.GATE_LOG) process.stderr.write(`${new Date().toISOString().slice(11, 19)} band ${br.browserType().name()} ${w}x${h} ${where}: ${r.frames} frames, bad ${JSON.stringify(r.bad.slice(0, 2))}\n`);
  return r;
}
async function paperBands(pw) {
  const out = [];
  for (const name of ['webkit', 'chromium']) {
    // Chromium은 폭 셋(390·834·1280, 높이 기본)만: 큰 뷰포트 흉내(390×950)는 WebKit에서(사용자 기기가 아이폰 사파리)
    const sizes = process.env.GATE_QUICK ? (name === 'webkit' ? [[390, 844]] : []) : name === 'webkit' ? [[390, 844], [390, 950], [834, 1194], [1280, 800]] : [[390, 844], [834, 1194], [1280, 800]];   // GATE_QUICK: 되돌림 시험용
    // 한 경우가 멈추면(이 맥의 Chromium에서 드물게 돌아오지 않음) 새 브라우저로 한 번 더. 두 번 다 멈추면 실패로 남긴다
    let br = await pw[name].launch();
    const once = (w, h, where) => Promise.race([paperBand(br, pages[0].path, w, h, where), sleep(120000).then(() => null)]);
    try {
      for (const [w, h] of sizes) for (const where of [0, 400, 'end']) {
        let r = await once(w, h, where);
        if (!r) { await br.close().catch(() => {}); br = await pw[name].launch(); r = await once(w, h, where); }
        out.push({ browser: name, ...(r || { w, h, where, bad: ['2분 넘게 멈춤(두 번)'], frames: 0 }) });
      }
    } finally { await br.close().catch(() => {}); }
  }
  return out;
}

// 닫을 때 화면 아래 띠(2026-12-02 실기 녹화 "닫을 때 아래 막대 띠가 진한 회색 판"): 아이폰 사파리는 화면 아래 가장자리에 닿는 fixed 요소의 바탕색으로
// 아래 막대 띠를 칠한다(에뮬레이션으로는 재현이 안 되어 구조로 지킨다, R03과 같은 종류). 닫기 0.3초를 시간축 40ms로 긁어(끌기는 손을 따라오는 동안도)
// ① 화면 아래 40px 안에 닿는 fixed 요소 0(보이는 것만) ② 닫기 시작 때 뒤 목록 행이 보이던 자리 그대로(≤ 1px) ③ 끝 시점에 종이가 화면 밖·어둠막 0이고 닫힌 직후 행 자리가 같음(≤ 1px)
//    (읽던 자리에서 닫아도 종이가 화면 아래에 남았다가 걷히며 사라지지 않음)
// ④ 닫힌 직후 fixed 요소 0, 바탕(html.up)·theme-color가 목록 쪽
// ⑤ (2026-12-02 실기 녹화 "끝에 조금 남았다가 덜컥") 정리 직전 종이 윗변이 큰 뷰포트 + 40px 아래. 아이폰 사파리는 innerHeight가 큰 뷰포트(아래 막대 뒤까지)보다 작아
//    'short'는 innerHeight를 120px 작게 속여 그 상황을 만든다. 그리고 마지막 40ms에도 평균 속도의 절반 넘게 움직임(끝에서 느려져 화면 아래에 머무르지 않음)
const fixedBottom = (pg) => pg.evaluate(() => [...document.querySelectorAll('body *')].filter((e) => { const c = getComputedStyle(e), ih = window.__ih || innerHeight; if (c.position !== 'fixed' || c.display === 'none' || c.visibility === 'hidden') return false;
  const q = e.getBoundingClientRect(); return q.width > 0 && q.height > 0 && q.bottom > ih - 40 && q.top < ih; }).map((e) => (e.id ? '#' + e.id : '') + '.' + String(e.className).split(' ')[0]));
const rowTops = (pg) => pg.evaluate(() => [...document.querySelectorAll('#topics .row')].map((a) => a.getBoundingClientRect().top));
const maxDiff = (a, b, h) => Math.round(Math.max(0, ...a.map((y, i) => (y > -100 && y < h + 100 ? Math.abs(b[i] - y) : 0))) * 10) / 10;
async function paperClose(br, home, w, how, where, short = false) {
  const h = innerHeightOf(w), ctx = await br.newContext({ ...DEV[w], deviceScaleFactor: 1 }), pg = await ctx.newPage(), r = { w, how: how + (short ? '(작은 innerHeight)' : ''), where, bad: [], frames: 0 };
  await pg.goto(base + home, { waitUntil: 'networkidle' }); await pg.evaluate(() => document.fonts.ready);
  await pg.evaluate(() => scrollTo(0, 140)); await sleep(150);
  const tc0 = await pg.evaluate(() => document.querySelector('meta[name="theme-color"]').content);
  await pressRow(pg, w, true);
  if (!(await pg.$('.ov'))) { r.bad.push('종이가 안 뜸'); await ctx.close(); return r; }
  await pg.evaluate((y) => scrollTo(0, y), where); await sleep(250);
  if (short) await pg.evaluate(() => { window.__ih = innerHeight; Object.defineProperty(window, 'innerHeight', { configurable: true, get: () => window.__ih - 120 }); });
  // 닫기 0.3초 끝의 교체 타이머(wait(300))만 붙잡아 둔다: 시간축을 긁는 동안 종이를 걷지 않게. 다른 타이머는 그대로
  await pg.evaluate(() => { const st = window.setTimeout; window.__rel = []; window.setTimeout = (f, ms, ...a) => (ms === 300 ? (window.__rel.push(() => f(...a)), 0) : st(f, ms, ...a)); });
  const before = await rowTops(pg);
  if (how === 'drag') {   // 손을 따라오는 동안(놓기 전): 한 걸음마다 구조
    await fire(pg, 'touchstart', 200, 300, '.ov');
    for (let i = 1; i <= 8; i++) { await sleep(16); await fire(pg, 'touchmove', 200, 300 + 25 * i, '.ov'); const f = await fixedBottom(pg); if (f.length) { r.bad.push(`끄는 중 ${25 * i}px: 아래 가장자리에 fixed ${f}`); break; } }
    await fire(pg, 'touchend', 200, 500, '.ov');
  } else if (how === 'outside') { if (w === 1280) await pg.mouse.click(16, 400); else if (w === 834) await pg.touchscreen.tap(8, 600); else await pg.touchscreen.tap(w / 2, 24); }
  else if (how === 'esc') await pg.keyboard.press('Escape');
  else if (how === 'back') await pg.evaluate(() => history.back());
  else if (how === 'x') await pg.evaluate(() => document.querySelector('.ov .x').click());
  const ok = await pg.waitForFunction(() => { const P = document.querySelector('.ov .sh-in'); return P && P.getAnimations().some((a) => a.transitionProperty === 'transform' || a.transitionProperty === 'opacity'); }, null, { timeout: 4000 }).then(() => true, () => false);
  if (!ok) { r.bad.push(`닫기가 시작되지 않음(${how})`); await ctx.close(); return r; }
  const end = await pg.evaluate(() => { window.__A = document.getAnimations().filter((a) => typeof a.effect.getComputedTiming().endTime === 'number'); for (const a of window.__A) a.pause(); return Math.max(0, ...window.__A.filter((a) => a.transitionProperty).map((a) => a.effect.getComputedTiming().endTime)); });   // 닫기 전환(0.3초)까지. 행이 잠깐 앉는 1.6초 애니메이션은 멈춘 채
  for (let t = 0; t <= end + 1; t += 40) {
    await pg.evaluate((t) => { for (const a of window.__A) a.currentTime = Math.min(t, a.effect.getComputedTiming().endTime); }, t);
    const f = await fixedBottom(pg); if (f.length) r.bad.push(`${t}ms 아래 가장자리에 fixed ${f}`);
    if (t === 0 && how !== 'drag') { const d = maxDiff(before, await rowTops(pg), h); if (d > 1) r.bad.push(`닫기 시작 때 뒤 목록이 ${d}px 움직임`); }
    r.frames++;
  }
  // 끝 시점(전환 끝 0.5ms 앞: WebKit은 멈춘 전환을 끝 시각에 맞추면 문서를 굴리는 일이 있어 측정이 틀어진다)
  r.end = await pg.evaluate(() => { const at = (t) => { for (const a of window.__A) a.currentTime = Math.max(0, Math.min(t, a.effect.getComputedTiming().endTime)); return document.querySelector('.ov .sh-in').getBoundingClientRect().top; };
    const e = Math.max(0, ...window.__A.filter((a) => a.transitionProperty).map((a) => a.effect.getComputedTiming().endTime)), t0 = at(0), t1 = at(e - 40.5), t2 = at(e - 0.5);
    const S = getComputedStyle(document.querySelector('.ov-s'));
    return { paperTop: Math.round(t2), scrim: +(+S.opacity).toFixed(3), y: Math.round(scrollY), lastRatio: +((t2 - t1) / (((t2 - t0) / e) * 40 || 1)).toFixed(2) }; });
  if (r.end.paperTop < h + 40 || r.end.scrim > 0.01) r.bad.push(`끝 시점에 종이가 화면에 남음(윗변 ${r.end.paperTop}, 큰 뷰포트 ${h} + 40, 어둠막 ${r.end.scrim})`);
  if (r.end.lastRatio < 0.5) r.bad.push(`끝에서 느려짐(마지막 40ms 이동 = 평균의 ${r.end.lastRatio}배)`);
  r.tcDuring = await pg.evaluate(() => document.querySelector('meta[name="theme-color"]').content);
  const rowsEnd = await rowTops(pg);
  await pg.evaluate(() => { for (const a of window.__A) a.finish(); for (const f of window.__rel.splice(0)) f(); }); await sleep(250);
  const after = await pg.evaluate(() => ({ ov: !!document.querySelector('.ov'), up: document.documentElement.classList.contains('up'), tc: document.querySelector('meta[name="theme-color"]').content, y: Math.round(scrollY) }));
  const rowsAfter = await rowTops(pg), f2 = await fixedBottom(pg);
  const d = maxDiff(rowsEnd, rowsAfter, h); if (d > 1) r.bad.push(`닫힌 직후 뒤 목록 행이 ${d}px 옮겨짐`);
  if (after.ov || after.up || after.tc !== tc0 || f2.length) r.bad.push(`닫힌 뒤 ${JSON.stringify(after)}·fixed ${f2}`);
  if (r.tcDuring !== tc0) r.bad.push(`닫는 동안 theme-color ${r.tcDuring}(목록 ${tc0})`);
  if (after.y !== 140) r.bad.push(`닫은 뒤 scrollY ${after.y}(140)`);
  await ctx.close();
  return r;
}
async function paperCloses(pw) {
  const out = [], quick = !!process.env.GATE_QUICK;
  for (const name of ['webkit', 'chromium']) {
    if (quick && name === 'chromium') continue;
    const br = await pw[name].launch();
    try {
      for (const w of quick ? [390] : [390, 834, 1280]) {
        const cases = [['esc', 0], ['esc', 400], ['back', 0], ['back', 400], ['outside', 0]];
        if (w !== 390) cases.push(['outside', 400]);
        if (w === 1280) cases.push(['x', 0], ['x', 400]); else if (name === 'webkit') cases.unshift(['drag', 0]);   // 끌기는 터치(WebKit 에뮬레이션)에서
        if (w === 390) { cases.push(['esc', 400, true], ['back', 0, true]); if (name === 'webkit') cases.push(['drag', 0, true]); }   // 아이폰처럼 innerHeight < 큰 뷰포트
        for (const [how, where, short] of cases) {
          const r = await Promise.race([paperClose(br, pages[0].path, w, how, where, short), sleep(90000).then(() => ({ w, how, where, bad: ['90초 넘게 멈춤'], frames: 0 }))]);
          out.push({ browser: name, ...r });
          if (process.env.GATE_LOG) process.stderr.write(`close ${name} ${w} ${how} ${where}: ${r.frames} frames ${JSON.stringify(r.bad.slice(0, 2))}\n`);
        }
      }
    } finally { await br.close(); }
  }
  return out;
}
// 근거 번호 → 출처(2026-12-02): 도착한 출처가 형광 색(accent-soft)으로 칠해졌다가 1.5~2초에 걸쳐 원래로, 같은 번호를 다시 누르면 다시 칠함.
// 띄운 종이(가져온 문서)와 바로 연 상세 양쪽, 움직임 줄임 = 칠한 채 그대로(움직임 없음), 스크립트 끔 = CSS만으로 칠했다 돌아옴
async function srcFlash(br, home, topic) {
  const out = [];
  const probe = (pg) => pg.evaluate(() => { const x = document.querySelector('.src:target'); if (!x) return null;
    const a = x.getAnimations().find((a) => a.animationName === 'src-hl'), bg = () => getComputedStyle(x).backgroundColor;
    if (!a) return { id: x.id, anim: false, bg: bg() };
    a.pause(); const dur = a.effect.getComputedTiming().endTime, t0 = a.currentTime; a.currentTime = 0; const b0 = bg(); a.currentTime = dur * 0.5; const bm = bg(); a.currentTime = dur - 1; const b1 = bg(); a.currentTime = t0; a.play();
    return { id: x.id, anim: true, dur, t0: Math.round(t0), b0, bm, b1 }; });
  for (const w of [390, 834, 1280]) for (const mode of ['ov', 'direct', 'rm', 'nojs']) {
    if ((mode === 'rm' || mode === 'nojs') && w !== 390) continue;
    const ctx = await br.newContext({ ...DEV[w], ...(mode === 'rm' && { reducedMotion: 'reduce' }), ...(mode === 'nojs' && { javaScriptEnabled: false }) }), pg = await ctx.newPage(), r = { browser: br.browserType().name(), w, mode };
    if (mode === 'ov') { await pg.goto(base + home, { waitUntil: 'networkidle' }); await pressRow(pg, w, true); } else await pg.goto(base + topic, { waitUntil: 'networkidle' });
    const href = await pg.evaluate(() => { const a = [...document.querySelectorAll('a.ref')].find((a) => a.getClientRects().length); return a && a.getAttribute('href'); });
    const tapRef = async () => { await pg.evaluate((h) => { const a = [...document.querySelectorAll(`a.ref[href="${h}"]`)].find((a) => a.getClientRects().length); a.scrollIntoView({ block: 'center' }); }, href); await sleep(100);
      const [x, y] = await pg.evaluate((h) => { const q = [...document.querySelectorAll(`a.ref[href="${h}"]`)].find((a) => a.getClientRects().length).firstElementChild.getBoundingClientRect(); return [q.left + q.width / 2, q.top + q.height / 2]; }, href);
      if (w === 1280) await pg.mouse.click(x, y); else await pg.touchscreen.tap(x, y); await sleep(150); };
    await tapRef(); r.first = await probe(pg); r.hash = await pg.evaluate(() => location.hash); r.want = href;
    if (mode !== 'nojs') { await sleep(2200); r.settled = await pg.evaluate(() => { const x = document.querySelector('.src:target'); return x && getComputedStyle(x).backgroundColor; }); r.len1 = await pg.evaluate(() => history.length); await tapRef(); r.again = await probe(pg);
      // 같은 번호 두 번째 누름(2026-12-02 "다시 누르면 이동 안 됨"): 출처 항목이 화면 안, 기록은 그대로
      r.againView = await pg.evaluate((h) => { const q = document.getElementById(h.slice(1)).getBoundingClientRect(); return { top: Math.round(q.top), in: q.top >= 0 && q.top < innerHeight - 20, len: history.length, hash: location.hash }; }, href); }
    out.push(r); await ctx.close();
  }
  return out;
}

async function paperEdge(wk, home) {
  const r = { adm: {} };
  // 관리 링크(.to-adm): 일반 브라우저에서는 계산된 display none·탭 순서 밖, (display-mode: standalone) 미디어 규칙 안에서만 보이는 값
  for (const w of [390, 1280]) {
    const ctx = await wk.newContext(DEV[w]), pg = await ctx.newPage();
    await pg.goto(base + home, { waitUntil: 'networkidle' });
    r.adm[w] = await pg.evaluate(() => { const a = document.querySelector('.to-adm'); if (!a) return { display: 'missing', tab: false, sa: '', href: '' };
      let sa = ''; for (const sh of document.styleSheets) for (const m of sh.cssRules) if (m.media && /display-mode:\s*standalone/.test(m.conditionText || m.media.mediaText))
        for (const x of m.cssRules) if (a.matches(x.selectorText) && x.style.display) sa = x.style.display;
      a.focus(); const tab = document.activeElement === a; a.blur();   // display:none이면 초점을 받지 못한다(탭 순서 밖)
      return { display: getComputedStyle(a).display, tab, sa, href: new URL(a.href).pathname }; });
    await ctx.close();
  }
  // 넓은 화면(1280): 올라오는 층(.fly)의 종이 높이 = 앉은 뒤 높이(짧은 글이 아래까지 늘었다 줄지 않게, 12/2 R25). 창을 높게(3200) 해 화면보다 짧은 글을 만든다
  { const ctx = await wk.newContext({ viewport: { width: 1280, height: 3200 } }), pg = await ctx.newPage();
    await pg.goto(base + home, { waitUntil: 'networkidle' }); await pg.evaluate(() => scrollTo(0, 300)); await sleep(150);
    const hgt = () => pg.evaluate(() => { const o = document.querySelector('.ov'), p = document.querySelector('.sh-in'); return o && { fly: o.classList.contains('fly'), h: p.offsetHeight, ih: innerHeight }; });
    await pg.evaluate(() => document.querySelector('#topics .row').click()); await sleep(60); const a = await hgt(); await sleep(1000); const b = await hgt();
    r.flyH = { fly: a, sat: b }; await ctx.close(); }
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
async function paperAll(wk, pages, want) {
  const home = pages[0].path, topic = pages.find((p) => p.topic).path, b = await wk.launch(), out = { flows: {} };
  try {
    if (want('paper')) { for (const w of [390, 834, 1280]) out.flows[w] = await paperFlow(b, home, topic, w); out.edge = await paperEdge(b, home); }
    if (want('cite')) out.cite = await citeHit(b, pages.filter((p) => p.topic).map((p) => p.path));
  } finally { await b.close(); }
  return out;
}

// GATE_ONLY=gates,behavior,paper,cite,band,close,srcflash,about 로 일부만(되돌림 시험 regress.py용). 비우면 전부 — check.py는 늘 전부 돌린다
const ONLY = (process.env.GATE_ONLY || '').split(',').filter(Boolean), want = (k) => !ONLY.length || ONLY.includes(k);
(async () => {
  const out = { gates: [], external: [] };
  const chromium = await pw.chromium.launch();
  const longTopic = (pages.find((p) => p.longTopic) || pages.find((p) => p.topic)).path;
  if (want('gates')) await gates(chromium, 'chromium', [[375, 812, true], [768, 1024, false], [1280, 900, false]], out.gates, out.external);
  if (want('behavior')) {
    out.behavior = await behavior(chromium, longTopic);
    Object.assign(out.behavior, await tabs(chromium, pages[0].path));
    out.behavior.tabScroll = await tabAnchorScroll(chromium, pages[0].path, { width: 375, height: 812 });
    out.behavior.side = await sideSticky(chromium, longTopic);
  }
  await chromium.close();
  const webkit = await pw.webkit.launch();
  if (want('gates')) await gates(webkit, 'webkit', [[375, 812, true], [1280, 900, false]], out.gates, out.external);
  if (want('behavior')) { out.touch = await touch(webkit, pages.find((p) => p.topic).path); out.tabScrollMobile = await tabAnchorScroll(webkit, pages[0].path, { width: 375, height: 812 }); }
  out.paper = await paperAll(pw.webkit, pages, want);
  if (want('cite')) out.paper.citeCr = await paperAll(pw.chromium, pages, (k) => k === 'cite').then((o) => o.cite);   // 인용 번호는 Chromium에서도
  if (want('band')) out.paper.band = await paperBands(pw);
  if (want('close')) out.paper.close = await paperCloses(pw);
  if (want('srcflash')) { out.paper.srcFlash = []; for (const n of ['webkit', 'chromium']) { const b = await pw[n].launch(); try { out.paper.srcFlash.push(...await srcFlash(b, pages[0].path, pages.find((p) => p.topic).path)); } finally { await b.close(); } } }
  if (want('about') || ONLY.includes('aboutmotion') || ONLY.includes('aboutctl')) out.about = await require('./gate_about.js').aboutAll(pw.webkit, base, pages[0].path);
  await webkit.close();
  out.tokens = TOKENS;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stderr.write(String(e && e.stack || e) + '\n'); process.exit(2); });
