# TOTO 暖風機 control-panel bus — protocol notes

Reverse-engineered on 2026-12-12 by watching the wire between the wall panel and the heater
unit with a logic analyzer, pressing buttons, and matching the results against the panel's
LEDs (two phone videos, not included). Raw data is in [`../captures/`](../captures/).

Confidence markers: **confirmed** = seen repeatedly and matched against the panel LEDs;
*hypothesis* = consistent with everything seen so far, not proven.

## 1. Physical layer
- One signal wire, 12 V logic, **half-duplex**: panel and unit both talk on it.
- UART **9600 baud, 8N1, idle high** (start bit pulls the line low).
- Measured through a resistor divider (12 V → ~5 V):
  - panel connected: idle ≈ 5.0 V, low ≈ 3.5 V
  - panel unplugged: idle ≈ 4.6 V (the panel contributes to the pull-up)
  - analyzer threshold **4.0 V** works in both cases (4.3 V works only with the panel connected).
- Plugging/handling the connector produces short bursts of junk bytes (`00`, `FF`, `E0 00` …)
  on an idle bus; they never corrupted a real frame (0 bad checksums in ~4 700 frames).

## 2. Framing
Two frame families, both ending in a checksum byte:

**Checksum:** `sum(all bytes of the frame) & 0xFF == 0`, i.e. the last byte is
`-(sum of the preceding bytes) & 0xFF`. **confirmed** (every frame).

Frames are usually separated by ≥ 3 ms of idle, but an ACK can follow in < 3 ms, so split
frames by their length (fixed 7 bytes for `CC`, `8 + len` for `TC`).

### 2.1 Heartbeat / poll — `CC <addr> 03 00 00 33 <ck>`
- Sent by the **unit** once per ~1.015 s: `CC 18 …`, then `CC 20 …` 35 ms later. **confirmed**
  (continues unchanged with the panel unplugged).
- *Hypothesis:* the unit polls bus addresses `0x18` and `0x20`; `0x20` is the panel, `0x18` an
  unused slot (e.g. a second panel). Payload `03 00 00 33` never changed.

### 2.2 Message — `54 43 <src> <dst> 00 <cmd> <len> <data × len> <ck>`
- `54 43` = ASCII `"TC"`.
- Addresses: **`0x20` = panel, `0x21` = unit**, `0x2F` = unit's probe/broadcast source (§5).
- `00 <cmd>`: 16-bit command, high byte always `00` so far.
- Every message is answered with an **ACK** (`cmd 0001`, len 0) with src/dst swapped.
  Unanswered messages are **retried 3× (~115 ms apart)**, then dropped. **confirmed**

| cmd | len | direction | meaning | status |
|-----|-----|-----------|---------|--------|
| `0001` | 0 | either | ACK | confirmed |
| `0080` | var | either | property write/report; data byte 0 = property id (§3) | confirmed for property 00 |
| `0005` | 3 | unit → panel | every ~60 s, always `FF FF FF` | meaning unknown |
| `0006` | 0 | unit (`2F`) → `20` | "panel present?" probe, every ~9.93 s while no panel is registered | hypothesis |
| `0007` | 6 | both | identity exchange during registration | hypothesis |
| `0015` | 0 | unit → panel | request during registration | unknown |
| `0016` | 6 | both | data block reply to `0015` | unknown |

## 3. `cmd 0080` — properties
Data byte 0 selects the property; the length depends on it.

| property | len | data | seen |
|----------|-----|------|------|
| `00` | 7 | operating state (§3.1) | every button press, every ~9.9 s status, every minute while a timer runs |
| `05` | 3 | `0D 00` | unit → panel after registration |
| `06` | 2 | `0D` | panel → unit during registration |
| `08` | 3 | `00 00` | unit → panel on every link change (panel lost / re-registered) |

### 3.1 Property `00` — operating state
`00 <origin> <mode> <rem_h> <rem_m> <set_h> <set_m>`

| byte | field | values |
|------|-------|--------|
| 0 | property id | `00` |
| 1 | origin | `03` = command from panel, `00` = status from unit |
| 2 | mode / level | high nibble = mode, low nibble = level (§3.2); `00` = off |
| 3–4 | time **remaining**, hours, minutes | counts down once a minute |
| 5–6 | timer **set**, hours, minutes | |

Timer bytes 3–6: `FF FF FF FF` = off, `FE FE FE FE` = 連續 (continuous). **confirmed**

### 3.2 Modes (byte 2) — **confirmed** (bus + panel LEDs)
Level: `2` = 強 (strong), `1` = 弱 (weak).

| value | mode | factory-default timer |
|-------|------|-----------------------|
| `00` | 止 off | — |
| `12` / `11` | 換氣 ventilation 強 / 弱 | 180 min |
| `22` | 乾燥 drying | 180 min |
| `32` / `31` | 暖房 heating 強 / 弱 | 60 min |
| `42` | 涼風 cool air | 60 min |

### 3.3 定時 timer steps — **confirmed** (bus + panel LEDs)
Each 定時 press advances 5 → 15 → 30 → 60 → 180 → 連續 → 5 …; remaining = set at the press.

| LED | bytes 3–6 |
|-----|-----------|
| 5 | `00 05 00 05` |
| 15 | `00 0F 00 0F` |
| 30 | `00 1E 00 1E` |
| 60 | `01 00 01 00` |
| 180 | `03 00 03 00` |
| 連續 | `FE FE FE FE` |

### 3.4 Button → frame (panel → unit), complete frames
| button | frame |
|--------|-------|
| 止 | `54 43 20 21 00 80 07 00 03 00 FF FF FF FF A2` |
| 換氣 (強, 180) | `54 43 20 21 00 80 07 00 03 12 03 00 03 00 86` |
| 換氣 again (弱, 180) | `54 43 20 21 00 80 07 00 03 11 03 00 03 00 87` |
| 乾燥 (180) | `54 43 20 21 00 80 07 00 03 22 03 00 03 00 76` |
| 暖房 (強, 60) | `54 43 20 21 00 80 07 00 03 32 01 00 01 00 6A` |
| 暖房 again (弱, 60) | `54 43 20 21 00 80 07 00 03 31 01 00 01 00 6B` |
| 涼風 (60) | `54 43 20 21 00 80 07 00 03 42 01 00 01 00 5A` |
| 定時 (e.g. 換氣 強 → 5 min) | `54 43 20 21 00 80 07 00 03 12 00 05 00 05 82` |

The unit answers each with ACK + its own property-00 status (origin `00`, same values).

## 4. Behaviour — **confirmed** unless marked
- **Panel logic:** the panel decides mode, level and timer; the unit just executes and reports.
- **Toggle:** pressing the active mode's button again toggles 強/弱.
- **Timer memory:** the panel remembers the last timer **per mode and level** and loads it on
  every mode/level change (e.g. 換氣 強 on 連續 → press 換氣 → 換氣 弱 comes up with *its* last
  timer, 180). The memory is **volatile**: after unplugging the panel, everything was back to
  the factory defaults.
- **Status cadence:** the unit sends property 00 every ~9.9 s, right after every panel command,
  and whenever the remaining minutes change.
- **Timer expiry:** the unit turns itself off and reports `00 00 00 FF FF FF FF`; there is no
  `00 00` remaining frame and no special expiry message. Works with the panel unplugged too.
- *Unverified:* whether the panel LEDs follow the unit's status echo or the button press (the
  echo arrives ~50 ms after the command; the video timestamps are too coarse to tell).

## 5. Panel unplugged / re-plugged
### Unplugged (20:49 – 20:57, `captures/bus-20261212-203808.jsonl` + `…-205020.jsonl`)
1. Heartbeats, ~9.9 s status and ~60 s `cmd 0005` continue; each `TC` message is now sent 3×
   (no ACK).
2. ~50 s after the last panel ACK the unit sends property `08` `[08 00 00]` once (3×).
3. Then every ~9.93 s, single-shot: `54 43 2F 20 00 06 00 14` (`2F → 20`, `cmd 0006`).
4. The running timer still counts down and expires normally.

### Re-plug handshake (20:57:55, `captures/bus-20261212-205020.jsonl`)
1. Panel announces itself unprompted: `20→21 cmd 0007 [00 09 03 07 02 03]` ×3 — not ACKed.
2. Next probe (20:58:01.9): panel answers with the same `cmd 0007` — still not ACKed; the unit
   resends status/property 08 even though the panel ACKs them.
3. Next probe (20:58:11.8): full registration —

| t (s) | direction | frame | notes |
|-------|-----------|-------|-------|
| 11.844 | unit(2F)→20 | `cmd 0006` | probe |
| 11.885 | panel→unit | `cmd 0007 [00 09 03 07 02 03]` | panel identity, now ACKed |
| 11.938 | unit→panel | `cmd 0007 [00 09 03 07 15 0D]` | unit identity |
| 11.975 | panel→unit | `cmd 0080 [06 0D]` | property 06 |
| 12.052 | unit→panel | `cmd 0015` | request |
| 12.175 | panel→unit | `cmd 0016 [00 FF FF FF FF FF]` | reply (0015/0016 repeat ~9×, interleaved) |
| 12.985 | unit→panel | `cmd 0016 [00 20 00 00 00 36]` | |
| 13.142 | unit→panel | `cmd 0080 [08 00 00]` | property 08 |
| 13.481 | unit→panel | `cmd 0080 [00 00 00 FF FF FF FF]` | state: off |
| 13.533 | unit→panel | `cmd 0080 [05 0D 00]` | property 05 |
| 13.695 | unit→panel | `cmd 0005 [FF FF FF]` | normal traffic resumes |

*Hypotheses:* `cmd 0007` = identity/version (shared prefix `00 09 03 07`, per-device suffix:
panel `02 03`, unit `15 0D`); the panel's all-`FF` `0016` block = its (empty) stored state.

## 6. Open questions
- `cmd 0005 [FF FF FF]` (every 60 s, never changed) — fault code? sensor value?
- Heartbeat payload `03 00 00 33`; what lives at address `0x18`.
- Properties `05`, `06`, `08`; the `0015`/`0016` data block; the `0007` identity bytes.
- These may only change during a fault or a long 暖房 run — worth recording next time.
