#!/usr/bin/env python3
"""Forward ChirpStack uplinks to EMQX.

Payload format (9 bytes, tanpa header 0xAA 0x55 dan tanpa CRC-8):
    [0]    sensor_id (uint8)
    [1..2] val1 (int16 big-endian)
    [3..4] val2 (uint16 big-endian)
    [5..6] v_bus * 100 (uint16 big-endian, Volt dari INA226)
    [7..8] i_bus * 10 (int16 big-endian, mA dari INA226)

Pemetaan sensor_id:
    1 = BME688      -> temperature (val1/10 C), humidity (val2/10 %)
    2 = CO_I2C      -> co_ppm (val1/10 ppm)
    3 = PMS7003T    -> pm2_5 (val1 ug/m3), pm10 (val2 ug/m3)
    4 = CO2_UART    -> co2_ppm (val1 ppm)
    5 = H2S_SEN0568 -> h2s_ppm (val1/100 ppm), h2s_voltage (val2/100 V)
    6 = CH4         -> ch4_ppm (val1 ppm), ch4_voltage (val2/100 V)
    7 = LPG         -> lpg_ppm (val1 ppm), lpg_voltage (val2/100 V)

The script prefers the decoded ChirpStack "object" field (JavaScript codec)
and falls back to decoding the raw base64 payload when the codec is not set.
"""

import base64
import json
import os
import socket
import subprocess
import sys
import time

import paho.mqtt.client as mqtt

# ==============================================================================
# KONFIGURASI MAPPING NODE & TOPIK EMQX
# ==============================================================================
NODE_TOPIC_MAP = {
    "a5eb12ec3b976416": "/iiot/node1",
    "b8a981137b70fc68": "/iiot/node2",
    "cf758a81dd3c0c9c": "/iiot/node3",
    "47e720dd24815ae7": "/iiot/node4",
}

# 1. ChirpStack MQTT Broker (Subscriber / Local Gateway)
CHIRPSTACK_BROKER = os.getenv("CHIRPSTACK_BROKER", "127.0.0.1")
CHIRPSTACK_PORT = int(os.getenv("CHIRPSTACK_PORT", "1883"))
CHIRPSTACK_TOPIC = os.getenv(
    "CHIRPSTACK_TOPIC", "application/+/device/+/event/up"
)

# 2. EMQX MQTT Broker (Publisher Target / Remote Server via SSH Tunnel)
EMQX_BROKER = os.getenv("EMQX_BROKER", "127.0.0.1")
EMQX_PORT = int(os.getenv("EMQX_PORT", "2883"))
EMQX_USER = os.getenv("EMQX_USER", "")
EMQX_PASS = os.getenv("EMQX_PASS", "")

# 3. SSH Tunnel ke Server (dipakai saat EMQX_BROKER mengarah ke loopback 127.0.0.1/localhost)
SSH_TARGET = os.getenv("SSH_TARGET", "elinsugm@100.95.51.126")
REMOTE_EMQX_HOST = os.getenv("REMOTE_EMQX_HOST", "127.0.0.1")
REMOTE_EMQX_PORT = int(os.getenv("REMOTE_EMQX_PORT", "1883"))

CLIENT_ID_SUB = "chirpstack_all_nodes_sub"
CLIENT_ID_PUB = "emqx_all_nodes_pub"

ENV_SENSOR_MAP = {
    0: "ID_NONE",
    1: "BME688",
    2: "CO_I2C",
    3: "PMS7003T",
    4: "CO2_UART",
    5: "H2S_SEN0568",
    6: "CH4",
    7: "LPG",
}

# Field wajib dari event["object"] per sensor_id (memicu fallback jika codec ChirpStack belum diperbarui)
REQUIRED_OBJECT_KEYS = {
    1: ("temperature", "humidity"),
    2: ("co_ppm",),
    3: ("pm2_5", "pm10"),
    4: ("co2_ppm",),
    5: ("h2s_ppm", "h2s_voltage"),
    6: ("ch4_ppm", "ch4_voltage"),
    7: ("lpg_ppm", "lpg_voltage"),
}


def make_client(client_id):
    try:
        return mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=client_id
        )
    except AttributeError:
        return mqtt.Client(client_id=client_id)


def _is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def ensure_ssh_tunnel(
    local_port: int,
    remote_host: str,
    remote_port: int,
    ssh_target: str,
    timeout_sec: float = 8.0,
):
    if _is_port_open("127.0.0.1", local_port):
        print(f"[SSH Tunnel] Port lokal 127.0.0.1:{local_port} sudah aktif.")
        return None

    cmd = [
        "ssh",
        "-N",
        "-o",
        "BatchMode=yes",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=30",
        "-o",
        "ServerAliveCountMax=3",
        "-L",
        f"{local_port}:{remote_host}:{remote_port}",
        ssh_target,
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _is_port_open("127.0.0.1", local_port):
            print(
                f"[SSH Tunnel] Aktif 127.0.0.1:{local_port} -> {ssh_target} ({remote_host}:{remote_port})"
            )
            return proc
        if proc.poll() is not None:
            err = (
                proc.stderr.read().decode("utf-8", errors="ignore").strip()
                if proc.stderr
                else ""
            )
            raise RuntimeError(
                f"SSH tunnel keluar (rc={proc.returncode}): {err or 'pastikan SSH key sudah terpasang (ssh-copy-id)'}"
            )
        time.sleep(0.2)

    proc.terminate()
    raise RuntimeError(
        f"SSH tunnel timeout setelah {timeout_sec}s pada port lokal {local_port}."
    )


sub_client = make_client(CLIENT_ID_SUB)
pub_client = make_client(CLIENT_ID_PUB)


# ==============================================================================
# PARSER SENSOR (IDENTIK DENGAN JS CODEC decodeUplink)
# ==============================================================================
def parse_raw_payload(raw: bytes):
    if len(raw) != 9:
        return None

    sensor_id = raw[0]
    val1 = int.from_bytes(raw[1:3], "big", signed=True)
    val2 = int.from_bytes(raw[3:5], "big", signed=False)
    v_bus = int.from_bytes(raw[5:7], "big", signed=False) / 100.0
    i_bus = int.from_bytes(raw[7:9], "big", signed=True) / 10.0

    data = {
        "sensor_id": sensor_id,
        "v_bus": v_bus,
        "i_bus": i_bus,
    }

    if sensor_id == 1:  # BME688
        data["sensor_name"] = "BME688"
        data["temperature"] = val1 / 10.0
        data["humidity"] = val2 / 10.0
    elif sensor_id == 2:  # CO_I2C (DFRobot SEN0466)
        data["sensor_name"] = "CO_I2C"
        data["co_ppm"] = val1 / 10.0
    elif sensor_id == 3:  # PMS7003T
        data["sensor_name"] = "PMS7003T"
        data["pm2_5"] = val1
        data["pm10"] = val2
    elif sensor_id == 4:  # CO2_UART (MH-Z19B)
        data["sensor_name"] = "CO2_UART"
        data["co2_ppm"] = val1
    elif sensor_id == 5:  # H2S_SEN0568 (val1 = ppm * 100, val2 = Vout * 100)
        data["sensor_name"] = "H2S_SEN0568"
        data["h2s_ppm"] = val1 / 100.0
        data["h2s_voltage"] = val2 / 100.0
    elif sensor_id == 6:  # CH4 Analog (val1 = ppm bulat, val2 = Vout * 100)
        data["sensor_name"] = "CH4"
        data["ch4_ppm"] = val1
        data["ch4_voltage"] = val2 / 100.0
    elif sensor_id == 7:  # LPG Analog MQ-5 (val1 = ppm bulat, val2 = Vout * 100)
        data["sensor_name"] = "LPG"
        data["lpg_ppm"] = val1
        data["lpg_voltage"] = val2 / 100.0
    else:  # UNKNOWN / ID_NONE
        data["sensor_name"] = "UNKNOWN"
        data["val1"] = val1
        data["val2"] = val2

    return data


def format_sensor_reading(decoded: dict):
    sensor_id = int(decoded.get("sensor_id", 0))
    sensor_name = decoded.get(
        "sensor_name", ENV_SENSOR_MAP.get(sensor_id, "UNKNOWN")
    )

    if sensor_id == 1:  # BME688
        return (
            sensor_name,
            {
                "temperature": round(float(decoded.get("temperature", 0.0)), 2),
                "humidity": round(float(decoded.get("humidity", 0.0)), 2),
            },
            "°C, %",
        )
    elif sensor_id == 2:  # CO_I2C
        return (
            sensor_name,
            {"co_ppm": round(float(decoded.get("co_ppm", 0.0)), 2)},
            "PPM",
        )
    elif sensor_id == 3:  # PMS7003T
        return (
            sensor_name,
            {
                "pm2_5": int(decoded.get("pm2_5", 0)),
                "pm10": int(decoded.get("pm10", 0)),
            },
            "ug/m3",
        )
    elif sensor_id == 4:  # CO2_UART
        return (
            sensor_name,
            {"co2_ppm": int(decoded.get("co2_ppm", 0))},
            "PPM",
        )
    elif sensor_id == 5:  # H2S_SEN0568
        return (
            sensor_name,
            {
                "h2s_ppm": round(float(decoded.get("h2s_ppm", 0.0)), 2),
                "h2s_voltage": round(float(decoded.get("h2s_voltage", 0.0)), 2),
            },
            "PPM, V",
        )
    elif sensor_id == 6:  # CH4
        return (
            sensor_name,
            {
                "ch4_ppm": int(decoded.get("ch4_ppm", 0)),
                "ch4_voltage": round(float(decoded.get("ch4_voltage", 0.0)), 2),
            },
            "PPM, V",
        )
    elif sensor_id == 7:  # LPG
        return (
            sensor_name,
            {
                "lpg_ppm": int(decoded.get("lpg_ppm", 0)),
                "lpg_voltage": round(float(decoded.get("lpg_voltage", 0.0)), 2),
            },
            "PPM, V",
        )
    elif sensor_id == 0:  # ID_NONE
        return (
            "ID_NONE",
            {"status": "no_env_sensor"},
            "-",
        )
    else:  # UNKNOWN
        return (
            sensor_name,
            {
                "val1": int(decoded.get("val1", 0)),
                "val2": int(decoded.get("val2", 0)),
            },
            "-",
        )


def _is_decoded_object_valid(decoded) -> bool:
    if (
        not isinstance(decoded, dict)
        or "sensor_id" not in decoded
        or "v_bus" not in decoded
    ):
        return False
    try:
        sid = int(decoded["sensor_id"])
    except (TypeError, ValueError):
        return False
    required_keys = REQUIRED_OBJECT_KEYS.get(sid)
    if required_keys and not all(k in decoded for k in required_keys):
        return False
    return True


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

        # Jika codec ChirpStack belum aktif/belum diperbarui atau format object tidak sesuai, decode manual 9-byte
        if not _is_decoded_object_valid(decoded):
            fallback = parse_raw_payload(raw)
            if fallback is None:
                print(
                    f"[Warning] {dev_name} ({dev_eui}) panjang payload harus 9 byte (diterima {len(raw)} byte)."
                )
                return
            decoded = fallback

        sensor_type, val_data, unit_str = format_sensor_reading(decoded)
        v_bus = round(float(decoded.get("v_bus", 0.0)), 2)
        i_bus = round(float(decoded.get("i_bus", 0.0)), 1)

        emqx_payload = {
            "device_name": dev_name,
            "packet_id": f_cnt,
            "sensor_type": sensor_type,
            "val": val_data,
            "unit": unit_str,
            "power": {
                "v_bus": v_bus,
                "i_bus": i_bus,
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
    tunnel_proc = None
    pub_started = False

    try:
        if EMQX_BROKER in ("127.0.0.1", "localhost"):
            tunnel_proc = ensure_ssh_tunnel(
                local_port=EMQX_PORT,
                remote_host=REMOTE_EMQX_HOST,
                remote_port=REMOTE_EMQX_PORT,
                ssh_target=SSH_TARGET,
            )

        pub_client.on_connect = on_pub_connect
        if EMQX_USER and EMQX_PASS:
            pub_client.username_pw_set(EMQX_USER, EMQX_PASS)

        print("[System] Menghubungkan ke EMQX...")
        pub_client.connect(EMQX_BROKER, EMQX_PORT, 60)
        pub_client.loop_start()
        pub_started = True

        sub_client.on_connect = on_sub_connect
        sub_client.on_message = on_chirpstack_message

        print("[System] Menghubungkan ke ChirpStack...")
        sub_client.connect(CHIRPSTACK_BROKER, CHIRPSTACK_PORT, 60)
        sub_client.loop_forever()
    except KeyboardInterrupt:
        print("\n[System] Dihentikan.")
    except Exception as exc:
        print(f"[Fatal] {exc}")
        sys.exit(1)
    finally:
        if pub_started:
            pub_client.loop_stop()
            pub_client.disconnect()
        try:
            sub_client.disconnect()
        except Exception:
            pass
        if tunnel_proc is not None and tunnel_proc.poll() is None:
            tunnel_proc.terminate()
            try:
                tunnel_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                tunnel_proc.kill()