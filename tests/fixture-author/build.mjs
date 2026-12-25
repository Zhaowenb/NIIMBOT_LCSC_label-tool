import fs from 'node:fs/promises';
import {Workbook,SpreadsheetFile} from '@oai/artifact-tool';
const workbook=Workbook.create();
const bom=workbook.worksheets.add('EasyEDA');
bom.getRange('A1:F4').values=[
 ['LCSC Part #','Manufacturer Part','Footprint','Quantity','Designator','Value'],
 ['C25804','0603WAF1002T5E','R0603',2,'R1,R2','10k'],
 ['C14663','CC0603KRX7R9BB104','C0603',1,'C1','100nF'],
 ['C844890','TNPW060310K0BEEA','R0603',1,'R3','10k'],
];
const receipt=workbook.worksheets.add('LCSC');
receipt.getRange('A1:E3').values=[['商品编号','商品型号','商品封装','采购数量','订单号'],['C25804','0603WAF1002T5E','0603',100,'TEST_ORDER_1'],['C14663','CC0603KRX7R9BB104','0603',30,'TEST_ORDER_1']];
for(const s of [bom,receipt]){s.showGridLines=false;s.getUsedRange().format.font.name='Arial';s.getUsedRange().format.font.size=10;s.getUsedRange().format.autofitColumns();s.getUsedRange().format.rowHeight=22;s.getRange('A1:F1').format.font.bold=true;}
workbook.recalculate();
const result=await SpreadsheetFile.exportXlsx(workbook);
await result.save('D:/patent/niimbot-label-tool/tests/exports-fixture.xlsx');
console.log((await workbook.inspect({kind:'table',range:'EasyEDA!A1:F4',include:'values',tableMaxRows:4,tableMaxCols:6,maxChars:1800})).ndjson);
const image=await workbook.render({sheetName:'EasyEDA',range:'A1:F4',scale:1.5});
await fs.writeFile('D:/patent/niimbot-label-tool/tests/fixture-preview.png',new Uint8Array(await image.arrayBuffer()));
