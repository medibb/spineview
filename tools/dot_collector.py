#!/usr/bin/env python3
"""
Movella DOT BLE Collector
=========================
Connects to two Movella DOT sensors (spine + pelvis) via BLE,
collects quaternion data, and pushes batches to the Django server
via HTTP POST every 1 second.

Requirements (install separately from Django):
    pip install bleak requests

Usage:
    python dot_collector.py --server http://192.168.1.100:8000 \
                            --spine-mac AA:BB:CC:DD:EE:F1 \
                            --pelvis-mac AA:BB:CC:DD:EE:F2

For testing without sensors (sends dummy sine wave data):
    python dot_collector.py --server http://192.168.1.100:8000 --dummy
"""

import argparse
import asyncio
import json
import math
import signal
import struct
import sys
import time
from collections import deque

import requests

# ─── Movella DOT BLE UUIDs ───────────────────────────────────────
# Short payload notification characteristic
MEASUREMENT_CHAR_UUID = "15172004-4947-11e9-8646-d663bd873d93"
# Medium payload notification characteristic (used for extended modes)
MEDIUM_PAYLOAD_CHAR_UUID = "15172003-4947-11e9-8646-d663bd873d93"
# Control characteristic to start/stop measurement
CONTROL_CHAR_UUID = "15172001-4947-11e9-8646-d663bd873d93"

# ─── Measurement Modes ───────────────────────────────────────────
# Control bytes: [0x01=start, 0x01=reserved, payload_mode]
# Tested with actual Movella DOT sensors (FW 3.x):
#   0x05 = Custom Mode 1  → Quaternion (w,x,y,z) on Short Payload, ~33Hz, |q|=1.0 ✓
#   0x04 = Rate quantities → Non-quaternion data on Short Payload, ~47Hz
#   0x01 = Complete Euler  → Euler data on Medium Payload, ~19Hz
#   0x06 = Custom Mode 2   → Non-quaternion data on Short Payload, ~49Hz
#   0x07 = Custom Mode 3   → Non-quaternion data on Medium Payload, ~18Hz
MEASUREMENT_MODE_QUATERNION = bytes([0x01, 0x01, 0x05])  # Custom Mode 1 = Quaternion
MEASUREMENT_STOP = bytes([0x01, 0x00])

# Fallback modes (in case Custom Mode 1 is reconfigured)
FALLBACK_MODES = [
    bytes([0x01, 0x01, 0x06]),  # Custom Mode 2
    bytes([0x01, 0x01, 0x04]),  # Rate quantities
    bytes([0x01, 0x01, 0x07]),  # Custom Mode 3
]


class SensorBuffer:
    """Buffer for collected samples with hardware timestamp support."""

    def __init__(self, sensor_name):
        self.sensor_name = sensor_name
        self.samples = deque(maxlen=200)  # ~2s at 100Hz
        self._hw_time_offset = None  # offset to convert HW timestamp to relative time
        self._fallback_start = None  # fallback using time.time()

    def add_sample(self, qw, qx, qy, qz, hw_timestamp=None):
        """
        Add a sample with optional hardware timestamp.

        Args:
            qw, qx, qy, qz: Quaternion components
            hw_timestamp: Sensor hardware timestamp (uint32, wrapping counter).
                          If None, falls back to time.time().
        """
        if hw_timestamp is not None:
            # Use hardware timestamp for consistent timing
            # Movella DOT hw_timestamp is a uint32 counter at ~1kHz (ms)
            if self._hw_time_offset is None:
                self._hw_time_offset = hw_timestamp
            t = (hw_timestamp - self._hw_time_offset) / 1000.0  # ms → sec
        else:
            # Fallback: wall clock time
            if self._fallback_start is None:
                self._fallback_start = time.time()
            t = time.time() - self._fallback_start

        self.samples.append({
            't': round(t, 4),
            'qw': round(qw, 6),
            'qx': round(qx, 6),
            'qy': round(qy, 6),
            'qz': round(qz, 6),
        })

    def flush(self):
        """Return all pending samples and clear buffer."""
        batch = list(self.samples)
        self.samples.clear()
        return batch


def push_to_server(server_url, sensor_name, samples):
    """POST a batch of samples to the Django server."""
    if not samples:
        return
    url = f"{server_url.rstrip('/')}/api/stream/push/"
    payload = {
        'sensor': sensor_name,
        'samples': samples,
    }
    try:
        resp = requests.post(url, json=payload, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            mon = data.get('buffer_size', {}).get('monitor', {})
            rec = data.get('buffer_size', {}).get('record', {})
            rec_flag = " [REC]" if data.get('recording') else ""
            print(f"  [{sensor_name}] pushed {len(samples)} samples "
                  f"(monitor: S={mon.get('spine', '?')}, P={mon.get('pelvis', '?')}"
                  f" | record: S={rec.get('spine', 0)}, P={rec.get('pelvis', 0)}){rec_flag}")
        else:
            print(f"  [{sensor_name}] push error: HTTP {resp.status_code}")
    except requests.RequestException as e:
        print(f"  [{sensor_name}] push failed: {e}")


def stop_session(server_url):
    """Send stop signal to the server."""
    url = f"{server_url.rstrip('/')}/api/stream/stop/"
    try:
        resp = requests.post(url, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            total = data.get('total', {})
            print(f"\nSession stopped. Total: S={total.get('spine', 0)}, "
                  f"P={total.get('pelvis', 0)}, elapsed={data.get('elapsed_sec', 0)}s")
    except requests.RequestException as e:
        print(f"\nStop request failed: {e}")


async def try_start_measurement(client, sensor_name):
    """
    Try to start measurement with the primary mode, then fallbacks.
    Returns True if a mode was accepted.
    """
    modes_to_try = [MEASUREMENT_MODE_QUATERNION] + FALLBACK_MODES

    for i, mode in enumerate(modes_to_try):
        try:
            await client.write_gatt_char(CONTROL_CHAR_UUID, mode)
            mode_id = mode[-1]
            if i == 0:
                print(f"  [{sensor_name}] Measurement mode 0x{mode_id:02X} started")
            else:
                print(f"  [{sensor_name}] Fallback mode 0x{mode_id:02X} started")
            return True
        except Exception as e:
            mode_id = mode[-1]
            print(f"  [{sensor_name}] Mode 0x{mode_id:02X} failed: {e}")
            continue

    print(f"  [{sensor_name}] ERROR: All measurement modes failed!")
    return False


async def _find_device(mac, name_hint="sensor"):
    """Find a BLE device by MAC address using scanner (required for Windows)."""
    from bleak import BleakScanner
    print(f"  Scanning for {name_hint} ({mac})...")
    device = await BleakScanner.find_device_by_address(mac, timeout=10)
    if device is None:
        print(f"  ERROR: {name_hint} ({mac}) not found! Is it powered on?")
    else:
        print(f"  Found: {device.name or mac}")
    return device


async def run_ble_collector(server_url, spine_mac, pelvis_mac):
    """Connect to sensors via BLE and stream data."""
    try:
        from bleak import BleakClient, BleakError
    except ImportError:
        print("Error: 'bleak' package required. Install with: pip install bleak")
        sys.exit(1)

    spine_buf = SensorBuffer('spine')
    pelvis_buf = SensorBuffer('pelvis')
    _stopped = False

    def make_handler(buf):
        def handler(sender, data):
            # Movella DOT Custom Mode 1 quaternion payload (20 bytes):
            # Bytes 0-3:   timestamp (uint32, ms counter)
            # Bytes 4-7:   qw (float32, little-endian)
            # Bytes 8-11:  qx (float32)
            # Bytes 12-15: qy (float32)
            # Bytes 16-19: qz (float32)
            if len(data) >= 20:
                ts, qw, qx, qy, qz = struct.unpack('<Iffff', data[:20])
                buf.add_sample(qw, qx, qy, qz, hw_timestamp=ts)
            else:
                print(f"  [{buf.sensor_name}] Warning: short notification ({len(data)} bytes)")
        return handler

    def make_disconnect_handler(name):
        def on_disconnect(client):
            print(f"\n  [{name}] BLE DISCONNECTED!")
        return on_disconnect

    print(f"Connecting to spine sensor:  {spine_mac}")
    print(f"Connecting to pelvis sensor: {pelvis_mac}")

    # Step 1: Find devices via scanner (required for reliable Windows BLE)
    spine_device = await _find_device(spine_mac, "spine")
    pelvis_device = await _find_device(pelvis_mac, "pelvis")

    if spine_device is None or pelvis_device is None:
        print("ERROR: Could not find one or both sensors. Make sure they are powered on.")
        return

    async def _connect_with_retry(device, name, max_retries=3):
        """Connect to a BLE device with retry logic."""
        for attempt in range(1, max_retries + 1):
            try:
                client = BleakClient(
                    device, timeout=30,
                    disconnected_callback=make_disconnect_handler(name),
                    winrt={"use_cached_services": False},
                )
                print(f"  [{name}] Connecting (attempt {attempt}/{max_retries})...")
                await client.connect()
                print(f"  [{name}] Connected!")
                return client
            except Exception as e:
                print(f"  [{name}] Attempt {attempt} failed: {type(e).__name__}: {e}")
                if attempt < max_retries:
                    print(f"  [{name}] Retrying in 3s...")
                    await asyncio.sleep(3)
                else:
                    raise
        return None

    try:
        # Step 2: Connect using BLEDevice objects with retry
        spine_client = await _connect_with_retry(spine_device, 'spine')
        pelvis_client = await _connect_with_retry(pelvis_device, 'pelvis')

        try:
            # Step 3: Subscribe to notifications BEFORE starting measurement
            await spine_client.start_notify(MEASUREMENT_CHAR_UUID, make_handler(spine_buf))
            await pelvis_client.start_notify(MEASUREMENT_CHAR_UUID, make_handler(pelvis_buf))

            # Step 4: Start measurement mode (with fallback)
            spine_ok = await try_start_measurement(spine_client, 'spine')
            pelvis_ok = await try_start_measurement(pelvis_client, 'pelvis')

            if not spine_ok or not pelvis_ok:
                print("ERROR: Could not start measurement on one or both sensors.")
                return

            # Wait briefly and check if data is arriving
            await asyncio.sleep(2.0)
            spine_count = len(spine_buf.samples)
            pelvis_count = len(pelvis_buf.samples)
            print(f"  Data check: spine={spine_count}, pelvis={pelvis_count} samples")
            if spine_count == 0 and pelvis_count == 0:
                print("WARNING: No data received after 2s. The measurement mode might be incorrect.")
                print("         Run test_connection.py to find the correct mode for your sensors.")

            print("Streaming... Press Ctrl+C to stop.\n")

            while True:
                await asyncio.sleep(1.0)

                # Check connections
                if not spine_client.is_connected:
                    print("[spine] Lost connection! Stopping...")
                    break
                if not pelvis_client.is_connected:
                    print("[pelvis] Lost connection! Stopping...")
                    break

                # Flush and push batches
                spine_samples = spine_buf.flush()
                pelvis_samples = pelvis_buf.flush()

                push_to_server(server_url, 'spine', spine_samples)
                push_to_server(server_url, 'pelvis', pelvis_samples)

        except asyncio.CancelledError:
            pass
        finally:
            # Stop measurement
            try:
                if spine_client.is_connected:
                    await spine_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_STOP)
                if pelvis_client.is_connected:
                    await pelvis_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_STOP)
                print("\nStopped sensor measurement.")
            except Exception as e:
                print(f"\nError stopping measurement: {e}")

            # Disconnect
            try:
                await spine_client.disconnect()
                await pelvis_client.disconnect()
            except Exception:
                pass
            _stopped = True

    except Exception as e:
        import traceback
        print(f"\nBLE connection error: {type(e).__name__}: {e}")
        traceback.print_exc()
        print("Troubleshooting:")
        print("  1. Go to Windows Settings > Bluetooth & devices")
        print("  2. Remove/forget the Movella DOT if it's listed there")
        print("  3. Power cycle the sensors (turn off, wait 5s, turn on)")
        print("  4. Try again")

    if not _stopped:
        stop_session(server_url)


async def run_dummy_collector(server_url, frequency=60):
    """Send dummy sine wave data for testing without real sensors."""
    print(f"Dummy mode: sending simulated data at {frequency}Hz to {server_url}")
    print("Press Ctrl+C to stop.\n")

    t0 = time.time()
    interval = 1.0 / frequency

    try:
        while True:
            batch_spine = []
            batch_pelvis = []

            for _ in range(frequency):  # 1 second worth of samples
                t = time.time() - t0

                # Simulate squat motion: sine wave with different phases
                spine_pitch = 30 * math.sin(2 * math.pi * 0.2 * t) + 5 * math.sin(2 * math.pi * 0.7 * t)
                pelvis_pitch = 20 * math.sin(2 * math.pi * 0.2 * t + 0.3) + 3 * math.sin(2 * math.pi * 0.5 * t)

                # Convert pitch back to quaternion (simplified: only pitch)
                spine_rad = math.radians(spine_pitch) / 2
                pelvis_rad = math.radians(pelvis_pitch) / 2

                batch_spine.append({
                    't': round(t, 4),
                    'qw': round(math.cos(spine_rad), 6),
                    'qx': 0,
                    'qy': round(math.sin(spine_rad), 6),
                    'qz': 0,
                })
                batch_pelvis.append({
                    't': round(t, 4),
                    'qw': round(math.cos(pelvis_rad), 6),
                    'qx': 0,
                    'qy': round(math.sin(pelvis_rad), 6),
                    'qz': 0,
                })

                await asyncio.sleep(interval)

            push_to_server(server_url, 'spine', batch_spine)
            push_to_server(server_url, 'pelvis', batch_pelvis)

    except asyncio.CancelledError:
        pass

    stop_session(server_url)


def main():
    parser = argparse.ArgumentParser(description='Movella DOT BLE Collector')
    parser.add_argument('--server', required=True, help='Django server URL (e.g. http://192.168.1.100:8000)')
    parser.add_argument('--spine-mac', help='Spine sensor MAC address')
    parser.add_argument('--pelvis-mac', help='Pelvis sensor MAC address')
    parser.add_argument('--dummy', action='store_true', help='Send dummy sine wave data (no sensors needed)')
    parser.add_argument('--hz', type=int, default=60, help='Dummy mode sample rate (default: 60)')
    args = parser.parse_args()

    if not args.dummy and (not args.spine_mac or not args.pelvis_mac):
        parser.error("--spine-mac and --pelvis-mac are required (or use --dummy for testing)")

    loop = asyncio.new_event_loop()

    # Handle Ctrl+C gracefully
    def signal_handler(sig, frame):
        print("\nStopping...")
        for task in asyncio.all_tasks(loop):
            task.cancel()

    signal.signal(signal.SIGINT, signal_handler)

    try:
        if args.dummy:
            loop.run_until_complete(run_dummy_collector(args.server, args.hz))
        else:
            loop.run_until_complete(run_ble_collector(args.server, args.spine_mac, args.pelvis_mac))
    except KeyboardInterrupt:
        stop_session(args.server)
    finally:
        loop.close()


if __name__ == '__main__':
    main()
