// 仅在临时测试目录加载，模拟 HT6004BX 的三通道 NORMAL 窗口。
#include <windows.h>
#define API __declspec(dllexport)
typedef struct {
    WORD mask, div, source, hpos, vpos, slope;
    DWORD length, read;
} ControlPrefix;
static DWORD rows;
static unsigned trigger;

API WORD WINAPI dsoHTDeviceConnect(WORD device) { return device == 3; }
API WORD WINAPI dsoInitHard(WORD d) { return d == 3; }
API WORD WINAPI dsoHTADCCHModGain(WORD d, WORD ch) { return 1; }
API WORD WINAPI dsoHTSetSampleRate(WORD d, WORD mode, void *relay, ControlPrefix *c) {
    rows = c->length;
    return mode == 0 && c->div == 15 && c->mask == 7 && rows == c->read
        && (rows == 4096 || rows == 8192);
}
API WORD WINAPI dsoHTSetCHAndTrigger(WORD d, void *r, WORD div) { return 1; }
API WORD WINAPI dsoHTSetRamAndTrigerControl(WORD d, WORD div, WORD mask, WORD src, WORD peak) { return 1; }
API WORD WINAPI dsoHTSetCHPos(WORD d, WORD scale, WORD pos, WORD ch, WORD mode) { return 1; }
API WORD WINAPI dsoHTSetVTriggerLevel(WORD d, WORD pos, WORD sensitivity) { return 1; }
API WORD WINAPI dsoHTSetTrigerMode(WORD d, WORD mode, WORD slope, WORD coupling) { return 1; }
API FLOAT WINAPI dsoGetSampleRate(WORD d) { return 1250000.f; }
API WORD WINAPI dsoHTStartCollectData(WORD d, WORD start) { return 1; }
API WORD WINAPI dsoHTGetState(WORD d) { return 2; }
API WORD WINAPI dsoHTGetData(WORD d, WORD *a, WORD *b, WORD *c, WORD *unused, ControlPrefix *ctl) {
    if (ctl->length != rows || ctl->read != rows) return 0;
    ++trigger;
    Sleep(15);
    // 模拟 SDK 第四块声称已写满，但实际少写一个通道的最后一点。
    const int partial = trigger == 4 && GetEnvironmentVariableA("ZV_TEST_SHORT", NULL, 0);
    for (DWORD i = 0; i < rows; ++i) {
        a[i] = i % 1250 < 625 ? 140 : 210;
        b[i] = 128;
        if (!partial || i + 1 < rows) c[i] = (i < 4096 ? 128 : 160) + (trigger % 16);
    }
    return trigger < 5 || !GetEnvironmentVariableA("ZV_TEST_SHORT", NULL, 0);
}
