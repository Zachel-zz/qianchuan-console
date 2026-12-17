(function attachMediaInspection(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiMediaInspection = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildMediaInspection() {
  "use strict";

  function asBytes(value) {
    return value instanceof Uint8Array ? value : new Uint8Array(value || []);
  }

  function u16be(bytes, offset) {
    return (bytes[offset] << 8) | bytes[offset + 1];
  }

  function u16le(bytes, offset) {
    return bytes[offset] | (bytes[offset + 1] << 8);
  }

  function u24le(bytes, offset) {
    return bytes[offset] | (bytes[offset + 1] << 8) | (bytes[offset + 2] << 16);
  }

  function u32be(bytes, offset) {
    return ((bytes[offset] * 0x1000000) + (bytes[offset + 1] << 16) + (bytes[offset + 2] << 8) + bytes[offset + 3]) >>> 0;
  }

  function u32le(bytes, offset) {
    return (bytes[offset] + (bytes[offset + 1] * 0x100) + (bytes[offset + 2] * 0x10000) + (bytes[offset + 3] * 0x1000000)) >>> 0;
  }

  function ascii(bytes, offset, length) {
    return String.fromCharCode(...bytes.slice(offset, offset + length));
  }

  function jpegDimensions(bytes) {
    if (bytes.length < 4 || bytes[0] !== 0xff || bytes[1] !== 0xd8) return null;
    let offset = 2;
    while (offset + 8 < bytes.length) {
      if (bytes[offset] !== 0xff) {
        offset += 1;
        continue;
      }
      const marker = bytes[offset + 1];
      offset += 2;
      if (marker === 0xd8 || marker === 0xd9 || marker === 0x01 || (marker >= 0xd0 && marker <= 0xd7)) continue;
      if (offset + 2 > bytes.length) return null;
      const segmentLength = u16be(bytes, offset);
      if (segmentLength < 2 || offset + segmentLength > bytes.length) return null;
      if ([0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf].includes(marker)) {
        if (segmentLength < 7) return null;
        const height = u16be(bytes, offset + 3);
        const width = u16be(bytes, offset + 5);
        return width && height ? { format: "jpeg", width, height } : null;
      }
      offset += segmentLength;
    }
    return null;
  }

  function webpDimensions(bytes) {
    if (bytes.length < 30 || ascii(bytes, 0, 4) !== "RIFF" || ascii(bytes, 8, 4) !== "WEBP") return null;
    const kind = ascii(bytes, 12, 4);
    if (kind === "VP8X") {
      return { format: "webp", width: u24le(bytes, 24) + 1, height: u24le(bytes, 27) + 1 };
    }
    if (kind === "VP8L" && bytes[20] === 0x2f) {
      const width = 1 + (bytes[21] | ((bytes[22] & 0x3f) << 8));
      const height = 1 + ((bytes[22] >> 6) | (bytes[23] << 2) | ((bytes[24] & 0x0f) << 10));
      return { format: "webp", width, height };
    }
    if (kind === "VP8 " && bytes[23] === 0x9d && bytes[24] === 0x01 && bytes[25] === 0x2a) {
      return { format: "webp", width: u16le(bytes, 26) & 0x3fff, height: u16le(bytes, 28) & 0x3fff };
    }
    return null;
  }

  function imageDimensions(value) {
    const bytes = asBytes(value);
    if (bytes.length >= 24
      && bytes[0] === 0x89 && ascii(bytes, 1, 3) === "PNG"
      && ascii(bytes, 12, 4) === "IHDR") {
      const width = u32be(bytes, 16);
      const height = u32be(bytes, 20);
      return width && height ? { format: "png", width, height } : null;
    }
    if (bytes.length >= 10 && (ascii(bytes, 0, 6) === "GIF87a" || ascii(bytes, 0, 6) === "GIF89a")) {
      const width = u16le(bytes, 6);
      const height = u16le(bytes, 8);
      return width && height ? { format: "gif", width, height } : null;
    }
    return jpegDimensions(bytes) || webpDimensions(bytes);
  }

  function startsWith(bytes, values, offset = 0) {
    return values.every((value, index) => bytes[offset + index] === value);
  }

  function isoFileType(bytes) {
    const imageBrands = new Set(["avif", "avis", "mif1", "msf1", "heic", "heix", "hevc", "hevx"]);
    const audioBrands = new Set(["m4a ", "m4b ", "m4p ", "f4a "]);
    const videoBrands = new Set([
      "isom", "iso2", "iso3", "iso4", "iso5", "iso6", "iso8", "iso9",
      "mp41", "mp42", "avc1", "dash", "m4v ", "m4vh", "f4v ", "3gp4", "3gp5", "qt  "
    ]);
    const leadingBoxTypes = new Set(["free", "skip", "wide", "uuid"]);
    const limit = Math.min(bytes.length, 4096);
    let offset = 0;
    while (offset + 8 <= limit) {
      let size = u32be(bytes, offset);
      const type = ascii(bytes, offset + 4, 4);
      let headerSize = 8;
      if (size === 1) {
        if (offset + 16 > limit) return null;
        const high = u32be(bytes, offset + 8);
        const low = u32be(bytes, offset + 12);
        if (high !== 0) return null;
        size = low;
        headerSize = 16;
      }
      if (size === 0) size = limit - offset;
      if (size < headerSize || offset + size > limit) return null;
      if (type === "ftyp") {
        if (size < headerSize + 8) return null;
        const brands = [ascii(bytes, offset + headerSize, 4)];
        for (let cursor = offset + headerSize + 8; cursor + 4 <= offset + size; cursor += 4) {
          brands.push(ascii(bytes, cursor, 4));
        }
        const normalized = brands.map((brand) => brand.toLowerCase());
        const imageBrand = normalized.find((brand) => imageBrands.has(brand));
        if (imageBrand) {
          return {
            kind: "image",
            format: imageBrand.startsWith("av") ? "avif" : "heif",
            extension: imageBrand.startsWith("av") ? "avif" : "heic"
          };
        }
        if (normalized.some((brand) => audioBrands.has(brand))) {
          return { kind: "audio", format: "mp4-audio", extension: "m4a" };
        }
        const videoBrand = normalized.find((brand) => videoBrands.has(brand));
        if (videoBrand) {
          return {
            kind: "video",
            format: videoBrand === "qt  " ? "quicktime" : "mp4",
            extension: videoBrand === "qt  " ? "mov" : "mp4"
          };
        }
        return null;
      }
      if (!leadingBoxTypes.has(type)) return null;
      if (type === "uuid" && size < 24) return null;
      offset += size;
    }
    return null;
  }

  function videoDimensions(value) {
    const bytes = asBytes(value);
    for (let typeOffset = 4; typeOffset + 4 <= bytes.length; typeOffset += 1) {
      if (ascii(bytes, typeOffset, 4) !== "tkhd") continue;
      const boxOffset = typeOffset - 4;
      let size = u32be(bytes, boxOffset);
      if (size === 1) {
        if (boxOffset + 16 > bytes.length || u32be(bytes, boxOffset + 8) !== 0) continue;
        size = u32be(bytes, boxOffset + 12);
      }
      if (size < 40 || boxOffset + size > bytes.length) continue;
      const boxEnd = boxOffset + size;
      const width = Math.round(u32be(bytes, boxEnd - 8) / 65536);
      const height = Math.round(u32be(bytes, boxEnd - 4) / 65536);
      if (width > 0 && width <= 16384 && height > 0 && height <= 16384) {
        return { format: "mp4", width, height };
      }
    }
    return null;
  }

  function createVideoDimensionScanner(options = {}) {
    const overlapBytes = Math.max(512, Math.min(65536, Number(options.overlapBytes || 4096)));
    let tail = new Uint8Array();
    let dimensions = null;
    return {
      push(value) {
        if (dimensions) return dimensions;
        const bytes = asBytes(value);
        if (!bytes.length) return null;
        const window = new Uint8Array(tail.length + bytes.length);
        window.set(tail, 0);
        window.set(bytes, tail.length);
        dimensions = videoDimensions(window);
        if (!dimensions) tail = window.slice(Math.max(0, window.length - overlapBytes));
        return dimensions;
      },
      result() {
        return dimensions;
      }
    };
  }

  function signatureForExpectedKind(signature, expectedKind) {
    if (!signature || !expectedKind || signature.kind === expectedKind) return signature;
    return signature;
  }

  function validId3Header(bytes) {
    return bytes.length >= 10
      && ascii(bytes, 0, 3) === "ID3"
      && bytes[3] !== 0xff
      && bytes[4] !== 0xff
      && (bytes[6] & 0x80) === 0
      && (bytes[7] & 0x80) === 0
      && (bytes[8] & 0x80) === 0
      && (bytes[9] & 0x80) === 0;
  }

  function validAdtsHeader(bytes) {
    if (bytes.length < 7 || bytes[0] !== 0xff || (bytes[1] & 0xf6) !== 0xf0) return false;
    const sampleRateIndex = (bytes[2] >> 2) & 0x0f;
    if (sampleRateIndex >= 13) return false;
    const headerLength = (bytes[1] & 0x01) ? 7 : 9;
    if (bytes.length < headerLength) return false;
    const frameLength = ((bytes[3] & 0x03) << 11) | (bytes[4] << 3) | ((bytes[5] & 0xe0) >> 5);
    return frameLength >= headerLength;
  }

  function validMpegAudioHeader(bytes) {
    if (bytes.length < 4 || bytes[0] !== 0xff || (bytes[1] & 0xe0) !== 0xe0) return false;
    const version = (bytes[1] >> 3) & 0x03;
    const layer = (bytes[1] >> 1) & 0x03;
    const bitrateIndex = (bytes[2] >> 4) & 0x0f;
    const sampleRateIndex = (bytes[2] >> 2) & 0x03;
    return version !== 1 && layer !== 0 && bitrateIndex !== 0 && bitrateIndex !== 15 && sampleRateIndex !== 3;
  }

  function synchsafe32(bytes, offset) {
    if (offset + 4 > bytes.length) return null;
    if ([bytes[offset], bytes[offset + 1], bytes[offset + 2], bytes[offset + 3]].some((value) => (value & 0x80) !== 0)) return null;
    return (bytes[offset] << 21) | (bytes[offset + 1] << 14) | (bytes[offset + 2] << 7) | bytes[offset + 3];
  }

  function mpegAudioFrameLength(bytes, offset = 0) {
    if (offset + 4 > bytes.length || !validMpegAudioHeader(bytes.slice(offset, offset + 4))) return 0;
    const versionBits = (bytes[offset + 1] >> 3) & 0x03;
    const layerBits = (bytes[offset + 1] >> 1) & 0x03;
    const bitrateIndex = (bytes[offset + 2] >> 4) & 0x0f;
    const sampleRateIndex = (bytes[offset + 2] >> 2) & 0x03;
    const padding = (bytes[offset + 2] >> 1) & 0x01;
    const mpeg1 = versionBits === 3;
    const sampleRates = versionBits === 3
      ? [44100, 48000, 32000]
      : versionBits === 2
        ? [22050, 24000, 16000]
        : [11025, 12000, 8000];
    const bitrateTables = {
      "1-3": [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
      "1-2": [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
      "1-1": [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
      "2-3": [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
      "2-2": [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
      "2-1": [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]
    };
    const bitrate = bitrateTables[`${mpeg1 ? 1 : 2}-${layerBits}`]?.[bitrateIndex] || 0;
    const sampleRate = sampleRates[sampleRateIndex] || 0;
    if (!bitrate || !sampleRate) return 0;
    if (layerBits === 3) return Math.floor((12 * bitrate * 1000) / sampleRate + padding) * 4;
    const coefficient = layerBits === 1 && !mpeg1 ? 72 : 144;
    return Math.floor((coefficient * bitrate * 1000) / sampleRate) + padding;
  }

  function mediaSignature(value) {
    const bytes = asBytes(value);
    if (!bytes.length) return null;
    if (startsWith(bytes, [0xff, 0xd8, 0xff])) return { kind: "image", format: "jpeg", extension: "jpg" };
    if (startsWith(bytes, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return { kind: "image", format: "png", extension: "png" };
    if (bytes.length >= 6 && ["GIF87a", "GIF89a"].includes(ascii(bytes, 0, 6))) return { kind: "image", format: "gif", extension: "gif" };
    if (bytes.length >= 12 && ascii(bytes, 0, 4) === "RIFF" && ascii(bytes, 8, 4) === "WEBP") return { kind: "image", format: "webp", extension: "webp" };
    if (startsWith(bytes, [0x42, 0x4d])) return { kind: "image", format: "bmp", extension: "bmp" };
    if (startsWith(bytes, [0x49, 0x49, 0x2a, 0x00]) || startsWith(bytes, [0x4d, 0x4d, 0x00, 0x2a])) return { kind: "image", format: "tiff", extension: "tif" };

    const isoType = isoFileType(bytes);
    if (isoType) return isoType;
    if (startsWith(bytes, [0x1a, 0x45, 0xdf, 0xa3])) return { kind: "video", format: "webm-or-matroska", extension: "webm" };
    if (bytes.length >= 3 && ascii(bytes, 0, 3) === "FLV") return { kind: "video", format: "flv", extension: "flv" };
    if (bytes[0] === 0x47 && bytes.length > 376 && bytes[188] === 0x47 && bytes[376] === 0x47) return { kind: "video", format: "mpeg-ts", extension: "ts" };
    if (startsWith(bytes, [0x00, 0x00, 0x01, 0xba]) || startsWith(bytes, [0x00, 0x00, 0x01, 0xb3])) return { kind: "video", format: "mpeg", extension: "mpg" };

    if (bytes.length >= 12 && ascii(bytes, 0, 4) === "RIFF" && ascii(bytes, 8, 4) === "WAVE") return { kind: "audio", format: "wav", extension: "wav" };
    if (bytes.length >= 4 && ascii(bytes, 0, 4) === "OggS") return { kind: "audio", format: "ogg", extension: "ogg" };
    if (bytes.length >= 4 && ascii(bytes, 0, 4) === "fLaC") return { kind: "audio", format: "flac", extension: "flac" };
    if (validId3Header(bytes)) return { kind: "audio", format: "mp3", extension: "mp3" };
    if (validAdtsHeader(bytes)) return { kind: "audio", format: "aac", extension: "aac" };
    if (validMpegAudioHeader(bytes)) return { kind: "audio", format: "mp3", extension: "mp3" };
    return null;
  }

  function endsWith(bytes, suffix) {
    if (bytes.length < suffix.length) return false;
    const offset = bytes.length - suffix.length;
    return suffix.every((value, index) => bytes[offset + index] === value);
  }

  function containsSequence(bytes, sequence, start = 0, end = bytes.length) {
    const limit = Math.min(bytes.length, end) - sequence.length;
    for (let offset = Math.max(0, start); offset <= limit; offset += 1) {
      if (startsWith(bytes, sequence, offset)) return true;
    }
    return false;
  }

  function pngComplete(bytes, tail, totalBytes) {
    if (totalBytes < 45 || bytes.length < 33 || u32be(bytes, 8) !== 13 || ascii(bytes, 12, 4) !== "IHDR") return false;
    if (!imageDimensions(bytes)) return false;
    let offset = 8;
    let sawImageData = false;
    while (offset + 8 <= bytes.length) {
      const length = u32be(bytes, offset);
      const type = ascii(bytes, offset + 4, 4);
      const chunkEnd = offset + 12 + length;
      if (chunkEnd > totalBytes) return false;
      if (type === "IDAT" && length > 0) sawImageData = true;
      if (chunkEnd > bytes.length) break;
      offset = chunkEnd;
    }
    return sawImageData && endsWith(tail, [0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82]);
  }

  function jpegComplete(bytes, tail, totalBytes) {
    if (totalBytes < 22 || bytes.length < 12 || !startsWith(bytes, [0xff, 0xd8, 0xff]) || !endsWith(tail, [0xff, 0xd9])) return false;
    let offset = 2;
    let sawFrame = false;
    while (offset + 1 < bytes.length) {
      if (bytes[offset] !== 0xff) return false;
      while (offset < bytes.length && bytes[offset] === 0xff) offset += 1;
      if (offset >= bytes.length) return false;
      const marker = bytes[offset];
      offset += 1;
      if (marker === 0xd9) return false;
      if (marker === 0x01 || (marker >= 0xd0 && marker <= 0xd7)) continue;
      if (offset + 2 > bytes.length) return false;
      const segmentLength = u16be(bytes, offset);
      if (segmentLength < 2 || offset + segmentLength > totalBytes) return false;
      if ([0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf].includes(marker)) {
        if (segmentLength < 7 || offset + 7 > bytes.length) return false;
        sawFrame = Boolean(u16be(bytes, offset + 3) && u16be(bytes, offset + 5));
      }
      if (marker === 0xda) return sawFrame && offset + segmentLength <= bytes.length;
      if (offset + segmentLength > bytes.length) return false;
      offset += segmentLength;
    }
    return false;
  }

  function gifComplete(bytes, tail, totalBytes) {
    if (totalBytes < 24 || bytes.length < 14 || !imageDimensions(bytes) || tail[tail.length - 1] !== 0x3b) return false;
    let offset = 13;
    if ((bytes[10] & 0x80) !== 0) offset += 3 * (2 ** ((bytes[10] & 0x07) + 1));
    while (offset < bytes.length) {
      const introducer = bytes[offset];
      if (introducer === 0x21) {
        if (offset + 2 >= bytes.length) return false;
        offset += 2;
        while (offset < bytes.length) {
          const blockSize = bytes[offset];
          offset += 1;
          if (blockSize === 0) break;
          if (offset + blockSize > bytes.length) return false;
          offset += blockSize;
        }
        continue;
      }
      if (introducer !== 0x2c || offset + 10 > bytes.length) return false;
      const packed = bytes[offset + 9];
      offset += 10;
      if ((packed & 0x80) !== 0) offset += 3 * (2 ** ((packed & 0x07) + 1));
      if (offset + 2 > bytes.length) return false;
      const firstBlockLength = bytes[offset + 1];
      return bytes[offset] >= 2 && bytes[offset] <= 12 && firstBlockLength > 0 && offset + 2 + firstBlockLength <= totalBytes;
    }
    return false;
  }

  function webpComplete(bytes, totalBytes) {
    if (totalBytes < 21 || bytes.length < 20 || ascii(bytes, 0, 4) !== "RIFF" || ascii(bytes, 8, 4) !== "WEBP") return false;
    const riffEnd = u32le(bytes, 4) + 8;
    if (riffEnd < 20 || riffEnd > totalBytes) return false;
    let offset = 12;
    while (offset + 8 <= bytes.length) {
      const type = ascii(bytes, offset, 4);
      const size = u32le(bytes, offset + 4);
      const chunkEnd = offset + 8 + size;
      if (chunkEnd > riffEnd || chunkEnd > totalBytes) return false;
      if (["VP8 ", "VP8L", "ANMF"].includes(type)) return size > 0;
      const paddedEnd = chunkEnd + (size & 1);
      if (paddedEnd > bytes.length) return false;
      offset = paddedEnd;
    }
    return false;
  }

  function bmpComplete(bytes, totalBytes) {
    if (totalBytes < 26 || bytes.length < 26 || ascii(bytes, 0, 2) !== "BM") return false;
    const fileSize = u32le(bytes, 2);
    const pixelOffset = u32le(bytes, 10);
    const dibSize = u32le(bytes, 14);
    if (fileSize < 26 || fileSize > totalBytes || ![12, 40, 52, 56, 64, 108, 124].includes(dibSize)) return false;
    if (pixelOffset < 14 + dibSize || pixelOffset >= fileSize) return false;
    if (dibSize === 12) return u16le(bytes, 18) > 0 && u16le(bytes, 20) > 0 && u16le(bytes, 22) === 1 && u16le(bytes, 24) > 0;
    if (bytes.length < 30) return false;
    return u32le(bytes, 18) > 0 && u32le(bytes, 22) !== 0 && u16le(bytes, 26) === 1 && u16le(bytes, 28) > 0;
  }

  function tiffComplete(bytes, totalBytes) {
    if (totalBytes < 14 || bytes.length < 10) return false;
    const little = startsWith(bytes, [0x49, 0x49, 0x2a, 0x00]);
    const big = startsWith(bytes, [0x4d, 0x4d, 0x00, 0x2a]);
    if (!little && !big) return false;
    const read16 = little ? u16le : u16be;
    const read32 = little ? u32le : u32be;
    const ifdOffset = read32(bytes, 4);
    if (ifdOffset < 8 || ifdOffset + 2 > bytes.length) return false;
    const entries = read16(bytes, ifdOffset);
    return entries > 0 && ifdOffset + 2 + (entries * 12) + 4 <= totalBytes;
  }

  function isoComplete(bytes, totalBytes, signature) {
    const payloadTypes = signature.kind === "image"
      ? new Set(["meta", "mdat"])
      : new Set(["moov", "moof", "mdat"]);
    const auxiliaryTypes = new Set(["free", "skip", "wide", "uuid", "sidx", "styp", "pdin", "prft", "emsg"]);
    let offset = 0;
    let sawFtyp = false;
    while (offset + 8 <= bytes.length) {
      let size = u32be(bytes, offset);
      const type = ascii(bytes, offset + 4, 4);
      let headerSize = 8;
      if (size === 1) {
        if (offset + 16 > bytes.length || u32be(bytes, offset + 8) !== 0) return false;
        size = u32be(bytes, offset + 12);
        headerSize = 16;
      } else if (size === 0) {
        size = totalBytes - offset;
      }
      if (size < headerSize || offset + size > totalBytes) return false;
      if (type === "ftyp") sawFtyp = true;
      else if (sawFtyp && payloadTypes.has(type) && size > headerSize) return true;
      else if (!sawFtyp && !auxiliaryTypes.has(type)) return false;
      if (offset + size > bytes.length) return false;
      offset += size;
    }
    return false;
  }

  function flvComplete(bytes, totalBytes) {
    if (totalBytes < 29 || bytes.length < 13 || ascii(bytes, 0, 3) !== "FLV" || bytes[3] !== 1 || (bytes[4] & 0xfa) !== 0) return false;
    const dataOffset = u32be(bytes, 5);
    if (dataOffset < 9 || dataOffset + 4 > bytes.length || u32be(bytes, dataOffset) !== 0) return false;
    let offset = dataOffset + 4;
    while (offset + 11 <= bytes.length) {
      const tagType = bytes[offset] & 0x1f;
      const dataSize = (bytes[offset + 1] << 16) | (bytes[offset + 2] << 8) | bytes[offset + 3];
      const tagEnd = offset + 11 + dataSize;
      if (dataSize <= 0 || tagEnd + 4 > totalBytes) return false;
      if (tagType === 8 || tagType === 9) {
        if (tagEnd + 4 <= bytes.length && u32be(bytes, tagEnd) !== 11 + dataSize) return false;
        return true;
      }
      if (tagType !== 18 || tagEnd + 4 > bytes.length || u32be(bytes, tagEnd) !== 11 + dataSize) return false;
      offset = tagEnd + 4;
    }
    return false;
  }

  function ebmlVint(bytes, offset) {
    if (offset >= bytes.length || bytes[offset] === 0) return null;
    let length = 1;
    let mask = 0x80;
    while (length <= 8 && (bytes[offset] & mask) === 0) {
      mask >>= 1;
      length += 1;
    }
    if (length > 8 || offset + length > bytes.length) return null;
    let value = bytes[offset] & (mask - 1);
    let unknown = value === mask - 1;
    for (let index = 1; index < length; index += 1) {
      value = (value * 256) + bytes[offset + index];
      unknown = unknown && bytes[offset + index] === 0xff;
    }
    return { length, value, unknown };
  }

  function webmComplete(bytes, totalBytes) {
    if (totalBytes < 32 || bytes.length < 16 || !startsWith(bytes, [0x1a, 0x45, 0xdf, 0xa3])) return false;
    const headerSize = ebmlVint(bytes, 4);
    if (!headerSize || headerSize.unknown || headerSize.value < 5 || headerSize.value > 1024) return false;
    const headerEnd = 4 + headerSize.length + headerSize.value;
    if (headerEnd + 5 > bytes.length || headerEnd > totalBytes) return false;
    const headerText = ascii(bytes, 4 + headerSize.length, headerSize.value).toLowerCase();
    if (!headerText.includes("webm") && !headerText.includes("matroska")) return false;
    if (!startsWith(bytes, [0x18, 0x53, 0x80, 0x67], headerEnd)) return false;
    const segmentSize = ebmlVint(bytes, headerEnd + 4);
    if (!segmentSize) return false;
    const segmentData = headerEnd + 4 + segmentSize.length;
    if (!segmentSize.unknown && (segmentSize.value <= 0 || segmentData + segmentSize.value > totalBytes)) return false;
    if (segmentData >= totalBytes) return false;
    const meaningfulIds = [
      [0x11, 0x4d, 0x9b, 0x74], [0x15, 0x49, 0xa9, 0x66], [0x16, 0x54, 0xae, 0x6b],
      [0x1f, 0x43, 0xb6, 0x75], [0x1c, 0x53, 0xbb, 0x6b], [0x19, 0x41, 0xa4, 0x69],
      [0x10, 0x43, 0xa7, 0x70], [0x12, 0x54, 0xc3, 0x67]
    ];
    return meaningfulIds.some((id) => containsSequence(bytes, id, segmentData, Math.min(bytes.length, segmentData + 1024)));
  }

  function oggComplete(bytes, totalBytes) {
    if (totalBytes < 29 || bytes.length < 28 || ascii(bytes, 0, 4) !== "OggS" || bytes[4] !== 0 || (bytes[5] & 0xf8) !== 0) return false;
    const segmentCount = bytes[26];
    if (segmentCount < 1 || 27 + segmentCount > bytes.length) return false;
    let bodySize = 0;
    for (let index = 0; index < segmentCount; index += 1) bodySize += bytes[27 + index];
    const bodyOffset = 27 + segmentCount;
    if (bodySize < 7 || bodyOffset + bodySize > totalBytes || bodyOffset + Math.min(bodySize, 8) > bytes.length) return false;
    return ascii(bytes, bodyOffset, 8) === "OpusHead"
      || (bytes[bodyOffset] === 0x01 && ascii(bytes, bodyOffset + 1, 6) === "vorbis")
      || ascii(bytes, bodyOffset, 8) === "Speex   "
      || (bytes[bodyOffset] === 0x7f && ascii(bytes, bodyOffset + 1, 4) === "FLAC");
  }

  function wavComplete(bytes, totalBytes) {
    if (totalBytes < 45 || bytes.length < 36 || ascii(bytes, 0, 4) !== "RIFF" || ascii(bytes, 8, 4) !== "WAVE") return false;
    const riffEnd = u32le(bytes, 4) + 8;
    if (riffEnd < 44 || riffEnd > totalBytes) return false;
    let offset = 12;
    let sawFormat = false;
    while (offset + 8 <= bytes.length) {
      const type = ascii(bytes, offset, 4);
      const size = u32le(bytes, offset + 4);
      const chunkEnd = offset + 8 + size;
      if (chunkEnd > riffEnd || chunkEnd > totalBytes) return false;
      if (type === "fmt ") {
        if (size < 16 || offset + 24 > bytes.length) return false;
        sawFormat = u16le(bytes, offset + 8) !== 0 && u16le(bytes, offset + 10) > 0 && u32le(bytes, offset + 12) > 0;
      }
      if (type === "data") return sawFormat && size > 0;
      const paddedEnd = chunkEnd + (size & 1);
      if (paddedEnd > bytes.length) return false;
      offset = paddedEnd;
    }
    return false;
  }

  function flacComplete(bytes, totalBytes) {
    if (totalBytes < 43 || bytes.length < 42 || ascii(bytes, 0, 4) !== "fLaC") return false;
    const firstType = bytes[4] & 0x7f;
    const firstLength = (bytes[5] << 16) | (bytes[6] << 8) | bytes[7];
    if (firstType !== 0 || firstLength !== 34 || 8 + firstLength > totalBytes) return false;
    return totalBytes > 8 + firstLength;
  }

  function validId3Frame(bytes, totalBytes, tagEnd) {
    const version = bytes[3];
    let offset = 10;
    if ((bytes[5] & 0x40) !== 0) {
      if (offset + 4 > bytes.length) return false;
      const extendedSize = version === 4 ? synchsafe32(bytes, offset) : u32be(bytes, offset);
      if (extendedSize === null || extendedSize < 4) return false;
      offset += version === 3 ? extendedSize + 4 : extendedSize;
    }
    const idLength = version === 2 ? 3 : 4;
    const headerLength = version === 2 ? 6 : 10;
    if (offset + headerLength > bytes.length || offset + headerLength > tagEnd) return false;
    const identifier = ascii(bytes, offset, idLength);
    if (!/^[A-Z0-9]{3,4}$/.test(identifier)) return false;
    const size = version === 2
      ? ((bytes[offset + 3] << 16) | (bytes[offset + 4] << 8) | bytes[offset + 5])
      : version === 4
        ? synchsafe32(bytes, offset + 4)
        : u32be(bytes, offset + 4);
    return Number.isInteger(size) && size > 0 && offset + headerLength + size <= tagEnd && offset + headerLength + size <= totalBytes;
  }

  function mp3Complete(bytes, totalBytes) {
    if (validId3Header(bytes)) {
      if (![2, 3, 4].includes(bytes[3])) return false;
      const tagSize = synchsafe32(bytes, 6);
      if (!tagSize) return false;
      const footerSize = bytes[3] === 4 && (bytes[5] & 0x10) !== 0 ? 10 : 0;
      const tagEnd = 10 + tagSize + footerSize;
      if (tagEnd + 4 > totalBytes || !validId3Frame(bytes, totalBytes, 10 + tagSize)) return false;
      if (tagEnd + 4 > bytes.length) return false;
      const frameLength = mpegAudioFrameLength(bytes, tagEnd);
      return frameLength > 0 && tagEnd + frameLength <= totalBytes;
    }
    const frameLength = mpegAudioFrameLength(bytes, 0);
    return frameLength > 0 && frameLength <= totalBytes;
  }

  function adtsComplete(bytes, totalBytes) {
    if (!validAdtsHeader(bytes)) return false;
    const headerLength = (bytes[1] & 0x01) ? 7 : 9;
    const frameLength = ((bytes[3] & 0x03) << 11) | (bytes[4] << 3) | ((bytes[5] & 0xe0) >> 5);
    return frameLength > headerLength && frameLength <= totalBytes;
  }

  function validateMediaComplete(value, options = {}) {
    const bytes = asBytes(value);
    const totalBytes = options.totalBytes === undefined ? bytes.length : Number(options.totalBytes);
    const eof = options.eof === undefined ? true : Boolean(options.eof);
    const tail = options.tail === undefined
      ? (totalBytes === bytes.length ? bytes : new Uint8Array())
      : asBytes(options.tail);
    const declaredSize = Number(options.declaredSize || 0);
    if (!eof || !Number.isSafeInteger(totalBytes) || totalBytes <= 0 || totalBytes < bytes.length) return null;
    if (declaredSize > 0 && declaredSize !== totalBytes) return null;
    const detected = signatureForExpectedKind(mediaSignature(bytes), options.expectedKind);
    if (!detected) return null;
    if (options.signature && ["kind", "format", "extension"].some((key) => options.signature[key] !== detected[key])) return null;
    const signature = detected;
    let complete = false;
    switch (signature.format) {
      case "png": complete = pngComplete(bytes, tail, totalBytes); break;
      case "jpeg": complete = jpegComplete(bytes, tail, totalBytes); break;
      case "gif": complete = gifComplete(bytes, tail, totalBytes); break;
      case "webp": complete = webpComplete(bytes, totalBytes); break;
      case "bmp": complete = bmpComplete(bytes, totalBytes); break;
      case "tiff": complete = tiffComplete(bytes, totalBytes); break;
      case "avif": case "heif": case "mp4": case "quicktime": case "mp4-audio":
        complete = isoComplete(bytes, totalBytes, signature); break;
      case "flv": complete = flvComplete(bytes, totalBytes); break;
      case "webm-or-matroska": complete = webmComplete(bytes, totalBytes); break;
      case "mpeg-ts": complete = totalBytes >= 564 && totalBytes % 188 === 0; break;
      case "mpeg": complete = totalBytes >= 32; break;
      case "wav": complete = wavComplete(bytes, totalBytes); break;
      case "ogg": complete = oggComplete(bytes, totalBytes); break;
      case "flac": complete = flacComplete(bytes, totalBytes); break;
      case "mp3": complete = mp3Complete(bytes, totalBytes); break;
      case "aac": complete = adtsComplete(bytes, totalBytes); break;
      default: complete = false;
    }
    return complete ? signature : null;
  }

  function concatenate(chunks, totalLength) {
    const output = new Uint8Array(totalLength);
    let offset = 0;
    for (const chunk of chunks) {
      output.set(chunk, offset);
      offset += chunk.length;
    }
    return output;
  }

  return { imageDimensions, videoDimensions, createVideoDimensionScanner, mediaSignature, signatureForExpectedKind, validateMediaComplete, concatenate };
});
