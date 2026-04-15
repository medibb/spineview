/**
 * Live Streaming Charts - HTTP Polling
 *
 * Key fix: Uses Plotly.react() with local data buffers instead of
 * extendTraces + relayout, which caused zoom-in-can't-zoom-out issue.
 *
 * Charts use fixedrange: true to prevent user zoom/pan,
 * ensuring the rolling window always works correctly.
 */

let _pollInterval = null;
let _lastTimestamp = 0;
let _liveChartsInitialized = false;
let _isRecording = false;

const ROLLING_WINDOW = 30; // seconds visible

// ─── Local Data Buffers ───────────────────────────────────────
const _live = {
    spine:  { t: [], v: [] },
    pelvis: { t: [], v: [] },
    ll:     { t: [], v: [] },
};

function _trimBuffer(buf, minT) {
    let i = 0;
    while (i < buf.t.length && buf.t[i] < minT) i++;
    if (i > 0) {
        buf.t = buf.t.slice(i);
        buf.v = buf.v.slice(i);
    }
}

// ─── Chart Init ───────────────────────────────────────────────

function _makeLayout(yTitle) {
    return {
        margin: { t: 10, r: 30, b: 40, l: 50 },
        xaxis: {
            title: 'Time (s)',
            range: [0, ROLLING_WINDOW],
            fixedrange: true,
        },
        yaxis: {
            title: yTitle,
            fixedrange: true,
            autorange: true,
        },
        showlegend: false,
    };
}

const _cfg = { responsive: true, displayModeBar: false, scrollZoom: false };

function initLiveCharts() {
    if (_liveChartsInitialized) return;

    Plotly.newPlot('livePelvisChart', [{
        x: [], y: [], mode: 'lines',
        line: { color: '#10B981', width: 2 },
        name: 'Pelvis Pitch',
    }], _makeLayout('Pelvis Pitch (deg)'), _cfg);

    Plotly.newPlot('liveSpineChart', [{
        x: [], y: [], mode: 'lines',
        line: { color: '#3B82F6', width: 2 },
        name: 'Spine Pitch',
    }], _makeLayout('Spine Pitch (deg)'), _cfg);

    Plotly.newPlot('liveLLChart', [
        {
            x: [], y: [], mode: 'lines',
            line: { color: '#F59E0B', width: 2 },
            name: 'Lumbar Lordosis',
        },
        {
            x: [0, ROLLING_WINDOW], y: [180, 180], mode: 'lines',
            line: { color: '#EF4444', width: 1, dash: 'dash' },
            name: '180 baseline',
            showlegend: true,
        },
    ], {
        ..._makeLayout('LL (deg)'),
        showlegend: true,
        legend: { x: 0.01, y: 0.99, bgcolor: 'rgba(255,255,255,0.7)' },
    }, _cfg);

    _liveChartsInitialized = true;
}

// ─── Monitoring Lifecycle ─────────────────────────────────────

function startMonitoring() {
    if (_pollInterval) return;
    initLiveCharts();
    _pollInterval = setInterval(pollLiveData, 250);
    pollLiveData();
}

function stopMonitoring() {
    if (_pollInterval) {
        clearInterval(_pollInterval);
        _pollInterval = null;
    }
}

// ─── Recording ────────────────────────────────────────────────

async function startRecording() {
    try {
        const response = await fetch('/api/stream/start/', { method: 'POST' });
        const data = await response.json();

        if (data.status === 'recording') {
            _isRecording = true;
            document.getElementById('liveStartBtn').classList.add('hidden');
            document.getElementById('liveStopBtn').classList.remove('hidden');
            setRecordingStatus(true);
        }
    } catch (err) {
        console.error('Start recording error:', err);
        showError('기록 시작 오류: ' + err.message);
    }
}

async function stopRecording() {
    setLiveStatus('stopping');

    try {
        const response = await fetch('/api/stream/stop/', { method: 'POST' });
        const data = await response.json();

        _isRecording = false;
        document.getElementById('liveStartBtn').classList.remove('hidden');
        document.getElementById('liveStopBtn').classList.add('hidden');
        setRecordingStatus(false);

        if (data.status === 'stopped') {
            if (data.spine.length > 50 && data.pelvis.length > 50) {

                // 1) Render inflection analysis (Tab 2)
                if (data.inflection_analysis && !data.inflection_analysis.error) {
                    if (typeof renderInflectionAnalysis === 'function') {
                        renderInflectionAnalysis(data.inflection_analysis);
                    }
                }

                // 2) Build time_series for squat/sit-to-stand tabs
                //    Use centisecond keys with ±1 tolerance for timestamp matching
                const pelvisMap = {};
                data.pelvis.forEach(p => { pelvisMap[Math.round(p.t * 100)] = p.v; });

                const time = [], spineFe = [], pelvisFe = [], relativeFe = [];
                data.spine.forEach(sp => {
                    const cs = Math.round(sp.t * 100);
                    let pv = pelvisMap[cs];
                    if (pv === undefined) pv = pelvisMap[cs - 1];
                    if (pv === undefined) pv = pelvisMap[cs + 1];
                    if (pv !== undefined) {
                        time.push(sp.t);
                        spineFe.push(sp.v);
                        pelvisFe.push(pv);
                        relativeFe.push(sp.v - pv);
                    }
                });

                window.analysisData = {
                    inflection_analysis: data.inflection_analysis,
                    squat_analysis: {
                        time_series: {
                            time: time,
                            spine_fe: spineFe,
                            pelvis_fe: pelvisFe,
                            relative_fe: relativeFe,
                        },
                        angular_velocity: { spine: [], pelvis: [], relative: [] },
                        acceleration: { spine: [], pelvis: [], relative: [] },
                        statistics: null,
                    },
                    metadata: {
                        source: 'live_stream',
                        duration_sec: data.elapsed_sec,
                        total_samples: time.length,
                    },
                };
                window.sitToStandRendered = false;

                const analysisResults = document.getElementById('analysisResults');
                if (analysisResults) analysisResults.classList.remove('hidden');

                if (typeof updateCharts === 'function' && time.length > 0) {
                    updateCharts(window.analysisData.squat_analysis);
                }

                // Build save info message
                let saveMsg = '';
                if (data.saved_files) {
                    if (data.saved_files.csv) {
                        saveMsg += ` CSV: ${data.saved_files.csv}`;
                    }
                    if (data.saved_files.analysis) {
                        saveMsg += ` | 분석: ${data.saved_files.analysis}`;
                    }
                }

                showSuccess(
                    `기록 종료. 척추 ${data.total.spine}개, 골반 ${data.total.pelvis}개 수집 (${data.elapsed_sec}초). ` +
                    `분석 탭에서 결과를 확인하세요.` +
                    (saveMsg ? ` [저장됨]${saveMsg}` : '')
                );

                switchTab('inflection');

            } else {
                showSuccess(`기록 종료 (${data.elapsed_sec}초). 데이터가 부족하여 분석을 건너뜁니다.`);
            }
        }
    } catch (err) {
        console.error('Stop recording error:', err);
        showError('기록 종료 오류: ' + err.message);
        _isRecording = false;
        document.getElementById('liveStartBtn').classList.remove('hidden');
        document.getElementById('liveStopBtn').classList.add('hidden');
        setRecordingStatus(false);
    }
}

// ─── Polling (core change: Plotly.react instead of extendTraces) ──

async function pollLiveData() {
    try {
        const response = await fetch(`/api/stream/latest/?since=${_lastTimestamp}`);
        const data = await response.json();

        // Debug: log data flow every 10 seconds
        if (!window._lastPollLog || Date.now() - window._lastPollLog > 10000) {
            console.log(`[POLL] since=${_lastTimestamp.toFixed(2)} → spine:${data.spine.length} pelvis:${data.pelvis.length} ll:${data.ll.length} | server total S:${data.monitor_total.spine} P:${data.monitor_total.pelvis}`);
            window._lastPollLog = Date.now();
        }

        // Update connection status
        if (data.monitor_active && (data.spine.length > 0 || data.pelvis.length > 0)) {
            setLiveStatus('streaming');
        } else if (data.monitor_active) {
            setLiveStatus('connected');
        } else {
            setLiveStatus('idle');
        }

        // Update monitor data count (show poll info too)
        const pollInfo = data.spine.length + data.pelvis.length > 0
            ? ` | poll: +${data.spine.length}S +${data.pelvis.length}P`
            : '';
        document.getElementById('liveDataCount').textContent =
            `S:${data.monitor_total.spine} / P:${data.monitor_total.pelvis}${pollInfo}`;

        // Update recording info
        if (data.recording) {
            const mins = Math.floor(data.record_elapsed_sec / 60);
            const secs = Math.floor(data.record_elapsed_sec % 60);
            document.getElementById('liveElapsed').textContent =
                `${mins}:${secs.toString().padStart(2, '0')}`;
            document.getElementById('liveRecordCount').textContent =
                `${data.record_total.spine + data.record_total.pelvis}`;
        }

        // Append new data to local buffers
        for (const p of data.spine)  { _live.spine.t.push(p.t);  _live.spine.v.push(p.v); }
        for (const p of data.pelvis) { _live.pelvis.t.push(p.t); _live.pelvis.v.push(p.v); }
        for (const p of data.ll)     { _live.ll.t.push(p.t);     _live.ll.v.push(p.v); }

        if (data.spine.length > 0)
            _lastTimestamp = Math.max(_lastTimestamp, data.spine[data.spine.length - 1].t);
        if (data.pelvis.length > 0)
            _lastTimestamp = Math.max(_lastTimestamp, data.pelvis[data.pelvis.length - 1].t);

        // Trim old data outside rolling window (keep 2s buffer)
        const cutoff = _lastTimestamp - ROLLING_WINDOW - 2;
        _trimBuffer(_live.spine, cutoff);
        _trimBuffer(_live.pelvis, cutoff);
        _trimBuffer(_live.ll, cutoff);

        // X-axis range: fixed rolling window
        const xMin = _lastTimestamp > ROLLING_WINDOW ? _lastTimestamp - ROLLING_WINDOW : 0;
        const xMax = _lastTimestamp > ROLLING_WINDOW ? _lastTimestamp + 1 : ROLLING_WINDOW;

        // Redraw all charts with Plotly.react (no zoom issues)
        Plotly.react('liveSpineChart', [{
            x: _live.spine.t, y: _live.spine.v, mode: 'lines',
            line: { color: '#3B82F6', width: 2 },
        }], {
            ..._makeLayout('Spine Pitch (deg)'),
            xaxis: { title: 'Time (s)', range: [xMin, xMax], fixedrange: true },
        }, _cfg);

        Plotly.react('livePelvisChart', [{
            x: _live.pelvis.t, y: _live.pelvis.v, mode: 'lines',
            line: { color: '#10B981', width: 2 },
        }], {
            ..._makeLayout('Pelvis Pitch (deg)'),
            xaxis: { title: 'Time (s)', range: [xMin, xMax], fixedrange: true },
        }, _cfg);

        Plotly.react('liveLLChart', [
            {
                x: _live.ll.t, y: _live.ll.v, mode: 'lines',
                line: { color: '#F59E0B', width: 2 },
                name: 'LL',
            },
            {
                x: [xMin, xMax], y: [180, 180], mode: 'lines',
                line: { color: '#EF4444', width: 1, dash: 'dash' },
                name: '180°',
            },
        ], {
            ..._makeLayout('LL (deg)'),
            xaxis: { title: 'Time (s)', range: [xMin, xMax], fixedrange: true },
            showlegend: true,
            legend: { x: 0.01, y: 0.99, bgcolor: 'rgba(255,255,255,0.7)' },
        }, _cfg);

    } catch (err) {
        console.error('Polling error:', err);
    }
}

// ─── Status UI ────────────────────────────────────────────────

function setLiveStatus(status) {
    const dot = document.getElementById('liveStatusDot');
    const text = document.getElementById('liveStatusText');
    const indicator = document.getElementById('liveIndicator');

    switch (status) {
        case 'streaming':
            dot.className = 'inline-block w-3 h-3 rounded-full bg-green-500 animate-pulse';
            text.textContent = '데이터 수신 중';
            text.className = 'text-sm font-medium text-green-600';
            if (indicator) indicator.className = 'inline-block w-3 h-3 rounded-full bg-green-500 animate-pulse mr-1 align-middle';
            break;
        case 'connected':
            dot.className = 'inline-block w-3 h-3 rounded-full bg-green-400';
            text.textContent = '연결됨';
            text.className = 'text-sm font-medium text-green-500';
            if (indicator) indicator.className = 'inline-block w-3 h-3 rounded-full bg-green-400 mr-1 align-middle';
            break;
        case 'stopping':
            dot.className = 'inline-block w-3 h-3 rounded-full bg-yellow-400';
            text.textContent = '분석 중...';
            text.className = 'text-sm font-medium text-yellow-600';
            break;
        case 'idle':
        default:
            dot.className = 'inline-block w-3 h-3 rounded-full bg-gray-400';
            text.textContent = '대기 중';
            text.className = 'text-sm font-medium text-gray-600';
            if (indicator) indicator.className = 'inline-block w-3 h-3 rounded-full bg-gray-400 mr-1 align-middle';
            break;
    }
}

function setRecordingStatus(recording) {
    const recDot = document.getElementById('liveRecDot');
    const recText = document.getElementById('liveRecText');

    if (!recDot || !recText) return;

    if (recording) {
        recDot.className = 'inline-block w-3 h-3 rounded-full bg-red-500 animate-pulse';
        recText.textContent = '기록 중';
        recText.className = 'text-sm font-medium text-red-600';
        document.getElementById('liveRecInfo').classList.remove('hidden');
    } else {
        recDot.className = 'inline-block w-3 h-3 rounded-full bg-gray-300';
        recText.textContent = '';
        recText.className = 'text-sm font-medium text-gray-400';
        document.getElementById('liveRecInfo').classList.add('hidden');
    }
}
