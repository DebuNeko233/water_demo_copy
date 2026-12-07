"""从实际数值渲染画布生成定框示意，额外需要 matplotlib（不属于应用依赖）。"""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.font_manager import FontProperties
import numpy as np

from rising_merge import generate
from calibrate import capture
from calibrate_roles import LAYOUT


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    fontpath = Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc')
    font = FontProperties(fname=str(fontpath)) if fontpath.exists() else FontProperties()
    plt.rcParams['svg.fonttype'] = 'path'
    cap = capture(generate(1., 200000, 42))
    cap.index = 6
    mask = cap.read()[1][:, :, 1] > 0
    image = np.ones((480, 640, 3))
    image[mask] = (.08, .50, .24)
    fig = plt.figure(figsize=(13, 7.2), facecolor='white')
    ax = fig.add_axes([.04, .14, .62, .77])
    ax.imshow(image, extent=(0, 640, 480, 0))
    colors = ['#3679cd', '#3679cd', '#da9a26', '#da9a26', '#9560c4', '#9560c4']
    for n, (x0, y0, x1, y1) in LAYOUT.rectangles().items():
        color = colors[n-1]
        ax.add_patch(Rectangle((x0, y0), x1-x0, y1-y0, facecolor=color, alpha=.10))
        ax.add_patch(Rectangle((x0, y0), x1-x0, y1-y0, fill=False, edgecolor=color, linewidth=1.8))
        ax.text(x0+7, y0+19, f'R{n}', color=color, fontsize=13, weight='bold')
    r = LAYOUT.baseline
    ax.add_patch(Rectangle((r.x, r.y), r.width, r.height, facecolor='#db5252', alpha=.12))
    ax.add_patch(Rectangle((r.x, r.y), r.width, r.height, fill=False, edgecolor='#b73333', linewidth=1.8))
    ax.text(305, 412, 'R7', fontsize=13, color='#b73333', weight='bold')
    # 非活动带必须标明：它属于可拖动框，但不参与扩展/侧边轮廓计量。
    cutoff = 192+int((408-192)*.85)
    ax.axhline(cutoff, xmin=.1, xmax=.9, color='#777', linestyle='--', linewidth=1)
    ax.annotate('', (86, 280), (117, 280), arrowprops={'arrowstyle':'->', 'color':colors[0], 'lw':2})
    ax.annotate('', (554, 280), (523, 280), arrowprops={'arrowstyle':'->', 'color':colors[1], 'lw':2})
    ax.set_xlim(45, 595); ax.set_ylim(437, 52)
    ax.set_xticks([64, 124, 180, 320, 460, 516, 576])
    ax.set_yticks([72, 104, 192, 300, cutoff, 421])
    ax.tick_params(labelsize=9, colors='#555')
    ax.set_xlabel('x / px', fontsize=11); ax.set_ylabel('y / px', fontsize=11)
    ax.spines[['top','right']].set_visible(False)
    fig.text(.05, .95, '七区域定框：扩展 / 两侧 / 顶端 / 基线', fontproperties=font, fontsize=20, weight='bold')
    text = [
        ('R1 / R2   向左右扩展', '#3679cd', '放在正常侧边之外。\n正常应基本为空，扩展后轨迹进入。'),
        ('R3 / R4   两侧轮廓', '#aa7416', '覆盖左右两侧及内部空间。\n只提取每行最外边缘，与正常参考比较。'),
        ('R5 / R6   顶端', '#9560c4', '覆盖左右顶端，并留出上下变化空间。\n逐列比较顶端高度，检测升降与变形。'),
        ('R7   基线下移', '#b73333', '正常基线约 y=384；R7 上边 y=389。\n比基线中心低 5 px，避开线宽与微噪声。'),
    ]
    for j, (title, color, body) in enumerate(text):
        y = .84-j*.165
        fig.text(.69, y, title, fontproperties=font, fontsize=14, weight='bold', color=color)
        fig.text(.69, y-.065, body, fontproperties=font, fontsize=11, color='#333', linespacing=1.6)
    fig.text(.05, .047, '虚线以下为 1–4 区的基线排除带（y≥375），不参与扩展/侧边包络计算；R7 独立检测。',
             fontproperties=font, fontsize=11, color='#555')
    fig.text(.69, .13, '固定画布 640×480 · 窗口 0.04 s\n模拟数据示意，实测需核对位置。', fontproperties=font, fontsize=10, color='#777')
    for suffix in ('png', 'svg'):
        fig.savefig(args.out/f'region_layout_v3.{suffix}', dpi=200, facecolor='white')


if __name__ == '__main__':
    main()
