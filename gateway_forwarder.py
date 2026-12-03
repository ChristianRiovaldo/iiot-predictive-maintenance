#!/usr/bin/env python3
"""Forward ChirpStack uplinks to EMQX.

Node2 (e02d6ee6c5f39cfd) sends a 9-byte dummy sensor payload:
    [0]    sensor_id
    [1..2] val1 (int16 big-endian)
    [3..4] val2 (uint16 big-endian)
    [5..6] voltage * 100 (uint16 big-endian)
    [7..8] current_mA * 10 (int16 big-endian)

The script prefers the decoded ChirpStack "object" field (JavaScript codec)
and falls back to decoding the raw base64 payload when the codec is not set.
"""

import base64
import json
import os
import sys

import paho.mqtt.client as mqtt

# ==============================================================================
# KONFIGURASI MAPPING NODE & TOPIK EMQX
# ==============================================================================
NODE_TOPIC_MAP = {
    # "737fa3925c5c2bba": "/iiot/node1",
    # "e02d6ee6c5f39cfd": "/iiot/node2",
    # "b5770a367b5cba7d": "/iiot/node3",
    "a15bb5d7ac18c711": "/iiot/node1"
}

# 1. ChirpStack MQTT Broker (Subscriber / Local Gateway)
CHIRPSTACK_BROKER = os.getenv("CHIRPSTACK_BROKER", "localhost")
CHIRPSTACK_PORT = int(os.getenv("CHIRPSTACK_PORT", "1883"))
CHIRPSTACK_TOPIC = os.getenv(
    "CHIRPSTACK_TOPIC", "application/+/device/+/event/up"
)

# 2. EMQX MQTT Broker (Publisher Target / Remote Server)
EMQX_BROKER = os.getenv("EMQX_BROKER", "100.95.51.126")
EMQX_PORT = int(os.getenv("EMQX_PORT", "1883"))
EMQX_USER = os.getenv("EMQX_USER", "")
EMQX_PASS = os.getenv("EMQX_PASS", "")

CLIENT_ID_SUB = "chirpstack_all_nodes_sub"
CLIENT_ID_PUB = "emqx_all_nodes_pub"

ENV_SENSOR_MAP = {
    0: "ID_NONE",
    1: "ID_BME688",
    2: "ID_CO_I2C",
    3: "ID_PMS7003T",
    4: "ID_CO2_UART",
    5: "ID_H2S_SEN0568",
}


def make_client(client_id):
    try:
        return mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=client_id
        )
    except AttributeError:
        return mqtt.Client(client_id=client_id)


sub_client = make_client(CLIENT_ID_SUB)
pub_client = make_client(CLIENT_ID_PUB)


# ==============================================================================
# PARSER SENSOR
# ==============================================================================
def parse_env_sensor(sensor_id, val1, val2):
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


# ==============================================================================
# CALLBACK
# ==============================================================================
def on_sub_connect(client, userdata, flags, reason_code, properties=None):
    if getattr(reason_code, "value", reason_code) == 0:
        print(f"[ChirpStack] Terhubung ke {CHIRPSTACK_BROKER}:{CHIRPSTACK_PORT}")
        client.subscribe(CHIRPSTACK_TOPIC, qos=1)
        print(f"[ChirpStack] Subscribe: {CHIRPSTACK_TOPIC}")
    else:
        print(f"[ChirpStack] Gagal terhubung: {reason_code}")


def on_pub_connect(client, userdata, flags, reason_code, properties=None):
    if getattr(reason_code, "value", reason_code) == 0:
        print(f"[EMQX] Terhubung ke {EMQX_BROKER}:{EMQX_PORT}")
    else:
        print(f"[EMQX] Gagal terhubung: {reason_code}")


def on_chirpstack_message(client, userdata, msg):
    try:
        event = json.loads(msg.payload.decode("utf-8"))

        dev_info = event.get("deviceInfo", {})
        dev_eui = dev_info.get("devEui", "").lower()
        dev_name = dev_info.get("deviceName", "unknown-node")
        f_cnt = event.get("fCnt", 0)
        f_port = event.get("fPort", 0)

        if dev_eui not in NODE_TOPIC_MAP:
            return

        target_topic = NODE_TOPIC_MAP[dev_eui]

        raw = b""
        if event.get("data"):
            try:
                raw = base64.b64decode(event["data"])
            except Exception:
                raw = b""

        decoded = event.get("object")

        # Kalau codec ChirpStack belum aktif, decode manual 9-byte
        if not isinstance(decoded, dict) or "sensor_id" not in decoded:
            fallback = parse_raw_payload(raw)
            if fallback is None:
                print(f"[Warning] {dev_name} ({dev_eui}) payload tidak valid.")
                return
            decoded = fallback

        sensor_id = int(decoded.get("sensor_id", 0))
        val1 = int(decoded.get("val1", 0))
        val2 = int(decoded.get("val2", 0))
        voltage_v = round(float(decoded.get("voltage_v", 0.0)), 2)
        current_ma = round(float(decoded.get("current_ma", 0.0)), 1)

        val_data, unit_str = parse_env_sensor(sensor_id, val1, val2)

        emqx_payload = {
            "device_name": dev_name,
            "packet_id": f_cnt,
            "sensor_type": ENV_SENSOR_MAP.get(sensor_id, "UNKNOWN"),
            "val": val_data,
            "unit": unit_str,
            "power": {
                "voltage_v": voltage_v,
                "current_ma": current_ma,
            },
            "fPort": f_port,
        }

        json_output = json.dumps(emqx_payload, indent=2)
        res = pub_client.publish(target_topic, json_output, qos=1)

        if res.rc == mqtt.MQTT_ERR_SUCCESS:
            print(f"\n[Forward -> EMQX] {dev_eui} | {target_topic}")
            print(json_output)
            print("-" * 55)
        else:
            print(f"[Error EMQX] publish gagal, rc={res.rc}")

    except json.JSONDecodeError:
        print("[Error] Pesan ChirpStack bukan JSON valid.")
    except Exception as exc:
        print(f"[Error] {exc}")


if __name__ == "__main__":
    pub_client.on_connect = on_pub_connect
    if EMQX_USER and EMQX_PASS:
        pub_client.username_pw_set(EMQX_USER, EMQX_PASS)

    print("[System] Menghubungkan ke EMQX...")
    try:
        pub_client.connect(EMQX_BROKER, EMQX_PORT, 60)
        pub_client.loop_start()
    except Exception as exc:
        print(f"[Fatal] EMQX: {exc}")
        sys.exit(1)

    sub_client.on_connect = on_sub_connect
    sub_client.on_message = on_chirpstack_message

    print("[System] Menghubungkan ke ChirpStack...")
    try:
        sub_client.connect(CHIRPSTACK_BROKER, CHIRPSTACK_PORT, 60)
        sub_client.loop_forever()
    except KeyboardInterrupt:
        print("\n[System] Dihentikan.")
        pub_client.loop_stop()
        pub_client.disconnect()
        sub_client.disconnect()
    except Exception as exc:
        print(f"[Fatal] ChirpStack: {exc}")