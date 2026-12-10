"""Draw the six figures embedded in the AI-07 software design specification."""

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

NAVY = "#153047"
TEAL = "#12675e"
SLATE = "#466278"
STROKE = "#91a7b3"
LIGHT = "#f1f6f8"
MINT = "#eaf5f1"
AMBER = "#945519"
WARM = "#fbf3e6"
DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "docs/design/sdd-figures"


def chinese_font(requested):
    if requested:
        return Path(requested)
    paths = {Path(font.fname).name.lower(): Path(font.fname) for font in font_manager.fontManager.ttflist}
    for name in ("msyh.ttc", "noto sans sc (truetype).otf", "notosanscjk-regular.ttc", "pingfang.ttc"):
        if name in paths:
            return paths[name]
    raise SystemExit("Pass --font with the path of a Chinese font (e.g. Microsoft YaHei or Noto Sans CJK).")


class Figure:
    def __init__(self, width, height, font):
        self.fig = plt.figure(figsize=(width, height), facecolor="white")
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set(xlim=(0, width), ylim=(0, height))
        self.ax.set_aspect("equal")
        self.ax.axis("off")
        self.font = font

    def text(self, x, y, value, *, size=12, color=NAVY, align="center", zorder=5):
        self.ax.text(x, y, value, fontproperties=self.font, fontsize=size, color=color,
                     ha=align, va="center", linespacing=1.25, zorder=zorder)

    def box(self, x, y, w, h, title, detail="", *, fill=LIGHT, border=STROKE, size=13):
        self.frame(x, y, w, h, fill, border, 3)
        self.text(x, y + (.14 if detail else 0), title, size=size)
        if detail:
            self.text(x, y - .17, detail, size=10.7, color=SLATE)

    def frame(self, x, y, w, h, fill, border, level=0):
        self.ax.add_patch(FancyBboxPatch(
            (x - w/2, y - h/2), w, h, boxstyle="round,pad=0.01,rounding_size=0.12",
            facecolor=fill, edgecolor=border, linewidth=.9, zorder=level,
        ))

    def line(self, *points, label="", label_at=None, arrow="->", dashed=False, color=SLATE):
        for a, b in zip(points[:-2], points[1:-1]):
            self.ax.plot((a[0], b[0]), (a[1], b[1]), color=color, linewidth=1, zorder=2)
        self.ax.add_patch(FancyArrowPatch(
            points[-2], points[-1], arrowstyle=arrow, color=color, linewidth=1,
            mutation_scale=13, shrinkA=0, shrinkB=0, linestyle="--" if dashed else "-",
            zorder=2,
        ))
        if label:
            if label_at is None:
                label_at = ((points[0][0] + points[-1][0])/2, (points[0][1] + points[-1][1])/2 + .15)
            self.text(*label_at, label, size=10.5, color=color)

    def save(self, path):
        self.fig.savefig(path, dpi=235, facecolor="white")
        plt.close(self.fig)


def context(font):
    f = Figure(11, 5.60, font)

    # The only cross-layer request path from the browser is through the Web entry.
    f.frame(5.5, 5.04, 10.62, .85, "#f2f6fa", STROKE)
    f.text(.43, 5.04, "前端 / 浏览器", size=13, align="left")
    f.box(5.18, 5.04, 4.32, .70, "Vue 3 工作台 / 三维编辑器",
          "场景配置、真实数据导入、审核与结果展示", fill="white")
    f.frame(5.5, 3.87, 10.62, .75, "#f5f8fa", STROKE)
    f.text(.43, 3.87, "Web 接入", size=13, align="left")
    f.box(5.18, 3.87, 4.32, .62, "Nginx", "静态站点与同源反向代理", fill="white")
    f.line((5.18, 4.68), (5.18, 4.19), label="业务 REST /api · 会话 Cookie",
           label_at=(6.63, 4.44), color=TEAL)

    # Backend entry ports use different sides of FastAPI and different credentials.
    f.frame(5.5, 1.77, 10.62, 3.11, "#f8fbfc", STROKE)
    f.text(.43, 3.14, "后端应用与执行", size=13, align="left")
    f.box(5.18, 2.54, 2.92, .79, "FastAPI 业务后端",
          "项目授权 · 审核发布 · 任务编排", fill=MINT, border=TEAL)
    f.line((5.18, 3.55), (5.18, 2.95), label="转发至 FastAPI",
           label_at=(6.08, 3.14), color=TEAL)
    f.box(9.33, 2.54, 2.30, .79, "Worker", "领取、心跳、回报", fill=MINT, border=TEAL)
    f.line((8.16, 2.54), (6.66, 2.54), label="/api/internal/*",
           label_at=(7.41, 2.72), color=TEAL)
    f.text(7.41, 2.35, "x-worker-key", size=10.3, color=TEAL)
    f.box(1.72, 2.54, 2.58, .79, "Label Studio / Git / DVC", "标注同步与数据版本", fill="white")
    f.line((3.70, 2.54), (3.03, 2.54), label="集成调用", label_at=(3.37, 2.72))

    # Data and engine dependencies each leave on their own side without crossings.
    f.box(1.72, .91, 2.58, .82, "PostgreSQL", "业务元数据与持久队列", fill="white")
    f.box(5.18, .91, 2.82, .82, "共享产物卷", "图像、物理场、视频、清单", fill="white")
    f.box(9.33, .91, 2.58, .82, "算法引擎", "FDS / Blender / SD / YOLO / FID", fill="white")
    f.line((4.44, 2.13), (4.44, 1.73), (1.72, 1.73), (1.72, 1.33),
           label="元数据与队列", label_at=(3.04, 1.88))
    f.line((5.18, 2.13), (5.18, 1.33), label="校验与读取",
           label_at=(5.80, 1.75))
    f.line((9.33, 2.13), (9.33, 1.33), label="执行阶段",
           label_at=(9.80, 1.75))
    f.line((8.02, .91), (6.61, .91), label="阶段产物", label_at=(7.31, 1.09))
    return f


def deployment(font):
    f = Figure(11, 4.75, font)
    f.frame(5.5, 1.98, 10.65, 3.61, "#f9fbfc", STROKE)
    f.text(.40, 3.53, "单机 Docker Compose / portable", color=TEAL, align="left")
    f.box(5.5, 4.35, 4.00, .55, "浏览器 · 本机 HTTP 或共享 HTTPS")
    f.box(5.5, 3.21, 3.42, .66, "platform-web / Nginx", "主机 3000 → 容器 80")
    f.line((5.5, 4.06), (5.5, 3.55))
    f.box(5.5, 2.12, 3.42, .74, "platform-api / FastAPI", "回环 8092 → 容器 8090", fill=MINT, border=TEAL)
    f.line((5.5, 2.87), (5.5, 2.50))
    f.box(1.91, 2.12, 2.99, .74, "worker", "无独立端口 · 原生引擎")
    f.line((3.42, 2.12), (3.77, 2.12))
    f.box(9.08, 2.12, 3.02, .74, "platform-db", "PostgreSQL 5432 · 内网")
    f.line((7.23, 2.12), (7.55, 2.12))
    f.box(1.91, .74, 2.99, .77, "annotation-platform", "回环 8082 → 容器 8080")
    f.box(5.5, .74, 3.42, .77, "持久化命名卷", "产物、模型、平台状态")
    f.box(9.08, .74, 3.02, .77, "backup · tools profile", "数据库转储和卷归档")
    f.line((4.72, 1.74), (4.72, 1.45), (1.91, 1.45), (1.91, 1.13))
    f.line((5.50, 1.74), (5.50, 1.13), arrow="-")
    f.line((2.79, 1.74), (2.79, 1.29), (4.33, 1.29), (4.33, 1.13), arrow="-")
    f.line((3.42, .74), (3.77, .74), arrow="-")
    f.line((7.55, .74), (7.23, .74), arrow="-")
    f.line((9.08, 1.13), (9.08, 1.74))
    return f


def entities(font):
    f = Figure(11, 4.95, font)
    # Identity and project membership.
    f.box(1.55, 4.35, 2.35, .64, "web_user", "账号与角色", size=12)
    f.box(4.15, 4.35, 2.35, .64, "web_session", "会话摘要与有效期", size=12)
    f.box(6.85, 4.35, 2.35, .64, "web_member", "项目成员复合主键", size=12)
    f.box(9.70, 4.35, 2.15, .64, "web_project", "项目作用域", fill=MINT, border=TEAL, size=12)
    f.line((2.73, 4.35), (2.97, 4.35), label="1:N", label_at=(2.85, 4.48))
    f.line((1.55, 4.67), (1.55, 4.82), (6.85, 4.82), (6.85, 4.67),
           label="1:N", label_at=(4.20, 4.90))
    f.line((9.70, 4.35), (8.03, 4.35), label="1:N", label_at=(8.86, 4.48))

    # Project-scoped runtime tables. Foreign keys are logical and enforced by the API.
    f.frame(5.50, 2.73, 7.55, 1.62, LIGHT, STROKE)
    f.text(1.85, 3.76, "项目作用域（project_id 逻辑外键）", size=10.8, align="left")
    f.line((9.70, 4.03), (9.20, 3.56), label="1:N", label_at=(9.62, 3.77))
    row_a = [
        (2.55, "web_scene", "场景与修订"),
        (4.47, "web_job", "任务与租约"),
        (6.39, "web_run", "候选批次", MINT, TEAL),
        (8.31, "web_version", "发布版本"),
    ]
    for x, title, detail, *style in row_a:
        fill, border = style if style else (LIGHT, STROKE)
        f.box(x, 3.13, 1.72, .58, title, detail, fill=fill, border=border, size=11.2)
    row_b = [
        (2.55, "web_experiment", "实验与结果"),
        (4.47, "web_event", "审计事件"),
        (6.39, "web_real_reference", "真实参照快照", MINT, TEAL),
    ]
    for x, title, detail, *style in row_b:
        fill, border = style if style else (LIGHT, STROKE)
        f.box(x, 2.36, 2.05, .58, title, detail, fill=fill, border=border, size=10.6)

    # Global setting and relations outside the project scope frame.
    f.box(1.65, .82, 2.45, .70, "web_setting", "运行设置与心跳", size=11.5)
    f.box(6.39, .82, 2.70, .70, "web_reference_binding", "场景至调参参照", size=10.6)
    f.box(9.35, .82, 2.55, .70, "web_label_link", "批次至外部标注映射", size=11.2)
    f.line((6.39, 2.07), (6.39, 1.17), label="1:N", label_at=(6.92, 1.55))
    f.line((2.55, 2.84), (2.55, 1.55), (5.60, 1.55), (5.60, 1.17),
           label="1 : 0..1", label_at=(3.95, 1.68))
    f.line((6.39, 2.84), (6.39, 2.72), (9.92, 2.72), (9.92, 1.52), (9.35, 1.52), (9.35, 1.17),
           label="1 : 0..1", label_at=(8.55, 1.65))
    f.text(5.50, .30, "共 14 张运行表；样本、审核、质检和版本明细由文件清单承载。",
           size=10.5, color=SLATE)
    return f


def sequence(font, actors, events):
    gap = .46
    height = 1.18 + gap * len(events)
    f = Figure(11, height, font)
    xs = [1.10 + index * 8.80 / (len(actors) - 1) for index in range(len(actors))]
    for x, title in zip(xs, actors):
        f.box(x, height - .41, 1.94, .51, title, fill=MINT, border=TEAL)
        f.ax.plot([x, x], [.22, height - .68], linestyle=(0, (3, 3)), color=STROKE, linewidth=.8)
    for index, (start, end, label, kind) in enumerate(events):
        y = height - 1.12 - index * gap
        f.line((xs[start], y), (xs[end], y), label=label,
               label_at=((xs[start] + xs[end])/2, y + .17), dashed=kind == "reply",
               color=AMBER if kind == "error" else SLATE)
    return f


def worker(font):
    return sequence(font, ["Web 工作台", "FastAPI", "PostgreSQL", "Worker", "产物卷"], [
        (0, 1, "场景修订和幂等键", ""),
        (1, 2, "持久化入队", ""),
        (1, 0, "Job ID · queued", "reply"),
        (3, 1, "claim + 密钥", ""),
        (1, 2, "领取并写租约", ""),
        (1, 3, "配置快照 + lease", "reply"),
        (3, 4, "阶段产物与摘要", ""),
        (3, 1, "阶段、心跳或终态", ""),
        (1, 4, "核验清单、来源、哈希", ""),
        (1, 2, "校验通过：提交终态与登记", ""),
        (1, 3, "失败分支：拒绝成功回报", "error"),
        (0, 1, "查询作业及结果", ""),
    ])


def publishing(font):
    return sequence(font, ["项目成员", "平台 API", "批次文件", "Label Studio", "DVC / 版本表"], [
        (0, 1, "提交人工框与决定", ""),
        (1, 2, "验证图像并追加修订", ""),
        (1, 0, "审核保存结果", "reply"),
        (1, 3, "可选同步 · 待同步或冲突可重试", ""),
        (0, 1, "发布版本", ""),
        (1, 4, "登记 staging", ""),
        (1, 2, "读取人工通过项并冻结复检", ""),
        (1, 4, "导出、提交、推送、核验、归档", ""),
        (1, 4, "置 published 或 failed", ""),
        (1, 0, "版本下载入口或错误", "reply"),
    ])


def states(font):
    f = Figure(11, 3.35, font)
    f.box(1.39, 2.38, 2.31, .72, "queued", "持久化排队")
    f.box(5.45, 2.38, 2.33, .72, "running", "有效租约", fill=MINT, border=TEAL)
    f.box(9.63, 2.38, 2.34, .72, "succeeded", "产物校验通过", fill=MINT, border=TEAL)
    f.line((2.56, 2.38), (4.27, 2.38), label="领取")
    f.line((6.63, 2.38), (8.44, 2.38), label="成功回报")
    for x, name, detail in [
        (1.39, "cancelled", "排队取消或执行器停止"),
        (5.45, "failed", "执行或校验失败"),
        (9.63, "interrupted", "租约超时"),
    ]:
        f.box(x, .76, 2.34, .72, name, detail, fill=WARM, border=AMBER)
    f.line((1.39, 2.01), (1.39, 1.13), label="排队取消", label_at=(.80, 1.55))
    f.line((4.91, 2.01), (4.91, 1.56), (2.25, 1.56), (2.25, 1.13),
           label="Worker 停止", label_at=(3.63, 1.74))
    f.line((5.45, 2.01), (5.45, 1.13))
    f.line((5.99, 2.01), (5.99, 1.56), (9.63, 1.56), (9.63, 1.13),
           label="心跳超时", label_at=(7.76, 1.74))
    f.text(5.5, .19, "重试创建新的 Job，并保存 retry_of。旧尝试保留终态。", color=SLATE)
    return f


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", help="Path to a Chinese TrueType/OpenType font")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    font = font_manager.FontProperties(fname=chinese_font(args.font))
    figures = [
        ("01-system-context", context),
        ("02-deployment", deployment),
        ("03-runtime-data", entities),
        ("04-job-sequence", worker),
        ("05-review-publish", publishing),
        ("06-job-states", states),
    ]
    for name, draw in figures:
        draw(font).save(args.output / f"{name}.png")


if __name__ == "__main__":
    main()
