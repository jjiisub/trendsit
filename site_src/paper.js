/* 공개 화면의 유일한 스크립트(빌드가 주차 목록·상세 문서에 인라인으로 넣는다. 원본 design-round4/M/tools/m.js v3, 2026-12-01 확정).
   목록에서 행을 누르면 그 상세 문서를 가져와(같은 출처의 /topic/<id>/만) 목록 위에 종이로 띄운다. 떠 있는 동안 뒤의 목록은 제자리에 얼리고
   종이가 문서의 스크롤이 된다(상태 막대 탭 = 종이 맨 위로, 주소창이 읽는 동안 접힘). 주소는 상세 주소(History API), 닫으면 목록은 들어가기 전 그대로.
   외부 요청 없음. 못 가져오면 그 문서로 그냥 이동, 스크립트가 꺼지면 모든 행이 그 문서로 가는 링크 */
(() => {
  const H = document.documentElement, RM = matchMedia("(prefers-reduced-motion: reduce)"), EZ = "cubic-bezier(.22,1,.36,1)";
  // 집어 드는 움직임: 천천히 떼고 부드럽게 앉는 곡선 0.52초(앞이 빠르면 아이폰에서 첫 장면이 빠져 "확 뜬다")
  const LIFT = "cubic-bezier(.32,.4,.2,1)";
  // 내려가는 움직임: 거의 고른 속도로 끝까지(끝에서 느려지면 종이 윗변이 화면 아래에 머물렀다가 걷힐 때 툭 사라진다, 12/2 실기 녹화). 시작 기울기 약 1
  const DROP = "cubic-bezier(.33,.35,.75,.7)";
  H.classList.add("js");
  const slugOf = (u) => (new URL(u, location.href).pathname.match(/\/topic\/([\w-]+)\/$/) || [])[1];
  const wait = (ms) => new Promise((f) => setTimeout(f, ms));
  const css = (el, ms, st, ez = EZ) => { el.style.transition = ms ? `transform ${ms}ms ${ez},opacity ${ms}ms ${ez}` : "none"; Object.assign(el.style, st); };
  const frame = () => Promise.race([new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))), wait(80)]);   // 시작 모습이 한 번 그려진 뒤에
  // 맨 위에서 아래로 끌기(터치). 맨 위(top() 0)에서 시작한 몸짓만 잡는다. 화면 가장자리(사파리 뒤로 가기)·두 손가락은 건드리지 않는다
  const drag = (el, move, end, top = () => scrollY) => {   // end(닫을지, 놓을 때 아래로 속도 px/ms)
    let x0, y0, y1, t1, dy, v, mode = "no";
    el.addEventListener("touchstart", (e) => {
      const t = e.touches[0]; x0 = t.clientX; y0 = y1 = t.clientY; t1 = e.timeStamp; dy = v = 0;
      mode = e.touches.length > 1 || x0 < 20 || x0 > innerWidth - 20 ? "no" : "";
    }, { passive: true });
    el.addEventListener("touchmove", (e) => {
      if (mode === "no") return;
      const t = e.touches[0]; dy = t.clientY - y0;
      if (!mode) mode = dy > 0 && dy >= Math.abs(t.clientX - x0) && top() <= 0 ? "y" : "no";
      if (mode !== "y") return;
      e.preventDefault();   // 고무줄·당겨서 새로고침 대신 종이가 손가락을 따라온다
      v = (t.clientY - y1) / Math.max(1, e.timeStamp - t1); y1 = t.clientY; t1 = e.timeStamp;
      move(Math.max(0, dy));
    }, { passive: false });
    // 놓기 직전 80ms 넘게 멈춰 있었으면 던진 것이 아니다(마지막 이동 속도가 남아 머뭇거린 손이 닫기가 되지 않게)
    const fin = (e) => { if (e.timeStamp - t1 > 80) v = 0; if (mode === "y") end(e.type === "touchend" && v > -0.2 && (dy > Math.min(140, innerHeight * 0.2) || (v > 0.5 && dy > 24)), v); mode = "no"; };
    el.addEventListener("touchend", fin); el.addEventListener("touchcancel", fin);
  };
  // 손잡이는 "끌 수 있다"는 표시다. 스크립트가 있으면 탭으로는 닫지 않는다(꺼지면 목록으로 가는 링크)
  document.addEventListener("click", (e) => { if (e.target.closest(".grip")) e.preventDefault(); });
  // 같은 근거 번호를 다시 누르면(:target이 그대로라 CSS만으로는 다시 안 칠해짐) 도착한 출처의 형광을 처음부터 다시.
  // 주소의 #이 같으면 WebKit(띄운 종이, 터치)이 이동하지 않아 직접 그 출처로 간다(기록은 쌓지 않음)
  document.addEventListener("click", (e) => {
    const a = e.target.closest('a[href^="#src-"]'), x = a && document.getElementById(a.getAttribute("href").slice(1));
    if (x && x.matches(":target")) { e.preventDefault(); x.scrollIntoView(); x.style.animation = "none"; void x.offsetWidth; x.style.animation = ""; }
  });
  const home = document.querySelector(".home-desk");

  if (!home) {   // 상세 주소로 바로 들어옴: 온전한 문서. 닫으면 목록 문서로 이동하고, 종이는 같은 몸짓으로 내려간다
    const P = document.querySelector(".paper"); if (!P) return;
    const to = document.querySelector(".back").href;
    const leave = async () => {   // 문서 간 전환(view transition)이 되면 그쪽이 종이를 마저 내린다
      if (!RM.matches && !window.CSSViewTransitionRule) { css(P, 260, { transform: `translateY(${innerHeight}px)` }); await wait(240); }
      location.href = to;
    };
    drag(P, (dy) => css(P, 0, { transform: `translateY(${dy}px)` }), (ok) => ok ? leave() : css(P, 260, { transform: "" }));
    addEventListener("keydown", (e) => e.key === "Escape" && leave());
    addEventListener("pageshow", () => css(P, 0, { transform: "" }));
    return;
  }

  // ── 목록 문서 ──
  for (const a of document.querySelectorAll("a[href]")) a.href = a.href;   // 주소가 상세로 바뀌어도 목록의 링크가 제자리로 가게
  const L = document.getElementById("list"), HD = L.querySelector(".top"), Lt = document.getElementById("topics");
  const ROOT = document.querySelector(".wm").href, HOME = location.pathname, WEEK = new URL(home.dataset.week, ROOT).pathname, title0 = document.title;
  const O = document.createElement("div"); O.className = "ov";
  for (const [k, v] of [["role", "dialog"], ["aria-modal", "true"], ["aria-labelledby", "tt"]]) O.setAttribute(k, v);
  O.innerHTML = '<div class="ov-s"></div><div class="sh-in"><div class="sh-c"></div></div>';
  const S = O.firstChild, P = O.lastChild, C = P.firstChild, cache = new Map();
  let cur = null, s0, Y0 = 0, Y = 0, k = 0, quiet = false, closing = false, kb = false;
  addEventListener("keydown", () => { kb = true; }, true); addEventListener("pointerdown", () => { kb = false; }, true);
  const url = (s) => ROOT + "topic/" + s + "/", fail = (s) => location.assign(url(s));   // 못 가져오면 그 문서로 그냥 이동
  const rowOf = (s) => Lt && Lt.querySelector(`.row[href="${url(s)}"]`);
  // 주차 시트: 종이와 같은 끌어 닫기(맨 위에서 아래로, 문턱·튕김·취소). 시트 바깥(어둠막)에서 시작한 몸짓은 뒤 목록을 밀지 않게 막는다
  const WK = document.getElementById("weeks");
  if (WK) {
    let out = false;
    WK.addEventListener("touchstart", (e) => { out = e.touches[0].clientY < WK.getBoundingClientRect().top; }, { passive: true });
    WK.addEventListener("touchmove", (e) => { if (out) e.preventDefault(); }, { passive: false });
    // 닫기(×·끌기·Esc)는 시트를 끝까지 내린 뒤 닫는다(WebKit은 popover가 닫히는 순간 사라져 CSS 전환만으로는 내려가지 않는다). 바깥 누르기는 브라우저 그대로
    const down = () => { if (RM.matches) return WK.hidePopover(); WK.classList.add("going"); css(WK, 260, { transform: `translateY(${WK.offsetHeight}px)` }); setTimeout(() => WK.hidePopover(), 250); };
    drag(WK, (dy) => css(WK, 0, { transform: `translateY(${dy}px)` }), (ok) => ok ? down() : css(WK, 260, { transform: "" }), () => WK.scrollTop);
    WK.querySelector(".sheet-x").addEventListener("click", (e) => { e.preventDefault(); down(); });
    addEventListener("keydown", (e) => { if (e.key === "Escape" && WK.matches(":popover-open") && !WK.classList.contains("going")) { e.preventDefault(); down(); } }, true);
    // 닫힌 뒤 손으로 옮긴 자리와 전환을 모두 비운다(transition:none이 남으면 다음 열림이 움직임 없이 뜬다)
    WK.addEventListener("toggle", (e) => { if (e.newState === "closed") setTimeout(() => { WK.classList.remove("going"); WK.style.transform = WK.style.transition = ""; }, 320); });
  }
  // 주차 시트가 열린 채 바깥을 누르면 시트만 닫힌다(그 손으로 뒤의 행까지 들어가지 않게)
  let eat = false;
  addEventListener("pointerdown", () => { eat = document.querySelector(":popover-open") !== null; }, true);
  addEventListener("click", (e) => { if (eat && !e.target.closest("[popover]")) { e.preventDefault(); e.stopPropagation(); } eat = false; }, true);
  // 닫힌 뒤: 그 행에 판이 잠깐 앉았다 가라앉는다
  const seat = (a) => { a.classList.remove("seat"); void a.offsetWidth; a.classList.add("seat"); setTimeout(() => a.classList.remove("seat"), 1600); };
  const get = (s) => {
    if (!cache.has(s)) cache.set(s, fetch(url(s)).then((r) => { if (!r.ok) throw r.status; return r.text(); }).then((t) => {
      const d = new DOMParser().parseFromString(t, "text/html"), p = d.querySelector(".paper");
      if (!p) throw 0;
      for (const a of d.querySelectorAll("[href]")) if (a.getAttribute("href")[0] !== "#") a.href = new URL(a.getAttribute("href"), url(s)).href;
      for (const i of d.querySelectorAll("[src]")) i.src = new URL(i.getAttribute("src"), url(s)).href;
      return { title: d.title, nodes: [p, d.querySelector(".next")].filter(Boolean) };
    }).catch((e) => { cache.delete(s); throw e; }));
    return cache.get(s);
  };
  const skel = (s) => {   // 가져오는 동안: 행의 제목만 얹은 빈 종이
    const x = document.createElement("article"), a = rowOf(s), rs = Lt ? [...Lt.querySelectorAll(".row")] : []; x.className = "paper sk";
    x.innerHTML = '<div class="pbar"><span class="pos num"></span><span class="grip"></span></div><h1 class="t-t" id="tt" tabindex="-1"></h1><p class="sk-l"></p><p class="sk-l"></p><p class="sk-l"></p>';
    if (a) { x.querySelector("h1").textContent = a.querySelector(".row-t").textContent; x.querySelector(".pos").textContent = rs.indexOf(a) + 1 + " / " + rs.length; }
    return { title: document.title, nodes: [x] };
  };
  const refill = (d) => { css(C, 0, { opacity: 0 }); fill(d); focus(); void C.offsetWidth; css(C, RM.matches ? 0 : 160, { opacity: 1 }); };   // 빈 종이 → 본문: 짧게 흐려졌다 나타남
  const fill = (d) => { C.replaceChildren(...d.nodes.map((n) => document.importNode(n, true))); document.title = d.title; if (!O.classList.contains("fly")) scrollTo(0, 0); };
  // 초점은 종이가 다 올라온 뒤에 제목으로(움직이는 중에 옮기면 WebKit이 초점을 보이게 하려고 스크롤한다)
  const focus = () => { const h = C.querySelector("h1"); if (cur && h) h.focus({ preventScroll: true }); };
  // 뒤의 목록을 y 자리에 얼린다. 붙어 따라오던 것(머리, 넓은 화면의 토픽 판)은 얼린 판 안에서 붙어 있던 자리에 그대로 둔다(position:sticky를 손으로 계산)
  let pins = [];
  const TC = document.querySelector('meta[name="theme-color"]'), tc0 = TC.content;
  // 뒤 목록은 모든 폭에서 화면에 고정한다: 종이만 스크롤되고 배경은 제자리(종이가 올라가 덮는다).
  // 폰(600 미만, 종이가 화면 폭을 다 덮음): 종이가 앉아 있는 동안은 배경을 위 틈(종이 위 여백 + 모서리)만큼만 남긴다 — 화면 아래 가장자리에 고정 요소가 없어야
  // 아이폰 사파리 아래 막대가 문서 바탕(종이색)을 가져간다. 종이가 그 틈을 다 덮으면 배경을 숨기고(위 가장자리도 비움), 끌거나 내려갈 때만 한 화면 전체를 편다
  const WIDE = matchMedia("(min-width:600px)");
  let rest = false, strip = 0, lo = false, ly = 0, far = 0, dn = 0, fling = 0, big = 0;
  // 내려가는 거리: 종이 윗변이 큰 뷰포트(아이폰 사파리 아래 막대 뒤까지, innerHeight보다 큼) + 그림자 여유 아래로 다 지나가게. 읽던 자리(종이 스크롤)를 더한다.
  // 큰 뷰포트는 미리 잰다(닫는 중에 재면 WebKit이 레이아웃을 강제하다 문서를 굴린다: 1280 스크롤 400에서 400px)
  const lvh = () => { const d = document.createElement("div"); d.style.cssText = "position:fixed;top:0;width:0;height:100lvh;visibility:hidden"; document.body.append(d); big = d.offsetHeight; d.remove(); };
  lvh(); addEventListener("resize", lvh);
  const reach = () => far || (far = Math.max(innerHeight, big) + 48 + scrollY);
  // 빠르게 위로 던지면 화면(합성)이 스크립트보다 몇 프레임 앞서 종이가 내려온다 — 숨긴 배경을 그만큼 미리 켠다(올라가는 속도 × 4프레임).
  // 12/2 아이폰 60fps 녹화: 맨 위에 닿는 3프레임 동안 위 틈 전체가 종이색(배경이 아직 숨은 채)이었다
  let sy0 = 0;
  const hide = () => { const v = Math.max(0, sy0 - scrollY); sy0 = scrollY; L.style.visibility = S.style.visibility = rest && scrollY > strip + v * 4 ? "hidden" : ""; };
  // 위 틈 아래로 30lvh를 더 남긴다(종이 뒤에 가려 안 보임): 맨 위로 빠르게 올려 종이가 고무줄로 더 내려와도 그 자리에 문서 바탕(종이색)이 아니라
  // 같은 목록·어둠막이 보이게(12/2 실기 녹화: 위 틈 아래 밝은 띠). 화면 아래 가장자리에는 여전히 닿지 않는다(R05)
  const OS = "30lvh";
  const edge = (r) => { rest = r && !WIDE.matches; strip = parseFloat(getComputedStyle(O).paddingTop) + 24; S.style.height = rest ? `calc(${strip}px + ${OS})` : ""; setY(Y); };
  addEventListener("scroll", () => rest && hide(), { passive: true });
  const top = (e) => { let t = 0; for (; e && e !== L; e = e.offsetParent) t += e.offsetTop; return t; };
  // 제자리(top 0px)에서 잰다: 비우면 CSS의 붙는 값(top:72px)이 relative 이동으로 남아 넓은 화면의 토픽 판이 72px 튄다
  const place = (y) => { for (const [e, t] of pins) { e.style.top = "0px"; const n = top(e), c = e.parentElement; e.style.top = Math.max(0, Math.min(top(c) + c.offsetHeight - e.offsetHeight - n, y + t - n)) + "px"; } };
  // 집어 들기 전에 붙은 것들을 보이던 자리 그대로 relative로 바꿔 둔다: 붙은 채로 뒤 목록을 축소하면 WebKit이 문서를 1~2px 굴린다(닫은 뒤 scrollY가 어긋남)
  const pin = (y) => {
    pins = [HD, Lt].filter((e) => e && getComputedStyle(e).position === "sticky").map((e) => [e, parseFloat(getComputedStyle(e).top) || 0]);
    for (const [e] of pins) e.style.position = "relative";
    place(y);
  };
  const setY = (y) => {
    Y = y; L.style.top = (lo ? ly : 0) - y + "px"; L.style.transformOrigin = `50% ${y}px`;
    L.style.height = rest ? `calc(${y + strip}px + ${OS})` : `calc(${y}px + 100lvh + 160px)`;   // 펼 때는 아이폰 아래 막대 뒤(보이는 화면 밖)까지
    place(y); hide();
  };
  const freeze = (y) => {
    const sh = getComputedStyle(HD).boxShadow;
    Object.assign(L.style, { position: "fixed", left: 0, right: 0, overflow: "hidden" }); Object.assign(HD.style, { animation: "none", boxShadow: sh });
    H.classList.add("up"); TC.content = getComputedStyle(H).getPropertyValue("--lift").trim();
    Y = y; edge(true); L.inert = true;
  };
  const thaw = () => { const y = Y; rest = false; L.style.cssText = HD.style.cssText = ""; if (Lt) Lt.style.cssText = ""; L.inert = false; H.classList.remove("up"); TC.content = tc0; scrollTo(0, y); requestAnimationFrame(() => L.classList.remove("still")); };
  // 이전·다음으로 다른 장에 가 있을 때만: 그 행이 머리에 가리거나 화면 밖이면 보이게 되는 최소한만 움직인다
  const fit = (s) => {
    const a = rowOf(s); if (!a) return Y;
    const t = top(a.parentNode), h = HD.offsetHeight + 8, b = t + a.parentNode.offsetHeight + 8, max = Math.max(0, L.scrollHeight - innerHeight);
    return t - Y < h ? Math.max(0, t - h) : b - Y > innerHeight ? Math.min(max, b - innerHeight) : Y;
  };
  // 내려가는 동안(끌기·닫기): 뒤 목록·어둠막을 화면 고정(fixed)에서 문서 좌표(absolute, 보이던 자리 그대로)로 옮긴다.
  // 아이폰 사파리는 화면 아래 가장자리에 닿는 fixed 요소의 바탕색(어둠막)으로 아래 막대 띠를 칠해, 닫는 내내와 닫힌 뒤 잠깐 띠가 진한 회색 판이 됐다(12/2 실기 녹화).
  // 올라올 때(R03)와 같은 원리: 문서 좌표의 층은 막대 뒤까지 그려지고 막대는 그 뒤 내용을 비춘다. 그동안은 스크롤을 막는다(층이 문서와 함께 밀리지 않게)
  const loose = (on) => {
    if (on === lo || (on && O.classList.contains("fly"))) return;   // 올라오는 층(.fly)은 이미 문서 좌표
    lo = on; ly = scrollY; hold(on); if (!on) far = 0;
    L.style.position = on ? "absolute" : "fixed"; S.style.position = on ? "absolute" : "";
    S.style.top = on ? ly - (O.getBoundingClientRect().top + scrollY) + "px" : ""; S.style.height = on ? "calc(100lvh + 160px)" : "";
    setY(Y);
  };
  // p: 1 = 종이가 다 올라옴, 0 = 다 내려감(뒤의 실제 목록이 드러남). 뒤의 목록은 그만큼 한 단 물러나고 어두워진다
  const pose = (p, ms = 0, hand = false, ez = EZ) => {
    const rm = RM.matches && !hand, t = rm && ms ? 160 : ms;   // 움직임 줄임: 저절로 움직이는 이동은 흐려짐으로
    if (p < 1 && rest) edge(false);   // 종이가 내려가면 그 밑의 목록이 드러나야 한다
    if (p < 1) loose(true);   // 아래로 가는 거리(reach)에는 읽던 자리를 더한다: 내려간 끝에 종이 윗부분이 화면 아래에 남았다가 걷히며 사라지지 않게
    if (!lo) far = 0;   // 올라오는 층(.fly)에서는 화면 높이만(그 사이 잰 값은 버린다)
    dn = (1 - p) * (lo ? reach() : innerHeight);
    css(P, t, rm ? { opacity: p, ...(p === 1 && { transform: "" }) } : { opacity: "", transform: p === 1 ? "" : `translateY(${dn}px)` }, ez);
    css(S, t, { opacity: p }, ez); if (!RM.matches) css(L, t, { transform: `scale(${1 - 0.025 * p})` }, ez);
    return wait(t);
  };
  const pre = () => { const n = C.querySelector(".pn-next"); n && get(slugOf(n.href)).catch(() => {}); };

  const stop = (e) => e.preventDefault(), hold = (on) => { for (const t of ["touchmove", "wheel"]) (on ? addEventListener : removeEventListener)(t, stop, { passive: false }); };
  const open = async (s, pop) => {
    const p = get(s); let d;
    try { d = await Promise.race([p, wait(140)]); } catch { return fail(s); }
    history.scrollRestoration = "manual";   // 목록 항목에 걸어 둔다(기록 항목마다 따로라 pushState보다 먼저): 돌아올 때 브라우저가 스크롤을 건드리지 않게
    if (!pop) history.pushState({ s2: s, k: 1 }, "", url(s));
    k = (history.state && history.state.k) || 1;
    // 종이는 먼저 보이는 화면 자리에 놓인 층(.fly)으로 올라오고(문서는 그대로), 다 올라온 다음 한 번에 목록을 얼리고 문서를 종이로 바꾼다(겉보기는 그대로).
    // 얼리기·scrollTo(0)를 올라옴과 같은 때에 하면 아이폰이 주소창을 다시 펼치며 화면 높이가 바뀐다.
    // 층은 fixed가 아니라 문서 좌표의 absolute(top = 지금 scrollY): 아이폰 사파리(26)는 fixed 층을 아래 막대 위까지만 그려 막대 뒤 띠에 뒤 목록이 비쳤다(12/1 실기 녹화).
    // 올라오는 동안은 스크롤을 막는다(층이 문서와 함께 밀리지 않게)
    cur = s0 = s; Y = Y0 = scrollY; L.inert = true; L.style.transformOrigin = `50% ${Y0}px`; pin(Y0);
    H.classList.add("up"); TC.content = getComputedStyle(H).getPropertyValue("--lift").trim();   // 올라오는 동안에도 바탕·막대는 종이색
    O.style.top = Y0 + "px"; O.classList.add("fly"); hold(true); document.body.append(O); fill(d || skel(s));
    pose(0); await frame(); await pose(1, 520, false, LIFT);
    hold(false);
    if (cur !== s || closing) return;
    Y0 = scrollY; O.classList.remove("fly"); O.style.top = ""; freeze(Y0); scrollTo(0, 0); focus();   // 올라오는 동안 뒤 문서가 밀렸으면 그 자리로
    if (!d) { try { d = await p; } catch { return fail(s); } if (cur === s) refill(d); }
    pre();
  };
  const show = async (s, pop) => {   // 이전·다음(또는 기록 이동): 같은 종이에서 글만 가라앉았다 떠오른다. 기록은 바꿔 쓰기(뒤로 = 목록)
    if (closing || cur === s) return;
    if (!pop) history.replaceState({ s2: s, k }, "", url(s));
    const p = get(s); let d;
    try { d = await Promise.race([p, wait(140)]); } catch { return fail(s); }
    const rm = RM.matches, out = rm ? 120 : 130;
    css(C, out, { opacity: 0, transform: rm ? "" : "translateY(6px)" }); await wait(out);
    cur = s; fill(d || skel(s)); focus();
    css(C, 0, { transform: rm ? "" : "translateY(14px)" }); void C.offsetWidth;
    css(C, rm ? 160 : 280, { opacity: 1, transform: "" });
    setY(s === s0 ? Y0 : fit(s));   // 처음 연 행이면 들어가기 전 자리 그대로
    if (!d) { try { d = await p; } catch { return fail(s); } if (cur === s) refill(d); }
    pre();
  };
  const close = async (go = true) => {
    if (!cur || closing) return; closing = true; TC.content = tc0;   // 막대 색 표시도 드러나는 목록 쪽으로 같은 때에
    const a = rowOf(cur) || rowOf(s0); if (a) seat(a);   // 지난 흐름으로 다른 주의 글에 가 있었으면 처음 연 행으로
    if (go && k) { quiet = true; history.go(-k); }
    // 손으로 던졌으면 놓은 속도에서 이어서(남은 거리 ÷ 속도, 0.18~0.3초), 아니면 0.3초. 곡선은 끝까지 같은 흐름(DROP)
    const v = fling; fling = 0;
    await pose(0, v > 0 ? Math.round(Math.max(180, Math.min(300, (reach() - dn) / v))) : 300, false, DROP);
    O.remove(); O.classList.remove("fly"); O.style.top = ""; C.replaceChildren(); P.style.cssText = S.style.cssText = ""; lo = false; far = 0; hold(false); thaw();   // 같은 프레임에: 종이를 걷고 목록을 얼린 자리 그대로 푼다
    document.title = title0; history.scrollRestoration = "auto"; cur = null; k = 0; closing = false;
    if (a) {   // 초점은 누른 행으로 돌아온다. 손으로 닫았으면 초점 테두리는 그리지 않는다(판이 이미 그 행을 가리킨다)
      a.classList.toggle("nf", !kb); a.focus({ preventScroll: true });
      a.addEventListener("blur", () => a.classList.remove("nf"), { once: true });
    }
  };

  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[href]");
    if (!a || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    // 색인 탭(600 미만): 기록을 쌓지 않고(뒤로 = 이전 문서), 탭 줄이 보이던 자리에서 판만 바뀐다(맨 위로 튀지 않게)
    if (a.classList.contains("tab")) { e.preventDefault(); const y = scrollY, t = a.parentNode.getBoundingClientRect().top + y - HD.offsetHeight; location.replace(a.hash); scrollTo(0, Math.min(y, Math.max(0, t))); return; }
    if (a.getAttribute("href")[0] === "#") { if (cur) history.replaceState({ ...history.state, y: scrollY }, ""); return; }   // 출처 번호: 문서의 #이동 그대로
    const u = new URL(a.href), s = slugOf(u);
    if (u.origin !== location.origin) return;
    if (s) { e.preventDefault(); if (cur) show(s); else open(s); }
    else if (cur && (u.pathname === HOME || u.pathname === WEEK)) { e.preventDefault(); close(); }
  });
  O.addEventListener("click", (e) => (e.target === O || e.target === S) && close());   // 종이 바깥(바닥)을 누르면 닫힘
  addEventListener("keydown", (e) => { if (e.key === "Escape" && cur) { e.preventDefault(); close(); } });
  drag(O, (dy) => pose(1 - dy / reach(), 0, true), (ok, v) => ok ? ((fling = v), close()) : pose(1, 260).then(() => { if (cur && !closing) { loose(false); edge(true); } }));
  addEventListener("popstate", () => {   // 뒤로·앞으로: 주소를 보고 맞춘다
    if (quiet) { quiet = false; return; }
    const s = slugOf(location.href), st = history.state || {};
    if (!s) return close(false);
    if (st.k) k = st.k;
    if (!cur) return open(s, true);
    if (cur !== s) return show(s, true);
    if (st.y != null) scrollTo(0, st.y);   // 출처로 갔다가 뒤로: 읽던 자리
  });
  addEventListener("hashchange", () => { if (cur && !history.state) history.replaceState({ s2: cur, k: ++k }, ""); });
  const hint = (e) => { const a = e.target.closest && e.target.closest("#topics a[href]"); if (a) get(slugOf(a.href)).catch(() => {}); };   // 손이 가면 미리 받기
  for (const t of ["pointerover", "touchstart", "focusin"]) home.addEventListener(t, hint, { passive: true });
  const back = /^#r-[\w-]+$/.test(location.hash) && document.querySelector(location.hash + " .row");   // 바로 연 상세에서 닫고 왔을 때(#r-…)도 같은 모습
  if (back) {   // 초점도 그 행으로(테두리는 그리지 않음). 문서의 #이동이 끝난 뒤에 건다(먼저 걸면 WebKit이 #이동 때 초점을 거둔다)
    seat(back);
    const f = () => setTimeout(() => { back.classList.add("nf"); back.focus({ preventScroll: true }); back.addEventListener("blur", () => back.classList.remove("nf"), { once: true }); });
    document.readyState === "complete" ? f() : addEventListener("load", f, { once: true });
  }
})();
