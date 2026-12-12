# TOTO 暖風機 control-panel bus — reverse-engineering notes

Live decoder: `tools/bus_watch.py` (see its docstring). Raw logs: `logs/*.jsonl`.

## Physical layer
- Single wire, 12 V, half-duplex (both directions share the wire).
- Observed through a resistor divider: idle ≈ 5 V, low ≈ 3.5 V → SLogic threshold 4.3 V on D0.
- UART 9600 baud, 8N1, idle high.

## Framing
- Frames are separated by > 3 ms of idle.
- Checksum: last byte = `-(sum of all previous bytes) & 0xFF`, i.e. `sum(frame) & 0xFF == 0`.

### Heartbeat — `CC <id> 03 00 00 33 <ck>`
- Pair every ~1.015 s: `CC 18 …` then `CC 20 …` 35 ms later. Content never changed so far.

### Message — `54 43 <a> <b> 00 <cmd> <len> <data × len> <ck>`
- `54 43` = ASCII "TC".
- Node `0x20` = wall panel, node `0x21` = heater unit.
- `<a> <b>` = sender, receiver (inferred: ACKs come back with them swapped).

| cmd | len | direction | meaning |
|-----|-----|-----------|---------|
| `0001` | 0 | either | ACK of the previous message |
| `0080` | 7 | panel → unit | new setting (button press) |
| `0080` | 7 | unit → panel | status; sent every ~9.9 s, right after each panel command, and when the countdown changes |
| `0005` | 3 | unit → panel | every ~60 s; data `FF FF FF` in every state seen so far (meaning unknown) |

## `cmd 0080` data (7 bytes)

| byte | meaning | values seen |
|------|---------|-------------|
| 0 | ? | always `00` |
| 1 | origin flag | `03` = from panel, `00` = unit status |
| 2 | mode / level | high nibble = mode, low nibble = level; `00` = off |
| 3–4 | time **remaining**, hours : minutes | `03 00` → `02 3B` → `02 3A`, ticks once a minute |
| 5–6 | timer **set**, hours : minutes | `03 00` (180 min), `01 00` (60 min) |

Timer special values (bytes 3–6): `FF FF FF FF` = off, `FE FE FE FE` = 連續 (continuous).

### 定時 cycle (each press; set = remaining at the moment of the press)
| LED | bytes 3–6 |
|-----|-----------|
| 5 | `00 05 00 05` |
| 15 | `00 0F 00 0F` |
| 30 | `00 1E 00 1E` |
| 60 | `01 00 01 00` |
| 180 | `03 00 03 00` |
| 連續 | `FE FE FE FE` |
Order: 5 → 15 → 30 → 60 → 180 → 連續 → 5 … (confirmed 2026-12-12, bus log + IMG_9013.MOV).
Starting a mode from off reuses that mode/level's last timer (換氣 started with 連續 after it had
been set to 連續 earlier; confirmed on panel LEDs in IMG_9013.MOV) — first-ever defaults seen: 換氣/乾燥 180, 暖房/涼風 60.

### Modes (byte 2) — high nibble = mode, low nibble = level (2 = 強, 1 = 弱)
| value | mode | default timer (first press from off) |
|-------|------|---------------|
| `00` | off (止) | `FF FF FF FF` |
| `12` / `11` | 換氣 強 / 弱 (1st / 2nd press) | 3:00 |
| `22` | 乾燥 | 3:00 |
| `32` / `31` | 暖房 強 / 弱 (1st / 2nd press) | 1:00 |
| `42` | 涼風 | 1:00 |

Confirmed 2026-12-12 against the bus log + video IMG_9009.MOV (panel LEDs).

## Confirmed button → frame (panel → unit data)
| button | data |
|--------|------|
| 止 | `00 03 00 FF FF FF FF` |
| 換氣 (from off) | `00 03 12 03 00 03 00` → 強, 180 min |
| 換氣 (again) | `00 03 11 03 00 03 00` → 弱 |
| 定時 (180 → 連續) | `00 03 12 FE FE FE FE` |
| 暖房 (from 換氣 or off) | `00 03 32 01 00 01 00` → 強, 60 min |
| 暖房 (again) | `00 03 31 01 00 01 00` → 弱 |
| 乾燥 | `00 03 22 03 00 03 00` → 180 min |
| 涼風 | `00 03 42 01 00 01 00` → 60 min |

Pressing the active mode's button again toggles 強/弱 (low nibble). The panel remembers a timer
per mode **and level**: every mode/level change loads that combination's last-used timer.
Evidence (20:43:18): 換氣 強 on 連續 → 換氣 again → `11 03 00 03 00` (換氣 弱's last timer was
180, from 20:34). Earlier 強→弱 toggles only looked timer-preserving because both levels had
the same timer (換氣 180/180, 暖房 60/60).

The unit answers every panel command with ACK + a `cmd 0080` status echo (byte 1 = `00`).
While a timer runs, the unit sends an extra status frame each time the remaining minutes change.
Timer expiry (seen 20:48:19, 換氣 弱 / 5 min): remaining went `00 01` → unit status
`00 00 00 FF FF FF FF` (off) — no `00 00` frame, no panel command, no special expiry message.
Unverified: whether the panel LEDs follow the unit's status echo or the button itself (video
timestamps are only to the second; the echo normally arrives ~50 ms after the command).

## Still to map
- Meaning of `cmd 0005` and of the `CC 18`/`CC 20` heartbeat.
- Panel→unit frame can be ACKed in < 3 ms: split frames by length field, not only by idle gap.
