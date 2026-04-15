/**
 * Web Bluetooth Manager for Movella DOT Sensors (v2 - simplified)
 * ================================================================
 * Two-phase connection: pickDevice() needs user gesture, connectGatt() does not.
 * On Windows, scanning for a 2nd device can drop the 1st GATT connection,
 * so we auto-reconnect using the saved device reference.
 */

// ─── BLE Constants ──────────────────────────────────────────────
const DOT_SERVICES = [
    '15172000-4947-11e9-8646-d663bd873d93',
    '15170000-4947-11e9-8646-d663bd873d93',
];
const DOT_CONTROL  = '15172001-4947-11e9-8646-d663bd873d93';
const DOT_PAYLOAD  = '15172004-4947-11e9-8646-d663bd873d93';
const CMD_START    = new Uint8Array([0x01, 0x01, 0x05]);
const CMD_STOP     = new Uint8Array([0x01, 0x00]);

// ─── Sensor ─────────────────────────────────────────────────────

class DotSensor {
    constructor(role) {
        this.role = role;
        this.device = null;
        this.server = null;
        this.ctrlChar = null;
        this.dataChar = null;
        this.connected = false;
        this.streaming = false;
        this.samples = [];
        this.totalSamples = 0;
        this._handler = this._onData.bind(this);
    }

    /** Phase 1 - must be called on user click (user gesture required) */
    async pickDevice() {
        this.device = await navigator.bluetooth.requestDevice({
            filters: [{ namePrefix: 'Movella' }, { namePrefix: 'Xsens' }, { namePrefix: 'DOT' }],
            optionalServices: DOT_SERVICES,
        });
        // Save device.id for future auto-reconnect (getDevices API)
        const saved = JSON.parse(localStorage.getItem('dotSensorIds') || '{}');
        saved[this.role] = { id: this.device.id, name: this.device.name || 'Sensor' };
        localStorage.setItem('dotSensorIds', JSON.stringify(saved));

        this._attachDisconnectListener();
    }

    /** Attach gattserverdisconnected listener to current device */
    _attachDisconnectListener() {
        if (!this.device) return;
        this.device.addEventListener('gattserverdisconnected', () => {
            console.log(`[${this.role}] GATT disconnected`);
            this.connected = false;
            this.streaming = false;
            bleManager._onDisconnect(this.role);
        });
    }

    /** Phase 2 - connect GATT + get characteristics (no gesture needed, retries once) */
    async connectGatt() {
        if (!this.device) throw new Error('No device selected');
        try {
            this.server = await this.device.gatt.connect();
        } catch (e) {
            console.warn(`[${this.role}] GATT connect failed, retry in 2s...`, e.message);
            await new Promise(r => setTimeout(r, 2000));
            this.server = await this.device.gatt.connect();
        }

        let svc = null;
        for (const uuid of DOT_SERVICES) {
            try { svc = await this.server.getPrimaryService(uuid); break; }
            catch (_) { /* try next */ }
        }
        if (!svc) throw new Error('DOT service not found');

        this.ctrlChar = await svc.getCharacteristic(DOT_CONTROL);
        this.dataChar = await svc.getCharacteristic(DOT_PAYLOAD);
        this.connected = true;
    }

    async startStreaming() {
        if (!this.connected || this.streaming) return;
        await this.dataChar.startNotifications();
        this.dataChar.addEventListener('characteristicvaluechanged', this._handler);
        await this.ctrlChar.writeValue(CMD_START);
        this.streaming = true;
        this.totalSamples = 0;
    }

    async stopStreaming() {
        if (!this.streaming) return;
        try { this.dataChar.removeEventListener('characteristicvaluechanged', this._handler); } catch (_) {}
        try { await this.dataChar.stopNotifications(); } catch (_) {}
        try { await this.ctrlChar.writeValue(CMD_STOP); } catch (_) {}
        this.streaming = false;
    }

    async disconnect(forgetDevice = false) {
        await this.stopStreaming();
        try { if (this.device?.gatt?.connected) this.device.gatt.disconnect(); } catch (_) {}
        if (forgetDevice) {
            try { if (this.device?.forget) await this.device.forget(); } catch (_) {}
        }
        this.connected = false;
        this.device = null;
        this.server = null;
        this.ctrlChar = null;
        this.dataChar = null;
    }

    flush() {
        const out = this.samples;
        this.samples = [];
        return out;
    }

    _onData(event) {
        const dv = event.target.value;
        if (dv.byteLength < 20) return;
        const t = (Date.now() - bleManager._epoch) / 1000.0;
        this.samples.push({
            t: +t.toFixed(4),
            qw: +dv.getFloat32(4, true).toFixed(6),
            qx: +dv.getFloat32(8, true).toFixed(6),
            qy: +dv.getFloat32(12, true).toFixed(6),
            qz: +dv.getFloat32(16, true).toFixed(6),
        });
        this.totalSamples++;
    }
}

// ─── Manager ────────────────────────────────────────────────────

class BLEManager {
    constructor() {
        this.sensors = { spine: new DotSensor('spine'), pelvis: new DotSensor('pelvis') };
        this._pushTimer = null;
        this._epoch = Date.now();   // Fixed epoch for entire page session - never reset
        this._connecting = false;   // lock to prevent concurrent connection attempts
    }

    get supported() { return !!navigator.bluetooth; }

    /**
     * Main connection flow for a sensor.
     * Windows BLE quirk: scanning for device 2 can drop device 1's GATT.
     * Strategy: pick device (user gesture) → pause other → connect → start both.
     */
    async connectSensor(role) {
        if (this._connecting) return;  // prevent double-click
        this._connecting = true;

        const sensor = this.sensors[role];
        const otherRole = role === 'spine' ? 'pelvis' : 'spine';
        const other = this.sensors[otherRole];
        const otherWasStreaming = other.streaming;
        const otherHadDevice = !!other.device;

        try {
            this._ui(role, 'connecting');

            // 1. Pick device - MUST be first await (user gesture)
            await sensor.pickDevice();

            // 2. Other sensor may have lost GATT during scan - that's OK.
            //    Stop its streaming cleanly if still connected.
            if (otherWasStreaming && other.connected) {
                await other.stopStreaming();
            }
            if (otherHadDevice && other.connected) {
                this._ui(otherRole, 'reconnecting');
            }

            // 3. Connect new sensor
            await sensor.connectGatt();
            await sensor.startStreaming();
            this._ui(role, 'streaming');
            this._ensurePushLoop();

            // 4. Auto-reconnect other sensor if it got dropped by scan
            if (otherHadDevice && !other.connected && other.device) {
                this._ui(otherRole, 'reconnecting');
                try {
                    await this._delay(1500);  // Windows BLE needs settling time
                    await other.connectGatt();
                    await other.startStreaming();
                    this._ui(otherRole, 'streaming');
                } catch (e) {
                    console.error(`[${otherRole}] auto-reconnect failed:`, e);
                    this._ui(otherRole, 'error', '자동 재연결 실패 - 다시 연결하세요');
                }
            } else if (otherWasStreaming && other.connected && !other.streaming) {
                // Other sensor still connected but we stopped its streaming - restart
                await other.startStreaming();
                this._ui(otherRole, 'streaming');
            }

        } catch (e) {
            console.error(`[${role}] connect error:`, e);

            // Restore other sensor if we interrupted it
            if (otherWasStreaming && other.connected && !other.streaming) {
                try { await other.startStreaming(); this._ui(otherRole, 'streaming'); }
                catch (_) {}
            }

            if (e.name === 'NotFoundError') {
                this._ui(role, 'idle');  // user cancelled picker
            } else if (e.name === 'SecurityError') {
                this._ui(role, 'error', 'HTTPS 필요 (edge://flags 설정 확인)');
            } else if (e.name === 'NetworkError' || e.message?.includes('connect')) {
                this._ui(role, 'error', 'GATT 연결 실패 - BT 리셋 후 재시도');
            } else {
                this._ui(role, 'error', e.message);
            }
        } finally {
            this._connecting = false;
        }
    }

    async disconnectSensor(role) {
        await this.sensors[role].disconnect();
        this._ui(role, 'idle');
        if (!this.sensors.spine.connected && !this.sensors.pelvis.connected) {
            this._stopPushLoop();
        }
    }

    async resetBluetooth() {
        const btn = document.getElementById('bleResetBtn');
        if (btn) { btn.disabled = true; btn.textContent = '리셋 중...'; }

        await this.sensors.spine.disconnect(true);  // forget device
        await this.sensors.pelvis.disconnect(true);  // forget device
        this.clearSavedSensors();
        this.sensors = { spine: new DotSensor('spine'), pelvis: new DotSensor('pelvis') };
        this._epoch = null;
        this._stopPushLoop();
        this._ui('spine', 'idle');
        this._ui('pelvis', 'idle');
        this._updateSavedSensorDisplay();

        await this._delay(2000);
        if (btn) { btn.disabled = false; btn.textContent = '센서 초기화'; }
    }

    // ─── Auto-Reconnect (getDevices API) ─────────────────────────

    /**
     * Try to reconnect to previously paired sensors without user gesture.
     * Requires Edge flags:
     *   edge://flags/#enable-experimental-web-platform-features → Enabled
     *   edge://flags/#enable-web-bluetooth-new-permissions-backend → Enabled
     */
    async tryAutoReconnect() {
        if (!navigator.bluetooth?.getDevices) {
            console.log('[AUTO] getDevices API not available');
            return false;
        }
        const saved = JSON.parse(localStorage.getItem('dotSensorIds') || '{}');
        if (!saved.spine && !saved.pelvis) return false;

        console.log('[AUTO] Attempting auto-reconnect...', saved);
        const devices = await navigator.bluetooth.getDevices();
        let reconnected = 0;

        for (const device of devices) {
            let role = null;
            if (saved.spine && device.id === saved.spine.id) role = 'spine';
            else if (saved.pelvis && device.id === saved.pelvis.id) role = 'pelvis';
            if (!role) continue;

            this._ui(role, 'reconnecting');
            try {
                const sensor = this.sensors[role];
                sensor.device = device;
                sensor._attachDisconnectListener();

                await this._waitForAd(device, 10000);
                await sensor.connectGatt();
                await sensor.startStreaming();
                this._ui(role, 'streaming');
                this._ensurePushLoop();
                reconnected++;
                console.log(`[AUTO] ${role} reconnected successfully`);
            } catch (e) {
                console.warn(`[AUTO] ${role} auto-reconnect failed:`, e.message);
                this._ui(role, 'idle');
            }
        }
        return reconnected > 0;
    }

    /** Wait for BLE advertisement from a known device (needed before GATT connect) */
    _waitForAd(device, timeoutMs) {
        return new Promise((resolve, reject) => {
            const abort = new AbortController();
            const timer = setTimeout(() => {
                abort.abort();
                reject(new Error('센서 광고 신호 대기 시간 초과 - 센서 전원을 확인하세요'));
            }, timeoutMs);
            device.addEventListener('advertisementreceived', () => {
                clearTimeout(timer);
                abort.abort();
                resolve();
            }, { once: true });
            device.watchAdvertisements({ signal: abort.signal }).catch(e => {
                clearTimeout(timer);
                if (e.name !== 'AbortError') reject(e);
            });
        });
    }

    /** Clear saved sensor IDs from localStorage */
    clearSavedSensors() {
        localStorage.removeItem('dotSensorIds');
        console.log('[AUTO] Saved sensor IDs cleared');
    }

    /** Check if there are saved sensors for auto-reconnect */
    get hasSavedSensors() {
        const saved = JSON.parse(localStorage.getItem('dotSensorIds') || '{}');
        return !!(saved.spine || saved.pelvis);
    }

    /** Get saved sensor info for display */
    getSavedSensorInfo() {
        return JSON.parse(localStorage.getItem('dotSensorIds') || '{}');
    }

    // ─── Push Loop ──────────────────────────────────────────────

    _ensurePushLoop() {
        if (this._pushTimer) return;
        this._pushTimer = setInterval(() => this._pushData(), 250);
    }

    _stopPushLoop() {
        clearInterval(this._pushTimer);
        this._pushTimer = null;
        // Note: _epoch is NOT reset - timestamps must be monotonically increasing
        // across reconnections, otherwise the poll's _lastTimestamp filter breaks.
    }

    async _pushData() {
        for (const role of ['spine', 'pelvis']) {
            const s = this.sensors[role];
            if (!s.streaming) continue;
            const batch = s.flush();
            if (!batch.length) continue;
            try {
                const r = await fetch('/api/stream/push/', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ sensor: role, samples: batch }),
                });
                if (r.ok) {
                    this._updateInfo(role, s.totalSamples, batch.length);
                } else {
                    console.warn(`[PUSH] ${role} HTTP ${r.status}`);
                }
            } catch (e) {
                console.error(`[PUSH] ${role} failed:`, e);
            }
        }
    }

    // ─── Events ─────────────────────────────────────────────────

    _onDisconnect(role) {
        // If we're in the middle of connecting the other sensor, don't mess with UI -
        // connectSensor() will handle the auto-reconnect.
        if (this._connecting) {
            this._ui(role, 'reconnecting');
            return;
        }
        this._ui(role, 'disconnected');
        if (!this.sensors.spine.connected && !this.sensors.pelvis.connected) {
            this._stopPushLoop();
        }
    }

    // ─── UI ─────────────────────────────────────────────────────

    _ui(role, status, msg) {
        const cap = role[0].toUpperCase() + role.slice(1);
        const el = {
            status: document.getElementById(`ble${cap}Status`),
            connect: document.getElementById(`ble${cap}ConnectBtn`),
            disconnect: document.getElementById(`ble${cap}DisconnectBtn`),
            info: document.getElementById(`ble${cap}Info`),
            card: document.getElementById(`ble${cap}Card`),
        };
        if (!el.status) return;

        const states = {
            connecting:    { text: '연결 중...',    cls: 'bg-yellow-100 text-yellow-700', showConnect: false },
            reconnecting:  { text: '재연결 중...', cls: 'bg-yellow-100 text-yellow-600', showConnect: false },
            streaming:     { text: '수신 중',      cls: 'bg-green-100 text-green-700',   showConnect: false, active: true },
            disconnected:  { text: '연결 끊김',    cls: 'bg-red-100 text-red-600',       showConnect: true, info: msg || '연결이 끊겼습니다' },
            error:         { text: '오류',          cls: 'bg-red-100 text-red-700',       showConnect: true, info: msg },
            idle:          { text: '미연결',        cls: 'bg-gray-100 text-gray-500',     showConnect: true },
        };

        const st = states[status] || states.idle;

        el.status.textContent = st.text;
        el.status.className = `text-xs px-2 py-0.5 rounded ${st.cls}`;

        if (st.showConnect) {
            el.connect.classList.remove('hidden');
            el.connect.disabled = false;
            el.connect.classList.remove('opacity-50');
            el.disconnect.classList.add('hidden');
            el.card.classList.remove('border-green-400');
            el.card.classList.add('border-gray-200');
        } else {
            el.connect.classList.add('hidden');
            el.connect.disabled = true;
            el.connect.classList.add('opacity-50');
        }

        if (st.active) {
            el.disconnect.classList.remove('hidden');
            el.card.classList.remove('border-gray-200');
            el.card.classList.add('border-green-400');
            el.info.textContent = this.sensors[role].device?.name || 'Sensor';
            el.info.className = 'text-xs text-gray-400 truncate max-w-[200px]';
            const hint = document.getElementById('bleResetHint');
            if (hint) hint.classList.add('hidden');
        } else if (st.info) {
            el.info.textContent = st.info;
            el.info.className = 'text-xs text-red-400 truncate max-w-[200px]';
        } else {
            el.info.textContent = '';
        }

        // Auto-clear error/disconnected states
        if (status === 'disconnected' || status === 'error') {
            const timeout = status === 'error' ? 8000 : 3000;
            setTimeout(() => {
                if (el.status.textContent === st.text) this._ui(role, 'idle');
            }, timeout);
        }
    }

    _updateInfo(role, total, batch) {
        const cap = role[0].toUpperCase() + role.slice(1);
        const el = document.getElementById(`ble${cap}Info`);
        if (el) {
            const name = this.sensors[role].device?.name || '';
            el.textContent = `${name} | ${total} samples (${batch}/s)`;
        }
    }

    /** Update the saved sensor info display below BLE panel */
    _updateSavedSensorDisplay() {
        const el = document.getElementById('bleSavedInfo');
        if (!el) return;
        const saved = this.getSavedSensorInfo();
        if (saved.spine || saved.pelvis) {
            const parts = [];
            if (saved.spine) parts.push(`척추: ${saved.spine.name}`);
            if (saved.pelvis) parts.push(`골반: ${saved.pelvis.name}`);
            el.textContent = `저장된 센서: ${parts.join(' | ')}`;
            el.classList.remove('hidden');
        } else {
            el.classList.add('hidden');
            el.textContent = '';
        }
    }

    _delay(ms) { return new Promise(r => setTimeout(r, ms)); }
}

// ─── Init ───────────────────────────────────────────────────────

const bleManager = new BLEManager();

window.addEventListener('beforeunload', () => {
    bleManager.sensors.spine.disconnect();
    bleManager.sensors.pelvis.disconnect();
});

document.addEventListener('DOMContentLoaded', async () => {
    const apiStatus = document.getElementById('bleApiStatus');
    if (!apiStatus) return;

    if (!navigator.bluetooth) {
        apiStatus.textContent = 'Web Bluetooth 미지원';
        apiStatus.className = 'text-xs text-red-400';
        document.getElementById('bleFallbackMsg')?.classList.remove('hidden');
        ['Spine', 'Pelvis'].forEach(c => {
            const btn = document.getElementById(`ble${c}ConnectBtn`);
            if (btn) { btn.disabled = true; btn.classList.add('opacity-50', 'cursor-not-allowed'); }
        });
        return;
    }

    apiStatus.textContent = 'Web Bluetooth 사용 가능';
    apiStatus.className = 'text-xs text-green-500';

    // Show saved sensor info
    bleManager._updateSavedSensorDisplay();

    // Auto-reconnect if saved sensors exist
    if (bleManager.hasSavedSensors && navigator.bluetooth.getDevices) {
        apiStatus.textContent = '자동 재연결 시도 중...';
        apiStatus.className = 'text-xs text-yellow-600';
        try {
            const success = await bleManager.tryAutoReconnect();
            if (success) {
                apiStatus.textContent = '자동 재연결 성공';
                apiStatus.className = 'text-xs text-green-500';
            } else {
                apiStatus.textContent = '자동 재연결 실패 - 수동 연결 필요';
                apiStatus.className = 'text-xs text-orange-500';
            }
        } catch (e) {
            console.warn('[AUTO] Auto-reconnect error:', e);
            apiStatus.textContent = 'Web Bluetooth 사용 가능';
            apiStatus.className = 'text-xs text-green-500';
        }
    }
});
