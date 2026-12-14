// 后台原始段写盘。只能在父进程创建的工作目录中按顺序生成临时段。
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#else
#include <unistd.h>
#endif

static bool sync_file(FILE* out) {
    if (std::fflush(out)) return false;
#ifdef _WIN32
    return _commit(_fileno(out)) == 0;
#else
    return fsync(fileno(out)) == 0;
#endif
}

static bool segment(FILE* out, const unsigned char* header) {
    uint32_t channels = 0;
    std::memcpy(&channels, header + 16, 4);
    if (std::memcmp(header, "ZWRAW01", 8) || channels < 2 || channels > 3 ||
        std::fwrite(header, 1, 64, out) != 64) return false;
    uint64_t frames = 0;
    std::array<unsigned char, 4096*3*4> buf;
    for (;;) {
        uint32_t bytes = 0;
        if (std::fread(&bytes, 4, 1, stdin) != 1) return false;
        if (!bytes) break;
        if (bytes > buf.size() || bytes % (4*channels) ||
            std::fread(buf.data(), 1, bytes, stdin) != bytes ||
            std::fwrite(buf.data(), 1, bytes, out) != bytes) return false;
        frames += bytes / (4*channels);
    }
    return frames && !std::fseek(out, 40, SEEK_SET)
        && std::fwrite(&frames, 8, 1, out) == 1 && sync_file(out);
}

int main() {
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) < 0 ||
        _setmode(_fileno(stdout), _O_BINARY) < 0) return 1;
#endif
    // 聚合小块磁盘写入，整个进程复用缓冲区，关闭每段前仍须同步。
    static char buffer[1024 * 1024];
    for (unsigned int n=1; ; ++n) {
        unsigned char header[64];
        const size_t read = std::fread(header, 1, sizeof(header), stdin);
        if (!read && std::feof(stdin)) return 0;
        if (read != sizeof(header) || n > 10000) return 2;
        char name[40];
        std::snprintf(name, sizeof(name), "part_%04u.zwraw.tmp", n);
        FILE* out = std::fopen(name, "wbx");
        if (!out) return 3;
        bool ok = std::setvbuf(out, buffer, _IOFBF, sizeof(buffer)) == 0
                  && segment(out, header);
        if (std::fclose(out) != 0 || !ok) return 4;
        if (std::putchar('K') == EOF || std::fflush(stdout)) return 5;
    }
}
