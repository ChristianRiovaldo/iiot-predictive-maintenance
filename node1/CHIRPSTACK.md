# node1 - E77 ke ChirpStack

Project ini sudah disiapkan untuk OTAA LoRaWAN 1.0.4 ke ChirpStack dengan
payload 9 byte yang sama dengan kode Arduino/RadioLib sebelumnya.

## 1. Yang sudah diubah

- Board E77 memakai **32 MHz crystal pasif**:
  - `IS_TCXO_SUPPORTED = 0`
  - `XTAL_DEFAULT_CAP_VALUE = 0x0B`
  - HSE dijalankan dalam crystal mode, PB0 dibuat analog
  - RTC memakai LSE 32.768 kHz dari modul E77
- RF switch internal E77:
  - `PA6 = RF_TXEN`
  - `PA7 = RF_RXEN`
  - Default polaritas aktif-high sesuai datasheet E77 terbaru.
    Jika modul batch lama tidak mau join, ubah `E77_RF_TXEN_ACTIVE_HIGH`
    menjadi `0` di `LoRaWAN/Target/radio_board_if.h`.
- DevEUI dari `se-identity.h` sekarang dipakai. Fallback ke UID MCU hanya
  terjadi kalau `LORAWAN_DEVICE_EUI` masih semua nol.
- `SendTxData()` sudah mengirim uplink ke FPort 2 setiap 60 detik.
- Payload memakai **mekanisme dummy seperti node2**:
  - sensor ID bergantian `1..5`
  - `val1`/`val2` berubah setiap uplink
  - `v_bus` dummy `3.20..3.39 V`
  - `i_bus` dummy `8.0..19.9 mA`
  Ini hanya untuk menguji decoder, dashboard, dan alur uplink. Sensor nyata
  (BME688/PMS/CO2/H2S/INA226) belum diporting. Hook penggantinya ada di
  `SendTxData_Sensor` pada `LoRaWAN/App/lora_app.c`.

## 2. Isi se-identity.h

Edit `LoRaWAN/App/se-identity.h`. Untuk LoRaWAN 1.0.4 OTAA, yang wajib diisi:

```c
/* Ini hanya contoh format. Ganti dengan nilai device Anda. */
#define LORAWAN_DEVICE_EUI   01,02,03,04,05,06,07,08
#define LORAWAN_JOIN_EUI     10,11,12,13,14,15,16,17
#define LORAWAN_APP_KEY      00,01,02,03,04,05,06,07,
                             08,09,0A,0B,0C,0D,0E,0F
```

Konversi angka 64-bit dari kode Arduino ke urutan byte: tulis dari byte paling
kiri (paling signifikan). Contoh DevEUI `0x737FA3925C5C2BBA` menjadi
`73,7F,A3,92,5C,5C,2B,BA`. Isi `LORAWAN_APP_KEY` dengan AppKey dari
ChirpStack, bukan contoh di atas.

Catatan:
- Format EUI dan key di STM32 adalah **big endian**, sama seperti yang
  ditampilkan ChirpStack.
- `LORAWAN_APP_KEY` adalah root key yang dipakai untuk join pada 1.0.4.
- `LORAWAN_GEN_APP_KEY` tidak dipakai untuk join 1.0.4. Boleh disamakan dengan
  `LORAWAN_APP_KEY` atau dibiarkan nol.
- `LORAWAN_NWK_S_KEY` dan `LORAWAN_APP_S_KEY` tidak dipakai untuk OTAA.
- Kalau sudah pernah join lalu key/DevEUI diganti, lakukan **full chip erase**
  agar session lama di flash (alamat `0x0803F000`) tidak dipakai lagi.

## 3. Device profile di ChirpStack

Buat device profile:

| Setting | Nilai |
|---|---|
| MAC version | LoRaWAN 1.0.4 |
| Regional parameters | RP002-1.0.3 |
| Region | AS923 atau AS923-2, **harus sama dengan gateway** |
| Activation | OTAA |
| Class | A |
| FPort | 2 |

Lalu daftarkan device dengan DevEUI, JoinEUI, dan AppKey yang sama seperti di
`se-identity.h`.

### Pilih sub-band AS923 dengan benar

Di `LoRaWAN/App/lora_app.h`:

```c
#define LORAWAN_AS923_GROUP  1
```

- `1` = AS923 / AS923-1, kanal 923.2 MHz dan 923.4 MHz.
  Pilih region **AS923** di ChirpStack.
- `2` = AS923-2, kanal 921.4 MHz dan 921.6 MHz.
  Pilih region **AS923-2** di ChirpStack. Ini yang umum dipakai di Indonesia.

Jangan mencampur AS923-1 di node dengan AS923-2 di gateway/ChirpStack.

## 4. Decoder payload

Payload 9 byte:

| Byte | Isi |
|---|---|
| 0 | sensor ID |
| 1..2 | val1, int16 big endian |
| 3..4 | val2, uint16 big endian |
| 5..6 | tegangan suplai, V x 100 |
| 7..8 | arus, mA x 10, int16 big endian |

Sensor ID: `0 = none`, `1 = BME688`, `2 = CO I2C`, `3 = PMS7003T`,
`4 = CO2 UART`, `5 = H2S SEN0568`.

Salin `chirpstack/decoder.js` ke tab **Device Profile > Codec** di
ChirpStack (fungsi `decodeUplink`).

## 5. Build dan flash

1. Buka project `node1` di STM32CubeIDE.
2. Isi `se-identity.h`.
3. Build project.
4. Flash ke E77.
5. Kalau berganti key/DevEUI, erase seluruh flash dahulu.
6. Hubungkan antena sebelum menyalakan radio.

Catatan: konfigurasi HSE/LSE, RTC, ADC, USART2, dan RF switch sudah ada
langsung di source. Jangan menjalankan **Generate Code** dari `node1.ioc`
tanpa menyamakan konfigurasi tersebut terlebih dahulu, karena file `.ioc`
belum disinkronkan dengan sumber yang sudah diperbaiki.

Hasil build terakhir juga tersedia di:

- `Debug/node1.elf`
- `Debug/node1.hex`
- `Debug/node1.bin`

UART log ada di USART2:
- `PA2 = TX`
- `PA3 = RX`
- Baud rate `115200 8N1`

## 6. Cek keberhasilan

Di serial log seharusnya terlihat:

```text
Event received: RESET
...
Event received: JOINED
...
Uplink #0: id=1 val1=... val2=... vbus=320 i=80
Event received: TXDONE
Transmission done, status=...
```

Uplink berikutnya akan memakai `id=2`, lalu `id=3`, dan seterusnya sampai
`id=5`, kemudian kembali ke `id=1`.

Di ChirpStack:
- **LoRaWAN frames** harus menunjukkan Join Request lalu Join Accept.
- **Events** device harus menampilkan join.
- **Uplink** akan masuk setiap 60 detik di FPort 2.

## 7. Troubleshooting

- **Tidak ada Join Request sama sekali**
  - Pastikan antena terpasang.
  - Pastikan gateway dan node memakai sub-band AS923 yang sama.
  - Cek polaritas RF switch. Untuk batch E77 lama, coba
    `E77_RF_TXEN_ACTIVE_HIGH = 0`.
  - Pastikan modul yang dipakai mendukung band yang dipilih. E77-900M22S
    mendukung AS923; E77-400M22S hanya 410-510 MHz dan tidak bisa AS923.
- **Join Request terkirim tapi Join Accept tidak diterima**
  - DevEUI/JoinEUI/AppKey harus sama persis dengan ChirpStack.
  - Coba full chip erase, lalu join ulang.
  - Cek region dan regional parameters di device profile.
- **Join sukses lalu berhenti setelah reboot**
  - Firmware sekarang memakai session yang tersimpan di flash. Kalau session
    dianggap tidak valid oleh server, erase flash dan join ulang.
- **Serial log tidak keluar**
  - Pastikan USB-TTL terhubung ke PA2/PA3 dan ground bersama.
  - Pastikan baud rate 115200.
