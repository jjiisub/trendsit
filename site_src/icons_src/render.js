// make_icons.py가 쓴 SVG에서 PNG·ICO·og-image를 만든다(2026-12-02). 실행: node site_src/icons_src/render.js <playwright-core 경로> [--og [출력 png] [배율] | --cmp <svg 폴더> <출력 폴더>]
// 기본: site_src/static/의 favicon-16/32/48.png·favicon.ico(16·32·48 PNG를 담은 ICO)·apple-touch-icon.png(180)·icon-192/512.png(마스커블 안전 영역)·og-image.png(1200×630)
const [pwPath, flag, cmpIn, cmpOut] = process.argv.slice(2);  // --og [출력 png] [배율]: 공유 이미지만(아이콘 PNG는 그대로)
const pw = require(pwPath), fs = require('fs'), path = require('path');
const STATIC = path.join(__dirname, '..', 'static');
const page = (b, w, h) => b.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
async function png(b, svgFile, size, out) {
  const p = await page(b, size, size);
  await p.setContent(`<html><body style="margin:0;background:transparent"><img src="data:image/svg+xml;base64,${fs.readFileSync(svgFile).toString('base64')}" width="${size}" height="${size}" style="display:block"></body></html>`);
  await p.waitForFunction(() => document.images[0].complete);
  await p.screenshot({ path: out, omitBackground: true, clip: { x: 0, y: 0, width: size, height: size } }); await p.close();
}
function ico(pngs, out) {   // ICO = 머리 6바이트 + 항목 16바이트씩 + PNG 그대로
  const bufs = pngs.map(([s, f]) => [s, fs.readFileSync(f)]), head = Buffer.alloc(6 + 16 * bufs.length);
  head.writeUInt16LE(0, 0); head.writeUInt16LE(1, 2); head.writeUInt16LE(bufs.length, 4);
  let off = head.length;
  bufs.forEach(([s, d], i) => { const o = 6 + 16 * i; head.writeUInt8(s >= 256 ? 0 : s, o); head.writeUInt8(s >= 256 ? 0 : s, o + 1); head.writeUInt8(0, o + 2); head.writeUInt8(0, o + 3);
    head.writeUInt16LE(1, o + 4); head.writeUInt16LE(32, o + 6); head.writeUInt32LE(d.length, o + 8); head.writeUInt32LE(off, o + 12); off += d.length; });
  fs.writeFileSync(out, Buffer.concat([head, ...bufs.map(([, d]) => d)]));
}
// 공유 이미지(2026-12-02 og2): 밤 바탕, 워드마크를 정확히 가운데, ":"는 소개 시작 화면 큰 로고와 같은 톱니 둘(점의 1.9배), 종이 더미는 아래 가운데 작게.
// 톱니 자리는 시작 화면 로고(landing.css .lg i·.lg .gr)와 같은 규칙: ":" 칸을 .06em 올리고(translate), 그 안 두 점 자리(가운데 .407em·.793em)에 톱니 가운데.
// 이 .06em이 빠지면 톱니 묶음이 대문자 높이의 8%만큼 처져 보인다(2026-12-02 사용자 지적, fix-icons에서 실측). OG_DX = 잉크 기준 가로 가운데 보정(px)
const OG_GK = 1.9, OG_DX = 0;
async function og(b, out, scale = 1) {
  const b64 = (f) => fs.readFileSync(f).toString('base64');
  const font = (w) => `data:font/woff2;base64,${b64(path.join(STATIC, 'fonts', `Pretendard-${w}.core.woff2`))}`;
  const gear = (f) => `data:image/svg+xml;base64,${b64(path.join(__dirname, f))}`;
  const paper = (x, y, r, c, z, w = 130, h = 88) => `<i style="position:absolute;left:${x}px;top:${y}px;width:${w}px;height:${h}px;border-radius:9px;background:${c};rotate:${r}deg;box-shadow:0 3px 3px rgb(8 8 3/.25),0 18px 36px -10px rgb(8 8 3/.6);z-index:${z}">`
    + `<b style="position:absolute;left:12%;right:16%;top:25%;height:9%;border-radius:3px;background:rgb(70 62 46/.32);box-shadow:0 ${h * .2}px 0 rgb(70 62 46/.22),0 ${h * .4}px 0 rgb(70 62 46/.18)"></b></i>`;
  const k = OG_GK;
  const p = await b.newPage({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: scale });
  await p.setContent(`<html><head><style>@font-face{font-family:P;src:url(${font('Regular')});font-weight:400}@font-face{font-family:P;src:url(${font('Medium')});font-weight:500}
    body{margin:0;width:1200px;height:630px;background:radial-gradient(60% 75% at 50% 50%,rgb(184 195 140/.10),transparent 70%),#1f2119;font-family:P;color:#eee8da;position:relative;overflow:hidden}
    .w{position:absolute;left:0;right:0;top:50%;translate:${OG_DX}px -58%;text-align:center;font-size:128px;line-height:1;letter-spacing:-.01em}.w b{font-weight:500}
    .w i{font-style:normal;font-weight:500;color:transparent;margin:0 .05em;display:inline-block;position:relative;translate:0 -.06em}
    .w i img{position:absolute;left:50%;width:${k * .14}em;height:${k * .14}em;margin-left:-${k * .07}em}</style></head>
    <body><div class="w"><span>trends</span><i>:<img src="${gear('og-gear.svg')}" style="top:calc(.407em - ${k * .07}em)"><img src="${gear('og-gear2.svg')}" style="top:calc(.793em - ${k * .07}em)"></i><b>IT</b></div>`
    + `${paper(526, 418, -8, '#bfb69f', 1)}${paper(546, 412, 6, '#d9d1bd', 2)}${paper(536, 426, -2, '#ece5d5', 3)}</body></html>`);
  await p.evaluate(() => document.fonts.ready); await p.waitForFunction(() => [...document.images].every((i) => i.complete));
  await p.screenshot({ path: out }); await p.close();
}
(async () => {
  const b = await pw.chromium.launch();
  if (flag === '--og') {
    await og(b, cmpIn || path.join(STATIC, 'og-image.png'), Number(cmpOut || 1));
  } else if (flag === '--cmp') {
    fs.mkdirSync(cmpOut, { recursive: true });
    for (const f of fs.readdirSync(cmpIn).filter((f) => f.endsWith('.svg'))) for (const s of [16, 32, 48, 180, 512]) await png(b, path.join(cmpIn, f), s, path.join(cmpOut, `${f.slice(0, -4)}-${s}.png`));
  } else {
    const S = (f) => path.join(STATIC, f);
    await png(b, S('favicon-16.svg'), 16, S('favicon-16.png'));
    await png(b, S('favicon.svg'), 32, S('favicon-32.png'));
    await png(b, S('favicon.svg'), 48, S('favicon-48.png'));
    ico([[16, S('favicon-16.png')], [32, S('favicon-32.png')], [48, S('favicon-48.png')]], S('favicon.ico'));
    await png(b, S('apple-touch-icon.svg'), 180, S('apple-touch-icon.png'));
    await png(b, path.join(__dirname, 'icon-maskable.svg'), 192, S('icon-192.png'));
    await png(b, path.join(__dirname, 'icon-maskable.svg'), 512, S('icon-512.png'));
    await og(b, S('og-image.png'));
  }
  await b.close(); console.log('ok');
})();
