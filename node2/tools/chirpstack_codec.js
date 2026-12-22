// ChirpStack device profile codec for node2 dummy sensor payload.
// Payload layout (9 bytes):
//   [0]    sensor_id (uint8)
//   [1..2] val1 (int16 big-endian)
//   [3..4] val2 (uint16 big-endian)
//   [5..6] voltage * 100 (uint16 big-endian)
//   [7..8] current_mA * 10 (int16 big-endian)
//
// Paste this file into:
// Device Profile -> Codec -> Custom JavaScript codec

function toHex(bytes) {
  var out = "";
  for (var i = 0; i < bytes.length; i++) {
    var h = bytes[i].toString(16);
    if (h.length < 2) h = "0" + h;
    out += h;
  }
  return out;
}

function decodeUplink(input) {
  var b = input.bytes || [];

  if (b.length < 9) {
    return {
      data: {
        fPort: input.fPort,
        hex: toHex(b),
        length: b.length
      },
      warnings: ["payload kurang dari 9 byte"],
      errors: []
    };
  }

  var sensorId = b[0];

  var val1 = (b[1] << 8) | b[2];
  if (val1 & 0x8000) val1 -= 0x10000;

  var val2 = (b[3] << 8) | b[4];

  var vBus = (b[5] << 8) | b[6];

  var iBus = (b[7] << 8) | b[8];
  if (iBus & 0x8000) iBus -= 0x10000;

  return {
    data: {
      sensor_id: sensorId,
      val1: val1,
      val2: val2,
      voltage_v: vBus / 100.0,
      current_ma: iBus / 10.0,
      fPort: input.fPort,
      hex: toHex(b),
      length: b.length
    },
    warnings: [],
    errors: []
  };
}
