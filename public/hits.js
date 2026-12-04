// 히트 랭킹 — games/index.json(요약) + games/{id}.json(일별)으로 순위·급등·신작·기록을 보여준다.
// app.js 와 같은 전역에서 돌기 때문에 drawChart·attachHover·fmt·esc 를 그대로 쓴다.
const hits = { index: null, tab: 'now', pick: null, detail: null, range: 90, loading: false };
const HITS_TABS = {
  now: { label: '지금 순위', sub: '최근 하루 평균 CCU 순', sort: g => g.d1Avg ?? g.lastAvg ?? 0 },
  rising: { label: '급등', sub: '최근 7일 평균이 직전보다 많이 오른 순 (평균 3만 이상)', sort: g => (g.d7Avg >= 30000 ? (g.chg7d ?? -999) : -999) },
  fresh: { label: '신작', sub: '관측 시작 90일 이내 · 최근 하루 평균 순', sort: g => (daysSince(g.firstSeen) <= 90 ? (g.d1Avg ?? 0) : -1) },
  record: { label: '역대 기록', sub: '관측된 최고 동시접속 순 · 그날 플랫폼에서 차지한 비중', sort: g => g.allPeak ?? 0 },
};

// 로블록스 게임 제목은 앞에 업데이트 태그([UPD]·[15 MINS])와 이모지가 붙어 목록에서 읽기 어렵다.
// 목록·카드에는 태그와 양끝 이모지를 뗀 이름을 쓰고, 원래 제목은 title 툴팁으로 남긴다.
const NAME_TAG = /^\s*(?:\[[^\]]*\]\s*)+/;
const EDGE_ICON = /^[\s\p{Extended_Pictographic}‍️⃣]+|[\s\p{Extended_Pictographic}‍️⃣]+$/gu;
function dispName(n) {
  const s = String(n || '').replace(NAME_TAG, '').replace(EDGE_ICON, '').trim();
  return s || String(n || '');
}

function daysSince(d) { return d ? Math.round((Date.now() - Date.parse(`${d}T00:00:00Z`)) / 86400000) : 9999; }
const pctText = v => v == null ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(1)}%`;
const pctClass = v => v == null ? '' : v > 0 ? 'up' : v < 0 ? 'down' : '';

async function loadHitsIndex() {
  if (hits.index || hits.loading) return hits.index;
  hits.loading = true;
  hits.index = await getJson('public/data/games/index.json', { games: [] });
  hits.loading = false;
  return hits.index;
}

function hitRows() {
  const conf = HITS_TABS[hits.tab];
  const q = ($('#hitSearch')?.value || '').trim().toLowerCase();
  return (hits.index?.games || [])
    .filter(g => !q || `${g.name} ${g.id}`.toLowerCase().includes(q))
    .map(g => ({ ...g, _k: conf.sort(g) }))
    .filter(g => g._k > -900)
    .sort((a, b) => b._k - a._k)
    .slice(0, 60);
}

async function renderHits() {
  renderShareHistory();
  renderSupply();
  await loadHitsIndex();
  const conf = HITS_TABS[hits.tab];
  $('#hitSub').textContent = conf.sub;
  $$('#hitTabs button').forEach(b => b.classList.toggle('active', b.dataset.hitTab === hits.tab));
  const rows = hitRows();
  $('#hitTable').innerHTML = rows.map((g, i) => `<tr data-hit-id="${esc(g.id)}" class="${hits.pick === g.id ? 'active' : ''}">
    <td class="rank">${i + 1}</td>
    <td class="game"><b title="${esc(g.name)}">${esc(dispName(g.name))}</b><small>${esc(g.creator || '제작자 미확인')}${g.genre ? ' · ' + esc(g.genre) : ''}</small></td>
    <td class="num">${fmt(g.d1Avg ?? g.lastAvg)}</td>
    <td class="num">${fmt(g.d7Peak)}</td>
    <td class="num ${pctClass(g.chg7d)}">${pctText(g.chg7d)}</td>
    <td class="num">${fmt(g.allPeak)}<small>${esc(g.allPeakDate || '')}</small></td>
    <td class="num">${g.peakShare == null ? '—' : g.peakShare.toFixed(1) + '%'}</td>
    <td class="num">${fmt(g.days)}일</td></tr>`).join('') || '<tr><td colspan="8" class="muted">해당 조건의 게임이 없습니다.</td></tr>';
  $('#hitFooter').textContent = `${hits.index?.count || 0}개 게임 중 ${rows.length}개 표시 · 색인 기준 ${hits.index?.updatedAt || '—'} (UTC 날짜) · 최고 ${fmtCompact(hits.index?.minPeakIndexed || 0)}명 이상만 목록에 올림`;
  if (hits.pick) renderHitDetail();
}

async function openHit(id) {
  hits.pick = String(id);
  $$('#hitTable tr').forEach(tr => tr.classList.toggle('active', tr.dataset.hitId === hits.pick));
  hits.detail = await getJson(`public/data/games/${hits.pick}.json`, null);
  renderHitDetail();
}

function hitSeries(d) {
  const cut = hits.range ? Date.now() - hits.range * 86400000 : 0;
  const rows = (d.days || []).filter(r => !cut || Date.parse(`${r[0]}T00:00:00Z`) >= cut);
  const mk = (i, name) => ({
    name, points: rows.filter(r => r[i] != null).map(r => ({
      date: r[0], t: Date.parse(`${r[0]}T12:00:00Z`), value: r[i], step: 86400000 * 2,
      src: r[4], tier: `관측 ${r[3]}회`,
    })),
  });
  return [mk(1, '일 최고'), mk(2, '일 평균')];
}

function renderHitDetail() {
  const box = $('#hitDetail');
  if (!hits.detail) { box.classList.add('hidden'); return; }
  const d = hits.detail, rec = d.records || {};
  box.classList.remove('hidden');
  $('#hitDetailName').textContent = dispName(d.name);
  $('#hitDetailName').title = d.name;
  $('#hitDetailMeta').textContent = `${d.creator || '제작자 미확인'}${d.genre ? ' · ' + d.genre : ''} · 관측 ${rec.daysTracked || 0}일 (${rec.firstSeen || '—'} ~ ${rec.lastSeen || '—'})`;
  const last = (d.days || []).at(-1) || [];
  $('#hitKpiNow').textContent = fmt(last[2]);
  $('#hitKpiNowSub').textContent = `${last[0] || '—'} 평균 · 관측 ${last[3] || 0}회`;
  $('#hitKpiPeak').textContent = fmt(rec.peak);
  $('#hitKpiPeakSub').textContent = `${rec.peakDate || '—'}${rec.peakShareOfPlatform ? ` · 그날 플랫폼의 ${rec.peakShareOfPlatform}%` : ''}`;
  const w = n => {
    const cut = Date.now() - n * 86400000;
    const rows = (d.days || []).filter(r => Date.parse(`${r[0]}T00:00:00Z`) >= cut);
    return { peak: Math.max(0, ...rows.map(r => r[1] || 0)), avg: mean(rows.map(r => r[2])) };
  };
  const w7 = w(7), w30 = w(30);
  $('#hitKpi7').textContent = fmt(w7.peak);
  $('#hitKpi7Sub').textContent = `평균 ${fmt(w7.avg)}`;
  $('#hitKpi30').textContent = fmt(w30.peak);
  $('#hitKpi30Sub').textContent = `평균 ${fmt(w30.avg)}`;
  const srcs = new Set((d.days || []).map(r => r[4]));
  $('#hitSourceNote').textContent = `출처: ${[...srcs].map(s => ({ live: '우리 수집(1시간 간격)', wayback: '웨이백 사본(하루 몇 회)', legacy: '옛 일별 아카이브' }[s] || s)).join(' · ')} — 관측 횟수가 적은 날은 피크를 놓쳤을 수 있음`;
  const canvas = $('#hitChart');
  drawChart(canvas, hitSeries(d), { emptyEl: $('#hitEmpty'), colors: ['#b64400', '#0071e3'], step: 86400000 * 2, period: 'daily' });
}

// ── 히트의 역사 ───────────────────────────────────────────────────────────────
// 게임 하나가 플랫폼을 얼마나 끌었는지는 절대 CCU 보다 비중이 잘 보여준다.
// (플랫폼 자체가 1년 새 몇 배로 커져서, 같은 200만이라도 2024년과 2026년의 의미가 다름)
const SHARE_COLORS = ['#0071e3', '#1d1d1f', '#b64400', '#163e64', '#9cc2f0', '#86868b',
  '#e8a27c', '#4a90d9', '#c7c7cc', '#5c5c61', '#7a3200', '#2f6fb0'];
const shareState = { data: null, range: 0, grain: 'weekly', loading: false, pick: null };

// 기본 선택 = 상위 10개 합 + 마지막 날 점유율 상위 3개 게임 (선이 13개면 서로 묻힘)
function defaultSharePick(d) {
  const last = g => { for (let i = g.values.length - 1; i >= 0; i--) if (g.values[i] != null) return i === d.dates.length - 1 ? g.values[i] : -1; return -1; };
  const top3 = d.games.map((g, i) => [i, last(g)]).sort((a, b) => b[1] - a[1]).slice(0, 3).map(x => `g${x[0]}`);
  return new Set(['top10', ...top3]);
}

async function loadShare() {
  if (shareState.data || shareState.loading) return shareState.data;
  shareState.loading = true;
  shareState.data = await getJson('public/data/games/share_history.json', null);
  shareState.loading = false;
  return shareState.data;
}

async function renderShareHistory() {
  const canvas = $('#shareChart');
  if (!canvas) return;
  const d = await loadShare();
  if (!d || !d.dates?.length) {
    $('#shareEmpty')?.classList.remove('hidden');
    $('#shareNote').textContent = '비중 곡선이 아직 만들어지지 않았습니다.';
    return;
  }
  const cut = shareState.range ? Date.now() - shareState.range * 86400000 : 0;
  const keep = d.dates.map((_, i) => i).filter(i => !cut || Date.parse(`${d.dates[i]}T00:00:00Z`) >= cut);
  // 하루 단위는 814점 × 13선이라 선이 서로 묻힌다. 기본은 주 평균(관측된 날만 평균, 없는 주는 비움).
  const weekOf = iso => {
    const t = Date.parse(`${iso}T00:00:00Z`), wd = (new Date(t).getUTCDay() + 6) % 7;
    return new Date(t - wd * 86400000).toISOString().slice(0, 10);
  };
  const mk = (label, vals) => {
    const have = keep.filter(i => vals[i] != null);
    if (shareState.grain === 'daily') {
      return { label, points: have.map(i => ({ date: d.dates[i], value: vals[i], step: 86400000 * 2 })) };
    }
    const acc = new Map();
    for (const i of have) {
      const k = weekOf(d.dates[i]), a = acc.get(k) || [0, 0];
      a[0] += vals[i]; a[1] += 1; acc.set(k, a);
    }
    return {
      label,
      points: [...acc].sort().map(([k, [sum, n]]) => ({ date: k, value: sum / n, days: n, step: 86400000 * 7 })),
    };
  };
  if (!shareState.pick) shareState.pick = defaultSharePick(d);
  const all = [{ key: 'top10', label: '상위 10개 합', vals: d.top10Share, color: '#86868b' },
    ...d.games.map((g, i) => ({ key: `g${i}`, label: dispName(g.name), vals: g.values, color: SHARE_COLORS[i % SHARE_COLORS.length] }))];
  const on = all.filter(x => shareState.pick.has(x.key));
  const series = on.map(x => mk(x.label, x.vals));
  const colors = on.map(x => x.color);
  const wk = shareState.grain === 'weekly';
  drawChart(canvas, series, {
    emptyEl: $('#shareEmpty'), colors, step: 86400000 * (wk ? 7 : 2), period: wk ? 'weekly' : 'daily',
    fmtY: v => `${v.toFixed(0)}%`, fmtV: v => `${v.toFixed(1)}%`,
  });
  $('#shareLegend').innerHTML = all.map(x => {
    const sel = shareState.pick.has(x.key);
    return `<button type="button" class="share-chip${sel ? ' on' : ''}" data-share-key="${x.key}"><i style="background:${sel ? x.color : '#c7c7cc'}"></i>${esc(x.label)}</button>`;
  }).join('') + '<button type="button" class="share-chip reset" data-share-key="__reset">현재 top 3로</button>';
  $('#shareSub').textContent = `${wk ? '주 평균' : '하루'} 기준 점유율 · 플랫폼 하루 평균 대비 · ${d.dates[keep[0]]} ~ ${d.dates[keep.at(-1)]} (UTC)`;
  $('#shareNote').textContent = `${d.policy} 선을 그린 기준: ${d.pickRule}.`;
}

$('#shareGrain')?.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  shareState.grain = b.dataset.shareGrain;
  $$('#shareGrain button').forEach(x => x.classList.toggle('active', x === b));
  renderShareHistory();
});
$('#shareRange')?.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  shareState.range = Number(b.dataset.shareRange);
  $$('#shareRange button').forEach(x => x.classList.toggle('active', x === b));
  renderShareHistory();
});
$('#shareLegend')?.addEventListener('click', e => {
  const b = e.target.closest('button[data-share-key]');
  if (!b || !shareState.data) return;
  const k = b.dataset.shareKey;
  if (k === '__reset') shareState.pick = defaultSharePick(shareState.data);
  else if (shareState.pick.has(k)) shareState.pick.delete(k);
  else shareState.pick.add(k);
  renderShareHistory();
});
attachHover($('#shareChart'));

window.renderHits = renderHits;

// 개요 화면 상단 하이라이트: 이번 주 가장 많이 오른 게임 3개
async function renderHitHighlights() {
  const box = $('#hitHighlights');
  if (!box) return;
  await loadHitsIndex();
  // 지금도 관측되는 게임만(마지막 관측이 최신 날짜에서 하루 안). 예전엔 9월에 끊긴 게임의 9월 상승률이 「이번 주 상승」에 떴음
  const allG = hits.index?.games || [];
  const newest = allG.reduce((m, g) => (g.last > m ? g.last : m), '');
  const fresh = g => newest && Date.parse(`${newest}T00:00:00Z`) - Date.parse(`${g.last}T00:00:00Z`) <= 86400000;
  const rising = allG
    .filter(g => fresh(g) && (g.d7Avg || 0) >= 50000 && g.chg7d != null)
    .sort((a, b) => b.chg7d - a.chg7d).filter(g => g.id !== allG.find(fresh)?.id).slice(0, 3);
  const topNow = allG.find(fresh);
  const cards = [];
  if (topNow) cards.push(`<article class="hl-card" data-game-id="${topNow.id}"><span>지금 1위</span><strong title="${esc(topNow.name)}">${esc(dispName(topNow.name))}</strong><small>하루 평균 ${fmt(topNow.d1Avg ?? topNow.lastAvg)} · 역대 최고 ${fmt(topNow.allPeak)} (${esc(topNow.allPeakDate || '')})</small></article>`);
  for (const g of rising) cards.push(`<article class="hl-card" data-game-id="${g.id}"><span>이번 주 상승</span><strong title="${esc(g.name)}">${esc(dispName(g.name))}</strong><small class="up">${pctText(g.chg7d)} · 7일 평균 ${fmt(g.d7Avg)}</small></article>`);
  box.innerHTML = cards.join('') || '<article class="hl-card"><span>—</span><strong>집계 준비 중</strong><small>게임별 일단위 집계가 만들어지면 표시됩니다.</small></article>';
}
window.renderHitHighlights = renderHitHighlights;

$('#hitTabs')?.addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; hits.tab = b.dataset.hitTab; renderHits(); });
$('#hitSearch')?.addEventListener('input', () => renderHits());
$('#hitTable')?.addEventListener('click', e => { const tr = e.target.closest('tr[data-hit-id]'); if (tr) openHit(tr.dataset.hitId); });
$('#hitRange')?.addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; hits.range = Number(b.dataset.hitRange); $$('#hitRange button').forEach(x => x.classList.toggle('active', x === b)); renderHitDetail(); });
$('#hitDetailClose')?.addEventListener('click', () => { hits.pick = null; hits.detail = null; $('#hitDetail').classList.add('hidden'); $$('#hitTable tr').forEach(tr => tr.classList.remove('active')); });
window.addEventListener('resize', () => { if (state.route !== 'hits') return; renderShareHistory(); renderSupply(); if (hits.detail) renderHitDetail(); });
attachHover($('#hitChart'));

// 개요 하이라이트 카드 클릭 → 게임 탭의 그 게임 CCU 차트(2026-12-04). 실측 행이 없으면 히트 랭킹 상세로
$('#hitHighlights')?.addEventListener('click', e => {
  const c = e.target.closest('[data-game-id]');
  if (!c) return;
  const id = c.dataset.gameId;
  routeTo('games');
  $('#gameDetail').classList.add('hidden');
  showGame(id);
  if ($('#gameDetail').classList.contains('hidden')) { routeTo('hits'); openHit(id); }
});

// 신작 비중: 그날 하루 평균 CCU 상위 N 중 created 가 90일 안인 게임 비중(games/supply_daily.json, 2026-12-04~)
const supplyState = { data: null, loading: false, range: 0, metric: 'new90', pick: new Set(['100', '200', '1000']) };
const SUPPLY_COLORS = { 100: '#1d1d1f', 200: '#0071e3', 500: '#9cc2f0', 1000: '#b64400' };
async function renderSupply() {
  const canvas = $('#supplyChart');
  if (!canvas) return;
  if (!supplyState.data && !supplyState.loading) {
    supplyState.loading = true;
    supplyState.data = await getJson('public/data/games/supply_daily.json', null);
    supplyState.loading = false;
  }
  const d = supplyState.data;
  if (!d || !d.days?.length) {
    $('#supplyEmpty')?.classList.remove('hidden');
    $('#supplyNote').textContent = '신작 비중 시계열이 아직 만들어지지 않았습니다(하루 한 번 계산).';
    return;
  }
  const cut = supplyState.range ? Date.now() - supplyState.range * 86400000 : 0;
  const days = d.days.filter(r => !cut || Date.parse(`${r.date}T00:00:00Z`) >= cut);
  const weekOf = iso => {
    const t = Date.parse(`${iso}T00:00:00Z`), wd = (new Date(t).getUTCDay() + 6) % 7;
    return new Date(t - wd * 86400000).toISOString().slice(0, 10);
  };
  const tops = (d.tops || [100, 200, 500, 1000]).map(String);
  const avail = {};
  const mk = n => {
    const acc = new Map();
    for (const r of days) {
      const v = r[`top${n}`]?.[supplyState.metric];
      if (v == null) continue;
      const k = weekOf(r.date), a = acc.get(k) || [0, 0];
      a[0] += v; a[1] += 1; acc.set(k, a);
    }
    const pts = [...acc].sort().map(([k, [sum, c]]) => ({ date: k, value: sum / c, days: c, step: 86400000 * 7 }));
    avail[n] = pts.length ? pts[0].date : null;
    return { label: `상위 ${n}`, points: pts };
  };
  const built = tops.map(n => [n, mk(n)]);
  const on = built.filter(([n]) => supplyState.pick.has(n));
  drawChart(canvas, on.map(([, s]) => s), {
    emptyEl: $('#supplyEmpty'), colors: on.map(([n]) => SUPPLY_COLORS[n] || '#86868b'),
    step: 86400000 * 7, period: 'weekly', fmtY: v => `${v.toFixed(0)}%`, fmtV: v => `${v.toFixed(1)}%`,
  });
  $('#supplyLegend').innerHTML = built.map(([n]) => {
    const sel = supplyState.pick.has(n);
    const since = avail[n] ? ` <small style="color:#86868b;margin-left:4px">${avail[n].slice(0, 7)}~</small>` : ' <small style="color:#86868b;margin-left:4px">이 기간 자료 없음</small>';
    return `<button type="button" class="share-chip${sel ? ' on' : ''}" data-supply-n="${n}"><i style="background:${sel ? SUPPLY_COLORS[n] : '#c7c7cc'}"></i>상위 ${n}${since}</button>`;
  }).join('');
  const last = d.days.at(-1);
  const lastTxt = tops.map(n => last[`top${n}`] ? `상위 ${n} ${last[`top${n}`][supplyState.metric].toFixed(1)}%` : null).filter(Boolean).join(' · ');
  $('#supplySub').textContent = `주 평균 · 출시 90일 안 게임의 ${supplyState.metric === 'new90' ? '개수' : 'CCU'} 비중 · 최근 ${last.date}: ${lastTxt}`;
  $('#supplyNote').textContent = '순위 = 그날 하루 평균 CCU(공개 게임 API playing). 2026-09-17 전은 웨이백에 남은 탐색 보드 사본이라 관측 게임 수가 적어, 관측 게임이 N의 1.5배 미만인 날은 비움 → 상위 500·1000은 우리 수집이 넓어진 2026-10부터 매일 있음. created(게임 생성일)를 모르는 게임은 분모에서 뺌. 로블록스 주주서한(28일 이용시간 순위)과 기준이 달라 수준은 비교하지 않고 방향만 봄.';
}
$('#supplyMetric')?.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  supplyState.metric = b.dataset.supplyMetric;
  $$('#supplyMetric button').forEach(x => x.classList.toggle('active', x === b));
  renderSupply();
});
$('#supplyRange')?.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  supplyState.range = Number(b.dataset.supplyRange);
  $$('#supplyRange button').forEach(x => x.classList.toggle('active', x === b));
  renderSupply();
});
$('#supplyLegend')?.addEventListener('click', e => {
  const b = e.target.closest('button[data-supply-n]');
  if (!b) return;
  const n = b.dataset.supplyN;
  if (supplyState.pick.has(n)) supplyState.pick.delete(n); else supplyState.pick.add(n);
  renderSupply();
});
attachHover($('#supplyChart'));
