// make_icons.py가 쓴 SVG에서 PNG·ICO·og-image를 만든다(2026-12-02). 실행: node site_src/icons_src/render.js <playwright-core 경로> [--cmp <svg 폴더> <출력 폴더>]
// 기본: site_src/static/의 favicon-16/32/48.png·favicon.ico(16·32·48 PNG를 담은 ICO)·apple-touch-icon.png(180)·icon-192/512.png(마스커블 안전 영역)·og-image.png(1200×630)
const [pwPath, flag, cmpIn, cmpOut] = process.argv.slice(2);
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
async function og(b, out) {   // 밤 바탕에 큰 워드마크와 종이 한 더미(글자는 워드마크만)
  const font = (w) => `data:font/woff2;base64,${fs.readFileSync(path.join(STATIC, 'fonts', `Pretendard-${w}.core.woff2`)).toString('base64')}`;
  const paper = (x, y, r, c, z) => `<i style="position:absolute;left:${x}px;top:${y}px;width:190px;height:128px;border-radius:9px;background:${c};rotate:${r}deg;box-shadow:0 3px 3px rgb(8 8 3/.25),0 18px 36px -10px rgb(8 8 3/.6);z-index:${z}">`
    + `<b style="position:absolute;left:12%;right:16%;top:25%;height:9%;border-radius:3px;background:rgb(70 62 46/.32);box-shadow:0 26px 0 rgb(70 62 46/.22),0 52px 0 rgb(70 62 46/.18)"></b></i>`;
  const p = await page(b, 1200, 630);
  await p.setContent(`<html><head><style>@font-face{font-family:P;src:url(${font('Regular')});font-weight:400}@font-face{font-family:P;src:url(${font('Medium')});font-weight:500}
    body{margin:0;width:1200px;height:630px;background:radial-gradient(120% 70% at 50% 120%,rgb(226 204 152/.16),transparent 60%),#1f2119;font-family:P;color:#eee8da;position:relative;overflow:hidden}
    .w{position:absolute;left:0;right:0;top:170px;text-align:center;font-size:150px;line-height:1;letter-spacing:-.01em}.w i{font-style:normal;font-weight:500;color:#b8c38c;margin:0 .04em;display:inline-block;translate:0 -.06em}.w b{font-weight:500}</style></head>
    <body><div class="w"><span>trends</span><i>:</i><b>IT</b></div>${paper(470, 380, -9, '#bfb69f', 1)}${paper(530, 372, 6, '#d9d1bd', 2)}${paper(500, 392, -2, '#ece5d5', 3)}</body></html>`);
  await p.evaluate(() => document.fonts.ready); await p.screenshot({ path: out }); await p.close();
}
(async () => {
  const b = await pw.chromium.launch();
  if (flag === '--cmp') {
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
