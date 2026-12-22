#!/usr/bin/env python3
"""Dummy LoRaWAN Gateway Forwarder untuk dijalankan di laptop.

Setiap node mengirimkan payload biner 9-byte setiap 60 detik ke broker EMQX,
lalu otomatis berpindah ke tipe sensor berikutnya pada siklus selanjutnya.
"""

import argparse
import json
import os
import random
import struct
import sys
import time

import paho.mqtt.client as mqtt

# ==============================================================================
# KONFIGURASI BROKER EMQX
# ==============================================================================
EMQX_BROKER = os.getenv("EMQX_BROKER", "100.95.51.126")
EMQX_PORT = int(os.getenv("EMQX_PORT", "1883"))
EMQX_USER = os.getenv("EMQX_USER", "")
EMQX_PASS = os.getenv("EMQX_PASS", "")

CLIENT_ID_PUB = f"laptop_dummy_gw_{random.randint(1000, 9999)}"

ENV_SENSOR_MAP = {
    0: "ID_NONE",
    1: "ID_BME688",
    2: "ID_CO_I2C",
    3: "ID_PMS7003T",
    4: "ID_CO2_UART",
    5: "ID_H2S_SEN0568",
}

# Urutan rotasi sensor setiap 60 detik (hapus 0 jika tidak ingin mengirim ID_NONE)
SENSOR_SEQUENCE = [1, 2, 3, 4, 5, 0]

# ==============================================================================
# KONFIGURASI DUMMY NODE & TOPIK EMQX
# ==============================================================================
DUMMY_NODES = [
    {
        "dev_eui": "a15bb5d7ac18c711",
        "device_name": "node1-dummy",
        "topic": "/iiot/node1",
        "sensor_id": 1,  # Sensor awal: ID_BME688
        "f_port": 1,
        "enabled": True,
    },
    {
        "dev_eui": "e02d6ee6c5f39cfd",
        "device_name": "node2-dummy",
        "topic": "/iiot/node2",
        "sensor_id": 4,  # Sensor awal: ID_CO2_UART
        "f_port": 1,
        "enabled": True,
    },
    {
        "dev_eui": "b5770a367b5cba7d",
        "device_name": "node3-dummy",
        "topic": "/iiot/node3",
        "sensor_id": 3,  # Sensor awal: ID_PMS7003T
        "f_port": 1,
        "enabled": True,
    },
]


def make_client(client_id: str):
    try:
        return mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=client_id
        )
    except AttributeError:
        return mqtt.Client(client_id=client_id)


# ==============================================================================
# GENERATOR & PARSER PAYLOAD 9-BYTE
# ==============================================================================
def build_dummy_9byte_payload(sensor_id: int) -> bytes:
    """Membentuk 9-byte raw payload sesuai spesifikasi firmware node."""
    if sensor_id == 1:  # ID_BME688: temp*10 (int16), hum*10 (uint16)
        val1 = int(round(random.uniform(24.0, 33.5) * 10))
        val2 = int(round(random.uniform(50.0, 82.0) * 10))
    elif sensor_id == 2:  # ID_CO_I2C: co_ppm*10 (int16)
        val1 = int(round(random.uniform(0.5, 18.0) * 10))
        val2 = 0
    elif sensor_id == 3:  # ID_PMS7003T: pm2_5 (int16), pm10 (uint16)
        val1 = random.randint(8, 65)
        val2 = val1 + random.randint(4, 25)
    elif sensor_id == 4:  # ID_CO2_UART: co2 ppm (int16)
        val1 = random.randint(420, 1150)
        val2 = 0
    elif sensor_id == 5:  # ID_H2S_SEN0568: adc_raw (int16), voltage*100 (uint16)
        val1 = random.randint(120, 950)
        val2 = int(round(random.uniform(0.15, 1.85) * 100))
    else:  # ID_NONE
        val1 = 0
        val2 = 0

    voltage_raw = int(round(random.uniform(3.65, 4.18) * 100))
    current_raw = int(round(random.uniform(14.0, 48.0) * 10))

    # [0] uint8, [1..2] int16 BE, [3..4] uint16 BE, [5..6] uint16 BE, [7..8] int16 BE
    return struct.pack(
        ">BhHHh", sensor_id, val1, val2, voltage_raw, current_raw
    )


def parse_env_sensor(sensor_id: int, val1: int, val2: int):
    if sensor_id == 1:  # ID_BME688
        return {
            "temperature": round(val1 / 10.0, 2),
            "humidity": round(val2 / 10.0, 2),
        }, "°C, %"
    elif sensor_id == 2:  # ID_CO_I2C
        return {"co_ppm": round(val1 / 10.0, 2)}, "PPM"
    elif sensor_id == 3:  # ID_PMS7003T
        return {"pm2_5": val1, "pm10": val2}, "ug/m3"
    elif sensor_id == 4:  # ID_CO2_UART
        return {"co2": val1}, "PPM"
    elif sensor_id == 5:  # ID_H2S_SEN0568
        return {
            "adc_raw": val1,
            "voltage": round(val2 / 100.0, 2),
        }, "V"
    else:  # ID_NONE
        return {"status": "no_env_sensor"}, "-"


def parse_raw_payload(raw: bytes):
    if len(raw) < 9:
        return None

    return {
        "sensor_id": raw[0],
        "val1": int.from_bytes(raw[1:3], "big", signed=True),
        "val2": int.from_bytes(raw[3:5], "big", signed=False),
        "voltage_v": int.from_bytes(raw[5:7], "big", signed=False) / 100.0,
        "current_ma": int.from_bytes(raw[7:9], "big", signed=True) / 10.0,
        "hex": raw.hex(),
        "length": len(raw),
    }


def build_emqx_message(node: dict, f_cnt: int, sensor_id: int):
    raw = build_dummy_9byte_payload(sensor_id)
    decoded = parse_raw_payload(raw)

    val_data, unit_str = parse_env_sensor(
        decoded["sensor_id"], decoded["val1"], decoded["val2"]
    )

    emqx_payload = {
        "device_name": node["device_name"],
        "packet_id": f_cnt,
        "sensor_type": ENV_SENSOR_MAP.get(sensor_id, "UNKNOWN"),
        "val": val_data,
        "unit": unit_str,
        "power": {
            "voltage_v": round(decoded["voltage_v"], 2),
            "current_ma": round(decoded["current_ma"], 1),
        },
        "fPort": node["f_port"],
    }
    return json.dumps(emqx_payload, indent=2), decoded["hex"]


# ==============================================================================
# MAIN LOOP
# ==============================================================================
def on_pub_connect(client, userdata, flags, reason_code, properties=None):
    if getattr(reason_code, "value", reason_code) == 0:
        print(f"[EMQX] Terhubung sebagai '{CLIENT_ID_PUB}'")
    else:
        print(f"[EMQX] Gagal terhubung, kode: {reason_code}")


def main():
    parser = argparse.ArgumentParser(
        description="Dummy Gateway Forwarder (rotasi sensor tiap 60 detik)"
    )
    parser.add_argument(
        "--broker", default=EMQX_BROKER, help="IP/Host broker EMQX"
    )
    parser.add_argument(
        "--port", type=int, default=EMQX_PORT, help="Port broker EMQX"
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=60.0,
        help="Jeda kirim & perpindahan sensor dalam detik (default: 60)",
    )
    parser.add_argument(
        "--fixed-sensor",
        action="store_true",
        help="Kunci tiap node pada sensor_id awalnya tanpa berpindah sensor",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Kirim 1 paket per node lalu berhenti",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Cetak payload JSON di terminal tanpa koneksi ke broker EMQX",
    )
    args = parser.parse_args()

    active_nodes = [n for n in DUMMY_NODES if n.get("enabled", True)]
    if not active_nodes:
        print("[Fatal] Tidak ada node aktif pada DUMMY_NODES.")
        sys.exit(1)

    pub_client = None
    if not args.dry_run:
        pub_client = make_client(CLIENT_ID_PUB)
        pub_client.on_connect = on_pub_connect
        if EMQX_USER and EMQX_PASS:
            pub_client.username_pw_set(EMQX_USER, EMQX_PASS)

        print(f"[System] Menghubungkan ke EMQX {args.broker}:{args.port}...")
        try:
            pub_client.connect(args.broker, args.port, 60)
            pub_client.loop_start()
            time.sleep(0.5)
        except Exception as exc:
            print(f"[Fatal] Tidak dapat terhubung ke EMQX: {exc}")
            sys.exit(1)

    packet_counters = {n["dev_eui"]: 1 for n in active_nodes}
    sensor_indices = {
        n["dev_eui"]: (
            SENSOR_SEQUENCE.index(n["sensor_id"])
            if n["sensor_id"] in SENSOR_SEQUENCE
            else 0
        )
        for n in active_nodes
    }

    try:
        while True:
            for node in active_nodes:
                dev_eui = node["dev_eui"]
                f_cnt = packet_counters[dev_eui]
                curr_idx = sensor_indices[dev_eui]
                sensor_id = SENSOR_SEQUENCE[curr_idx]

                # Hitung sensor berikutnya untuk siklus 60 detik selanjutnya
                next_idx = (
                    curr_idx
                    if args.fixed_sensor
                    else (curr_idx + 1) % len(SENSOR_SEQUENCE)
                )
                next_sensor_name = ENV_SENSOR_MAP[SENSOR_SEQUENCE[next_idx]]

                json_output, raw_hex = build_emqx_message(
                    node, f_cnt, sensor_id
                )
                target_topic = node["topic"]

                if args.dry_run:
                    print(
                        f"\n[DRY-RUN] {dev_eui} -> {target_topic} "
                        f"| next: {next_sensor_name} (raw: {raw_hex})"
                    )
                    print(json_output)
                    print("-" * 55)
                else:
                    res = pub_client.publish(target_topic, json_output, qos=1)
                    if res.rc == mqtt.MQTT_ERR_SUCCESS:
                        print(
                            f"\n[Dummy -> EMQX] {dev_eui} -> {target_topic} "
                            f"| next: {next_sensor_name} (raw: {raw_hex})"
                        )
                        print(json_output)
                        print("-" * 55)
                    else:
                        print(f"[Error EMQX] Publish gagal, rc={res.rc}")

                packet_counters[dev_eui] += 1
                sensor_indices[dev_eui] = next_idx

            if args.once:
                break

            print(
                f"[Wait] Menunggu {args.interval:.0f} detik sebelum kirim sensor berikutnya..."
            )
            time.sleep(args.interval)

    except KeyboardInterrupt:
        print("\n[System] Dummy forwarder dihentikan.")
    finally:
        if pub_client is not None:
            pub_client.loop_stop()
            pub_client.disconnect()


if __name__ == "__main__":
    main()
