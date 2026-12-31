/** Real devices over USB, from the browser (Web Serial). */

export const canConnect = () => typeof navigator !== 'undefined' && 'serial' in navigator;

/** Numbers in a line, with names if it has them: "tilt:3.2 speed=1" or "3.2,1". */
export function readings(line) {
  const named = [...line.matchAll(/([A-Za-z_][\w ]{0,20}?)\s*[:=]\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g)].map((m) => [m[1].trim(), Number(m[2])]);
  if (named.length) return named.slice(0, 4);
  const parts = line.trim().split(/[,;\s]+/);
  return parts.length <= 4 && parts.every((p) => /^-?\d+(\.\d+)?([eE][+-]?\d+)?$/.test(p)) && parts[0] ? parts.map((p, i) => [`value ${i + 1}`, Number(p)]) : [];
}

/** Opens a port and calls onData(Uint8Array). close() always gives the port back. */
export async function connect(baudRate, onData, onEnd) {
  const port = await navigator.serial.requestPort();
  await port.open({ baudRate });
  let open = true;
  let reader = null;
  let writer;
  const loop = (async () => {
    while (open && port.readable) {
      reader = port.readable.getReader();
      try { for (;;) { const { value, done } = await reader.read(); if (done) break; onData(value); } } catch { /* framing errors: the next reader goes on. A pulled plug ends the outer loop. */ } finally { reader.releaseLock(); }
    }
    if (open) { open = false; writer.abort().catch(() => {}); writer.releaseLock(); await port.close().catch(() => {}); onEnd('The device was unplugged or the connection was lost.'); }
  })();
  writer = port.writable.getWriter(); // one for all writes, so they stay in order
  return {
    send: (data) => writer.write(typeof data === 'string' ? new TextEncoder().encode(data) : data),
    async close() {
      if (!open) return;
      open = false;
      // A device that stopped listening would keep the last write, and with it the port, waiting for ever.
      await Promise.race([writer.close(), new Promise((_, no) => { setTimeout(no, 600); })]).catch(() => { writer.abort().catch(() => {}); }); // not awaited: it waits for that write too
      writer.releaseLock();
      await reader?.cancel().catch(() => {});
      await loop;
      await port.close();
    },
  };
}

// ---- Feetech STS servos, as in the SO-100 and SO-101 ---------------------------------
// Only the READ instruction exists here. This page can look at an arm, and cannot move it.

const sum = (list) => ~list.reduce((a, b) => a + b, 0) & 0xff;
export const askPosition = (id) => { const body = [id, 4, 0x02, 56, 2]; return Uint8Array.from([0xff, 0xff, ...body, sum(body)]); };

/** Collects bytes and gives back whole answers: { id, error, position }. */
export class Answers {
  constructor() { this.buffer = []; }

  add(bytes) {
    this.buffer.push(...bytes);
    const out = [];
    for (;;) {
      const at = this.buffer.findIndex((b, i) => b === 0xff && this.buffer[i + 1] === 0xff && this.buffer[i + 2] !== 0xff);
      if (at < 0) { this.buffer = this.buffer.slice(-2); return out; }
      this.buffer.splice(0, at);
      if (this.buffer.length < 4) return out;
      const size = this.buffer[3];
      if (size < 2 || size > 40) { this.buffer.splice(0, 2); continue; }
      if (this.buffer.length < size + 4) return out;
      const packet = this.buffer.slice(2, size + 4);
      if (sum(packet.slice(0, -1)) !== packet[packet.length - 1]) { this.buffer.splice(0, 2); continue; }
      this.buffer.splice(0, size + 4);
      const echo = packet[2] === 0x02 && packet[3] === 56 && packet[4] === 2; // one wire for both ways: our own question comes back
      if (size === 4 && !echo) out.push({ id: packet[0], error: packet[2], position: (packet[3] | (packet[4] << 8)) & 0x0fff });
    }
  }
}
/** Degrees from the pose in which it was zeroed, the short way around. */
export const turnedBy = (position, zero) => { const d = ((position - zero + 6144) % 4096) - 2048; return (d * 360) / 4096; };
