// ChirpStack v4 payload decoder for node1.
//
// Payload (9 bytes, big endian):
//   [0]     sensor ID
//   [1..2]  val1  (int16)
//   [3..4]  val2  (uint16)
//   [5..6]  supply voltage, V * 100
//   [7..8]  current, mA * 10 (int16)
//
// Sensor IDs:
//   0 = none, 1 = BME688, 2 = CO I2C, 3 = PMS7003T,
//   4 = CO2 UART, 5 = H2S SEN0568

function toInt16(msb, lsb) {
  var value = ((msb & 0xff) << 8) | (lsb & 0xff);
  return value >= 0x8000 ? value - 0x10000 : value;
}

function decodeUplink(input) {
  var bytes = input.bytes;

  if (!bytes || bytes.length !== 9) {
    return {
      data: {},
      warnings: [],
      errors: ["node1 payload must be exactly 9 bytes"]
    };
  }

  var sensorId = bytes[0];
  var val1 = toInt16(bytes[1], bytes[2]);
  var val2 = ((bytes[3] & 0xff) << 8) | (bytes[4] & 0xff);
  var supplyVoltage = (((bytes[5] & 0xff) << 8) | (bytes[6] & 0xff)) / 100.0;
  var currentMa = toInt16(bytes[7], bytes[8]) / 10.0;

  var names = {
    0: "none",
    1: "bme688",
    2: "co_i2c",
    3: "pms7003t",
    4: "co2_uart",
    5: "h2s_sen0568"
  };

  var data = {
    sensor_id: sensorId,
    sensor: names[sensorId] || "unknown",
    val1: val1,
    val2: val2,
    supply_voltage_v: supplyVoltage,
    current_ma: currentMa
  };

  switch (sensorId) {
    case 1:
      data.temperature_c = val1 / 10.0;
      data.humidity_pct = val2 / 10.0;
      break;
    case 2:
      data.co_ppm = val1 / 10.0;
      break;
    case 3:
      data.pm2_5_ugm3 = val1;
      data.pm10_ugm3 = val2;
      break;
    case 4:
      data.co2_ppm = val1;
      break;
    case 5:
      data.h2s_adc_raw = val1;
      data.h2s_voltage_v = val2 / 100.0;
      break;
    default:
      break;
  }

  return {
    data: data,
    warnings: [],
    errors: []
  };
}
