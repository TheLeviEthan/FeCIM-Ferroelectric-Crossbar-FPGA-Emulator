// model/cosim/run_top.cpp -- full-top co-simulation over a virtual UART (task C5).
//
// The whole design, exactly as the board sees it: request frames are
// bit-banged into a Verilated fecim_top on ARDUINO_IO0 (8N1, LSB first), the
// RTL parses them, writes registers, streams weights through the write path,
// runs the sequencer and the array, and answers on ARDUINO_IO1. The same
// frames are decoded here and applied to ModelExact; the expected reply is
// built from the model and compared with the RTL's reply byte for byte.
//
//   L1: each non-ideality alone; L2: all six together; plus L0, tile sizes and
//   every protocol error path -- whatever gen_top_stimulus.py put in stim.bin.
//
// Per case (a 'C' record in the stimulus), the first mismatch is reported with
// the frame index, command, byte offset, the field it falls in (READ_RESULT:
// the column and both int32 values) and both bytes. A failing case does not
// stop the run: every case re-programs every register, the weights and the
// LFSRs, so the next one starts in sync. Exit 1 if any case failed.
//
// Reply fields the model cannot know, and how each is handled (README):
//   * IDENTIFY error counters: PREDICTED, not masked. CRC errors are counted
//     here from the frames sent with a bad CRC; framing errors and timeouts
//     must stay 0 (the virtual UART is clean and never stalls mid-frame).
//   * STATUS[5] last_err: PREDICTED -- the parser's err_latched is sticky from
//     the first error reply until reset.
//   * STATUS[15:8] result_seq: NOT COMPARED. config_regs drives it as 0 (no
//     port from the result buffer yet); the model counts. Each masked read is
//     counted and printed with the model's value. Remove kMaskResultSeq when
//     the port lands.
//
// Usage: run_top [stim.bin] [--stop] [--quiet]
//        run_top --serve      the Verilated board on stdin/stdout: request
//                             frames in, the RTL's reply frames out (for
//                             sw/examples/check_hw_vs_model.py --backend rtl)
// Build: make -C model/cosim run_top   (Verilates all of rtl/ with --top-module fecim_top)

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <memory>
#include <string>
#include <vector>

#include "Vfecim_top.h"
#include "verilated.h"

#include "fecim/model_exact.h"
#include "fecim/params.h"
#include "fecim/primitives.h"
#include "fecim/virtual_board.h"

using namespace fecim;
using namespace fecim::vboard;

namespace {

constexpr bool kMaskResultSeq = true;   // see header comment

// ===========================================================================
// DUT with a bit-accurate virtual UART on its two pins
// ===========================================================================
class Board {
public:
    Board() : ctx_(new VerilatedContext), dut_(new Vfecim_top(ctx_.get())) {
        dut_->MAX10_CLK1_50 = 0;
        dut_->KEY = 0b10;                 // KEY[0] = arst_n low: reset; KEY[1] released
        dut_->SW = 0;
        dut_->ARDUINO_IO0 = 1;            // UART idle high
        for (int i = 0; i < 8; ++i) tick();
        dut_->KEY = 0b11;
        for (int i = 0; i < 8; ++i) tick();
    }
    ~Board() { dut_->final(); }

    std::uint64_t cycles() const { return cyc_; }

    // Bit period for a BAUD_INC: 16 ticks of a 16-bit phase accumulator
    // = 16 * 65536 / inc clocks (baud_gen.sv). Transmit and receive are set
    // separately so a baud switch can be handled at the right moment (main()).
    static double period(std::uint32_t inc) { return 16.0 * 65536.0 / static_cast<double>(inc); }
    void set_tx_baud(std::uint32_t inc) { tx_period_ = period(inc); }
    void set_rx_baud(std::uint32_t inc) { rx_period_ = period(inc); }

    // Send bytes; meanwhile collect anything the DUT transmits.
    void send(const std::vector<std::uint8_t>& bytes) {
        for (std::uint8_t b : bytes) {
            // 10 bits: start 0, data LSB first, stop 1, each `period_` clocks.
            const double t0 = static_cast<double>(cyc_);
            for (int k = 0; k < 10; ++k) {
                const int bit = k == 0 ? 0 : k == 9 ? 1 : (b >> (k - 1)) & 1;
                dut_->ARDUINO_IO0 = static_cast<std::uint8_t>(bit);
                while (static_cast<double>(cyc_) < t0 + (k + 1) * tx_period_) tick();
            }
        }
        dut_->ARDUINO_IO0 = 1;
    }

    // Run until a complete reply frame has arrived (or `limit` clocks pass).
    bool receive(std::vector<std::uint8_t>& out, std::uint64_t limit) {
        const std::uint64_t end = cyc_ + limit;
        while (cyc_ < end) {
            if (rx_.size() >= 4) {
                const std::size_t len = rx_[2] | (rx_[3] << 8);
                if (rx_.size() >= 5 + len) {
                    out.assign(rx_.begin(), rx_.begin() + static_cast<long>(5 + len));
                    rx_.erase(rx_.begin(), rx_.begin() + static_cast<long>(5 + len));
                    return true;
                }
            }
            tick();
        }
        out = rx_;
        rx_.clear();
        return false;
    }

    std::size_t stray_bytes() const { return rx_.size(); }

private:
    void tick() {
        dut_->MAX10_CLK1_50 = 1; dut_->eval();
        dut_->MAX10_CLK1_50 = 0; dut_->eval();
        ++cyc_;
        sample_txd();
    }

    // Host-side receiver on ARDUINO_IO1: find the start edge, then sample the
    // middle of each bit.
    void sample_txd() {
        const int line = dut_->ARDUINO_IO1 & 1;
        if (!rx_busy_) {
            if (prev_line_ == 1 && line == 0) { rx_busy_ = true; rx_t0_ = static_cast<double>(cyc_); rx_bit_ = 0; rx_byte_ = 0; }
        } else if (static_cast<double>(cyc_) >= rx_t0_ + (rx_bit_ + 0.5) * rx_period_) {
            if (rx_bit_ == 0 && line != 0) rx_busy_ = false;            // glitch, not a start bit
            else if (rx_bit_ >= 1 && rx_bit_ <= 8) rx_byte_ |= static_cast<std::uint8_t>(line << (rx_bit_ - 1));
            else if (rx_bit_ == 9) {
                if (line != 1) std::printf("  ! framing error on TX line at cycle %llu\n",
                                           static_cast<unsigned long long>(cyc_));
                rx_.push_back(rx_byte_);
                rx_busy_ = false;
            }
            ++rx_bit_;
        }
        prev_line_ = line;
    }

    std::unique_ptr<VerilatedContext> ctx_;
    std::unique_ptr<Vfecim_top>       dut_;
    std::uint64_t cyc_ = 0;
    double        tx_period_ = period(BAUD_INC_115200);
    double        rx_period_ = period(BAUD_INC_115200);
    // receiver
    int           prev_line_ = 1;
    bool          rx_busy_ = false;
    double        rx_t0_ = 0;
    int           rx_bit_ = 0;
    std::uint8_t  rx_byte_ = 0;
    std::vector<std::uint8_t> rx_;
};

// Name the reply field a byte offset falls in, for the mismatch report.
std::string field_at(const Reply& e, std::size_t off) {
    if (off == 0) return "sync";
    if (off == 1) return "status";
    if (off <= 3) return "length";
    if (off == e.bytes.size() - 1) return "crc";
    const std::size_t p = off - 4;
    switch (e.cmd) {
    case 0x05: return "column " + std::to_string(e.rd_start + p / 4) + " byte " + std::to_string(p % 4);
    case 0x08: return p < 2 ? "max_idx" : p < 6 ? "max_val" : "second_val";
    case 0x06: { static const char* f[] = {"magic", "magic", "proto_ver", "build_id", "num_lanes", "num_lanes",
                     "tile_rows", "tile_rows", "tile_cols", "tile_cols", "framing_err_cnt", "framing_err_cnt",
                     "crc_err_cnt", "crc_err_cnt", "timeout_cnt", "timeout_cnt"};
                 return p < 16 ? f[p] : "?"; }
    case 0x07: return "value byte " + std::to_string(p);
    default:   return "payload byte " + std::to_string(p);
    }
}

std::int32_t word_at(const std::vector<std::uint8_t>& b, std::size_t off) {
    if (off + 4 > b.size()) return 0;
    return static_cast<std::int32_t>(b[off] | (b[off + 1] << 8) | (b[off + 2] << 16) | (std::uint32_t(b[off + 3]) << 24));
}

struct Case { std::string name; int frames = 0; int bad = 0; std::string first; };

void print_case(const Case& c, bool quiet) {
    if (quiet && !c.bad) return;
    std::printf("%s  %-74s %4d frames\n", c.bad ? "FAIL" : "ok  ", c.name.c_str(), c.frames);
    if (c.bad) std::printf("        first of %d mismatching frames: %s\n", c.bad, c.first.c_str());
    std::fflush(stdout);
}

} // namespace

// --serve: frames from stdin go out on the virtual UART; the RTL's replies go
// to stdout. The link is first switched to BAUD_INC 32768 by a frame of its
// own (reply discarded), so a full tile loads in seconds, not minutes; the
// host's own baud-switch frames are forwarded and followed like any other.
int serve() {
    Board board;
    auto exchange = [&](const std::vector<std::uint8_t>& f, std::vector<std::uint8_t>& reply) {
        std::uint32_t inc = 0;
        if (f.size() == 10 && f[1] == 0x03 && f[4] == REG_BAUD_INC && vboard::crc8(f.data() + 1, 8) == f[9])
            inc = (f[5] | (f[6] << 8)) & 0xFFFF;
        if (inc) board.set_rx_baud(inc);
        board.send(f);
        if (inc) board.set_tx_baud(inc);
        return board.receive(reply, 20'000'000);
    };
    std::vector<std::uint8_t> f, r;
    {   // fast link first
        f = {kSyncH2F, 0x03, 5, 0, REG_BAUD_INC, 0x00, 0x80, 0, 0};
        f.push_back(vboard::crc8(f.data() + 1, f.size() - 1));
        if (!exchange(f, r)) { std::fprintf(stderr, "run_top --serve: no reply to the baud switch\n"); return 1; }
    }
    for (;;) {
        int c;
        do { c = std::fgetc(stdin); if (c == EOF) return 0; } while (c != kSyncH2F);
        f.assign(1, kSyncH2F);
        for (int i = 0; i < 3; ++i) { if ((c = std::fgetc(stdin)) == EOF) return 0; f.push_back(static_cast<std::uint8_t>(c)); }
        const std::size_t len = f[2] | (f[3] << 8);
        if (len <= kMaxPayload)
            for (std::size_t i = 0; i < len + 1; ++i) { if ((c = std::fgetc(stdin)) == EOF) return 0; f.push_back(static_cast<std::uint8_t>(c)); }
        if (!exchange(f, r)) std::fprintf(stderr, "run_top --serve: incomplete reply (%zu bytes)\n", r.size());
        std::fwrite(r.data(), 1, r.size(), stdout);
        std::fflush(stdout);
    }
}

int main(int argc, char** argv) {
    for (int i = 1; i < argc; ++i)
        if (!std::strcmp(argv[i], "--serve")) return serve();
    std::string path = "stim.bin";
    bool stop = false, quiet = false;
    for (int i = 1; i < argc; ++i) {
        if (!std::strcmp(argv[i], "--stop")) stop = true;
        else if (!std::strcmp(argv[i], "--quiet")) quiet = true;
        else path = argv[i];
    }
    std::ifstream in(path, std::ios::binary);
    if (!in) { std::printf("run_top: cannot open %s (make it with gen_top_stimulus.py)\n", path.c_str()); return 2; }
    std::vector<std::uint8_t> stim((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());

    Board board;
    VirtualBoard host;
    host.mask_result_seq = kMaskResultSeq;
    std::vector<Case> cases;
    int frame_idx = 0, masked_reads = 0, last_masked_seq = -1;

    for (std::size_t pos = 0; pos + 3 <= stim.size();) {
        const char tag = static_cast<char>(stim[pos]);
        const std::size_t n = stim[pos + 1] | (stim[pos + 2] << 8);
        const std::vector<std::uint8_t> data(stim.begin() + static_cast<long>(pos + 3),
                                             stim.begin() + static_cast<long>(pos + 3 + n));
        pos += 3 + n;
        if (tag == 'H') {
            host.magic = static_cast<std::uint16_t>(data[0] | (data[1] << 8));
            host.proto = data[2];
            host.build = data[3];
            continue;
        }
        if (tag == 'C') {
            if (!cases.empty()) print_case(cases.back(), quiet);
            cases.push_back({std::string(data.begin(), data.end())});
            continue;
        }
        if (tag != 'F' || cases.empty()) { std::printf("run_top: bad stimulus record\n"); return 2; }

        Case& c = cases.back();
        ++c.frames;
        ++frame_idx;
        const Reply e = host.reply(data);
        // Baud switch (SET_CONFIG BAUD_INC), handled here and only here. The
        // RTL applies the new BAUD_INC on the edge after the write, before
        // packet_tx starts, so the reply comes at the NEW rate (A2). The
        // parser accepts the CRC byte at mid-stop-bit, i.e. half an old bit
        // before the host finishes sending it, so the host receiver must be
        // at the new rate before the frame goes out; the transmitter changes
        // after.
        if (host.baud_after) board.set_rx_baud(host.baud_after);
        board.send(data);
        if (host.baud_after) board.set_tx_baud(host.baud_after);
        std::vector<std::uint8_t> got;
        const bool complete = board.receive(got, 3'000'000);
        if (e.masked_seq >= 0) { ++masked_reads; last_masked_seq = e.masked_seq; }

        std::string why;
        if (!complete) {
            why = "no complete reply (got " + std::to_string(got.size()) + " bytes)";
        } else if (got != e.bytes) {
            std::size_t off = 0;
            while (off < got.size() && off < e.bytes.size() && got[off] == e.bytes[off]) ++off;
            char buf[256];
            if (off < got.size() && off < e.bytes.size()) {
                std::snprintf(buf, sizeof buf, "byte %zu (%s): rtl 0x%02X, model 0x%02X",
                              off, field_at(e, off).c_str(), got[off], e.bytes[off]);
                why = buf;
                if (e.cmd == 0x05 && off >= 4 && off < e.bytes.size() - 1) {
                    const std::size_t w = 4 + (off - 4) / 4 * 4;
                    std::snprintf(buf, sizeof buf, "; column %zu: rtl %d, model %d",
                                  e.rd_start + (off - 4) / 4, word_at(got, w), word_at(e.bytes, w));
                    why += buf;
                }
            } else {
                std::snprintf(buf, sizeof buf, "length: rtl %zu bytes, model %zu", got.size(), e.bytes.size());
                why = buf;
            }
        }
        if (!why.empty()) {
            if (c.bad++ == 0) {
                char head[160];
                std::snprintf(head, sizeof head, "frame %d (%s, case frame %d): ", frame_idx,
                              cmd_name(e.cmd), c.frames);
                c.first = head + why;
            }
            if (stop) break;
        }
    }

    // ---- report ----------------------------------------------------------------
    if (!cases.empty()) print_case(cases.back(), quiet);
    int failed = 0;
    for (const Case& c : cases) failed += c.bad ? 1 : 0;
    if (failed) {
        std::printf("\nfailed cases:\n");
        for (const Case& c : cases) if (c.bad) std::printf("  %s\n", c.name.c_str());
    }
    if (host.out_of_range_writes)
        std::printf("FAIL  stimulus wrote %d bulk bytes outside the tile (generator bug)\n",
                    host.out_of_range_writes), ++failed;
    if (board.stray_bytes())
        std::printf("FAIL  %zu unexpected bytes left on the TX line\n", board.stray_bytes()), ++failed;
    if (masked_reads)
        std::printf("note: STATUS[15:8] result_seq masked in %d reads (config_regs ties it to 0; "
                    "model's last value %d)\n", masked_reads, last_masked_seq);
    std::printf("%s: full-top co-sim, %zu cases, %d frames, %d failed, %llu cycles\n",
                failed ? "FAIL" : "PASS", cases.size(), frame_idx, failed,
                static_cast<unsigned long long>(board.cycles()));
    return failed ? 1 : 0;
}
