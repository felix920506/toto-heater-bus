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

## Behaviour with the panel unplugged (test 20:49–20:54, 換氣 弱 / 5 min)
- Bus idle (after divider) drops from ~5.0 V to ~4.6 V → use a 4.0 V threshold
  (`tools/bus_watch.py --threshold 4.0`); 0 checksum errors in 739 frames.
- `CC 18` and `CC 20` heartbeats continue unchanged → both are sent by the **unit**
  (likely polling addresses 0x18 and 0x20; 0x20 = panel, 0x18 = unknown / unused slot).
- Unit `TC` messages are no longer ACKed → each is sent **3×, ~115 ms apart**, then dropped.
  The ~9.9 s status and ~60 s `cmd 0005` keep their schedule.
- ~50 s after the last panel ACK (20:49:56) the unit, once (3× retry):
  `54 43 21 20 00 80 03 08 00 00 9D` — `cmd 0080` with **len 3**, data `08 00 00`
  (meaning unknown; possibly a "panel lost" / error code).
- From then on, every ~9.93 s, single-shot (no retries): `54 43 2F 20 00 06 00 14`
  — source **0x2F** → 0x20, `cmd 0006`, no data (looks like a discovery / "panel present?" probe).
- The timer keeps counting without the panel; at expiry (20:54:05.6, set at 20:49:06) the unit
  turns itself off and sends the normal off status `00 00 00 FF FF FF FF` (3×).

## Re-plug handshake (panel reconnected 20:57:55)
Raw sequence (heartbeats omitted, all checksums ok). Log: `logs/bus-20261212-205020.jsonl`.

1. Panel announces itself unprompted, ×3, **not ACKed**: `20→21 cmd 0007 [00 09 03 07 02 03]`.
2. 20:58:01.9 unit probe (`2F→20 cmd 0006`) → panel answers `cmd 0007` within 36 ms, still not
   ACKed. Unit then sends off-status ×3, `0080 [08 00 00]`, off-status ×2 — the panel ACKs each,
   but the unit resends anyway (it isn't processing ACKs from an unregistered panel yet).
3. 20:58:11.8 next probe → full handshake:

| time | dir | frame | notes |
|------|-----|-------|-------|
| 11.844 | unit(2F)→20 | `cmd 0006` | probe |
| 11.885 | panel→unit | `cmd 0007 [00 09 03 07 02 03]` | panel identity — **now ACKed** |
| 11.938 | unit→panel | `cmd 0007 [00 09 03 07 15 0D]` | unit identity (ACKed) |
| 11.975 | panel→unit | `cmd 0080 [06 0D]` | len 2 |
| 12.052 | unit→panel | `cmd 0015` (len 0) | request |
| 12.175 | panel→unit | `cmd 0016 [00 FF FF FF FF FF]` | reply; 0015/0016 then repeat ~9× interleaved (collisions/retries) |
| 12.985 | unit→panel | `cmd 0016 [00 20 00 00 00 36]` | |
| 13.142 | unit→panel | `cmd 0080 [08 00 00]` ×3 | each ACKed |
| 13.481 | unit→panel | `cmd 0080 [00 00 00 FF FF FF FF]` | operating state: off |
| 13.533 | unit→panel | `cmd 0080 [05 0D 00]` ×2 | |
| 13.695 | unit→panel | `cmd 0005 [FF FF FF]` | back to normal traffic |

After the re-plug the panel's per-mode/level timer memory was **reset to defaults**:
21:05:37 換氣 強 → 180 (was 連續), 21:05:40 換氣 弱 → 180 (was 5 min). So that memory lives in
the panel's volatile RAM (consistent with the panel's `cmd 0016` block being all `FF`).

### Working hypotheses from the handshake
- `cmd 0007` = identity/version exchange; common prefix `00 09 03 07`, last two bytes per device
  (panel `02 03`, unit `15 0D`).
- `cmd 0080` = generic "property" write/report; **data byte 0 = property id**, length depends on it:
  `00` = operating state (7 bytes, decoded above), `05` = `0D 00`, `06` = `0D` (from panel),
  `08` = `00 00` (sent on every link change — lost and re-established — so probably a
  status/error property, not "panel lost" per se).
- `cmd 0015` (len 0) = request, `cmd 0016` (len 6) = data block reply; meaning unknown.

## Still to map
- Meaning of `cmd 0005`, of the `CC` poll payload, of `cmd 0080` properties 05/06/08, and of
  the `cmd 0007` identity bytes and the `cmd 0015/0016` data block.
- Panel→unit frame can be ACKed in < 3 ms: split frames by length field, not only by idle gap.
