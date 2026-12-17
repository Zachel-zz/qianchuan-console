(function attachStreamZip(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiStreamZip = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildStreamZip() {
  "use strict";

  const ZIP32_MAX = 0xffffffff;
  const encoder = new TextEncoder();
  const crcTable = new Uint32Array(256);
  for (let index = 0; index < 256; index += 1) {
    let value = index;
    for (let bit = 0; bit < 8; bit += 1) value = (value & 1) ? (0xedb88320 ^ (value >>> 1)) : (value >>> 1);
    crcTable[index] = value >>> 0;
  }

  function uint16(view, offset, value) { view.setUint16(offset, value, true); }
  function uint32(view, offset, value) { view.setUint32(offset, value >>> 0, true); }

  function dosDateTime(value = new Date()) {
    const date = value instanceof Date ? value : new Date(value);
    const safe = Number.isFinite(date.getTime()) ? date : new Date();
    const year = Math.max(1980, safe.getFullYear());
    return {
      date: ((year - 1980) << 9) | ((safe.getMonth() + 1) << 5) | safe.getDate(),
      time: (safe.getHours() << 11) | (safe.getMinutes() << 5) | Math.floor(safe.getSeconds() / 2)
    };
  }

  function updateCrc(crc, bytes) {
    let value = crc >>> 0;
    for (let index = 0; index < bytes.length; index += 1) value = crcTable[(value ^ bytes[index]) & 0xff] ^ (value >>> 8);
    return value >>> 0;
  }

  function localHeader(nameBytes, stamp) {
    const bytes = new Uint8Array(30 + nameBytes.length);
    const view = new DataView(bytes.buffer);
    uint32(view, 0, 0x04034b50);
    uint16(view, 4, 20);
    uint16(view, 6, 0x0808);
    uint16(view, 8, 0);
    uint16(view, 10, stamp.time);
    uint16(view, 12, stamp.date);
    uint16(view, 26, nameBytes.length);
    bytes.set(nameBytes, 30);
    return bytes;
  }

  function dataDescriptor(crc, size) {
    const bytes = new Uint8Array(16);
    const view = new DataView(bytes.buffer);
    uint32(view, 0, 0x08074b50);
    uint32(view, 4, crc);
    uint32(view, 8, size);
    uint32(view, 12, size);
    return bytes;
  }

  function centralHeader(entry) {
    const bytes = new Uint8Array(46 + entry.nameBytes.length);
    const view = new DataView(bytes.buffer);
    uint32(view, 0, 0x02014b50);
    uint16(view, 4, 20);
    uint16(view, 6, 20);
    uint16(view, 8, 0x0808);
    uint16(view, 10, 0);
    uint16(view, 12, entry.stamp.time);
    uint16(view, 14, entry.stamp.date);
    uint32(view, 16, entry.crc);
    uint32(view, 20, entry.size);
    uint32(view, 24, entry.size);
    uint16(view, 28, entry.nameBytes.length);
    uint32(view, 42, entry.offset);
    bytes.set(entry.nameBytes, 46);
    return bytes;
  }

  function endOfCentralDirectory(entryCount, centralSize, centralOffset) {
    const bytes = new Uint8Array(22);
    const view = new DataView(bytes.buffer);
    uint32(view, 0, 0x06054b50);
    uint16(view, 8, entryCount);
    uint16(view, 10, entryCount);
    uint32(view, 12, centralSize);
    uint32(view, 16, centralOffset);
    return bytes;
  }

  async function* bytesAsChunks(value) {
    yield value instanceof Uint8Array ? value : new Uint8Array(value || []);
  }

  class StoredZipWriter {
    constructor(sink) {
      if (!sink || typeof sink.write !== "function") throw new Error("ZIP 输出目标不可用");
      this.sink = sink;
      this.offset = 0;
      this.entries = [];
      this.closed = false;
    }

    async write(bytes) {
      const value = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
      if (this.offset + value.length > ZIP32_MAX) throw new Error("批次超过 ZIP 兼容容量上限，请减少所选作品后重试");
      await this.sink.write(value);
      this.offset += value.length;
    }

    async rollback(offset) {
      if (typeof this.sink.truncate !== "function" || typeof this.sink.seek !== "function") return false;
      await this.sink.truncate(offset);
      await this.sink.seek(offset);
      this.offset = offset;
      return true;
    }

    async add(name, chunks, options = {}) {
      if (this.closed) throw new Error("ZIP 已完成，不能继续写入");
      if (this.entries.length >= 65535) throw new Error("批次文件数超过 ZIP 兼容上限，请减少所选内容");
      const safeName = String(name || "").replaceAll("\\", "/").replace(/^\/+/, "");
      if (!safeName || safeName.includes("../")) throw new Error("ZIP 内部文件名无效");
      const nameBytes = encoder.encode(safeName);
      if (nameBytes.length > 65535) throw new Error("ZIP 内部文件名过长");
      const startOffset = this.offset;
      const stamp = dosDateTime(options.date || new Date());
      let size = 0;
      let crc = 0xffffffff;
      try {
        await this.write(localHeader(nameBytes, stamp));
        for await (const chunk of chunks) {
          const bytes = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk || []);
          if (!bytes.length) continue;
          size += bytes.length;
          if (size > ZIP32_MAX) throw new Error(`单个文件超过 ZIP 兼容容量上限：${safeName}`);
          crc = updateCrc(crc, bytes);
          await this.write(bytes);
          if (typeof options.onChunk === "function") options.onChunk(bytes.length, size);
        }
        crc = (crc ^ 0xffffffff) >>> 0;
        await this.write(dataDescriptor(crc, size));
        this.entries.push({ name: safeName, nameBytes, offset: startOffset, stamp, crc, size });
        return { name: safeName, size, crc };
      } catch (error) {
        const rolledBack = await this.rollback(startOffset).catch(() => false);
        if (!rolledBack) throw new Error(`写入 ZIP 失败且无法回退：${error?.message || error}`);
        throw error;
      }
    }

    async addBytes(name, bytes, options = {}) {
      return this.add(name, bytesAsChunks(bytes), options);
    }

    async close() {
      if (this.closed) return { entries: this.entries.length, size: this.offset };
      const centralOffset = this.offset;
      for (const entry of this.entries) await this.write(centralHeader(entry));
      const centralSize = this.offset - centralOffset;
      await this.write(endOfCentralDirectory(this.entries.length, centralSize, centralOffset));
      this.closed = true;
      if (typeof this.sink.close === "function") await this.sink.close();
      return { entries: this.entries.length, size: this.offset };
    }
  }

  return { StoredZipWriter, ZIP32_MAX, bytesAsChunks, dosDateTime, updateCrc };
});
