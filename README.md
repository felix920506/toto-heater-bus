<img src="assets/icon.svg" width="64" height="64" alt="">

# toto暖風機 — control-panel bus reverse engineering

Decoding the single-wire bus between a TOTO bathroom heater/ventilator (暖風機) and its wall
control panel (止 / 換氣 / 乾燥 / 暖房 / 涼風 / 定時), by sniffing it with a USB logic analyzer.

**Result:** the bus is plain 9600-baud UART with a simple framed, checksummed protocol. Every
button, mode, strength and timer setting is decoded, plus the unit's heartbeat, status
reporting, retries, and the panel registration handshake. See
**[docs/protocol.md](docs/protocol.md)** for the full write-up.

## Protocol at a glance

```
54 43 20 21 00 80 07 | 00 03 <mode> <rem_h> <rem_m> <set_h> <set_m> | <ck>
"TC"  panel→unit  cmd 0080 (property write), len 7, property 00 = operating state
```

| mode byte | | timer bytes (h, m) | |
|---|---|---|---|
| `00` | 止 off | `00 05` `00 0F` `00 1E` | 5 / 15 / 30 min |
| `12` / `11` | 換氣 強 / 弱 | `01 00` `03 00` | 60 / 180 min |
| `22` | 乾燥 | `FE FE` | 連續 (continuous) |
| `32` / `31` | 暖房 強 / 弱 | `FF FF` | off |
| `42` | 涼風 | | |

Checksum: all bytes of a frame sum to `0x00` (mod 256). The unit ACKs every command
(`54 43 21 20 00 01 00 27`), echoes the new state, and counts the remaining time down.

## Hardware setup
- **Logic analyzer:** Sipeed SLogic16 U3 (USB 3), channel **D0**, ground to the panel's ground.
- **Level shifting:** the bus is 12 V, so it is probed through a resistor divider
  (12 V → ~5 V). After the divider: idle ≈ 5.0 V (≈ 4.6 V with the panel unplugged),
  low ≈ 3.5 V. The analyzer threshold is set to **4.0 V**, which works in both cases. The default
  1.7 V threshold reads the whole signal as "high", so nothing shows up.

## Software setup (macOS, Apple Silicon)
Stock sigrok (e.g. Homebrew `sigrok-cli` 0.7.2 / libsigrok 0.5.2) has **no driver** for the
SLogic16 U3. Use Sipeed's builds from [sipeed/SLogic releases](https://github.com/sipeed/SLogic/releases)
(tested with 2.3.3, driver `sipeed-slogic-analyzer`):

```sh
gh release download release-2.3.3 -R sipeed/SLogic \
  -p 'sigrok-cli-SLogic-2.3.3-macos-arm64.zip' -p 'PulseView-SLogic-2.3.3-macos-arm64.dmg'
unzip sigrok-cli-SLogic-2.3.3-macos-arm64.zip -d ~/.local/opt   # → sigrok-cli-SLogic-macos-arm64/
# the bundled launcher resolves its own directory, so wrap it instead of symlinking:
printf '#!/bin/sh\nexec "$HOME/.local/opt/sigrok-cli-SLogic-macos-arm64/sigrok-cli" "$@"\n' \
  > ~/.local/bin/sigrok-cli-slogic && chmod +x ~/.local/bin/sigrok-cli-slogic
sigrok-cli-slogic --scan     # → sipeed-slogic-analyzer - (5G) SLogic16 U3 … 16 channels
```

PulseView (GUI) is in the `.dmg`. Note that in `--continuous` mode sigrok-cli stops on any
key press or EOF on stdin, so keep stdin open when scripting it.

## Live decoder — `tools/bus_watch.py`
Python 3 standard library only. Drives `sigrok-cli-slogic`, decodes UART, splits frames,
verifies checksums, labels them, hides periodic repeats and logs every frame to `logs/*.jsonl`.

```sh
tools/bus_watch.py                          # live; hide frames repeated within 12 s
tools/bus_watch.py --window 65              # also hide the once-a-minute cmd 0005
tools/bus_watch.py --all                    # print every frame
tools/bus_watch.py -i captures/buttons-20261212-2028.sr   # replay a sigrok capture
```

Example output:
```
20:41:46.809  t= 218.3609s  NEW [ok ] 54 43 20 21 00 80 07 00 03 12 00 05 00 05 82  TC 20>21 cmd=0080 len=7 data=[00 03 12 00 05 00 05]
20:41:46.821  t= 218.3786s      [ok ] 54 43 21 20 00 01 00 27                       TC 21>20 cmd=0001 ACK len=0 data=[]
20:41:46.864  t= 218.4144s  NEW [ok ] 54 43 21 20 00 80 07 00 00 12 00 05 00 05 85  TC 21>20 cmd=0080 len=7 data=[00 00 12 00 05 00 05]
```

## Captured data — `captures/`
All from 2026-12-12; JSONL lines are `{"wall", "t", "hex", "ck"}` (one decoded frame each).

| file | time | contents |
|------|------|----------|
| `buttons-20261212-2028.sr` | 15 s | raw sigrok capture (D0, 5 MHz): heartbeats, status, a few button presses |
| `bus-20261212-203318.jsonl` | 20:33–20:38 | first live session: 換氣 presses, countdown, 止, mode buttons |
| `bus-20261212-203808.jsonl` | 20:38–20:50 | all modes, full 定時 cycle, timer expiry, panel unplugged (20:49) |
| `bus-20261212-205020.jsonl` | 20:50–21:00 | unit alone (probe, retries, expiry), panel re-plug handshake (20:57–20:58) |
| `bus-20261212-210040.jsonl` | 21:00–21:06 | after re-plug: timer memory reset, connector noise |

## Open questions
`cmd 0005 [FF FF FF]` (every 60 s), the heartbeat payload and address `0x18`, `cmd 0080`
properties `05`/`06`/`08`, and the `0007`/`0015`/`0016` registration data never changed during
these tests. They may only change during a fault or a long 暖房 run. Details are in
[docs/protocol.md §6](docs/protocol.md#6-open-questions).

## License
MIT. See [LICENSE](LICENSE).
