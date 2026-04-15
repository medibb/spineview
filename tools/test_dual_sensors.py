#!/usr/bin/env python3
"""
Dual Sensor Connection Test
============================
Connects to both Movella DOT sensors simultaneously and verifies
quaternion data reception from both.

Usage:
    python test_dual_sensors.py --spine D4:22:CD:00:A5:48 --pelvis D4:22:CD:00:A6:06
"""

import asyncio
import argparse
import struct
import sys
import time
import math

MEASUREMENT_CHAR_UUID = "15172004-4947-11e9-8646-d663bd873d93"
CONTROL_CHAR_UUID = "15172001-4947-11e9-8646-d663bd873d93"
MEASUREMENT_MODE = bytes([0x01, 0x01, 0x05])  # Custom Mode 1 = Quaternion
MEASUREMENT_STOP = bytes([0x01, 0x00])


class SensorStats:
    def __init__(self, name):
        self.name = name
        self.count = 0
        self.start_time = None
        self.last_quat = None

    def on_data(self, sender, data):
        if len(data) < 20:
            return
        ts, qw, qx, qy, qz = struct.unpack('<Iffff', data[:20])
        mag = math.sqrt(qw**2 + qx**2 + qy**2 + qz**2)
        self.count += 1
        self.last_quat = (qw, qx, qy, qz, mag)
        if self.start_time is None:
            self.start_time = time.time()


async def test_dual(spine_mac, pelvis_mac, duration=10):
    from bleak import BleakClient, BleakScanner

    print("=== Dual Sensor Connection Test ===\n")

    # Scan for both devices
    print("Scanning for sensors...")
    spine_dev = await BleakScanner.find_device_by_address(spine_mac, timeout=10)
    pelvis_dev = await BleakScanner.find_device_by_address(pelvis_mac, timeout=10)

    if not spine_dev:
        print(f"  Spine sensor ({spine_mac}) not found!")
        return
    if not pelvis_dev:
        print(f"  Pelvis sensor ({pelvis_mac}) not found!")
        return

    print(f"  Found spine:  {spine_dev.name}")
    print(f"  Found pelvis: {pelvis_dev.name}")

    spine_stats = SensorStats("spine")
    pelvis_stats = SensorStats("pelvis")

    # Connect both
    spine_client = BleakClient(spine_dev, timeout=15, winrt={"use_cached_services": False})
    pelvis_client = BleakClient(pelvis_dev, timeout=15, winrt={"use_cached_services": False})

    print("\nConnecting...")
    await spine_client.connect()
    print("  [spine]  Connected!")
    await pelvis_client.connect()
    print("  [pelvis] Connected!")

    try:
        # Subscribe FIRST, then start measurement
        await spine_client.start_notify(MEASUREMENT_CHAR_UUID, spine_stats.on_data)
        await pelvis_client.start_notify(MEASUREMENT_CHAR_UUID, pelvis_stats.on_data)

        await spine_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_MODE)
        await pelvis_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_MODE)
        print("  Measurement started (Mode 0x05)!")

        print(f"\nCollecting data for {duration} seconds...\n")
        print(f"{'Time':>6s}  {'Spine Hz':>9s}  {'Spine Quat':>45s}  {'Pelvis Hz':>9s}  {'Pelvis Quat':>45s}")
        print("-" * 130)

        t0 = time.time()
        for i in range(duration):
            await asyncio.sleep(1.0)
            elapsed = time.time() - t0

            s_hz = spine_stats.count / elapsed if elapsed > 0 else 0
            p_hz = pelvis_stats.count / elapsed if elapsed > 0 else 0

            s_q = ""
            if spine_stats.last_quat:
                qw, qx, qy, qz, mag = spine_stats.last_quat
                s_q = f"w={qw:+.3f} x={qx:+.3f} y={qy:+.3f} z={qz:+.3f} |q|={mag:.3f}"

            p_q = ""
            if pelvis_stats.last_quat:
                qw, qx, qy, qz, mag = pelvis_stats.last_quat
                p_q = f"w={qw:+.3f} x={qx:+.3f} y={qy:+.3f} z={qz:+.3f} |q|={mag:.3f}"

            print(f"{elapsed:5.1f}s  {s_hz:7.1f}Hz  {s_q:>45s}  {p_hz:7.1f}Hz  {p_q:>45s}")

        # Stop measurement
        await spine_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_STOP)
        await pelvis_client.write_gatt_char(CONTROL_CHAR_UUID, MEASUREMENT_STOP)

        # Final summary
        elapsed = time.time() - t0
        print(f"\n{'='*60}")
        print(f"  TEST RESULTS")
        print(f"{'='*60}")
        print(f"  Duration: {elapsed:.1f}s")
        print(f"  Spine:  {spine_stats.count} samples ({spine_stats.count/elapsed:.1f} Hz)")
        print(f"  Pelvis: {pelvis_stats.count} samples ({pelvis_stats.count/elapsed:.1f} Hz)")

        valid = True
        if spine_stats.count == 0:
            print(f"  [FAIL] No data from spine sensor!")
            valid = False
        if pelvis_stats.count == 0:
            print(f"  [FAIL] No data from pelvis sensor!")
            valid = False

        if spine_stats.last_quat and not (0.9 < spine_stats.last_quat[4] < 1.1):
            print(f"  [WARN] Spine quaternion |q| = {spine_stats.last_quat[4]:.3f} (expected ~1.0)")
            valid = False
        if pelvis_stats.last_quat and not (0.9 < pelvis_stats.last_quat[4] < 1.1):
            print(f"  [WARN] Pelvis quaternion |q| = {pelvis_stats.last_quat[4]:.3f} (expected ~1.0)")
            valid = False

        if valid:
            print(f"\n  [PASS] Both sensors streaming valid quaternion data!")
            print(f"\n  Ready for live streaming. Run:")
            print(f"    python dot_collector.py --server http://localhost:8000 \\")
            print(f"        --spine-mac {spine_mac} \\")
            print(f"        --pelvis-mac {pelvis_mac}")

    finally:
        await spine_client.disconnect()
        await pelvis_client.disconnect()
        print("\nDisconnected.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--spine', required=True, help='Spine sensor MAC')
    parser.add_argument('--pelvis', required=True, help='Pelvis sensor MAC')
    parser.add_argument('--duration', type=int, default=10, help='Test duration (default: 10s)')
    args = parser.parse_args()

    asyncio.run(test_dual(args.spine, args.pelvis, args.duration))


if __name__ == '__main__':
    main()
