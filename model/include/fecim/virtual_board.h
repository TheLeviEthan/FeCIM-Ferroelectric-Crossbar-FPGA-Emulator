// fecim/virtual_board.h -- the board's host-protocol layer on top of ModelExact.
//
// VirtualBoard takes one request frame, exactly as the host sends it
// ([A5][CMD][LEN:2][PAYLOAD][CRC8], protocol.md §3), applies it to a
// ModelExact the way the board's packet_parser + config_regs + readout do,
// and returns the reply frame the board must send ([5A][STATUS][LEN:2][PAYLOAD][CRC8]).
//
// Two users, one implementation:
//   * model/cosim/run_top       -- the expected side of the full-top co-sim (C5);
//   * model/tools/fecim_wire_model -- ModelExact on stdin/stdout, so the host
//     driver can talk to the exact model through its real protocol code (C8).
//
// Written from protocol.md; where the spec is silent it follows the RTL, and
// each such point is marked SPEC-SILENT. Link-level fields the model cannot
// observe are predicted from the frames it has seen (see run_top.cpp).

#pragma once

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>

#include "fecim/model_exact.h"
#include "fecim/params.h"

namespace fecim {
namespace vboard {

inline constexpr std::size_t kMaxPayload    = 512;
inline constexpr std::uint8_t kSyncH2F = 0xA5, kSyncF2H = 0x5A;

inline const char* cmd_name(int c) {
    switch (c) {
    case 0x01: return "WRITE_WEIGHTS"; case 0x02: return "WRITE_ACT";
    case 0x03: return "SET_CONFIG";    case 0x04: return "COMPUTE";
    case 0x05: return "READ_RESULT";   case 0x06: return "IDENTIFY";
    case 0x07: return "GET_CONFIG";    case 0x08: return "READ_ARGMAX";
    case 0x09: return "WRITE_ATTEN";   default:   return "UNKNOWN";
    }
}

inline std::uint8_t crc8(const std::uint8_t* p, std::size_t n) {   // protocol.md §3.1, written here independently
    std::uint8_t c = 0;
    for (std::size_t i = 0; i < n; ++i) {
        c ^= p[i];
        for (int b = 0; b < 8; ++b) c = static_cast<std::uint8_t>((c & 0x80) ? (c << 1) ^ 0x07 : (c << 1));
    }
    return c;
}

inline void put16(std::vector<std::uint8_t>& v, std::uint32_t x) { v.push_back(x & 0xFF); v.push_back((x >> 8) & 0xFF); }
inline void put32(std::vector<std::uint8_t>& v, std::uint32_t x) { put16(v, x & 0xFFFF); put16(v, x >> 16); }

struct Reply {
    std::vector<std::uint8_t> bytes;
    int cmd = 0;
    int masked_seq = -1;          // model's result_seq when STATUS[15:8] is masked
    std::uint16_t rd_start = 0;   // READ_RESULT field naming
};

class VirtualBoard {
public:
    std::uint16_t magic = 0xFEC1;
    std::uint8_t  proto = 0x02, build = 0x02;
    std::uint32_t baud_after = 0;          // non-zero: the frame switched BAUD_INC
    bool          mask_result_seq = false; // run_top: STATUS[15:8] not compared (RTL ties it to 0)

    Reply reply(const std::vector<std::uint8_t>& f) {
        Reply e;
        baud_after = 0;
        e.cmd = f.size() > 1 ? f[1] : -1;
        Status st = ST_OK;
        std::vector<std::uint8_t> pl;

        const std::size_t len = f.size() >= 4 ? static_cast<std::size_t>(f[2] | (f[3] << 8)) : 0;
        if (len > kMaxPayload) {                     // §3.2: rejected at the length field
            return finish(e, error(ST_BAD_LEN), pl);
        }
        if (f.size() != 5 + len) {               // caller's framing error, not a protocol case
            std::fprintf(stderr, "virtual_board: frame has %zu bytes, LEN says %zu\n", f.size(), 5 + len);
            std::exit(2);
        }
        const std::uint8_t* p = f.data() + 4;
        const int cmd = f[1];
        const bool bulk = cmd == 0x01 || cmd == 0x02 || cmd == 0x09;
        // Bulk data streams into memory as it arrives, before the CRC is seen
        // (§4.1: "a CRC failure leaves that chunk partially written").
        if (bulk && len >= 3) {
            const std::uint32_t addr0 = p[0] | (p[1] << 8);
            for (std::size_t i = 2; i < len; ++i) apply_bulk(cmd, addr0 + static_cast<std::uint32_t>(i - 2), p[i]);
        }
        if (crc8(f.data() + 1, 3 + len) != f[4 + len]) {
            ++crc_errors_;
            return finish(e, error(ST_CRC_ERR), pl);
        }
        switch (cmd) {
        case 0x01: case 0x02: case 0x09:
            if (len < 3) st = ST_BAD_LEN;
            break;
        case 0x03: {                                  // SET_CONFIG [reg:1][value:4]
            if (len != 5) { st = ST_BAD_LEN; break; }
            const std::uint32_t v = p[1] | (p[2] << 8) | (p[3] << 16) | (std::uint32_t(p[4]) << 24);
            st = m.set_reg(p[0], v);                  // §6.0 access policy lives in the model
            if (st == ST_OK && p[0] == REG_BAUD_INC) baud_after = v & 0xFFFF;
            break;
        }
        case 0x07: {                                  // GET_CONFIG [reg:1]
            if (len != 1) { st = ST_BAD_LEN; break; }
            std::uint32_t v = 0;
            st = m.get_reg(p[0], v);
            if (st == ST_OK && p[0] == REG_STATUS) {
                v = (v & ~(1u << 5)) | (last_err_ ? 1u << 5 : 0u);   // predicted, not masked
                if (mask_result_seq) { e.masked_seq = static_cast<int>((v >> 8) & 0xFF); v &= ~0xFF00u; }
            }
            if (st == ST_OK) put32(pl, v);
            break;
        }
        case 0x04:                                    // COMPUTE: replies on completion
            if (len != 0) { st = ST_BAD_LEN; break; }
            if (m.busy()) { st = ST_BUSY; break; }
            m.start_compute();
            for (int i = 0; i < 100000 && (i == 0 || m.state() != CTRL_IDLE); ++i) m.step();
            break;
        case 0x05: {                                  // READ_RESULT [start:2][count:2]
            if (len != 4) { st = ST_BAD_LEN; break; }
            const int start = p[0] | (p[1] << 8), count = p[2] | (p[3] << 8);
            // SPEC-SILENT / SPEC-CONFLICT: §4.4 bounds start+count by TILE_COLS,
            // §5 says "outside the configured tile". The parser bounds by
            // ACTIVE_COLS and rejects count == 0; this follows the parser.
            if (count == 0 || start + count > m.config().active_cols) { st = ST_ADDR_RANGE; break; }
            const auto y = m.results();
            for (int i = 0; i < count; ++i) put32(pl, static_cast<std::uint32_t>(y[static_cast<std::size_t>(start + i)]));
            e.rd_start = static_cast<std::uint16_t>(start);
            break;
        }
        case 0x06:                                    // IDENTIFY, §4.5
            if (len != 0) { st = ST_BAD_LEN; break; }
            put16(pl, magic); pl.push_back(proto); pl.push_back(build);
            put16(pl, NUM_LANES); put16(pl, TILE_ROWS); put16(pl, TILE_COLS);
            put16(pl, 0);                             // framing errors: the virtual UART is clean
            put16(pl, crc_errors_);
            put16(pl, 0);                             // timeouts: frames are never left half-sent
            break;
        case 0x08: {                                  // READ_ARGMAX, §4.6
            if (len != 0) { st = ST_BAD_LEN; break; }
            const auto a = m.argmax();
            put16(pl, a.max_idx);
            put32(pl, static_cast<std::uint32_t>(a.max_val));
            put32(pl, static_cast<std::uint32_t>(a.second_val));
            break;
        }
        default:
            st = ST_UNKNOWN_CMD;
        }
        if (st != ST_OK) { pl.clear(); error(st); }
        return finish(e, st, pl);
    }

    ModelExact m;

private:
    Status error(Status s) { last_err_ = true; return s; }

    void apply_bulk(int cmd, std::uint32_t addr, std::uint8_t v) {
        if (cmd == 0x01) {
            if (addr >= static_cast<std::uint32_t>(TILE_ROWS * TILE_COLS)) { stim_range(addr); return; }
            m.write_weight(static_cast<int>(addr % TILE_ROWS), static_cast<int>(addr / TILE_ROWS),
                           static_cast<std::int8_t>(v));
        } else {
            if (addr >= static_cast<std::uint32_t>(TILE_ROWS)) { stim_range(addr); return; }
            if (cmd == 0x02) m.write_activation(static_cast<int>(addr), v);
            else             m.write_atten(static_cast<int>(addr), v);
        }
    }
    void stim_range(std::uint32_t addr) {
        // SPEC-SILENT: the parser does not range-check bulk addresses (the RTL
        // aliases them, keeping the low address bits). The model refuses to
        // guess an alias: the write is dropped and counted.
        ++out_of_range_writes;
        (void)addr;
    }
public:
    int out_of_range_writes = 0;
private:

    Reply& finish(Reply& e, Status st, const std::vector<std::uint8_t>& pl) {
        std::vector<std::uint8_t>& b = e.bytes;
        b = {kSyncF2H, static_cast<std::uint8_t>(st)};
        put16(b, static_cast<std::uint32_t>(pl.size()));
        b.insert(b.end(), pl.begin(), pl.end());
        b.push_back(crc8(b.data() + 1, b.size() - 1));
        return e;
    }

    std::uint16_t crc_errors_ = 0;
    bool          last_err_ = false;
};

} // namespace vboard
} // namespace fecim
