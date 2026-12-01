// model/tools/fecim_wire_model.cpp -- ModelExact behind the real wire protocol.
//
// Reads host request frames on stdin and writes the reply frames the board
// would send on stdout, byte for byte (protocol.md §3), using the same
// VirtualBoard the full-top co-sim (run_top) checks the RTL against.
//
// Purpose (task C8): the host driver can talk to the bit-exact model through
// its own unmodified protocol code -- FeCIMDriver over a pipe instead of a
// serial port -- so "hardware == model" compares two far ends behind the same
// driver, encoder, chunking and parser. sw/examples/check_hw_vs_model.py
// starts this as a subprocess.
//
// Framing: hunt for 0xA5, read CMD and LEN; LEN > MAX_PAYLOAD is answered at
// once (the board rejects it at the length field, no payload follows);
// otherwise read LEN payload bytes and the CRC, then answer. Exits at EOF.
//
//   fecim_wire_model [--build-id N]     (default: BUILD_ID from params; IDENTIFY reports it)

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

#include "fecim/virtual_board.h"

using namespace fecim;
using namespace fecim::vboard;

namespace {
bool read_byte(std::uint8_t& b) {
    const int c = std::fgetc(stdin);
    if (c == EOF) return false;
    b = static_cast<std::uint8_t>(c);
    return true;
}
} // namespace

int main(int argc, char** argv) {
    VirtualBoard vb;
    for (int i = 1; i + 1 < argc; ++i)
        if (!std::strcmp(argv[i], "--build-id")) vb.build = static_cast<std::uint8_t>(std::strtoul(argv[i + 1], nullptr, 0));

    std::vector<std::uint8_t> f;
    std::uint8_t b = 0;
    for (;;) {
        do { if (!read_byte(b)) return 0; } while (b != kSyncH2F);   // hunt
        f.assign(1, b);
        for (int i = 0; i < 3; ++i) { if (!read_byte(b)) return 0; f.push_back(b); }
        const std::size_t len = f[2] | (f[3] << 8);
        if (len <= kMaxPayload)
            for (std::size_t i = 0; i < len + 1; ++i) { if (!read_byte(b)) return 0; f.push_back(b); }
        const Reply r = vb.reply(f);
        std::fwrite(r.bytes.data(), 1, r.bytes.size(), stdout);
        std::fflush(stdout);
    }
}
