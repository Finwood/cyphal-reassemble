# Legacy MF4 BusChannel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Teach `canedge-mf4` to decode older CANedge MF4 files whose `BusChannel` is a fixed (`cn_type` 0) bit field, then re-convert the legacy cohort under `/var/lasse/canedge/`.

**Architecture:** Add a `BusPlan` beside `FlagPlan` in `decode.cpp`: bind virtual (type 6) or fixed (type 0) `BusChannel` once per channel group, apply per row. Extend `mdf_builder.hpp` with synthetic legacy classic/error groups for Decode tests. No real MF4 goldens.

**Tech Stack:** C++17, GoogleTest, existing `mdf_builder.hpp`, `canedge-mf4`, `uv run canedge-cyphal`.

## Global Constraints

- Work in `/home/lasse/work/canedge/cyphal-reassemble.feat-mf4-legacy-channels` on branch `feat/mf4-legacy-channels`.
- Follow TDD: failing test first, watch it fail, then minimal implementation.
- Synthetic tests only — no committed real MF4/parquet goldens.
- `BusChannel` may be `cn_type` 6 (virtual, slope 0) or `cn_type` 0 (in-record bits); other types still fail the file.
- Format `frame.channel` as `"CAN"` + decimal bus id with no padding (`9` → `CAN9`).
- Bus integer range remains `[0, 2147483647]` (same as today's `virtual_int` call).
- Do not change hive layout, marker policy, convert CLI, or `FRAME_SCHEMA`.
- Unrelated MFC checksum failure (`3544BCD3/.../00000009-6AE0CC44.MFC`) is out of scope for the acceptance gate.
- Prefer Conventional Commits (`feat:`, `test:`, `docs:`).
- Spec: `docs/superpowers/specs/2026-11-30-mf4-legacy-channels-design.md`.

## File map

| File | Role |
| --- | --- |
| `packages/canedge-cyphal/tests/cpp/mdf_builder.hpp` | Add legacy classic/error group + record APIs |
| `packages/canedge-cyphal/tests/cpp/test_decode.cpp` | Two new Decode tests |
| `packages/canedge-cyphal/cpp/src/decode.cpp` | `BusPlan`, `bind_bus`, `apply_bus`; wire data + error paths |
| `docs/superpowers/specs/2026-11-27-canedge-mf4-design.md` | Note type-0 `BusChannel` is allowed |

---

### Task 1: Failing Decode tests + legacy `mdf_builder` APIs

**Files:**
- Modify: `packages/canedge-cyphal/tests/cpp/mdf_builder.hpp`
- Modify: `packages/canedge-cyphal/tests/cpp/test_decode.cpp`
- Test: `packages/canedge-cyphal/tests/cpp/test_decode.cpp`

**Interfaces:**
- Consumes: existing `MdfBuilder` helpers (`add_block`, `add_cn`, `add_cc`, `add_cg`, `add_tx`, `append_u48`)
- Produces:
  - `void add_legacy_classic_group(uint8_t record_id, double time_slope = 1e-6)`
  - `void add_legacy_classic_record(uint8_t record_id, uint64_t raw_us, uint32_t bus, uint32_t can_id, uint8_t dlc, std::vector<uint8_t> payload, bool ide = false, bool dir = false)`
  - `void add_legacy_error_group(uint8_t record_id, double time_slope = 1e-6)`
  - `void add_legacy_error_record(uint8_t record_id, uint64_t raw_us, uint32_t bus, uint8_t error_type)`

**Legacy classic layout (synthetic, document in builder header):**

- `cg_data_bytes` = 17
- bytes 0–5: timestamp u48 (same as classic)
- byte 6 / byte 7: ID 11-bit + DLC/DataLength nibble (same as classic)
- bytes 8–15: inline DataBytes (8 bytes)
- byte 16: IDE at bit 0, Dir at bit 1, BusChannel at bits 2–3 (`bit_count` 2)
- CN: `BusChannel` / `IDE` / `Dir` are `cn_type` 0 (no virtual CC). ID, DLC, DataLength, DataBytes match classic offsets.

**Legacy error layout:**

- `cg_data_bytes` = 8
- bytes 0–5: timestamp u48
- byte 6: ErrorType bits 0–5
- byte 7: BusChannel bits 0–1 (`bit_count` 2)
- CN: `BusChannel` is `cn_type` 0; `ErrorType` remains type 0

- [ ] **Step 1: Extend `Kind` and public APIs in `mdf_builder.hpp`**

In the private `enum class Kind`, add `LegacyClassic` and `LegacyError`.

Add the four public methods listed under Interfaces. `add_legacy_classic_group` / `add_legacy_error_group` push a `Group` with `bus` unused (0). Records encode bus into the trailing byte as specified above.

Update the file header comment to describe the legacy layouts.

- [ ] **Step 2: Implement `build()` branches for the new kinds**

In the `for (const Group& g : groups_)` loop, handle `LegacyClassic` and `LegacyError` similarly to Classic/Error but:

- `add_cn(0, …)` for BusChannel/IDE/Dir (classic) or BusChannel (error) — **no** `add_cc` / type 6
- `cg_data_bytes` 17 (legacy classic) or 8 (legacy error)
- Composition links same shape as classic/error roots

Record writers:

```cpp
void add_legacy_classic_record(uint8_t record_id, uint64_t raw_us, uint32_t bus, uint32_t can_id,
                               uint8_t dlc, std::vector<uint8_t> payload, bool ide = false,
                               bool dir = false) {
    records_.push_back(record_id);
    append_u48(records_, raw_us);
    uint32_t id_bits = can_id & 0x7ffu;
    records_.push_back(static_cast<uint8_t>(id_bits));
    uint8_t flags = static_cast<uint8_t>(((id_bits >> 8) & 0x7u) | ((dlc & 0x0fu) << 4));
    records_.push_back(flags);
    for (size_t i = 0; i < 8; ++i) {
        records_.push_back(i < payload.size() ? payload[i] : 0);
    }
    uint8_t trailer = 0;
    if (ide) trailer = static_cast<uint8_t>(trailer | 0x01u);
    if (dir) trailer = static_cast<uint8_t>(trailer | 0x02u);
    trailer = static_cast<uint8_t>(trailer | ((bus & 0x3u) << 2));
    records_.push_back(trailer);
}

void add_legacy_error_record(uint8_t record_id, uint64_t raw_us, uint32_t bus, uint8_t error_type) {
    records_.push_back(record_id);
    append_u48(records_, raw_us);
    records_.push_back(static_cast<uint8_t>(error_type & 0x3fu));
    records_.push_back(static_cast<uint8_t>(bus & 0x3u));
}
```

- [ ] **Step 3: Write the two failing Decode tests**

Append to `test_decode.cpp`:

```cpp
TEST(Decode, LegacyClassicRxFrame) {
    MdfBuilder builder;
    builder.start_ns = 1'700'000'000'000'000'000ull;
    builder.add_legacy_classic_group(1);
    builder.add_legacy_classic_record(1, /*raw_us=*/1000, /*bus=*/1, /*can_id=*/0x123, /*dlc=*/2,
                                      {0xaa, 0xbb});
    auto file = builder.build();
    auto got = decode_mf4(file.data(), file.size());
    ASSERT_TRUE(got.error.empty()) << got.error;
    ASSERT_EQ(got.frames.size(), 1u);
    const auto& f = got.frames[0];
    EXPECT_EQ(f.channel, "CAN1");
    EXPECT_EQ(f.timestamp_us, 1'700'000'000'000'000ll + 1000);
    EXPECT_EQ(f.id, 0x123u);
    EXPECT_EQ(f.dlc, 2);
    EXPECT_FALSE(f.ide);
    EXPECT_FALSE(f.rtr);
    EXPECT_FALSE(f.err);
    EXPECT_FALSE(f.edl);
    EXPECT_FALSE(f.brs);
    EXPECT_FALSE(f.esi);
    EXPECT_FALSE(f.tx);
    EXPECT_EQ(f.data, std::vector<uint8_t>({0xaa, 0xbb}));
}

TEST(Decode, LegacyErrorFrame) {
    MdfBuilder builder;
    builder.start_ns = 0;
    builder.add_legacy_error_group(2);
    builder.add_legacy_error_record(2, /*raw_us=*/50, /*bus=*/2, /*error_type=*/5);
    auto file = builder.build();
    auto got = decode_mf4(file.data(), file.size());
    ASSERT_TRUE(got.error.empty()) << got.error;
    ASSERT_EQ(got.frames.size(), 1u);
    const auto& f = got.frames[0];
    EXPECT_EQ(f.channel, "CAN2");
    EXPECT_EQ(f.timestamp_us, 50);
    EXPECT_EQ(f.id, 0x20u);
    EXPECT_EQ(f.dlc, 8);
    EXPECT_TRUE(f.err);
    EXPECT_EQ(f.data, (std::vector<uint8_t>{0x00, 0x00, 0x01, 0x19, 0x00, 0x00, 0x00, 0x00}));
}
```

- [ ] **Step 4: Run tests — expect RED**

Run:

```bash
make -C packages/canedge-cyphal test-unit
```

Expected: `LegacyClassicRxFrame` and/or `LegacyErrorFrame` FAIL with `got.error` containing `MF4 virtual channel has the wrong type` (or similar). Existing tests still PASS.

- [ ] **Step 5: Commit**

```bash
git add packages/canedge-cyphal/tests/cpp/mdf_builder.hpp packages/canedge-cyphal/tests/cpp/test_decode.cpp
git commit -m "$(cat <<'EOF'
test: add Decode coverage for legacy type-0 BusChannel

EOF
)"
```

---

### Task 2: Implement `BusPlan` in `decode.cpp`

**Files:**
- Modify: `packages/canedge-cyphal/cpp/src/decode.cpp`
- Test: `packages/canedge-cyphal/tests/cpp/test_decode.cpp` (from Task 1)

**Interfaces:**
- Consumes: `BitField`, `virtual_int`, `read_bits`, `Channel`, existing `DataPlan` / error decode
- Produces:
  - `struct BusPlan { bool constant = false; int64_t value = 0; BitField bits; };`
  - `const char* bind_bus(const uint8_t* data, size_t size, const std::vector<size_t>& blocks, const Channel* channel, BusPlan& out)`
  - `const char* apply_bus(const BusPlan& bus, const uint8_t* rec, size_t rec_len, std::string& channel)`

- [ ] **Step 1: Add `BusPlan`, `bind_bus`, `apply_bus` next to `FlagPlan`**

```cpp
struct BusPlan {
    bool constant = false;
    int64_t value = 0;
    BitField bits;
};

const char* bind_bus(const uint8_t* data, size_t size, const std::vector<size_t>& blocks, const Channel* channel,
                     BusPlan& out) {
    if (channel == nullptr) return "MF4 data frame is missing a channel.";
    if (channel->type == 6) {
        const char* error = nullptr;
        int64_t value = 0;
        if (!virtual_int(data, size, blocks, *channel, 0, 2147483647, value, &error)) return error;
        out.constant = true;
        out.value = value;
        out.bits = {};
        return nullptr;
    }
    if (channel->type != 0) return "MF4 channel type is unsupported.";
    out.constant = false;
    out.value = 0;
    out.bits.byte_offset = channel->byte_offset;
    out.bits.bit_offset = channel->bit_offset;
    out.bits.bit_count = channel->bit_count;
    return nullptr;
}

const char* apply_bus(const BusPlan& bus, const uint8_t* rec, size_t rec_len, std::string& channel) {
    int64_t value = bus.value;
    if (!bus.constant) {
        const char* error = nullptr;
        uint64_t bits = 0;
        if (!read_bits(rec, rec_len, bus.bits.byte_offset, bus.bits.bit_offset, bus.bits.bit_count, bits, &error)) {
            return error;
        }
        if (bits > 2147483647ull) return "MF4 virtual channel value is out of range.";
        value = static_cast<int64_t>(bits);
    }
    channel = "CAN" + std::to_string(value);
    return nullptr;
}
```

Replace `DataPlan::channel` (`std::string`) with `DataPlan::bus` (`BusPlan`).

- [ ] **Step 2: Wire data-frame path**

In `build_data_plan`, replace:

```cpp
int64_t bus = 0;
if (!virtual_int(data, size, blocks, *fields.bus, 0, 2147483647, bus, &error)) return error;
plan.channel = "CAN" + std::to_string(bus);
```

with:

```cpp
if (const char* bus_error = bind_bus(data, size, blocks, fields.bus, plan.bus)) return bus_error;
```

In `decode_prepared_frame`, replace `frame.channel = plan.channel;` with:

```cpp
if (const char* bus_error = apply_bus(plan.bus, rec, rec_len, frame.channel)) return bus_error;
```

- [ ] **Step 3: Wire error-frame path**

In `decode_error_frame`, replace the `virtual_int` + `frame.channel = ...` block with bind+apply. Error-frame missing bus should return `"MF4 error frame is missing a channel."` — either specialize `bind_bus` with a message parameter, or check `bus == nullptr` before calling `bind_bus` and keep the existing missing-channel message (preferred: keep the nullptr check that already exists, then call `bind_bus`).

```cpp
BusPlan bus_plan;
if (const char* bus_error = bind_bus(data, size, blocks, bus, bus_plan)) return bus_error;
if (const char* bus_error = apply_bus(bus_plan, rec, group.data_bytes, frame.channel)) return bus_error;
```

- [ ] **Step 4: Run tests — expect GREEN**

```bash
make -C packages/canedge-cyphal test-unit
```

Expected: all Decode tests PASS, including `LegacyClassicRxFrame` and `LegacyErrorFrame`.

Also:

```bash
make -C packages/canedge-cyphal test
```

Expected: unit + any golden/package tests PASS.

- [ ] **Step 5: Manual smoke on one real old file**

```bash
packages/canedge-cyphal/build/canedge-mf4 \
  /var/lasse/canedge/canedge/2E1D090E/00000003/00000001-631098D4.MF4 \
  >/tmp/legacy-smoke.arrows
echo exit:$?
# non-zero size:
wc -c /tmp/legacy-smoke.arrows
```

Expected: exit 0, non-empty stdout, empty/no fatal stderr.

- [ ] **Step 6: Commit**

```bash
git add packages/canedge-cyphal/cpp/src/decode.cpp
git commit -m "$(cat <<'EOF'
feat: decode type-0 BusChannel in canedge-mf4

EOF
)"
```

---

### Task 3: Amend parent MF4 design note

**Files:**
- Modify: `docs/superpowers/specs/2026-11-27-canedge-mf4-design.md`

**Interfaces:**
- Consumes: legacy channels design decision (type 0 or 6 for `BusChannel`)
- Produces: parent spec sentence allowing type-0 `BusChannel`

- [ ] **Step 1: Edit the bit-field / virtual-channel paragraph**

Near the existing text that says `BusChannel`, `IDE`, `Dir`, and `EDL` are virtual constants on the session fixture, add that `BusChannel` may also be a fixed-length unsigned bit field (`cn_type` 0), matching how flags already allow both forms. Keep the session-fixture virtual description intact.

- [ ] **Step 2: Commit**

```bash
git add docs/superpowers/specs/2026-11-27-canedge-mf4-design.md
git commit -m "$(cat <<'EOF'
docs: allow type-0 BusChannel in canedge-mf4 design

EOF
)"
```

---

### Task 4: Acceptance — re-convert legacy hive sources

**Files:**
- None in-repo (runtime under `/var/lasse/canedge/`)

**Interfaces:**
- Consumes: rebuilt `packages/canedge-cyphal/build/canedge-mf4`
- Produces: cleared `.error` markers and new frame parquet for the legacy cohort

- [ ] **Step 1: Ensure Release binary is current**

```bash
make -C packages/canedge-cyphal
```

- [ ] **Step 2: Clear only virtual-channel error markers for the legacy cohort**

Delete markers whose text contains `MF4 virtual channel has the wrong type` under `/var/lasse/canedge/canedge/` (primarily `2E1D090E`). Do **not** delete the MFC checksum marker for `3544BCD3/00001416/00000009-6AE0CC44.MFC.error`.

```bash
# Example approach — implement carefully:
find /var/lasse/canedge/canedge -name '*.error' -print0 |
  while IFS= read -r -d '' m; do
    if grep -q 'MF4 virtual channel has the wrong type' "$m"; then
      rm -f "$m"
    fi
  done
```

- [ ] **Step 3: Re-convert**

```bash
uv run --package canedge-cyphal canedge-cyphal \
  --skip-reassemble \
  --mf4-dir /var/lasse/canedge/canedge \
  --frames-dir /var/lasse/canedge/frames \
  -j 8
```

Expected: convert completes; legacy `2E1D090E` sessions that previously only had markers now have frame parquet under `/var/lasse/canedge/frames/logger=2E1D090E/session=…`. Spot-check session `00000003`. The checksum-corrupt MFC may still fail (allowed).

- [ ] **Step 4: Verify acceptance gate**

```bash
# No remaining virtual-channel markers:
find /var/lasse/canedge/canedge -name '*.error' -exec grep -l 'MF4 virtual channel has the wrong type' {} + | wc -l
# Expect: 0

# Early session has parquet:
ls /var/lasse/canedge/frames/logger=2E1D090E/session=00000003/
```

- [ ] **Step 5: Commit a short note only if something in-repo changed**

Acceptance mutates `/var/lasse/canedge/` only. If no repo files changed, do not create an empty commit. Optionally append a one-line note to the plan’s checkbox progress via the SDD ledger — no docs commit required unless the operator wants a run log in-repo.

---

## Spec coverage checklist

| Spec requirement | Task |
| --- | --- |
| `BusPlan` type 6 + type 0 | Task 2 |
| Error-frame same helper | Task 2 |
| Synthetic legacy builder + 2 Decode tests | Task 1 |
| Parent design amendment | Task 3 |
| Unit tests green | Task 2 |
| Manual real-file smoke | Task 2 Step 5 |
| Hive re-convert acceptance under `/var/lasse/canedge/` | Task 4 |
| MFC checksum out of scope | Task 4 |
