#!/usr/bin/env python3
"""Live decoder for the heater control-panel bus (Sipeed SLogic16 U3 on D0).

Bus facts (measured 2026-12-12; full notes in docs/protocol.md):
  * 12 V single-wire, half-duplex; seen through a divider: idle ~5 V (~4.6 V with the
    panel unplugged), low ~3.5 V -> default analyzer threshold 4.0 V.
  * UART 9600 baud, 8N1, idle high.
  * Every frame checksums to 0: sum(all bytes) & 0xFF == 0 (last byte = -sum).
  * Frame families:
      CC <addr> 03 00 00 33 <ck>                       unit heartbeat/poll, ~1.015 s
      54 43 ("TC") <src> <dst> 00 <cmd> <len> <data*len> <ck>
          0x20 = panel, 0x21 = unit; cmd 0001 = ACK; cmd 0080 = property write/report

Usage:
  tools/bus_watch.py                # live, hides repeats of frames seen in the last 12 s
  tools/bus_watch.py --all          # live, print every frame
  tools/bus_watch.py -i cap.sr      # replay a sigrok capture file
Every frame is also appended to logs/bus-<timestamp>.jsonl.
"""
import argparse, datetime, json, os, pty, re, select, signal, subprocess, sys, time

SR = 5_000_000
GAP_S = 0.003  # > ~3 byte times of silence ends a frame
LINE = re.compile(r'^(\d+)-(\d+) uart-1: ([0-9A-Fa-f]{2})$')


def describe(bs):
    ck = "ok " if sum(bs) & 0xFF == 0 else "BAD"
    if len(bs) >= 8 and bs[0] == 0x54 and bs[1] == 0x43:
        a, b, hi, cmd, ln = bs[2:7]
        data = bs[7:-1]
        lflag = "" if len(data) == ln else f" (len mismatch: got {len(data)})"
        name = " ACK" if (hi, cmd, ln) == (0, 1, 0) else ""
        return ck, f"TC {a:02X}>{b:02X} cmd={hi:02X}{cmd:02X}{name} len={ln}{lflag} data=[{' '.join(f'{x:02X}' for x in data)}]"
    if len(bs) >= 3 and bs[0] == 0xCC:
        return ck, f"CC id={bs[1]:02X} data=[{' '.join(f'{x:02X}' for x in bs[2:-1])}]"
    return "JNK", "unknown / noise (not a CC or TC frame)"


class Framer:
    def __init__(self, show_all, log, window):
        self.cur, self.last_t, self.show_all, self.log, self.window = [], None, show_all, log, window
        self.recent = {}  # frame -> last time printed/seen
        self.hidden = 0

    def byte(self, t, b):
        if self.last_t is not None and t - self.last_t > GAP_S:
            self.flush()
        if not self.cur:
            self.t0 = t
        self.cur.append(b)
        self.last_t = t
        # Replies can follow in < 3 ms, so also end a frame when its own length says so.
        c = self.cur
        if c[0] == 0x54 and len(c) >= 7 and c[1] == 0x43 and len(c) == 8 + c[6]:
            self.flush()
        elif c[0] == 0xCC and len(c) == 7:
            self.flush()

    def flush(self):
        if not self.cur:
            return
        bs, t = tuple(self.cur), self.t0
        self.cur = []
        ck, desc = describe(bs)
        hexs = " ".join(f"{x:02X}" for x in bs)
        wall = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
        self.log.write(json.dumps({"wall": wall, "t": round(t, 6), "hex": hexs, "ck": ck.strip()}) + "\n")
        self.log.flush()
        prev = self.recent.get(bs)
        self.recent[bs] = t
        if not self.show_all and prev is not None and t - prev < self.window:
            self.hidden += 1
            return
        new = "NEW " if prev is None else "    "
        print(f"{wall}  t={t:9.4f}s  {new}[{ck}] {hexs:<48}  {desc}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-i", "--input", help="replay a .sr capture instead of live capture")
    ap.add_argument("--all", action="store_true", help="don't hide repeated frames")
    ap.add_argument("--window", type=float, default=12.0,
                    help="hide a frame identical to one seen within this many seconds (default 12; covers the 1 s heartbeat and the ~9.9 s 0080 status)")
    ap.add_argument("--threshold", default="4.0", help="logic threshold in volts (default 4.0)")
    ap.add_argument("--channel", default="D0")
    ap.add_argument("--sigrok", default="sigrok-cli-slogic")
    args = ap.parse_args()

    dec = ["-P", f"uart:rx={args.channel}:baudrate=9600", "-A", "uart=rx-data", "--protocol-decoder-samplenum"]
    if args.input:
        cmd = [args.sigrok, "-i", args.input] + dec
    else:
        cmd = [args.sigrok, "-d", "sipeed-slogic-analyzer", "-C", args.channel,
               "-c", f"samplerate=5M:voltage_threshold={args.threshold}-{args.threshold}",
               "--continuous"] + dec

    logdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logs")
    os.makedirs(logdir, exist_ok=True)
    logpath = os.path.normpath(os.path.join(logdir, datetime.datetime.now().strftime("bus-%Y%m%d-%H%M%S.jsonl")))
    print(f"# {' '.join(cmd)}\n# logging to {logpath}", flush=True)

    # Run sigrok-cli on a pty so its output is line-buffered (live).
    master, slave = pty.openpty()
    # stdin must stay open: in --continuous mode sigrok-cli stops on any key / EOF.
    proc = subprocess.Popen(cmd, stdout=slave, stderr=subprocess.DEVNULL, stdin=subprocess.PIPE)
    os.close(slave)
    def _stop(*_):
        raise KeyboardInterrupt
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _stop)
    fr = Framer(args.all, open(logpath, "a"), args.window)
    buf = b""
    try:
        while True:
            r, _, _ = select.select([master], [], [], 0.05)
            if not r:
                fr.flush()  # no bytes for 50 ms wall-time: frame is complete
                if proc.poll() is not None:
                    break
                continue
            try:
                chunk = os.read(master, 65536)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for ln in lines:
                m = LINE.match(ln.decode(errors="replace").strip())
                if m:
                    fr.byte(int(m.group(1)) / SR, int(m.group(3), 16))
    except KeyboardInterrupt:
        pass
    finally:
        fr.flush()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
        print(f"# done; {fr.hidden} repeated frames hidden (all are in the log)", flush=True)


if __name__ == "__main__":
    main()
