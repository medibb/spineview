#!/usr/bin/env python3
"""
Movella DOT Connection Test v3
==============================
Subscribe to ALL notify chars first, then start one mode at a time.
"""

import asyncio
import argparse
import struct
import sys
import time

CONTROL_CHAR = "15172001-4947-11e9-8646-d663bd873d93"

NOTIFY_CHARS = {
    "15172002": "OrientNotify",
    "15172003": "MediumPayload",
    "15172004": "ShortPayload",
}

MODES = [
    (0x01, "CompleteEuler"),
    (0x04, "RateQuant"),
    (0x05, "Custom1"),
    (0x06, "Custom2"),
    (0x07, "Custom3"),
]

STOP = bytes([0x01, 0x00])


async def test_one_mode(mac, mode_id, mode_name):
    """Connect, subscribe all notifies, start one mode, report results."""
    from bleak import BleakClient, BleakScanner

    device = await BleakScanner.find_device_by_address(mac, timeout=8)
    if not device:
        print(f"  Device not found!")
        return {}

    received = {k: [] for k in NOTIFY_CHARS}

    def make_cb(key):
        def cb(sender, data):
            received[key].append(data)
        return cb

    try:
        client = BleakClient(device, timeout=15, winrt={"use_cached_services": False})
        await client.connect()

        # Subscribe to ALL notify chars FIRST
        for uuid_prefix in NOTIFY_CHARS:
            full_uuid = f"{uuid_prefix}-4947-11e9-8646-d663bd873d93"
            try:
                await client.start_notify(full_uuid, make_cb(uuid_prefix))
            except Exception as e:
                print(f"    Subscribe {uuid_prefix} failed: {e}")

        # Now start measurement mode
        mode_bytes = bytes([0x01, 0x01, mode_id])
        await client.write_gatt_char(CONTROL_CHAR, mode_bytes)
        print(f"  Mode 0x{mode_id:02X} ({mode_name}) started, collecting 3s...")

        await asyncio.sleep(3)

        # Stop measurement
        try:
            await client.write_gatt_char(CONTROL_CHAR, STOP)
        except Exception:
            pass

        await asyncio.sleep(0.2)

        # Unsubscribe
        for uuid_prefix in NOTIFY_CHARS:
            full_uuid = f"{uuid_prefix}-4947-11e9-8646-d663bd873d93"
            try:
                await client.stop_notify(full_uuid)
            except Exception:
                pass

        await client.disconnect()

    except Exception as e:
        print(f"  Connection error: {e}")
        return {}

    # Report
    results = {}
    for uuid_prefix, name in NOTIFY_CHARS.items():
        data = received[uuid_prefix]
        if data:
            results[uuid_prefix] = len(data)
            pkt = data[0]
            print(f"    [{name}] {len(data)} samples ({len(data)/3:.0f} Hz), pkt_size={len(pkt)}B")
            print(f"      hex: {pkt[:24].hex()}{'...' if len(pkt) > 24 else ''}")

            # Try quaternion parse
            if len(pkt) >= 20:
                ts, qw, qx, qy, qz = struct.unpack('<Iffff', pkt[:20])
                mag = (qw**2 + qx**2 + qy**2 + qz**2) ** 0.5
                print(f"      quat: ts={ts} w={qw:.4f} x={qx:.4f} y={qy:.4f} z={qz:.4f} |q|={mag:.3f}", end="")
                if 0.9 < mag < 1.1:
                    print("  VALID!")
                else:
                    print("  (not quaternion)")

            # Try Euler parse (ts + 3 floats)
            if len(pkt) >= 16:
                ts_e, v1, v2, v3 = struct.unpack('<Ifff', pkt[:16])
                if all(-180 < v < 360 for v in [v1, v2, v3]):
                    print(f"      euler: ts={ts_e} r={v1:.2f} p={v2:.2f} y={v3:.2f}")

    return results


async def main_test(mac):
    from bleak import BleakClient, BleakScanner

    print(f"Target: {mac}\n")

    all_results = {}

    for mode_id, mode_name in MODES:
        print(f"\n--- Mode 0x{mode_id:02X}: {mode_name} ---")
        r = await test_one_mode(mac, mode_id, mode_name)
        if r:
            all_results[(mode_id, mode_name)] = r
        else:
            print("    (no data)")

        # Wait between connections
        await asyncio.sleep(2)

    # Final summary
    print(f"\n{'='*60}")
    print(f"  FINAL SUMMARY")
    print(f"{'='*60}")
    if all_results:
        best_mode = None
        best_count = 0
        best_char = None

        for (mode_id, mode_name), chars in all_results.items():
            for char_prefix, count in chars.items():
                char_name = NOTIFY_CHARS[char_prefix]
                hz = count / 3
                print(f"  Mode 0x{mode_id:02X} + {char_name}: {count} samples ({hz:.0f} Hz)")
                if count > best_count:
                    best_count = count
                    best_mode = (mode_id, mode_name)
                    best_char = char_prefix

        if best_mode:
            print(f"\n  BEST: Mode 0x{best_mode[0]:02X} ({best_mode[1]}) on char {best_char}")
            print(f"  Update dot_collector.py with:")
            print(f"    MEASUREMENT_MODE_QUATERNION = bytes([0x01, 0x01, 0x{best_mode[0]:02X}])")
            print(f'    MEASUREMENT_CHAR_UUID = "{best_char}-4947-11e9-8646-d663bd873d93"')
    else:
        print("  No working mode found!")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--mac', required=True)
    args = parser.parse_args()
    asyncio.run(main_test(args.mac))


if __name__ == '__main__':
    main()
