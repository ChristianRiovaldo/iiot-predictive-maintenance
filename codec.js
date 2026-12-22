/**
 * ChirpStack v4 JavaScript Uplink Codec (9-byte Payload)
 * Proyek: Node Sensor IIoT ESP32-C6 + STM32WLE5
 *
 * Struktur payload (9 byte, tanpa header 0xAA 0x55 dan tanpa CRC-8):
 *   bytes[0]    : sensor_id (uint8)
 *   bytes[1..2] : val1      (int16 big-endian)
 *   bytes[3..4] : val2      (uint16 big-endian)
 *   bytes[5..6] : v_bus     (uint16 big-endian, V * 100 dari INA226)
 *   bytes[7..8] : i_bus     (int16 big-endian, mA * 10 dari INA226)
 *
 * Pemetaan sensor_id:
 *   1 = BME688      -> temperature (val1/10 C), humidity (val2/10 %)
 *   2 = CO_I2C      -> co_ppm (val1/10 ppm)
 *   3 = PMS7003T    -> pm2_5 (val1 ug/m3), pm10 (val2 ug/m3)
 *   4 = CO2_UART    -> co2_ppm (val1 ppm)
 *   5 = H2S_SEN0568 -> h2s_ppm (val1/100 ppm), h2s_voltage (val2/100 V)
 *   6 = CH4         -> ch4_ppm (val1 ppm), ch4_voltage (val2/100 V)
 *   7 = LPG         -> lpg_ppm (val1 ppm), lpg_voltage (val2/100 V)
 */

function decodeUplink(input) {
  if (!input || !Array.isArray(input.bytes)) {
    return {
      errors: ["Input payload tidak valid"]
    };
  }

  const bytes = input.bytes;

  if (bytes.length !== 9) {
    return {
      errors: ["Panjang payload harus 9 byte (diterima " + bytes.length + " byte)"]
    };
  }

  const sensorId = bytes[0];

  // val1: int16 big-endian
  let val1 = (bytes[1] << 8) | bytes[2];
  if (val1 & 0x8000) {
    val1 -= 0x10000;
  }

  // val2: uint16 big-endian
  const val2 = (bytes[3] << 8) | bytes[4];

  // Vbus: uint16 big-endian (V * 100)
  const vBus = ((bytes[5] << 8) | bytes[6]) / 100.0;

  // Ibus: int16 big-endian (mA * 10)
  let rawIbus = (bytes[7] << 8) | bytes[8];
  if (rawIbus & 0x8000) {
    rawIbus -= 0x10000;
  }
  const iBus = rawIbus / 10.0;

  const data = {
    sensor_id: sensorId,
    v_bus: vBus,
    i_bus: iBus
  };

  switch (sensorId) {
    case 1: // BME688
      data.sensor_name = "BME688";
      data.temperature = val1 / 10.0;
      data.humidity = val2 / 10.0;
      break;

    case 2: // CO I2C (DFRobot SEN0466)
      data.sensor_name = "CO_I2C";
      data.co_ppm = val1 / 10.0;
      break;

    case 3: // PMS7003T
      data.sensor_name = "PMS7003T";
      data.pm2_5 = val1;
      data.pm10 = val2;
      break;

    case 4: // CO2 UART (MH-Z19B)
      data.sensor_name = "CO2_UART";
      data.co2_ppm = val1;
      break;

    case 5: // H2S Analog (SEN0568: 0.5-50 ppm, val1 = ppm * 100, val2 = Vout * 100)
      data.sensor_name = "H2S_SEN0568";
      data.h2s_ppm = val1 / 100.0;
      data.h2s_voltage = val2 / 100.0;
      break;

    case 6: // CH4 Analog (1-10000 ppm, val1 = ppm bulat, val2 = Vout * 100)
      data.sensor_name = "CH4";
      data.ch4_ppm = val1;
      data.ch4_voltage = val2 / 100.0;
      break;

    case 7: // LPG Analog (MQ-5, val1 = ppm bulat, val2 = Vout * 100)
      data.sensor_name = "LPG";
      data.lpg_ppm = val1;
      data.lpg_voltage = val2 / 100.0;
      break;

    default:
      data.sensor_name = "UNKNOWN";
      data.val1 = val1;
      data.val2 = val2;
      break;
  }

  return {
    data: data
  };
}
