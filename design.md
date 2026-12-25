# B1 component label tool

Phone browser scans the QR payload and sends it to the PC.
PC extracts pc, queries LCSC and returns a three-line preview.
Only rating, package/material and LCSC code appear on the label.
Default output: four identical stickers per scan, with duplicate-scan debounce.

Label: 25 x 15 mm, initial raster 200 x 120 at approximately 203 dpi.
Font: Arial 22 px; three centered lines.
Paper profile T25*15/2L2R-920: physical row/column arrangement and gaps require calibration; do not assume a 50 mm print width.

Printing starts after explicit preview confirmation by default.
Automatic printing can be enabled after calibration.
Cache only normalized label fields and product code; do not persist order or bag quantity.
Missing fields require review instead of guessed electrical ratings.
