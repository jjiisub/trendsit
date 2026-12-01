// 실행 기록: 최근 실행(정상은 한 줄, 문제만 펼침), 이번 주, 주간 발행
(async () => {
const { api, esc, $, n, dot, paint, md, failed } = window.ADM;
let D;
try { D = await api('runs'); } catch (e) { failed(e); return; }
const hm = (iso) => iso.slice(11, 16), mins = (s) => `${Math.max(1, Math.round((s || 0) / 60))}분`;
const NAME = { collect: '수집', filter: '필터', summarize: '요약', plan: '계획', deep_text: '본문 분석', video: '영상', repo_analyze: '레포 분석', weekly: '주간 발행' };
const cause = (r) => { const e = (r.fail || []).map((f) => f.error).join(' '); const m = e.match(/사용 \$([\d.]+) \+ 예상 \$[\d.]+ > 상한 \$([\d.]+)/);
  return /BudgetExceeded|예산/.test(e) ? '예산 상한 초과' : r.status === 'stopped' ? '앞 단계 실패' : '단계 실패'; };
const runs = D.runs, night = runs.filter((r) => r.kind === 'nightly' && r.mode !== 'manual'), last7 = night.slice(0, 7);
const ok7 = last7.every((r) => r.status === 'ok');
$('#stat').innerHTML = `<span class="${ok7 ? 'ok' : ''}">최근 밤 실행 ${last7.length}회 ${ok7 ? '정상' : '중 문제 있음'}</span>${dot}<span>밤 실행 ${last7.length}회 비용 $${last7.reduce((s, r) => s + (r.cost_usd || 0), 0).toFixed(2)}</span>`;
const groups = [];
runs.forEach((r) => { const g = groups[groups.length - 1], key = [r.kind, r.status, r.mode, r.status === 'ok' ? (r.mode === 'manual' ? r.at.slice(0, 10) : r.at) : cause(r)].join('|');
  if (g && g.key === key) g.rs.push(r); else groups.push({ key, rs: [r] }); });
$('#n-k').textContent = runs.length ? `${md(runs[runs.length - 1].at)}부터 ${runs.length}회` : '';
let all = false;
const drawRuns = () => { $('#runs').innerHTML = (all ? groups : groups.slice(0, 10)).map(({ rs }) => {
  const r = rs[0], old = rs[rs.length - 1], many = rs.length > 1, ok = r.status === 'ok', wk = r.kind === 'weekly';
  const when = many ? `${md(old.at)}${old.at.slice(0, 10) === r.at.slice(0, 10) ? ` ${hm(old.at)}~${hm(r.at)}` : `~${md(r.at)}`}` : `${md(r.at)} ${hm(r.at)}`;
  const what = wk ? '주간 발행' : r.mode === 'manual' ? '수동 실행' : '밤 실행';
  const cost = rs.reduce((s, x) => s + (x.cost_usd || 0), 0), sec = rs.reduce((s, x) => s + (x.duration_sec || 0), 0);
  if (ok) {
    const s = r.summary || {}, m = wk ? `토픽 ${s.topics ?? '-'}개` : many ? `${rs.length}회${dot}수집 ${rs.reduce((a, x) => a + (x.summary?.collected || 0), 0)}건` : `수집 ${s.collected ?? 0}건${dot}통과 ${s.filter_keep ?? 0}건${dot}요약 ${s.cards ?? 0}건`;
    return `<li><div class="rr"><span class="w">${when}${dot}${what}</span><span class="s">${mins(sec)}${dot}$${cost.toFixed(2)}</span><span class="m">${m}</span></div></li>`;
  }
  return `<li><div class="rr bad"><span class="w">${when}${dot}${what}${many ? ` ${rs.length}회` : ''}<span class="stt">${r.status === 'partial' ? '일부 실패' : r.status === 'stopped' ? '중단' : '실패'}</span></span><span class="s">${mins(sec)}</span>
    <span class="m">원인: ${esc(cause(r))}</span>
    ${(r.fail || []).length ? `<ul class="fl"><li>${esc(r.fail.map((f) => NAME[f.name] || '기타 단계').join(' · '))} ${/BudgetExceeded|예산/.test(r.fail.map((f) => f.error).join(' ')) ? '건너뜀' : '실패'}</li></ul>` : ''}</div></li>`;
}).join('') + (!all && groups.length > 10 ? `<li><div class="more"><button class="btn sm" type="button" id="r-more">${groups.length - 10}묶음 더 보기</button></div></li>` : ''); };
drawRuns();
$('#runs').addEventListener('click', (e) => { if (e.target.closest('#r-more')) { all = true; drawRuns(); } });
const days = ['화', '수', '목', '금', '토', '일', '월'];
const lastPub = runs.find((r) => r.kind === 'weekly' && r.status === 'ok')?.at || '';
const doneN = Math.min(6, night.filter((r) => r.at > lastPub).length);
$('#wkr').innerHTML = days.map((d, i) => `<li class="${i === 6 ? 'arr' : i < doneN ? 'done' : ''}${doneN && i === doneN - 1 ? ' now' : ''}"><i></i>${d}</li>`).join('');
$('#t-k').textContent = `다음 발행 ${D.when.weekly}`;
$('#t-n').innerHTML = `<span><i></i>밤 실행 ${doneN}회</span><span><i class="a"></i>${esc(D.when.weekly)} 발행</span>`;
const WR = D.weekly, mx = Math.max(1, ...WR.map((x) => x.min));
$('#wk').innerHTML = WR.map((x, i) => `<li class="wb${i ? '' : ' cur'}"><span class="w">${esc(x.week)}</span><span class="b" aria-hidden="true"><i data-w="${Math.round(x.min / mx * 100)}"></i></span>
  <span class="v">토픽 ${x.topics}${dot}${Math.round(x.min)}분${dot}$${x.usd.toFixed(2)}</span></li>`).join('');
paint($('#wk'));
})();
