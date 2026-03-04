/**
 * Live Streaming Charts - HTTP Polling
 *
 * Monitoring: always polls /api/stream/latest/ when live tab is active.
 *             Charts update continuously as long as sensor data flows in.
 * Recording:  "시작" marks the start of a recording segment.
 *             "종료 + 분석" stops recording and sends data to analysis tabs.
 *             Monitoring continues uninterrupted during/after recording.
 */

let _pollInterval = null;
let _lastTimestamp = 0;
let _liveChartsInitialized = false;
let _isRecording = false;

const ROLLING_WINDOW = 30;

/**
 * Initialize the 3 live Plotly charts (empty)
 */
function initLiveCharts() {
    if (_liveChartsInitialized) return;

    const commonLayout = {
        margin: { t: 10, r: 30, b: 40, l: 50 },
        xaxis: { title: 'Time (s)', range: [0, ROLLING_WINDOW] },
        yaxis: { title: 'Angle (deg)' },
        showlegend: false,
    };

    const config = { responsive: true, displayModeBar: false };

    Plotly.newPlot('livePelvisChart', [{
        x: [], y: [], mode: 'lines',
        line: { color: '#10B981', width: 2 },
        name: 'Pelvis Pitch',
    }], { ...commonLayout, yaxis: { title: 'Pelvis Pitch (deg)' } }, config);

    Plotly.newPlot('liveSpineChart', [{
        x: [], y: [], mode: 'lines',
        line: { color: '#3B82F6', width: 2 },
        name: 'Spine Pitch',
    }], { ...commonLayout, yaxis: { title: 'Spine Pitch (deg)' } }, config);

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
        ...commonLayout,
        yaxis: { title: 'LL (deg)' },
        showlegend: true,
        legend: { x: 0.01, y: 0.99, bgcolor: 'rgba(255,255,255,0.7)' },
    }, config);

    _liveChartsInitialized = true;
}

/**
 * Start monitoring (polling). Called automatically when live tab is shown.
 */
function startMonitoring() {
    if (_pollInterval) return;

    initLiveCharts();

    _pollInterval = setInterval(pollLiveData, 1000);
    pollLiveData();
}

/**
 * Stop monitoring (polling). Called when leaving live tab.
 */
function stopMonitoring() {
    if (_pollInterval) {
        clearInterval(_pollInterval);
        _pollInterval = null;
    }
}

/**
 * Start recording a segment for analysis.
 */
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

/**
 * Stop recording and send data to analysis tabs.
 * Monitoring continues running.
 */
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
                const pelvisMap = {};
                data.pelvis.forEach(p => { pelvisMap[p.t.toFixed(2)] = p.v; });

                const time = [], spineFe = [], pelvisFe = [], relativeFe = [];
                data.spine.forEach(sp => {
                    const key = sp.t.toFixed(2);
                    if (pelvisMap[key] !== undefined) {
                        time.push(sp.t);
                        spineFe.push(sp.v);
                        pelvisFe.push(pelvisMap[key]);
                        relativeFe.push(sp.v - pelvisMap[key]);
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

/**
 * Poll the server for new monitor data
 */
async function pollLiveData() {
    try {
        const response = await fetch(`/api/stream/latest/?since=${_lastTimestamp}`);
        const data = await response.json();

        // Update connection status
        if (data.monitor_active && (data.spine.length > 0 || data.pelvis.length > 0)) {
            setLiveStatus('streaming');
        } else if (data.monitor_active) {
            setLiveStatus('connected');
        } else {
            setLiveStatus('idle');
        }

        // Update monitor data count
        document.getElementById('liveDataCount').textContent =
            `S:${data.monitor_total.spine} / P:${data.monitor_total.pelvis}`;

        // Update recording info
        if (data.recording) {
            const mins = Math.floor(data.record_elapsed_sec / 60);
            const secs = Math.floor(data.record_elapsed_sec % 60);
            document.getElementById('liveElapsed').textContent =
                `${mins}:${secs.toString().padStart(2, '0')}`;
            document.getElementById('liveRecordCount').textContent =
                `${data.record_total.spine + data.record_total.pelvis}`;
        }

        // Extend charts with new data
        if (data.spine.length > 0) {
            const newT = data.spine.map(p => p.t);
            const newV = data.spine.map(p => p.v);
            Plotly.extendTraces('liveSpineChart', { x: [newT], y: [newV] }, [0]);
            _lastTimestamp = Math.max(_lastTimestamp, newT[newT.length - 1]);
        }

        if (data.pelvis.length > 0) {
            const newT = data.pelvis.map(p => p.t);
            const newV = data.pelvis.map(p => p.v);
            Plotly.extendTraces('livePelvisChart', { x: [newT], y: [newV] }, [0]);
            _lastTimestamp = Math.max(_lastTimestamp, newT[newT.length - 1]);
        }

        if (data.ll.length > 0) {
            const newT = data.ll.map(p => p.t);
            const newV = data.ll.map(p => p.v);
            Plotly.extendTraces('liveLLChart', { x: [newT], y: [newV] }, [0]);
        }

        // Rolling window
        if (_lastTimestamp > ROLLING_WINDOW) {
            const xMin = _lastTimestamp - ROLLING_WINDOW;
            const xMax = _lastTimestamp + 1;
            const rangeUpdate = { 'xaxis.range': [xMin, xMax] };
            Plotly.relayout('liveSpineChart', rangeUpdate);
            Plotly.relayout('livePelvisChart', rangeUpdate);
            Plotly.relayout('liveLLChart', rangeUpdate);
            Plotly.restyle('liveLLChart', { x: [[xMin, xMax]], y: [[180, 180]] }, [1]);
        }

    } catch (err) {
        console.error('Polling error:', err);
    }
}

/**
 * Update the live connection status indicator
 */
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

/**
 * Update recording indicator
 */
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
