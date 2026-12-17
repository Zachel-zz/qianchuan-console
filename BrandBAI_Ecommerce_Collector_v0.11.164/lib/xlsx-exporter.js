(function attachXlsxExporter(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiXlsxExporter = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildXlsxExporter() {
  "use strict";

  function xmlEscape(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&apos;");
  }

  const CRC_TABLE = (() => {
    const table = new Uint32Array(256);
    for (let index = 0; index < 256; index += 1) {
      let value = index;
      for (let bit = 0; bit < 8; bit += 1) {
        value = (value & 1) ? (0xEDB88320 ^ (value >>> 1)) : (value >>> 1);
      }
      table[index] = value >>> 0;
    }
    return table;
  })();

  function crc32(bytes) {
    let value = 0xFFFFFFFF;
    for (const byte of bytes) value = CRC_TABLE[(value ^ byte) & 0xFF] ^ (value >>> 8);
    return (value ^ 0xFFFFFFFF) >>> 0;
  }

  function littleEndian16(value) {
    return Uint8Array.of(value & 0xFF, (value >>> 8) & 0xFF);
  }

  function littleEndian32(value) {
    return Uint8Array.of(
      value & 0xFF,
      (value >>> 8) & 0xFF,
      (value >>> 16) & 0xFF,
      (value >>> 24) & 0xFF
    );
  }

  function concatenate(parts) {
    const length = parts.reduce((sum, part) => sum + part.length, 0);
    const output = new Uint8Array(length);
    let offset = 0;
    for (const part of parts) {
      output.set(part, offset);
      offset += part.length;
    }
    return output;
  }

  function dosDateTime(date = new Date()) {
    const year = Math.max(1980, date.getFullYear());
    return {
      date: ((year - 1980) << 9) | ((date.getMonth() + 1) << 5) | date.getDate(),
      time: (date.getHours() << 11) | (date.getMinutes() << 5) | Math.floor(date.getSeconds() / 2)
    };
  }

  function createStoredZip(entries, mimeType) {
    const encoder = new TextEncoder();
    const localParts = [];
    const centralParts = [];
    let localOffset = 0;
    const timestamp = dosDateTime();
    for (const entry of entries) {
      const name = encoder.encode(entry.name);
      const data = typeof entry.data === "string" ? encoder.encode(entry.data) : entry.data;
      const crc = crc32(data);
      const localHeader = concatenate([
        littleEndian32(0x04034B50),
        littleEndian16(20),
        littleEndian16(0x0800),
        littleEndian16(0),
        littleEndian16(timestamp.time),
        littleEndian16(timestamp.date),
        littleEndian32(crc),
        littleEndian32(data.length),
        littleEndian32(data.length),
        littleEndian16(name.length),
        littleEndian16(0),
        name
      ]);
      localParts.push(localHeader, data);
      centralParts.push(concatenate([
        littleEndian32(0x02014B50),
        littleEndian16(20),
        littleEndian16(20),
        littleEndian16(0x0800),
        littleEndian16(0),
        littleEndian16(timestamp.time),
        littleEndian16(timestamp.date),
        littleEndian32(crc),
        littleEndian32(data.length),
        littleEndian32(data.length),
        littleEndian16(name.length),
        littleEndian16(0),
        littleEndian16(0),
        littleEndian16(0),
        littleEndian16(0),
        littleEndian32(0),
        littleEndian32(localOffset),
        name
      ]));
      localOffset += localHeader.length + data.length;
    }
    const centralDirectory = concatenate(centralParts);
    const end = concatenate([
      littleEndian32(0x06054B50),
      littleEndian16(0),
      littleEndian16(0),
      littleEndian16(entries.length),
      littleEndian16(entries.length),
      littleEndian32(centralDirectory.length),
      littleEndian32(localOffset),
      littleEndian16(0)
    ]);
    return new Blob([...localParts, centralDirectory, end], { type: mimeType });
  }

  function columnName(index) {
    let value = index + 1;
    let output = "";
    while (value > 0) {
      value -= 1;
      output = String.fromCharCode(65 + (value % 26)) + output;
      value = Math.floor(value / 26);
    }
    return output;
  }

  function cellXml(value, rowIndex, columnIndex, styleIndex) {
    const ref = `${columnName(columnIndex)}${rowIndex + 1}`;
    const style = styleIndex ? ` s="${styleIndex}"` : "";
    if (typeof value === "number" && Number.isFinite(value)) {
      return `<c r="${ref}"${style}><v>${value}</v></c>`;
    }
    const text = String(value === null || value === undefined ? "" : value);
    const preserve = /^\s|\s$|\n/.test(text) ? ' xml:space="preserve"' : "";
    return `<c r="${ref}" t="inlineStr"${style}><is><t${preserve}>${xmlEscape(text)}</t></is></c>`;
  }

  function worksheetXml(sheet) {
    const rows = Array.isArray(sheet.rows) ? sheet.rows : [];
    const widths = Array.isArray(sheet.widths) ? sheet.widths : [];
    const textColumns = new Set(Array.isArray(sheet.textColumns) ? sheet.textColumns : []);
    const noWrapTextColumns = new Set(Array.isArray(sheet.noWrapTextColumns) ? sheet.noWrapTextColumns : []);
    const columns = widths.length
      ? `<cols>${widths.map((width, index) => `<col min="${index + 1}" max="${index + 1}" width="${width}" customWidth="1"/>`).join("")}</cols>`
      : "";
    const rowXml = rows.map((row, rowIndex) => {
      const cells = row.map((value, columnIndex) => {
        const styleIndex = rowIndex === 0 && sheet.header !== false
          ? 1
          : noWrapTextColumns.has(columnIndex) ? 3
            : textColumns.has(columnIndex) ? 2 : 0;
        return cellXml(value, rowIndex, columnIndex, styleIndex);
      }).join("");
      return `<row r="${rowIndex + 1}">${cells}</row>`;
    }).join("");
    const maxColumns = rows.reduce((max, row) => Math.max(max, row.length), 1);
    const autoFilter = sheet.autoFilter !== false && rows.length
      ? `<autoFilter ref="A1:${columnName(maxColumns - 1)}${rows.length}"/>`
      : "";
    const freeze = sheet.freezeHeader === false
      ? ""
      : '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>';
    return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">${freeze}<sheetFormatPr defaultRowHeight="18"/>${columns}<sheetData>${rowXml}</sheetData>${autoFilter}</worksheet>`;
  }

  function contentTypesXml(sheetCount) {
    const sheets = Array.from({ length: sheetCount }, (_unused, index) =>
      `<Override PartName="/xl/worksheets/sheet${index + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>`
    ).join("");
    return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
  <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
  <Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>${sheets}
</Types>`;
  }

  function workbookXml(sheets) {
    const entries = sheets.map((sheet, index) =>
      `<sheet name="${xmlEscape(sheet.name || `Sheet${index + 1}`)}" sheetId="${index + 1}" r:id="rId${index + 1}"/>`
    ).join("");
    return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>${entries}</sheets></workbook>`;
  }

  function workbookRelationshipsXml(sheetCount) {
    const sheets = Array.from({ length: sheetCount }, (_unused, index) =>
      `<Relationship Id="rId${index + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet${index + 1}.xml"/>`
    ).join("");
    return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">${sheets}<Relationship Id="rId${sheetCount + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>`;
  }

  const ROOT_RELS = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
  <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>`;

  const STYLES = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <fonts count="2"><font><sz val="10"/><name val="Microsoft YaHei"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="10"/><name val="Microsoft YaHei"/></font></fonts>
  <fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF1C3D5A"/><bgColor indexed="64"/></patternFill></fill></fills>
  <borders count="2"><border/><border><left style="thin"><color rgb="FFD8DEE8"/></left><right style="thin"><color rgb="FFD8DEE8"/></right><top style="thin"><color rgb="FFD8DEE8"/></top><bottom style="thin"><color rgb="FFD8DEE8"/></bottom><diagonal/></border></borders>
  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
  <cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0"><alignment vertical="top" wrapText="1"/></xf><xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf><xf numFmtId="49" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1"><alignment vertical="top" wrapText="1"/></xf><xf numFmtId="49" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyAlignment="1"><alignment vertical="top" wrapText="0"/></xf></cellXfs>
  <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>`;

  function corePropertiesXml(title) {
    const now = new Date().toISOString();
    return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>${xmlEscape(title)}</dc:title><dc:creator>布兰德老白 BrandBAI</dc:creator><cp:lastModifiedBy>布兰德老白 BrandBAI</cp:lastModifiedBy><dcterms:created xsi:type="dcterms:W3CDTF">${now}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">${now}</dcterms:modified></cp:coreProperties>`;
  }

  function appPropertiesXml(sheets) {
    return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"><Application>BrandBAI Collection Master</Application><TitlesOfParts><vt:vector size="${sheets.length}" baseType="lpstr">${sheets.map((sheet) => `<vt:lpstr>${xmlEscape(sheet.name)}</vt:lpstr>`).join("")}</vt:vector></TitlesOfParts></Properties>`;
  }

  async function buildWorkbook(sheets, options = {}) {
    if (!Array.isArray(sheets) || !sheets.length) throw new Error("至少需要一个工作表");
    const entries = [
      { name: "[Content_Types].xml", data: contentTypesXml(sheets.length) },
      { name: "_rels/.rels", data: ROOT_RELS },
      { name: "docProps/core.xml", data: corePropertiesXml(options.title || "BrandBAI 抖音评论下载") },
      { name: "docProps/app.xml", data: appPropertiesXml(sheets) },
      { name: "xl/workbook.xml", data: workbookXml(sheets) },
      { name: "xl/styles.xml", data: STYLES },
      { name: "xl/_rels/workbook.xml.rels", data: workbookRelationshipsXml(sheets.length) }
    ];
    sheets.forEach((sheet, index) => entries.push({
      name: `xl/worksheets/sheet${index + 1}.xml`,
      data: worksheetXml(sheet)
    }));
    return createStoredZip(entries, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
  }

  return { buildWorkbook, columnName, createStoredZip, crc32, xmlEscape };
});
