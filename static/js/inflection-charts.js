/**
 * inflection-charts.js
 * 연구기반 분석 (Tab 1): Plotly.js 기반 차트 렌더링
 * - 골반 Pitch: raw + smoothed + 변곡점 + SPPT-I/E
 * - 요추 Pitch: raw + smoothed
 * - LL 시계열: 요추전만 + 180° 기준선
 * - 지표 카드: PPA, LL 초기/종료, 운동 구간
 */

function renderInflectionAnalysis(data) {
    if (!data || data.error) {
        console.warn('Inflection analysis data unavailable:', data);
        return;
    }

    updateInflectionMetrics(data);
    renderInflectionPelvisChart(data);
    renderInflectionLumbarChart(data);
    renderInflectionLLChart(data);
}

function updateInflectionMetrics(data) {
    // PPA
    const ppaEl = document.getElementById('inf-ppa-value');
    if (data.ppa !== null && data.ppa !== undefined) {
        const ppa = data.ppa;
        ppaEl.textContent = ppa.toFixed(2) + '°';
        ppaEl.className = 'text-3xl font-bold ' + (ppa > 0 ? 'text-green-500' : 'text-red-500');
    } else {
        ppaEl.textContent = '--';
        ppaEl.className = 'text-3xl font-bold';
    }

    // LL Initial
    const llInitEl = document.getElementById('inf-ll-initial');
    if (data.ll_initial !== null && data.ll_initial !== undefined) {
        llInitEl.textContent = data.ll_initial.toFixed(1) + '°';
    } else {
        llInitEl.textContent = '--';
    }

    // LL Final
    const llFinalEl = document.getElementById('inf-ll-final');
    if (data.ll_final !== null && data.ll_final !== undefined) {
        llFinalEl.textContent = data.ll_final.toFixed(1) + '°';
    } else {
        llFinalEl.textContent = '--';
    }

    // Movement range
    const rangeEl = document.getElementById('inf-movement-range');
    if (data.sppt_i && data.sppt_e) {
        rangeEl.textContent = data.sppt_i.t.toFixed(2) + 's ~ ' + data.sppt_e.t.toFixed(2) + 's';
    } else {
        rangeEl.textContent = '--';
    }
}

function renderInflectionPelvisChart(data) {
    const traces = [];

    // Raw pelvis (grey, thin)
    if (data.raw_pelvis_z && data.raw_pelvis_z.length > 0) {
        traces.push({
            x: data.raw_pelvis_z.map(p => p.t),
            y: data.raw_pelvis_z.map(p => p.v),
            type: 'scatter',
            mode: 'lines',
            name: 'Pelvis (raw)',
            line: { color: '#D1D5DB', width: 1 }
        });
    }

    // Smoothed pelvis (green)
    if (data.smoothed_pelvis_z && data.smoothed_pelvis_z.length > 0) {
        traces.push({
            x: data.smoothed_pelvis_z.map(p => p.t),
            y: data.smoothed_pelvis_z.map(p => p.v),
            type: 'scatter',
            mode: 'lines',
            name: 'Pelvis (smoothed)',
            line: { color: '#10B981', width: 2 }
        });
    }

    // Inflection points (orange dots)
    if (data.inflection_points && data.inflection_points.length > 0) {
        traces.push({
            x: data.inflection_points.map(p => p.t),
            y: data.inflection_points.map(p => p.v),
            type: 'scatter',
            mode: 'markers',
            name: 'Inflection Points',
            marker: { color: '#F97316', size: 7, symbol: 'circle' }
        });
    }

    // SPPT-I / SPPT-E markers (red, large)
    if (data.sppt_i && data.sppt_e) {
        traces.push({
            x: [data.sppt_i.t, data.sppt_e.t],
            y: [data.sppt_i.v, data.sppt_e.v],
            type: 'scatter',
            mode: 'markers+text',
            name: 'SPPT-I / SPPT-E',
            marker: { color: '#EF4444', size: 12, symbol: 'diamond' },
            text: ['SPPT-I', 'SPPT-E'],
            textposition: 'top center',
            textfont: { size: 11, color: '#EF4444' }
        });
    }

    const layout = {
        xaxis: { title: 'Time (s)', showgrid: true, gridcolor: '#E5E7EB' },
        yaxis: { title: 'Pelvis Pitch (°)', showgrid: true, gridcolor: '#E5E7EB' },
        margin: { l: 50, r: 30, t: 30, b: 50 },
        hovermode: 'x unified',
        showlegend: true,
        legend: { orientation: 'h', yanchor: 'bottom', y: 1.02, xanchor: 'left', x: 0 }
    };

    Plotly.newPlot('infPelvisChart', traces, layout, { responsive: true });
}

function renderInflectionLumbarChart(data) {
    const traces = [];

    // Raw lumbar (grey)
    if (data.raw_lumbar_z && data.raw_lumbar_z.length > 0) {
        traces.push({
            x: data.raw_lumbar_z.map(p => p.t),
            y: data.raw_lumbar_z.map(p => p.v),
            type: 'scatter',
            mode: 'lines',
            name: 'Lumbar (raw)',
            line: { color: '#D1D5DB', width: 1 }
        });
    }

    // Smoothed lumbar (blue)
    if (data.smoothed_lumbar_z && data.smoothed_lumbar_z.length > 0) {
        traces.push({
            x: data.smoothed_lumbar_z.map(p => p.t),
            y: data.smoothed_lumbar_z.map(p => p.v),
            type: 'scatter',
            mode: 'lines',
            name: 'Lumbar (smoothed)',
            line: { color: '#3B82F6', width: 2 }
        });
    }

    const layout = {
        xaxis: { title: 'Time (s)', showgrid: true, gridcolor: '#E5E7EB' },
        yaxis: { title: 'Lumbar Pitch (°)', showgrid: true, gridcolor: '#E5E7EB' },
        margin: { l: 50, r: 30, t: 30, b: 50 },
        hovermode: 'x unified',
        showlegend: true,
        legend: { orientation: 'h', yanchor: 'bottom', y: 1.02, xanchor: 'left', x: 0 }
    };

    Plotly.newPlot('infLumbarChart', traces, layout, { responsive: true });
}

function renderInflectionLLChart(data) {
    const traces = [];

    // LL series (purple)
    if (data.ll_series && data.ll_series.length > 0) {
        traces.push({
            x: data.ll_series.map(p => p.t),
            y: data.ll_series.map(p => p.v),
            type: 'scatter',
            mode: 'lines',
            name: 'Lumbar Lordosis',
            line: { color: '#8B5CF6', width: 2 }
        });

        // 180° reference line
        const tStart = data.ll_series[0].t;
        const tEnd = data.ll_series[data.ll_series.length - 1].t;
        traces.push({
            x: [tStart, tEnd],
            y: [180, 180],
            type: 'scatter',
            mode: 'lines',
            name: 'Neutral (180°)',
            line: { color: '#EF4444', width: 1.5, dash: 'dash' }
        });
    }

    // SPPT-I / SPPT-E markers on LL
    if (data.sppt_i && data.sppt_e && data.ll_initial !== null && data.ll_final !== null) {
        traces.push({
            x: [data.sppt_i.t, data.sppt_e.t],
            y: [data.ll_initial, data.ll_final],
            type: 'scatter',
            mode: 'markers+text',
            name: 'SPPT-I / SPPT-E',
            marker: { color: '#EF4444', size: 10, symbol: 'diamond' },
            text: [
                'SPPT-I: ' + data.ll_initial.toFixed(1) + '°',
                'SPPT-E: ' + data.ll_final.toFixed(1) + '°'
            ],
            textposition: 'top center',
            textfont: { size: 10, color: '#EF4444' }
        });
    }

    const layout = {
        xaxis: { title: 'Time (s)', showgrid: true, gridcolor: '#E5E7EB' },
        yaxis: { title: 'Lumbar Lordosis (°)', showgrid: true, gridcolor: '#E5E7EB' },
        margin: { l: 50, r: 30, t: 30, b: 50 },
        hovermode: 'x unified',
        showlegend: true,
        legend: { orientation: 'h', yanchor: 'bottom', y: 1.02, xanchor: 'left', x: 0 }
    };

    Plotly.newPlot('infLLChart', traces, layout, { responsive: true });
}
