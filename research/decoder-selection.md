# QR decoder selection — 2026-11-06

Scope: phone browser takes a bag photo, Windows computer decodes it locally.
No claim is made that any single library is universally best or equivalent to
the current WeChat application.

## Measured comparison

Frozen inputs and SHA-256 hashes are in `decoder-benchmark.json`.
Three real component-bag photos are used; one is a reduced copy of an earlier
failed phone photo. Each case runs three times and is checked against the exact
expected product code, rather than counting arbitrary detected text as success.

| Method | C5137501 | C7419421 (reduced failure sample) | C18186127 (full phone photo) |
|---|---|---|---|
| ZXing-C++ direct | pass | fail | fail |
| ZBar direct (Windows pyzbar distribution) | pass | fail | fail |
| OpenCV QRCodeDetector direct | fail | fail | fail |
| OpenCV WeChat model (2000px, native retry) | pass | fail | fail |
| Local complementary pipeline | pass | pass | pass |

The successful pipeline's median decoding times were 281, 204 and 1032 ms,
excluding phone image upload and LCSC queries. These three photos are regression
cases, not a statistically meaningful global accuracy benchmark. Windows pyzbar
bundles its own ZBar DLL; this result does not characterize all modern ZBar builds.

Chosen implementation: try ZXing-C++ first; use the WeChat open-source model as a
complementary detector/decoder; use local QR localization and ink-gap repair,
then try both ZXing and ZBar. C7419421 was recovered by ZXing after repair;
C18186127 was recovered by ZBar after repair. A single-brand switch would have
missed this complementary behavior.

## Other candidates researched, not benchmarked here

- QReader: YOLOv8-based QR detector plus Pyzbar decoder with preprocessing. It is
  not a wholly new decoding core. It adds model/runtime dependencies; accuracy
  on these bags has not been measured, so it is not ranked below the chosen path.
- Google ML Kit: native Android/iOS on-device barcode API. It is not a drop-in
  library for the current Windows backend / ordinary mobile website.
- Dynamsoft and Scandit: commercial web/native scanning SDKs with license setup.
  Their documentation supports browser-camera integration; their superiority on
  these samples has not been tested. No account, trial agreement or purchase was
  initiated, and no user photo was uploaded to a third-party demo.

Primary sources:

- https://github.com/zxing-cpp/zxing-cpp
- https://github.com/opencv/opencv_contrib/tree/4.x/modules/wechat_qrcode
- https://github.com/opencv/opencv_3rdparty/tree/wechat_qrcode_20210119
- https://github.com/NaturalHistoryMuseum/pyzbar
- https://github.com/mchehab/zbar
- https://github.com/Eric-Canas/QReader
- https://developers.google.com/ml-kit/vision/barcode-scanning
- https://www.dynamsoft.com/barcode-reader/docs/web/programming/javascript/user-guide/
- https://docs.scandit.com/sdks/web/barcode-capture/get-started/
