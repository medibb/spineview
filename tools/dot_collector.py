#!/usr/bin/env python3
"""
Movella DOT BLE Collector
=========================
Connects to two Movella DOT sensors (spine + pelvis) via BLE,
collects quaternion + accelerometer + gyroscope data,
and pushes batches to the Django server via HTTP POST every 1 second.

Usage:
    pip install bleak requests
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

# Movella DOT BLE UUIDs
# Short payload characteristic (quaternion + free acceleration)
MEASUREMENT_CHAR_UUID = "15172004-4947-11e9-8646-d663bd873d93"
# Control characteristic to start/stop measurement
CONTROL_CHAR_UUID = "15172001-4947-11e9-8646-d663bd873d93"

# Measurement mode: Complete (quaternion) = 0x01, Extended (quaternion + free accel) = 0x04
MEASUREMENT_MODE_COMPLETE_QUATERNION = bytes([0x01, 0x01, 0x04])
MEASUREMENT_STOP = bytes([0x01, 0x00])


class SensorBuffer:
    """Thread-safe buffer for collected samples."""
    def __init__(self, sensor_name):
        self.sensor_name = sensor_name
        self.samples = deque(maxlen=200)  # ~2s at 100Hz
        self.start_time = None

    def add_sample(self, qw, qx, qy, qz, ax=0, ay=0, az=0, gx=0, gy=0, gz=0):
        if self.start_time is None:
            self.start_time = time.time()
        t = time.time() - self.start_time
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
            print(f"  [{sensor_name}] pushed {len(samples)} samples "
                  f"(buffer: S={data['buffer_size']['spine']}, P={data['buffer_size']['pelvis']})")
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
            print(f"\nSession stopped. Total: S={data['total']['spine']}, "
                  f"P={data['total']['pelvis']}, elapsed={data['elapsed_sec']}s")
    except requests.RequestException as e:
        print(f"\nStop request failed: {e}")


async def run_ble_collector(server_url, spine_mac, pelvis_mac):
    """Connect to sensors via BLE and stream data."""
    try:
        from bleak import BleakClient
    except ImportError:
        print("Error: 'bleak' package required. Install with: pip install bleak")
        sys.exit(1)

    spine_buf = SensorBuffer('spine')
    pelvis_buf = SensorBuffer('pelvis')

    def make_handler(buf):
        def handler(sender, data):
            # Movella DOT Complete (Quaternion) payload:
            # Bytes 0-3: timestamp (uint32)
            # Bytes 4-7: qw (float32)
            # Bytes 8-11: qx (float32)
            # Bytes 12-15: qy (float32)
            # Bytes 16-19: qz (float32)
            if len(data) >= 20:
                ts, qw, qx, qy, qz = struct.unpack('<Iffff', data[:20])
                buf.add_sample(qw, qx, qy, qz)
        return handler

    print(f"Connecting to spine sensor: {spine_mac}")
    print(f"Connecting to pelvis sensor: {pelvis_mac}")

    async with BleakClient(spine_mac) as spine_client, \
               BleakClient(pelvis_mac) as pelvis_client:

        print("Connected! Starting measurement mode...")

        # Start measurement mode
        await spine_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_MODE_COMPLETE_QUATERNION)
        await pelvis_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_MODE_COMPLETE_QUATERNION)

        # Subscribe to notifications
        await spine_client.start_notify(MEASUREMENT_CHAR_UUID, make_handler(spine_buf))
        await pelvis_client.start_notify(MEASUREMENT_CHAR_UUID, make_handler(pelvis_buf))

        print("Streaming... Press Ctrl+C to stop.\n")

        try:
            while True:
                await asyncio.sleep(1.0)

                # Flush and push batches
                spine_samples = spine_buf.flush()
                pelvis_samples = pelvis_buf.flush()

                push_to_server(server_url, 'spine', spine_samples)
                push_to_server(server_url, 'pelvis', pelvis_samples)

        except asyncio.CancelledError:
            pass
        finally:
            # Stop measurement
            await spine_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_STOP)
            await pelvis_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_STOP)
            print("\nStopped sensor measurement.")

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
