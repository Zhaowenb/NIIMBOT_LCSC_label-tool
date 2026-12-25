# Third-party components

`niimprint/printer.py` and `niimprint/packet.py` are copied without changes from
https://github.com/niimbot/niimprintx (main, retrieved 2026-11-06).
MIT license: `research/LICENSE`. The application uses its transport, packet
encoder and print commands, with bounded job handling in `printing.py`.

B1 V4 task ordering and payload variants follow the published protocol reference:
https://github.com/eigger/hass-niimbot/blob/master/docs/printing.md .
Reference source and license are retained under `research/hass-niimbot/`.

QR image decoding uses jsQR (Apache-2.0), distributed in `static/jsQR.js`.
Phone photo decoding uses a complementary local pipeline: ZXing-C++ fast pass,
OpenCV WeChatQRCode, then OpenCV localization/print repair with ZXing and ZBar.
WeChatQRCode comes from the open-source WeChat QR project with local models.
Model source: https://github.com/opencv/opencv_3rdparty/tree/wechat_qrcode_20210119
Module documentation: https://docs.opencv.org/5.0/extra_modules/wechat_qrcode.html
ZXing-C++ remains a fallback for difficult print patterns and Data Matrix codes.
Python dependencies are installed in `vendor/` with their distribution licenses.

Official NIIMBOT paper metadata: `research/official-paper.json`, obtained using
barcode `031425063` read from the connected B1 through upstream GET_RFID.
Official endpoint: https://print.niimbot.com/api/template/getCloudTemplateByOneCode
Official device list: https://oss-print.niimbot.com/public_resources/static_resources/devices.json
