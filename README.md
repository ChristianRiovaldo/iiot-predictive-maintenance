# Dokumentasi Setup LoRaWAN Gateway & IIoT Forwarder

Panduan menyeluruh untuk membangun LoRaWAN Gateway menggunakan **Raspberry Pi 5** dan **Seeed WM1302 (AS923-1)** hingga pengiriman data *uplink* ke broker **EMQX** melalui **ChirpStack v4** dan script Python `gateway_forwarder.py`.

---

## 1. Arsitektur & Spesifikasi Sistem

| Komponen | Spesifikasi / Keterangan |
| :--- | :--- |
| **SBC** | Raspberry Pi 5 (Raspberry Pi OS Bookworm / `pinctrl`) |
| **Konsentrator** | Seeed WM1302 SPI (SX1302 + SX1250) + WM1302 Pi Hat v1.1 |
| **Region / Frekuensi** | AS923-1 (922.3 MHz & 923.1 MHz) |
| **Network Server** | ChirpStack v4 (Docker — Web UI `:8080`, UDP Bridge `:1700`) |
| **MQTT Broker Lokal** | EMQX (Docker — MQTT `:1883`, Dashboard `:18083`) |
| **Jaringan VPN** | Tailscale (koneksi ke EMQX Server Pusat, misal `100.95.51.126:1883`) |
| **Forwarder Script** | `gateway_forwarder.py` (Python 3 + `paho-mqtt`) |

---

## 2. Wiring Hardware & Aturan Keselamatan

> **PERINGATAN KESELAMATAN ANTENA & DAYA**
> * **Antena LoRa wajib selalu terpasang kencang di port `RF0`** sebelum Raspberry Pi 5 diberi daya listrik.
> * Jangan pernah melepas atau mengganti antena maupun kabel jumper saat Raspberry Pi menyala atau lampu LED pada HAT masih hidup.
> * Selalu matikan sistem dengan `sudo shutdown -h now`, lalu cabut adaptor daya USB-C hingga seluruh lampu LED padam total sebelum menyentuh hardware.

### Tabel Wiring (12 Kabel Jumper — I2C Suhu Aktif + Bypass Reset)

*Catatan: Pada setup ini, jalur Reset dipindahkan dari Pin 11 (GPIO 17) ke **Pin 13 (GPIO 27)** untuk menghindari pin yang rusak/short, dan jalur I2C (**Pin 3 SDA & Pin 5 SCL**) dihubungkan agar sensor suhu hardware **STTS751** terbaca normal.*

| No | Fungsi Jalur | Pin Raspberry Pi 5 (Male) | Lubang WM1302 HAT (Female) |
| :---: | :--- | :--- | :--- |
| 1 | Daya 3.3V | Pin 1 (`3V3`) | Pin 1 |
| 2 | Daya 5V | Pin 2 (`5V`) | Pin 2 |
| 3 | I2C1 SDA (Sensor Suhu) | Pin 3 (`GPIO 2`) | Pin 3 |
| 4 | I2C1 SCL (Sensor Suhu) | Pin 5 (`GPIO 3`) | Pin 5 |
| 5 | Ground Utama | Pin 6 (`GND`) | Pin 6 |
| 6 | Reset (Bypass) | Pin 13 (`GPIO 27`) | Pin 11 |
| 7 | Power Enable | Pin 12 (`GPIO 18`) | Pin 12 |
| 8 | SPI0 MOSI | Pin 19 (`GPIO 10`) | Pin 19 |
| 9 | SPI0 MISO | Pin 21 (`GPIO 9`) | Pin 21 |
| 10 | SPI0 SCLK | Pin 23 (`GPIO 11`) | Pin 23 |
| 11 | SPI0 CS0 | Pin 24 (`GPIO 8`) | Pin 24 |
| 12 | Ground SPI | Pin 25 (`GND`) | Pin 25 |

### Arti Warna Lampu LED pada WM1302 Pi Hat
* **MERAH:** Daya utama 5V masuk, namun `GPIO 18` (`PWR_EN`) belum diaktifkan (kondisi awal saat *booting* sebelum `lora_pkt_fwd` jalan).
* **KUNING:** Kombinasi optik LED Merah + LED Hijau yang menyala bersamaan setelah `GPIO 18` diaktifkan oleh `reset_lgw.sh` (menandakan modul konsentrator mendapat daya normal).

---

## 3. Persiapan OS Raspberry Pi 5

Aktifkan antarmuka **SPI** dan **I2C**, serta instal paket pendukung yang diperlukan:

```bash
sudo apt update && sudo apt install -y git build-essential python3-pip netcat-openbsd
sudo raspi-config nonint do_spi 0
sudo raspi-config nonint do_i2c 0
```

Pastikan device SPI dan I2C muncul (lakukan `sudo reboot` jika `/dev/i2c-1` belum tampil):

```bash
ls -l /dev/spidev0.0 /dev/i2c-1
```

---

## 4. Instalasi & Konfigurasi `sx1302_hal`

### 4.1. Clone Repository

```bash
cd ~
git clone https://github.com/Lora-net/sx1302_hal.git
cd ~/sx1302_hal
```

### 4.2. Konfigurasi `reset_lgw.sh` untuk Raspberry Pi 5 (`pinctrl`)

Raspberry Pi 5 menggunakan chip RP1 sehingga kontrol GPIO wajib menggunakan `pinctrl` (bukan `sysfs` lama):

```bash
cd ~/sx1302_hal/packet_forwarder
cat << 'EOF' > reset_lgw.sh
#!/bin/sh
case "$1" in
  start)
    echo "Concentrator power enable through GPIO18..."
    pinctrl set 18 op dh
    sleep 0.1
    echo "Concentrator reset through GPIO27..."
    pinctrl set 27 op dh
    sleep 0.1
    pinctrl set 27 op dl
    sleep 0.1
    ;;
  stop)
    pinctrl set 27 op dh
    sleep 0.1
    pinctrl set 18 op dl
    ;;
esac
EOF
chmod +x reset_lgw.sh
```

### 4.3. Compile & Cek Gateway ID (EUI)

```bash
cd ~/sx1302_hal && make clean all
cd ~/sx1302_hal/packet_forwarder
../util_chip_id/chip_id -d /dev/spidev0.0
```

**Output yang diharapkan:**
* `Note: chip version is 0x10 (v1.0)`
* `INFO: concentrator EUI: 0x0016c001f122b7f0` *(catat 16 digit EUI unik modul Anda)*.

### 4.4. Konfigurasi `global_conf.json.sx1250.AS923`

Masukkan **Gateway ID** asli Anda dan nonaktifkan fitur LBT/Spectral Scan (karena WM1302 tidak memiliki chip radio tambahan SX1261):

```bash
cd ~/sx1302_hal/packet_forwarder

# Ganti 0016c001f122b7f0 dengan EUI modul Anda
sed -i 's/"gateway_ID"[[:space:]]*:[[:space:]]*"[^"]*"/"gateway_ID": "0016c001f122b7f0"/' global_conf.json.sx1250.AS923

python3 - << 'EOF'
import json, re
p = "global_conf.json.sx1250.AS923"
clean = re.sub(r"/\*.*?\*/", "", open(p).read(), flags=re.S)
data = json.loads(clean)
data["SX130x_conf"]["sx1261_conf"]["lbt"]["enable"] = False
data["SX130x_conf"]["sx1261_conf"]["spectral_scan"]["enable"] = False
with open(p, "w") as f:
    json.dump(data, f, indent=4)
EOF
```

---

## 5. Service Otomatis `systemd` (`lora-pkt-fwd.service`)

Daftarkan packet forwarder ke `systemd` agar otomatis berjalan saat Raspberry Pi menyala:

```bash
# Pastikan tidak ada proses manual yang sedang berjalan
pkill -f lora_pkt_fwd

sudo tee /etc/systemd/system/lora-pkt-fwd.service > /dev/null << 'EOF'
[Unit]
Description=Semtech SX1302 LoRa Packet Forwarder (AS923)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=iiotgw
WorkingDirectory=/home/iiotgw/sx1302_hal/packet_forwarder
ExecStart=/home/iiotgw/sx1302_hal/packet_forwarder/lora_pkt_fwd -c /home/iiotgw/sx1302_hal/packet_forwarder/global_conf.json.sx1250.AS923
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now lora-pkt-fwd
```

### Perintah Manajemen `systemd`
* **Cek status singkat:** `systemctl is-active lora-pkt-fwd` (harus mencetak `active`).
* **Pantau log real-time:** `sudo journalctl -u lora-pkt-fwd -f` (`Ctrl+C` untuk keluar tanpa mematikan service).
* **Restart setelah ubah config:** `sudo systemctl restart lora-pkt-fwd`.
* **Hentikan sementara:** `sudo systemctl stop lora-pkt-fwd`.

---

## 6. Setup Docker (ChirpStack v4 + EMQX) & Tailscale

### 6.1. Instal Docker & Tailscale

```bash
# Instal Docker
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER

# Instal & aktifkan Tailscale
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```
*(Logout lalu login SSH kembali agar hak akses grup `docker` aktif).*

### 6.2. Jalankan ChirpStack & EMQX

```bash
cd ~
git clone https://github.com/chirpstack/chirpstack-docker.git
cd ~/chirpstack-docker
docker compose up -d

# Jalankan container EMQX pada jaringan Docker yang sama dengan ChirpStack
NET_NAME=$(docker inspect chirpstack-docker-chirpstack-1 --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}')
docker run -d --name emqx \
  --network "$NET_NAME" \
  --restart unless-stopped \
  -p 1883:1883 -p 18083:18083 \
  emqx/emqx:latest
```

### 6.3. Ubah Region ke `as923` & Host Broker ke `emqx`

```bash
cd ~/chirpstack-docker
sed -i 's/eu868/as923/g' docker-compose.yml configuration/chirpstack-gateway-bridge/chirpstack-gateway-bridge.toml
sed -i 's/mosquitto/emqx/g' docker-compose.yml configuration/chirpstack/chirpstack.toml configuration/chirpstack-gateway-bridge/chirpstack-gateway-bridge.toml
docker compose up -d
```

Verifikasi koneksi bridge ke EMQX:
```bash
docker logs --tail 15 chirpstack-docker-chirpstack-gateway-bridge-1
```
Pastikan muncul log: `topic=as923/gateway/<GATEWAY_EUI>/event/stats`.

---

## 7. Konfigurasi Dashboard ChirpStack & JS Payload Codec

1. Buka browser ke `http://<IP-RASPBERRY-PI>:8080` (login default: `admin` / `admin`).
2. **Daftarkan Gateway:** Masuk menu **Gateways** -> **Add gateway** -> masukkan 16 digit **Gateway ID (EUI64)** -> klik **Submit**. Tunggu maksimal 30 detik hingga status **Last seen** menjadi hijau.
3. **Buat Device Profile AS923:** Masuk menu **Device profiles** -> **Add device profile** -> pilih Region **AS923** -> buka tab **Codec** -> pilih **JavaScript functions**, lalu isikan dengan file **codec.js**
4. **Daftarkan End-Node:** Masuk menu **Applications** -> buat aplikasi baru -> tambahkan perangkat (*Add device*) dengan `DevEUI` dan `AppKey` masing-masing node.

---

## 8. Setup `gateway_forwarder.py`

### 8.1. Instal Library Python & Buat Direktori Proyek

```bash
mkdir -p ~/iiot_gateway && cd ~/iiot_gateway
pip3 install --break-system-packages paho-mqtt
```

### 8.2. Script `gateway_forwarder.py`

Jalankan script **gateway_forwarder.py** untuk meneruskan data ke emqx server, sesuaikan `NODE_TOPIC_MAP` dengan `DevEUI` node Anda:

### 8.3. (Opsional) Auto-Start `gateway_forwarder.py` via `systemd`

```bash
sudo tee /etc/systemd/system/gateway-forwarder.service > /dev/null << 'EOF'
[Unit]
Description=IIoT ChirpStack to EMQX Gateway Forwarder
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=simple
User=iiotgw
WorkingDirectory=/home/iiotgw/iiot_gateway
ExecStart=/usr/bin/python3 -u /home/iiotgw/iiot_gateway/gateway_forwarder.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now gateway-forwarder
```

---

## 9. Troubleshooting & Penyebab Error Umum

### 9.1. `ERROR: no temperature sensor found` (Sensor Suhu WM1302 Tidak Terdeteksi)
* **Penyebab:** Jalur I2C (**Pin 3 SDA** & **Pin 5 SCL**) antara Raspberry Pi 5 dan WM1302 Pi Hat tidak terpasang, kabel tertukar, atau fitur I2C belum diaktifkan di `raspi-config`.
* **Solusi 1 (Disarankan — Hardware Normal):** Pasang kabel jumper Pin 3 (SDA) dan Pin 5 (SCL), aktifkan I2C (`sudo raspi-config nonint do_i2c 0`), lalu pastikan kode `loragw_hal.c` bersih dari patch bypass (`git checkout -- libloragw/src/loragw_hal.c && make clean all`).
* **Solusi 2 (Bypass Suhu 25.0 C — Jika Tidak Memakai Kabel SDA/SCL):**
  Jalankan patch berikut lalu compile ulang (`make clean all`):
  ```bash
  python3 - << 'EOF'
  import os, re
  p = os.path.expanduser("~/sx1302_hal/libloragw/src/loragw_hal.c")
  s = open(p).read()
  bs = chr(92)
  s = re.sub(
      r'printf\("ERROR: no temperature sensor found\.\\n"\);\s*return LGW_HAL_ERROR;',
      f'printf("WARNING: no temperature sensor found, bypassing (25.0 C).{bs}{bs}n");',
      s
  )
  s = s.replace(
      'CHECK_NULL(temperature);',
      'CHECK_NULL(temperature);\n    if (ts_addr == 0) { *temperature = 25.0; return LGW_HAL_SUCCESS; }',
      1
  )
  open(p, "w").write(s)
  EOF
  cd ~/sx1302_hal && make clean all
  ```

### 9.2. `chip version is 0x05` atau `0x00` Saat Menjalankan `chip_id`
* **Penyebab:** Sinyal *reset* tidak sampai ke chip SX1302 (misalnya Pin 11 / GPIO 17 rusak atau `reset_lgw.sh` masih menggunakan script lama non-`pinctrl`).
* **Solusi:** Pindahkan kabel reset ke **Pin 13 (GPIO 27)** dan pastikan `reset_lgw.sh` menggunakan perintah `pinctrl set 18` dan `pinctrl set 27`.

### 9.3. `ERROR: failed to connect to the sx1261 radio (LBT/Spectral Scan)`
* **Penyebab:** Konfigurasi bawaan `global_conf.json.sx1250.AS923` mengaktifkan fitur LBT/Spectral Scan, sedangkan modul WM1302 tidak memiliki chip SX1261.
* **Solusi:** Ubah `"enable": false` pada bagian `lbt` dan `spectral_scan` (lihat Bagian 4.4), lalu restart service `lora-pkt-fwd`.

### 9.4. Status Gateway di Web ChirpStack Tetap `"Never seen"`
* **Penyebab:**
  1. Gateway ID pada `global_conf.json.sx1250.AS923` berbeda dengan yang didaftarkan di menu **Gateways** ChirpStack.
  2. Topik MQTT `chirpstack-gateway-bridge` masih menggunakan `eu868` padahal ChirpStack memakai `as923`.
  3. Service `lora-pkt-fwd` belum aktif.
* **Solusi:** Samakan 16 digit Gateway EUI, pastikan `eu868` sudah diganti menjadi `as923` pada `docker-compose.yml` dan `.toml`, lalu jalankan `docker compose up -d`.

### 9.5. `timed out` Saat `gateway_forwarder.py` Menghubungi EMQX Server (`100.95.51.126:1883`)
* **Penyebab:** Jalur `ping` Tailscale berhasil, tetapi paket TCP ke port `1883` di-*drop* oleh firewall UFW di server pusat, pembatasan **Tailscale ACL / Node Sharing**, atau container EMQX di server hanya terikat ke `127.0.0.1:1883`.
* **Solusi (dijalankan di server EMQX tujuan):**
  ```bash
  sudo docker ps --filter "publish=1883"
  sudo ufw allow in on tailscale0 to any port 1883 proto tcp
  sudo ufw reload
  ```
  Jika menggunakan Tailscale *Node Sharing*, pastikan pemilik server mengizinkan akses TCP port `1883` pada pengaturan ACL Tailscale.

### 9.6. Bentrok Jalur SPI (`/dev/spidev0.0`)
* **Penyebab:** Menjalankan `./lora_pkt_fwd` secara manual di terminal saat service `systemd` (`lora-pkt-fwd.service`) sudah berjalan di latar belakang.
* **Solusi:** Jangan jalankan `./lora_pkt_fwd` manual lagi setelah `systemd` aktif. Gunakan `sudo systemctl restart lora-pkt-fwd` dan `sudo journalctl -u lora-pkt-fwd -f` untuk pengelolaan dan pemantauan.