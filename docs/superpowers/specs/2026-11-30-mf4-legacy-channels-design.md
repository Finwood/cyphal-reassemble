# Legacy MF4 BusChannel channels — design

**Status:** Draft (2026-11-30)
**Package:** `canedge-cyphal`
**Amends:** `docs/superpowers/specs/2026-11-27-canedge-mf4-design.md`
**Context:** Logger `2E1D090E` sessions through `00000588` fail convert with
`MF4 virtual channel has the wrong type.` Newer sessions on the same logger
succeed. The failing files store `BusChannel` (and often `IDE` / `Dir`) as
fixed-length channels (`cn_type` 0) in the record. The current decoder requires
`BusChannel` to be a virtual channel (`cn_type` 6).

## Goal

`canedge-mf4` accepts both layouts: virtual-constant `BusChannel` (current) and
in-record bit-field `BusChannel` (older CANedge files). Convert markers for the
old sessions clear on a successful re-run. No change to hive layout, markers,
or the Arrow `FRAME_SCHEMA`.

## Decisions

| Topic | Choice |
| --- | --- |
| Approach | `BusPlan` beside `FlagPlan`: bind once per channel group, apply per row |
| Virtual (`cn_type` 6) | Unchanged: linear CC with slope 0; constant becomes `"CAN" + decimal` |
| Fixed (`cn_type` 0) | Read the bit field from each record; same `"CAN" + decimal` formatting |
| Other `cn_type` | Still fail the file (`MF4 channel type is unsupported` / wrong-type path) |
| Error frames | Same `BusPlan` helper; replace the error-path `virtual_int`-only call |
| Flags | No change: `bind_flag` already accepts type 0 and type 6 |
| Tests | Synthetic only via `mdf_builder` — no real MF4 goldens |
| Real packing | Synthetic bit positions need not match historical CANedge; CN metadata must match the synthetic records |

## Decode

### `BusPlan`

Mirror `FlagPlan`:

- `constant == true`: bus id known at plan bind time (virtual channel).
- `constant == false`: `BitField` (`byte_offset`, `bit_offset`, `bit_count`) read each row.

`bind_bus`:

1. Missing `BusChannel` → fail (`MF4 data frame is missing a channel` / error-frame equivalent).
2. `cn_type == 6` → `virtual_int` in `[0, 2147483647]`; store constant.
3. `cn_type == 0` → store the channel's bit field; do not require a CC.
4. Else → fail as unsupported type.

`apply_bus` (data and error rows):

1. If constant, use the bound value.
2. Else `read_bits` from the record; value must fit the same integer range.
3. Set `frame.channel` to `"CAN"` plus the decimal bus id with no padding (`9` → `CAN9`).

Wire `bind_bus` / `apply_bus` in `build_data_plan` + `decode_prepared_frame`, and in
`decode_error_frame` instead of calling `virtual_int` on `BusChannel` alone.

Existing virtual-channel fixtures and tests remain the oracle for the new layout.

### Spec amendment (parent design)

In the parent canedge-mf4 design, the sentence that treats `BusChannel` as a
virtual constant on the session fixture stays true for that fixture. Add: a
`BusChannel` channel may also be a fixed-length unsigned bit field (`cn_type`
0). Flags already allow both forms; `BusChannel` follows the same rule. A
per-row bus value outside the accepted integer range fails the file.

## Synthetic fixture

Extend `packages/canedge-cyphal/tests/cpp/mdf_builder.hpp`:

- `add_legacy_classic_group` / `add_legacy_classic_record` — classic-shaped
  data group where `BusChannel`, `IDE`, and `Dir` are `cn_type` 0 bit fields
  packed into the record. Bus id is an argument on the record API, not a
  virtual CC on the group.
- `add_legacy_error_group` / `add_legacy_error_record` — same for
  `CAN_ErrorFrame.BusChannel` as type 0, with `ErrorType` still a fixed field.

Bit layout is documented in the builder header comment. It is a test layout,
not a byte-for-byte clone of device firmware.

## Tests

Add Decode tests in `packages/canedge-cyphal/tests/cpp/test_decode.cpp`:

1. **Legacy classic RX** — one legacy classic record; expect channel, timestamp,
   id, dlc, flags, and payload.
2. **Legacy error frame** — one legacy error record; expect SocketCAN map row
   and channel from the type-0 bus field.

Keep all existing Decode tests green without edits beyond what the builder API
requires.

## Out of scope

- Committing real clipped MF4 / parquet goldens from `2E1D090E`
- Repairing the unrelated `3544BCD3` MFC checksum failure
- Exact historical CANedge record packing
- LIN / remote groups, convert CLI, marker policy, pandas/`mdf-iter` path
- Making `BusChannel` optional

## Success

- `make -C packages/canedge-cyphal test` passes, including the two new Decode tests.
- A hand check: `canedge-mf4` on
  `data/canedge/2E1D090E/00000003/00000001-631098D4.MF4` exits 0 and emits a
  non-empty Arrow IPC stream (manual; not a committed golden).
- **Acceptance (last step):** after tests pass, re-convert all old (pre-virtual
  `BusChannel`) MF4/MFC sources under `/var/lasse/canedge/` so their `.error`
  markers clear and frame parquet appears. Scope is the legacy layout cohort
  (logger `2E1D090E` sessions through `00000588`, and any other source that
  fails today with `MF4 virtual channel has the wrong type`); do not treat the
  unrelated MFC checksum failure as part of this gate.
