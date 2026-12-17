(function attachAudioExtraction(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.BrandbaiAudioExtraction = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function buildAudioExtraction() {
  "use strict";

  function writeAscii(view, offset, value) {
    for (let index = 0; index < value.length; index += 1) view.setUint8(offset + index, value.charCodeAt(index));
  }

  function pcm16(value) {
    const sample = Math.max(-1, Math.min(1, Number(value) || 0));
    return sample < 0 ? Math.round(sample * 0x8000) : Math.round(sample * 0x7fff);
  }

  function audioBufferToWav(audioBuffer) {
    const rawChannelCount = Number(audioBuffer?.numberOfChannels) || 0;
    const rawFrameCount = Number(audioBuffer?.length) || 0;
    const rawSampleRate = Number(audioBuffer?.sampleRate) || 0;
    if (!rawChannelCount || !rawFrameCount || !rawSampleRate || typeof audioBuffer?.getChannelData !== "function") {
      throw new Error("成片视频没有可提取的完整音轨");
    }
    const channelCount = Math.max(1, Math.min(8, rawChannelCount));
    const frameCount = Math.max(0, rawFrameCount);
    const sampleRate = Math.max(8000, rawSampleRate);
    const bytesPerSample = 2;
    const blockAlign = channelCount * bytesPerSample;
    const dataBytes = frameCount * blockAlign;
    const output = new ArrayBuffer(44 + dataBytes);
    const view = new DataView(output);
    writeAscii(view, 0, "RIFF");
    view.setUint32(4, 36 + dataBytes, true);
    writeAscii(view, 8, "WAVE");
    writeAscii(view, 12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, channelCount, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * blockAlign, true);
    view.setUint16(32, blockAlign, true);
    view.setUint16(34, 16, true);
    writeAscii(view, 36, "data");
    view.setUint32(40, dataBytes, true);
    const channels = Array.from({ length: channelCount }, (_, index) => audioBuffer.getChannelData(index));
    let offset = 44;
    for (let frame = 0; frame < frameCount; frame += 1) {
      for (let channel = 0; channel < channelCount; channel += 1) {
        view.setInt16(offset, pcm16(channels[channel][frame]), true);
        offset += bytesPerSample;
      }
    }
    return output;
  }

  function validateAudioBuffer(audioBuffer) {
    const channelCount = Math.max(0, Number(audioBuffer?.numberOfChannels) || 0);
    const frameCount = Math.max(0, Number(audioBuffer?.length) || 0);
    const sampleRate = Math.max(0, Number(audioBuffer?.sampleRate) || 0);
    if (!channelCount || !frameCount || !sampleRate || typeof audioBuffer?.getChannelData !== "function") {
      throw new Error("成片视频没有可提取的完整音轨");
    }
    return { channelCount: Math.min(2, channelCount), frameCount, sampleRate };
  }

  function concatBytes(chunks) {
    const total = chunks.reduce((sum, chunk) => sum + chunk.byteLength, 0);
    const output = new Uint8Array(total);
    let offset = 0;
    chunks.forEach((chunk) => {
      output.set(chunk, offset);
      offset += chunk.byteLength;
    });
    return output;
  }

  async function audioBufferToDownload(audioBuffer, environment = globalThis) {
    const { channelCount, frameCount, sampleRate } = validateAudioBuffer(audioBuffer);
    const AudioEncoderClass = environment?.AudioEncoder;
    const AudioDataClass = environment?.AudioData;
    const fallback = () => ({
      bytes: new Uint8Array(audioBufferToWav(audioBuffer)),
      extension: "wav",
      contentType: "audio/wav",
      encoding: "pcm16-wav",
      fallback: true
    });
    if (!AudioEncoderClass || !AudioDataClass || typeof AudioEncoderClass.isConfigSupported !== "function") {
      return fallback();
    }

    const config = {
      codec: "mp4a.40.2",
      sampleRate,
      numberOfChannels: channelCount,
      bitrate: channelCount === 1 ? 96000 : 128000,
      aac: { format: "adts" }
    };
    let support;
    try {
      support = await AudioEncoderClass.isConfigSupported(config);
    } catch (_error) {
      return fallback();
    }
    if (!support?.supported || support.config?.aac?.format !== "adts") return fallback();

    const chunks = [];
    let encoderError = null;
    const encoder = new AudioEncoderClass({
      output(chunk) {
        const bytes = new Uint8Array(chunk.byteLength);
        chunk.copyTo(bytes);
        chunks.push(bytes);
      },
      error(error) {
        encoderError = error || new Error("AAC 编码失败");
      }
    });
    try {
      encoder.configure(support.config);
      const framesPerBlock = 4096;
      let blockIndex = 0;
      for (let offset = 0; offset < frameCount; offset += framesPerBlock) {
        const numberOfFrames = Math.min(framesPerBlock, frameCount - offset);
        const planar = new Float32Array(numberOfFrames * channelCount);
        for (let channel = 0; channel < channelCount; channel += 1) {
          planar.set(
            audioBuffer.getChannelData(channel).subarray(offset, offset + numberOfFrames),
            channel * numberOfFrames
          );
        }
        const data = new AudioDataClass({
          format: "f32-planar",
          sampleRate,
          numberOfFrames,
          numberOfChannels: channelCount,
          timestamp: Math.round(offset * 1000000 / sampleRate),
          data: planar
        });
        encoder.encode(data);
        data.close();
        blockIndex += 1;
        if (blockIndex % 32 === 0) await encoder.flush();
        if (encoderError) throw encoderError;
      }
      await encoder.flush();
      if (encoderError) throw encoderError;
      const bytes = concatBytes(chunks);
      if (!bytes.byteLength) throw new Error("AAC 编码没有产生音频数据");
      return {
        bytes,
        extension: "aac",
        contentType: "audio/aac",
        encoding: "aac-lc-adts",
        fallback: false
      };
    } catch (_error) {
      return fallback();
    } finally {
      try {
        if (encoder.state !== "closed") encoder.close();
      } catch (_error) {
        // The encoder may already be closed after an asynchronous codec error.
      }
    }
  }

  return { audioBufferToWav, audioBufferToDownload };
});
