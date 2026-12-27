// 采集进程只输出 ZVB1 数据块。发布版不包含协议测试用的信号源。
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
using Clock = std::chrono::steady_clock;
using HardwareRanges = std::array<int, 4>;
static std::atomic<bool> shouldStop{false};
static std::vector<int> channelsFromMask(int mask) {
    std::vector<int> channels;
    for (int i=0; i<4; ++i) if (mask & (1 << i)) channels.push_back(i);
    return channels;
}

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#ifndef ZV_PROTOCOL_TEST
#include <windows.h>
static constexpr std::array<double, 12> kHardwareVoltsPerDiv{
    .002, .005, .01, .02, .05, .1, .2, .5, 1., 2., 5., 10.
};
class Device {
public:
    virtual ~Device() = default;
    virtual double connect(double, int, const HardwareRanges&) = 0;
    virtual size_t acquire(size_t, std::vector<float>&) = 0;
    virtual std::string source() const = 0;
    virtual std::string continuity() const = 0;
};
#include "hantek_device.h"
#endif

#pragma pack(push, 1)
struct Header {
    char magic[4] = {'Z','V','B','1'};
    uint32_t version = 1, mask = 0, rows = 0;
    uint64_t sequence = 0, start = 0, hostMs = 0;
    double rate = 0;
};
#pragma pack(pop)
static_assert(sizeof(Header) == 48 && sizeof(float) == 4);

int main(int argc, char** argv) try {
    if (argc != 7 && argc != 8) return 2;
    // 老版六参数采集工具只接受 4096 点。监控程序总是显式传入点数。
    const std::string length = argc == 8 ? argv[7] : "4096";
    if (length != "4096" && length != "8192") return 2;
    const uint32_t blockSize = length == "8192" ? 8192 : 4096;
    Header header;
    header.mask = std::stoi(argv[1]);
    const auto count = channelsFromMask(header.mask).size();
    if (header.mask > 15 || count < 2 || count > 3) return 2;
    const double requested = std::stod(argv[2]);
    HardwareRanges ranges{};
    for (int i=0; i<4; ++i) {
        ranges[i] = std::stoi(argv[3+i]);
        if (ranges[i] < 0 || ranges[i] > 11) return 2;
    }
#ifdef _WIN32
    if (_setmode(_fileno(stdout), _O_BINARY) < 0) return 3;
#endif
#ifdef ZV_PROTOCOL_TEST
    header.rate = requested;
#else
    // 父进程退出会关闭写管。驱动长时间未返回时也不能孤立占用设备。
    std::thread([] {
        std::getchar();
        shouldStop.store(true);
        std::this_thread::sleep_for(std::chrono::seconds(2));
        ExitProcess(1);
    }).detach();
    HantekDevice device(blockSize);
    header.rate = device.connect(requested, header.mask, ranges);
#endif
    std::vector<float> data;
    while (!shouldStop.load()) {
#ifdef ZV_PROTOCOL_TEST
        if (header.sequence == 3) break;
        header.rows = blockSize;
        data.assign(header.rows * count, static_cast<float>(header.sequence));
#else
        header.rows = static_cast<uint32_t>(device.acquire(blockSize, data));
#endif
        if (header.rows == 0 || data.size() != header.rows * count) break;
        header.hostMs = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        if (std::fwrite(&header, sizeof(header), 1, stdout) != 1 ||
            std::fwrite(data.data(), sizeof(float), data.size(), stdout) != data.size() ||
            std::fflush(stdout) != 0) return 4;
        header.start += header.rows;
        ++header.sequence;
    }
    return 0;
} catch (...) { return 1; }
