// 순서 기준 계산(화면, LLM 없음). 재료 = GET /admin/api/rank 의 clusters[].f(0~1 여섯 기준, brief/rank.py와 같은 값).
// 기본 정렬(now) = 묶기 점수 → 관심 유사도. 가중치 정렬 = Σ w·f / Σ w(비율로 계산), 동점은 기본 정렬 순. 서버 rank.order와 같은 식
(() => {
const KEYS = ['relevance', 'sources', 'articles', 'interest', 'recency', 'priority'];
function make(R) {
  const C = R.clusters, CUT = R.limit;
  const score = (w, c) => { const t = KEYS.reduce((a, k) => a + w[k], 0) || 1; return KEYS.reduce((a, k) => a + w[k] * c.f[k], 0) / t; };
  function rank(w) {
    const order = w ? [...C].sort((a, b) => (Math.round(score(w, b) * 1e9) - Math.round(score(w, a) * 1e9)) || a.now - b.now) : [...C].sort((a, b) => a.now - b.now);
    const pos = {}; order.forEach((c, i) => { pos[c.id] = i + 1; }); return { order, pos };
  }
  // 추천 조정: 가중치는 서로 독립(0~100, 5 단위). 한 항목만 바꾸는 것 → 두 항목을 바꾸는 것 순으로, 바꾼 양이 가장 적은 것
  // (같으면 지난주 토픽을 덜 밀어내는 쪽). 다른 항목은 그대로 둔다
  function suggest(id, w) {
    let best = null;
    const vals = Array.from({ length: 21 }, (_, i) => i * 5);
    const tryW = (t) => {
      const dist = KEYS.reduce((s, x) => s + Math.abs(t[x] - w[x]), 0);
      if (!dist || (best && dist > best.dist) || !KEYS.some((k) => t[k] > 0)) return;
      const r = rank(t);
      if (r.pos[id] > CUT) return;
      const kept = C.filter((x) => x.pub && r.pos[x.id] <= CUT).length;
      if (!best || dist < best.dist || kept > best.kept) best = { w: { ...t }, dist, kept, at: r.pos[id] };
    };
    KEYS.forEach((k) => vals.forEach((v) => tryW({ ...w, [k]: v })));
    if (!best) KEYS.forEach((a, i) => KEYS.slice(i + 1).forEach((b) => vals.forEach((va) => vals.forEach((vb) => tryW({ ...w, [a]: va, [b]: vb })))));
    return best;
  }
  return { KEYS, CUT, C, rank, suggest, byId: Object.fromEntries(C.map((c) => [c.id, c])) };
}
window.RK = { make, KEYS };
})();
