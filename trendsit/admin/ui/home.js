// 관리 홈: 지난주 흐름 네 단계 + 적용 대기(GET /admin/api/week)
(async () => {
const { api, esc, $, n, dot, dots, paint, toast, md, failed, failMsg } = window.ADM;
let W;
try { W = await api('week'); } catch (e) { failed(e); return; }
const F = W.funnel, fa = F.fate, when = W.when;
const night = W.runs.filter((r) => r.kind === 'nightly' && r.mode !== 'manual'), last7 = night.slice(0, 7);
const bad7 = last7.filter((r) => r.status !== 'ok').length;
const hm = (iso) => iso.slice(11, 16);
$('#stat').innerHTML = `<span class="${bad7 ? '' : 'ok'}"><a href="/admin/runs">${bad7 ? `최근 밤 실행 ${bad7}회 문제` : `최근 밤 실행 ${last7.length}회 정상`}</a></span>${dot}<span>다음 발행 ${esc(when.weekly)}</span>`;
let showAll = false;
function pend(p) {
  const vis = showAll ? p : p.slice(0, 5);
  $('#pend').innerHTML = p.length ? `<section class="pend" aria-labelledby="pd-h"><div class="bh"><h2 id="pd-h">적용 대기<span class="num">${p.length}</span></h2></div>
    <ul class="pend-l">${vis.map((x) => `<li><span class="w">${dots(x.label)}</span><span class="e">${x.when === 'night' ? esc(when.nightly) + ' 실행부터' : esc(when.weekly) + ' 발행부터'}</span>
      <button class="btn sm" type="button" data-f="${esc(x.file)}" data-k="${esc(x.key)}" aria-label="되돌리기: ${esc(x.label)}">되돌리기</button></li>`).join('')}</ul>
    ${p.length > vis.length ? `<div class="more"><button class="btn sm" type="button" id="pd-more">${p.length - vis.length}건 더 보기</button></div>` : ''}</section>` : '';
}
$('#pend').addEventListener('click', async (e) => {
  if (e.target.closest('#pd-more')) { showAll = true; pend(W.pending); return; }
  const b = e.target.closest('button[data-k]'); if (!b || b.disabled) return; b.disabled = true;
  try { await api('pending/revert', { method: 'POST', body: { file: b.dataset.f, key: b.dataset.k } }); toast('되돌림 완료'); setTimeout(() => location.reload(), 500); }
  catch (err) { toast(failMsg(err)); b.disabled = false; }
});
pend(W.pending);
$('#hq-k').textContent = `${W.week.label} ${n(F.collected)}건`;
$('#fl-k').innerHTML = `${esc(W.week.label)}${dot}${esc(W.week.range)}`;
const srcs = W.by_source, top = srcs.slice(0, 3), rest = srcs.slice(3).reduce((s, x) => s + x[1], 0);
const skip = (fa.none || 0) + (fa.late || 0), out = F.collected - F.members;
const notPicked = Math.max(0, F.editor - F.published), below = Math.max(0, F.clusters - F.editor);
const days = ['화', '수', '목', '금', '토', '일', '월'];
const doneN = Math.min(6, night.filter((r) => r.at > (W.week.published_at || '')).length);
const wk = W.runs.find((r) => r.kind === 'weekly' && r.status === 'ok');
const bar = (parts) => `<div class="sbar" aria-hidden="true">${parts.map(([v, c]) => `<i class="${c}" data-flex="${v}"></i>`).join('')}</div>`;
const li = (c, l, v) => `<li class="${c}"><span>${l}</span><span class="num">${v}</span></li>`;
const pub = W.week.published_at;
$('#band').innerHTML = [['s1', '모으고', n(F.collected), '수집'], ['s2', '내 기준으로 추리고', n(F.members), '통과'], ['s3', '한 묶음으로', F.published, '토픽'],
  ['s4', '도착', pub ? md(pub).replace(/\(.\)/, '') : '-', '발행']]
  .map(([id, k, v, u]) => `<a href="#${id}"><span class="k">${k}</span><b>${v}</b><small>${u}</small></a>`).join('');
$('#flow').innerHTML = `
<section class="stage" aria-labelledby="s1"><h3 class="st-k" id="s1">모으고</h3>
  <p class="st-n"><b class="num">${n(F.collected)}</b>건 수집</p><p class="st-s">글 ${F.text}건${dot}영상 ${F.video}건${dot}GitHub ${F.repos}건</p>
  ${bar([...top.map(([, v]) => [v, 'keep']), [rest, 'keep']])}
  <ul class="legend">${top.map(([s, v]) => li('keep', esc(s), v)).join('')}${rest ? li('keep', `기타 ${srcs.length - 3}곳`, rest) : ''}</ul>
  <a class="st-go" href="/admin/sources"><span class="g">소스</span><span class="v">소스 ${W.counts.sources_on}곳${dot}추적 레포 ${W.counts.repos}개</span><span class="chev" aria-hidden="true"></span></a>
</section>
<div class="link" aria-hidden="true"></div>
<section class="stage" aria-labelledby="s2"><h3 class="st-k" id="s2">내 기준으로 추리고</h3>
  <p class="st-n"><b class="num">${n(F.members)}</b>건 통과</p><p class="st-s">제외 ${n(out)}건</p>
  ${bar([[F.members, 'keep'], [fa.kw || 0, ''], [fa.ex || 0, 'mid'], [fa.rel || 0, 'lo'], [skip, 'lo']])}
  <ul class="legend">${li('keep', '통과', F.members)}${li('', '키워드 미일치', fa.kw || 0)}${li('mid', '제외어', fa.ex || 0)}${li('lo', '관련성 낮음', fa.rel || 0)}${li('lo', fa.late ? '미분류·발행 후 수집' : '미분류', skip)}</ul>
  <a class="st-go" href="/admin/rules"><span class="g">키워드·제외어</span><span class="v">키워드 ${W.counts.keywords}개${dot}제외어 ${W.counts.exclude}개</span><span class="chev" aria-hidden="true"></span></a>
</section>
<div class="link" aria-hidden="true"></div>
<section class="stage" aria-labelledby="s3"><h3 class="st-k" id="s3">한 묶음으로</h3>
  <p class="st-n"><b class="num">${F.published}</b>토픽</p><p class="st-s">이야기 ${n(F.clusters)}개 중 상위 ${F.editor}개 검토</p>
  ${bar([[F.published, 'keep'], [notPicked, 'mid'], [below, 'lo']])}
  <ul class="legend">${li('keep', '토픽', F.published)}${li('mid', `상위 ${F.editor} 중 미선정`, notPicked)}${li('lo', `상위 ${F.editor} 밖`, below)}</ul>
  <a class="st-go" href="/admin/rules#r-h"><span class="g">정렬·토픽 수</span><span class="v">토픽 최대 ${W.topics.max}개${dot}정렬 ${W.topics.mode === 'weighted' ? '직접 설정' : '기본값'}</span><span class="chev" aria-hidden="true"></span></a>
</section>
<div class="link" aria-hidden="true"></div>
<section class="stage" aria-labelledby="s4"><h3 class="st-k" id="s4">도착</h3>
  <p class="st-n"><b class="num">${pub ? md(pub) : '-'}</b>${pub ? hm(pub) : ''}</p><p class="st-s">${wk ? `소요 ${Math.round((wk.duration_sec || 0) / 60)}분${dot}$${(wk.cost_usd || 0).toFixed(2)}` : ''}</p>
  <ol class="wkr" aria-label="이번 주 진행">${days.map((d, i) => `<li class="${i === 6 ? 'arr' : i < doneN ? 'done' : ''}${doneN && i === doneN - 1 ? ' now' : ''}"><i></i>${d}</li>`).join('')}</ol>
  <p class="wk-k"><span><i></i>이번 주 밤 실행 ${doneN}회</span><span><i class="a"></i>${esc(when.weekly)} 발행</span></p>
  <a class="st-go" href="/admin/notify"><span class="g">알림</span><span class="v">${W.push.devices ? `등록 기기 ${W.push.devices}대` : '등록 기기 없음'}</span><span class="chev" aria-hidden="true"></span></a>
</section>`;
paint($('#flow'));
})();
