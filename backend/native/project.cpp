// 仅处理已经完成消隐和量程检查的同步块，不持有调用方的缓冲区。
#include <cmath>
#include <cstdint>
#ifdef _WIN32
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C" __attribute__((visibility("default")))
#endif

API int zv_project_v1(const float* data, int rows, int stride, int x, int y,
                      const uint8_t* visible, const double* limits, int sign,
                      int64_t* density) noexcept {
    if (!data || !visible || !limits || !density || rows < 0 || stride < 2 ||
        stride > 4 || x < 0 || x >= stride || y < 0 || y >= stride || x == y ||
        (sign != 1 && sign != -1)) return -1;
    const double dx = limits[1] - limits[0], dy = limits[3] - limits[2];
    if (!(dx > 0 && dy > 0)) return -1;
    for (int i = 0; i < rows; ++i, data += stride) {
        if (!visible[i]) continue;
        const double u = std::nearbyint(24.0 + (data[x] - limits[0]) * 592.0 / dx);
        const double v = std::nearbyint(456.0 - (data[y] - limits[2]) * 432.0 / dy);
        if (!(u >= 0 && u < 640 && v >= 0 && v < 480)) continue;
        density[static_cast<int>(v)*640 + static_cast<int>(u)] += sign;
    }
    return 0;
}
