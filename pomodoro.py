"""
桌面番茄钟 (Tkinter) — 头脑特工队主题
===========================================

功能一览
--------
- 25/5/15 三段计时，可配置；满 N 个番茄进入一次长休息
- 任务列表：增删改、设置当前任务、每个任务的番茄数自动 +1
- 历史统计：今天 / 累计 / 最近 7 天柱状图
- 阶段切换提醒：屏幕右下角弹窗 4.5 秒自消失 + 三声 do-mi-sol 提示音
- 卡通主题：
    专注 → 乐乐（黄）
    短休 → 忧忧（蓝）
    长休 → 怒怒（红）
  头像优先读 images/ 文件夹下的图，没图就用代码画的卷画风圆脸

代码结构（自顶向下）
--------------------
依赖导入 → 数据模型 → 通知/提示音 → 主题(角色/颜色/文案)
      → 头像加载与手绘 → 阶段结束 toast → PomodoroApp(主应用) → main()

PomodoroApp 内部约定
--------------------
- 所有"状态变了就要刷新界面"的事，都收敛到 _update_display() 一处
- 计时驱动用 tkinter 的 after(1000, callback) 自递归，不开线程
- 任务/历史/设置只要变更就立刻 save_data，避免崩溃丢数据

运行
----
    py pomodoro.py
"""

from __future__ import annotations

# ---- 标准库 -----------------------------------------------------------------
import glob                                # 一行 glob 替代手动后缀循环
import json                                # 数据持久化用 JSON
import os                                  # 路径拼接、文件存在判断
import random                              # 鼓励语随机抽
import sys                                 # 备份失败时往 stderr 写日志
import time                                # 给损坏的 data.json 备份打时间戳
import tkinter as tk                       # 主 GUI 框架（Python 自带，零依赖）
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from tkinter import messagebox, ttk       # ttk 提供更好看的现代化控件

# ---- 可选依赖 ---------------------------------------------------------------
# 思路：能用就用，没装就走"降级路径"，避免给小朋友/初学者制造安装门槛。
# 用一个 HAS_* 布尔位代替 try-import 散落各处。

# Windows 自带的提示音模块；macOS/Linux 上 ImportError → 用终端响铃 "\a" 凑合
try:
    import winsound  # type: ignore
    HAS_WINSOUND = True
except ImportError:
    HAS_WINSOUND = False

# Pillow 用来加载 PNG/JPG 头像并平滑缩放；没装就回退到代码手绘卡通脸
try:
    from PIL import Image, ImageTk  # type: ignore
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# ---- 路径常量 ---------------------------------------------------------------
# images/ 放在脚本同目录，跟着代码走，方便分发。
# 打包成 exe 后，PyInstaller 会把附加数据解压到 sys._MEIPASS 临时目录，
# 这里做个兼容：有 _MEIPASS 用它，没有就用脚本目录。
if hasattr(sys, "_MEIPASS"):
    IMAGES_DIR = os.path.join(sys._MEIPASS, "images")  # type: ignore[attr-defined]
else:
    IMAGES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "images")
# 用户数据放在家目录的隐藏文件夹，不污染脚本目录，备份/迁移也直观
DATA_DIR = os.path.join(os.path.expanduser("~"), ".pomodoro")
DATA_FILE = os.path.join(DATA_DIR, "data.json")


# ============================================================================
# 数据模型
# ----------------------------------------------------------------------------
# 用 dataclass 是因为：
#   1) 自动生成 __init__ / __repr__，少写一堆样板代码
#   2) asdict() 可以一键把对象树转成纯 dict，方便 json.dumps
#   3) 字段有默认值时也能直接序列化/反序列化
# ============================================================================

@dataclass
class Task:
    """一条待办。"""
    title: str                  # 任务标题（必填）
    pomodoros: int = 0          # 这个任务下已完成的番茄数（每完成一个 +1）
    done: bool = False          # 是否已完成（可来回切换）


@dataclass
class Settings:
    """用户偏好设置。所有时间单位都用"分钟"而不是"秒"，UI 显示更直观。"""
    work_min: int = 25                   # 专注时长
    short_break_min: int = 5             # 短休息时长
    long_break_min: int = 15             # 长休息时长
    long_break_every: int = 4            # 每完成 N 个番茄触发一次长休息
    sound: bool = True                   # 是否启用提示音
    autostart_break: bool = True         # 番茄结束后自动开始休息
    autostart_work: bool = False         # 休息结束后是否自动开下一个番茄（默认关，不强迫用户）


@dataclass
class AppData:
    """整个应用的持久化状态：设置 + 任务列表 + 每日完成数。"""
    settings: Settings = field(default_factory=Settings)
    tasks: list[Task] = field(default_factory=list)
    # history 用 "YYYY-MM-DD" → 完成番茄数 的字典，
    # 这样 JSON 里就是普通对象，不需要任何自定义解码器
    history: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> str:
        """序列化成带缩进的 JSON 字符串，方便人肉查看 / 手动编辑。"""
        return json.dumps(
            {
                "settings": asdict(self.settings),
                "tasks": [asdict(t) for t in self.tasks],
                "history": self.history,
            },
            ensure_ascii=False,  # 中文直接写汉字，不变成 \uXXXX
            indent=2,
        )

    @classmethod
    def from_json(cls, raw: str) -> "AppData":
        """反序列化。用 .get(key, {}) 兜底，老版本的 data.json 缺字段也不崩。"""
        d = json.loads(raw)
        return cls(
            settings=Settings(**d.get("settings", {})),
            tasks=[Task(**t) for t in d.get("tasks", [])],
            history=d.get("history", {}),
        )


def load_data() -> AppData:
    """读取持久化文件。三种情况：
    1) 文件不存在 → 全新用户，返回默认 AppData
    2) 读取/解析失败 → 文件可能损坏，自动备份成 .bak.<时间戳>，然后给个空白状态
       （这样既不丢数据，也不会因为一个坏字符卡死整个应用）
    3) 正常 → 返回解析结果
    """
    if not os.path.exists(DATA_FILE):
        return AppData()
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return AppData.from_json(f.read())
    except Exception as e:
        backup = DATA_FILE + f".bak.{int(time.time())}"
        try:
            os.replace(DATA_FILE, backup)
        except OSError:
            pass  # 连备份都失败也只能算了，至少别让程序起不来
        print(f"[warn] data.json 读取失败 ({e})，已备份到 {backup}", file=sys.stderr)
        return AppData()


def save_data(data: AppData) -> None:
    """原子写入：先写到同目录的 .tmp，再用 os.replace 改名。
    这样即使在写一半时断电/进程被杀，原文件依然完整，不会读到半截 JSON。"""
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data.to_json())
    os.replace(tmp, DATA_FILE)  # Windows / POSIX 上都是原子操作


# ============================================================================
# 通知 / 提示音
# ============================================================================

def beep(enabled: bool, root: tk.Tk | None = None) -> None:
    """播放阶段结束的提示音（do-mi-sol 三连）。

    设计要点：winsound.Beep 是**同步阻塞**的，三个音 550ms 会冻住 UI 主线程，
    导致 toast 弹窗延迟出现 + 自动开始下一阶段被推后。所以传入 root 时
    用 after() 把三个音排到事件循环里串行播放，UI 不卡顿。
    """
    if not enabled:
        return
    if not HAS_WINSOUND:
        print("\a", end="", flush=True)
        return

    notes = ((523, 150), (659, 150), (784, 250))  # C5 - E5 - G5

    def play(idx: int = 0) -> None:
        if idx >= len(notes):
            return
        freq, dur = notes[idx]
        try:
            winsound.Beep(freq, dur)
        except RuntimeError:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
            return
        if root is not None:
            # 串到事件循环，让前一个音播完再排下一个
            root.after(1, lambda: play(idx + 1))
        else:
            play(idx + 1)

    if root is not None:
        # 完全异步：第一个 Beep 也丢到 after(0) 去，不阻塞当前调用
        root.after(0, lambda: play(0))
    else:
        play(0)


# ============================================================================
# 头脑特工队主题：阶段 ↔ 角色 / 颜色 / 文案 的映射表
# ----------------------------------------------------------------------------
# 把所有主题相关的"魔法值"集中放在 PhaseSpec 里，以后要换颜色/换角色/调文案，
# 只改这一段就够了，不用全文件搜替换。
# ============================================================================

WORK = "work"     # 阶段：专注
SHORT = "short"   # 阶段：短休息
LONG = "long"     # 阶段：长休息


@dataclass(frozen=True)
class PhaseSpec:
    """一个阶段的全部展示数据。
    把"角色""颜色""文案""时长字段名"放在一起，
    UI 只需要 PHASES[phase].xxx 就能拿到所有信息。"""
    name: str                       # 角色名（乐乐/忧忧/怒怒）
    main: str                       # 主色（脸蛋）
    edge: str                       # 描边色（更深，用在勾边和文字）
    kind: str                       # 表情 kind，决定 draw_character 走哪条画法分支
    img_basename: str               # images/ 下文件基础名（不含后缀）
    label: str                      # 中文阶段名
    bg_soft: str                    # 柔和底色（计时 tab 和 toast 的背景）
    settings_attr: str              # Settings 里对应的"分钟数"字段名
    tips: tuple[str, ...]           # 鼓励文案池
    title_template: str             # toast 标题模板，{name} 会被替换


PHASES: dict[str, PhaseSpec] = {
    WORK: PhaseSpec(
        name="乐乐", main="#FFD93D", edge="#E6A700",
        kind="happy", img_basename="joy",
        label="专注时间", bg_soft="#FFF8DC",
        settings_attr="work_min",
        tips=(
            "现在交给我啦！冲鸭~ 🎉",
            "今天也要超棒的呀！",
            "专注一下下，番茄就到手啦!",
            "一鼓作气，加油加油！",
        ),
        title_template="{name}来啦！",
    ),
    SHORT: PhaseSpec(
        name="忧忧", main="#5DADE2", edge="#2E86C1",
        kind="sad", img_basename="sadness",
        label="短休息", bg_soft="#E8F4FB",
        settings_attr="short_break_min",
        tips=(
            "做得真棒！歇一会儿吧~",
            "辛苦啦，喝口水眨眨眼睛 💧",
            "起来扭一扭，看看远处~",
            "你已经完成一个番茄啦 🍅",
        ),
        title_template="{name}说：歇一歇~",
    ),
    LONG: PhaseSpec(
        name="怒怒", main="#E74C3C", edge="#922B21",
        kind="angry", img_basename="anger",
        label="长休息", bg_soft="#FDEBEA",
        settings_attr="long_break_min",
        tips=(
            "完成 4 个番茄！该好好歇歇啦 🌟",
            "去走一走、伸个懒腰吧~",
            "了不起！这段时间是给你的奖励 🎁",
            "干得漂亮！现在该痛痛快快放空一下啦 🔥",
        ),
        title_template="{name}说：歇会儿吧~",
    ),
}


# ============================================================================
# 头像：图片加载（首选） + 手绘卡通脸（兜底）
# ----------------------------------------------------------------------------
# 设计：先试图加载 images/ 里的真图；任何一步失败都返回 False，
# 调用方收到 False 就回退去调 draw_character() 画一张代码生成的脸。
# 这样"没装 Pillow""图被删了""图坏了"都能让程序继续跑。
# ============================================================================

def _load_character_image(canvas: tk.Canvas, x: int, y: int, size: int,
                          kind: str, basename: str) -> bool:
    """把 images/<basename>.<ext> 加载、缩放到 size×size，画到 canvas 上。

    成功返回 True，失败（没装 PIL / 文件不存在 / 解码出错）返回 False。
    """
    if not HAS_PIL:
        return False

    # glob 一行搞定多后缀匹配，命中第一个即用
    matches = glob.glob(os.path.join(IMAGES_DIR, basename + ".*"))
    if not matches:
        return False
    path = matches[0]

    try:
        # 统一转 RGBA，PNG 的透明通道能保留下来
        img = Image.open(path).convert("RGBA")
        # LANCZOS 是高质量重采样算法，缩放后边缘不会发糊
        img = img.resize((size, size), Image.LANCZOS)
        photo = ImageTk.PhotoImage(img)

        canvas.delete("char")  # 先清掉旧头像（无论是图还是手绘）
        canvas.create_image(x, y, image=photo, tags="char")

        # ⚠ 关键陷阱：ImageTk.PhotoImage 不被引用就会被 GC 立刻回收，
        # 图像就会"瞬间消失"。把它挂到 canvas 上当属性，命续到 canvas 死为止。
        canvas.image = photo  # type: ignore[attr-defined]
        return True
    except Exception:
        # 任何解码错误都视作"加载失败"，让调用方回退到手绘
        return False


def render_character(canvas: tk.Canvas, x: int, y: int, size: int,
                     phase: str) -> None:
    """统一入口：先试加载真图，失败回退到手绘。
    上层不需要再关心"图片还是手绘"——两个调用点（计时 tab、toast）共用这一处。
    """
    spec = PHASES[phase]
    if not _load_character_image(canvas, x, y, size, spec.kind, spec.img_basename):
        # 手绘的"半径"约为目标 size 的 0.3 倍（脸 + 头发 + 脚刚好撑满）
        draw_character(canvas, x, y, int(size * 0.3), spec.kind,
                       spec.main, spec.edge)


def draw_character(canvas: tk.Canvas, x: int, y: int, r: int, kind: str,
                   main: str, edge: str) -> None:
    """在 canvas 上以 (x,y) 为中心、半径 r 画一个手绘风圆脸。

    kind 决定表情：
      - "happy"  → 大笑 + 小舌头（乐乐）
      - "sad"    → 倒弧嘴 + 一滴泪（忧忧）
      - "angry"  → 龇牙咧嘴 + 怒眉 + 头顶火苗（怒怒）

    所有图元都打上 tags="char"，重绘时一句 delete("char") 就能整组清掉。
    """
    canvas.delete("char")

    # -------- 头顶：火苗 (angry) 或 蓬松毛球 (其他) --------
    if kind == "angry":
        # 三朵火苗：左小、中大、右小，营造跳动感
        for dx, fy, fw, fh in ((-r*0.5, -r*1.15, r*0.35, r*0.55),
                               (0,       -r*1.35, r*0.4,  r*0.65),
                               (r*0.5,   -r*1.15, r*0.35, r*0.55)):
            canvas.create_polygon(
                x+dx-fw, y+fy+fh,
                x+dx,    y+fy-fh,
                x+dx+fw, y+fy+fh,
                fill="#FF7043", outline="#C0392B", width=2,
                smooth=True, tags="char")
    else:
        # 5 个互相错位的小圆，叠出"毛绒云朵"质感（仿头脑特工队头发）
        for dx, dy, rr in ((-r*0.7, -r*0.55, r*0.45),
                           (r*0.7, -r*0.55, r*0.45),
                           (-r*0.35, -r*0.85, r*0.4),
                           (r*0.35, -r*0.85, r*0.4),
                           (0, -r*0.95, r*0.42)):
            canvas.create_oval(x+dx-rr, y+dy-rr, x+dx+rr, y+dy+rr,
                               fill=main, outline=edge, width=2, tags="char")

    # -------- 脸（主圆） --------
    canvas.create_oval(x-r, y-r, x+r, y+r,
                       fill=main, outline=edge, width=3, tags="char")

    # -------- 腮红（不分表情，统一加，显得可爱） --------
    blush = "#FFB3B3"
    canvas.create_oval(x-r*0.75, y+r*0.05, x-r*0.4, y+r*0.35,
                       fill=blush, outline="", tags="char")
    canvas.create_oval(x+r*0.4, y+r*0.05, x+r*0.75, y+r*0.35,
                       fill=blush, outline="", tags="char")

    # -------- 眼睛 --------
    eye_r = r * 0.16     # 眼球半径
    ex_off = r * 0.42    # 双眼到中线的水平偏移
    ey_off = -r * 0.05   # 双眼相对脸中心的垂直偏移（略微靠上）
    for sign in (-1, 1):
        cx = x + sign * ex_off
        cy = y + ey_off
        # 白眼球
        canvas.create_oval(cx-eye_r, cy-eye_r, cx+eye_r, cy+eye_r,
                           fill="white", outline="#333", width=2, tags="char")

        if kind == "angry":
            # 怒目：小而圆的瞳孔 + 上眼睑压下一半，凸显凶悍
            pr = eye_r * 0.4
            canvas.create_oval(cx-pr, cy-pr, cx+pr, cy+pr,
                               fill="#222", outline="", tags="char")
            # 用主色画一个上半圆扇形，盖住眼球上半，模拟眯眼
            canvas.create_arc(cx-eye_r, cy-eye_r, cx+eye_r, cy+eye_r,
                              start=0, extent=180, fill=main, outline="",
                              tags="char")
        else:
            # 普通圆瞳孔 + 一个白色高光，让眼睛"活起来"
            pr = eye_r * 0.55
            canvas.create_oval(cx-pr, cy-pr*0.8, cx+pr, cy+pr*1.2,
                               fill="#222", outline="", tags="char")
            hr = pr * 0.35
            canvas.create_oval(cx-hr+pr*0.3, cy-hr-pr*0.2,
                               cx+hr+pr*0.3, cy+hr-pr*0.2,
                               fill="white", outline="", tags="char")

    # -------- 怒眉（只在 angry 时画，覆在眼睛上方） --------
    if kind == "angry":
        for sign in (-1, 1):
            bx = x + sign * ex_off
            by = y + ey_off - eye_r * 1.4
            # "内高外低"的斜线 → 经典怒眉
            canvas.create_line(bx - sign*eye_r*1.1, by + eye_r*0.5,
                               bx + sign*eye_r*1.1, by - eye_r*0.2,
                               fill="#222", width=4, capstyle="round",
                               tags="char")

    # -------- 嘴巴：表情区分 --------
    mx, my = x, y + r * 0.45
    mw = r * 0.45
    if kind == "happy":
        # 乐乐：张大的笑弧 + 小舌头
        canvas.create_arc(mx-mw, my-mw*0.6, mx+mw, my+mw*0.8,
                          start=200, extent=140, style="arc",
                          outline="#333", width=3, tags="char")
        canvas.create_oval(mx-mw*0.3, my+mw*0.05, mx+mw*0.3, my+mw*0.45,
                           fill="#FF6B81", outline="#333", width=1, tags="char")
    elif kind == "sad":
        # 忧忧：倒过来的弧 + 右眼下方一滴蓝色泪滴
        canvas.create_arc(mx-mw*0.7, my+mw*0.2, mx+mw*0.7, my+mw*1.0,
                          start=20, extent=140, style="arc",
                          outline="#333", width=3, tags="char")
        tear_x = x + ex_off
        tear_y = y + ey_off + eye_r * 1.2
        canvas.create_polygon(
            tear_x, tear_y,
            tear_x - 5, tear_y + 12,
            tear_x + 5, tear_y + 12,
            fill="#7FC8F8", outline="#3A8FCB", width=1, tags="char",
        )
    else:
        # 怒怒：方形大嘴 + 4 颗白色三角牙齿（龇牙咧嘴的卡通经典造型）
        canvas.create_rectangle(mx-mw*0.6, my-mw*0.1, mx+mw*0.6, my+mw*0.55,
                                fill="#3D1414", outline="#333", width=2,
                                tags="char")
        teeth_top = my - mw*0.05
        for i in range(4):
            tx = mx - mw*0.55 + i * (mw*1.1/4)
            canvas.create_polygon(
                tx, teeth_top,
                tx + mw*0.275, teeth_top,
                tx + mw*0.137, teeth_top + mw*0.2,
                fill="white", outline="", tags="char")


# ============================================================================
# 阶段结束时的弹窗（屏幕右下角"小气泡"，4.5 秒自动消失）
# ============================================================================

def toast(root: tk.Tk, next_phase: str, sound_on: bool) -> None:
    """弹一个带角色头像和鼓励语的小窗。
    next_phase 决定头像、底色、文案：让用户一眼知道"现在该干嘛了"。
    """
    # 主窗如果被最小化，先把它拉到前台 + 短暂置顶，确保用户看得到
    try:
        root.deiconify()
        root.lift()
        root.attributes("-topmost", True)
        # 500ms 后取消置顶，避免一直霸占焦点
        root.after(500, lambda: root.attributes("-topmost", False))
    except tk.TclError:
        pass  # 主窗已销毁等异常情况，悄悄忽略

    spec = PHASES[next_phase]
    tip = random.choice(spec.tips)
    title = spec.title_template.format(name=spec.name)

    # 用 Toplevel 做一个独立浮窗
    top = tk.Toplevel(root)
    top.title("番茄钟")
    top.resizable(False, False)
    top.attributes("-topmost", True)
    top.configure(bg=spec.bg_soft)

    # 定位到屏幕右下角（距离边缘留点 padding，不顶到任务栏）
    w, h = 360, 200
    sw = top.winfo_screenwidth()
    sh = top.winfo_screenheight()
    top.geometry(f"{w}x{h}+{sw - w - 30}+{sh - h - 80}")

    # 左：头像区（render_character 内部处理图片/手绘回退）
    cv = tk.Canvas(top, width=110, height=h, bg=spec.bg_soft,
                   highlightthickness=0)
    cv.pack(side="left", padx=(8, 0), pady=8)
    render_character(cv, 55, 90, 100, next_phase)

    # 右：标题 + 一句鼓励语
    right = tk.Frame(top, bg=spec.bg_soft)
    right.pack(side="left", fill="both", expand=True, padx=8, pady=12)
    tk.Label(right, text=title, font=("Microsoft YaHei UI", 14, "bold"),
             bg=spec.bg_soft, fg=spec.edge).pack(anchor="w")
    tk.Label(right, text=tip, font=("Microsoft YaHei UI", 11),
             bg=spec.bg_soft, fg="#444", wraplength=210,
             justify="left").pack(anchor="w", pady=(8, 0))

    # 4.5 秒后自动关闭。不用阻塞循环，after() 是非阻塞的
    top.after(4500, top.destroy)
    beep(sound_on, root=root)


# ============================================================================
# 主应用
# ============================================================================

class PomodoroApp:
    """整个番茄钟的"控制器"。

    持有：
        - root: tk.Tk 主窗
        - data / settings: 持久化状态
        - phase / remaining / running: 计时状态机的核心字段
        - completed_in_cycle: 当前这一轮里已经完成的番茄数（决定下次走短休还是长休）
        - current_task_index: 正在做的任务在 data.tasks 里的下标，None 代表没选

    设计上 UI 构造（_build_*）和事件回调（toggle/skip/...）分离，
    所有需要刷新视图的事都调 _update_display()。
    """

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.data = load_data()
        self.settings = self.data.settings  # 引用同一个对象，改 settings 直接影响 data

        # 计时状态——初始化为"专注阶段，未启动"
        self.phase: str = WORK
        self.remaining: int = self.settings.work_min * 60   # 用秒做计时单位
        self.running: bool = False
        self.completed_in_cycle = 0
        self.current_task_index: int | None = None
        self._tick_job: str | None = None   # after() 的句柄，用于暂停时取消

        # 先建 UI 再刷一遍数据，保证一打开就是最新状态
        self._build_ui()
        self._refresh_tasks()
        self._refresh_history()
        self._update_display()

        # 拦截关窗按钮：跑着的时候问一句，避免误关丢进度
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ============================== UI 构造 ===================================
    def _build_ui(self) -> None:
        """搭建窗口骨架：标题/尺寸 + ttk 主题 + 四个 Tab。"""
        self.root.title("🍅 番茄钟·头脑小队")
        self.root.geometry("560x680")
        self.root.minsize(520, 640)
        self.root.configure(bg=BG_SOFT[WORK])

        style = ttk.Style()
        try:
            # clam 主题对自定义颜色最宽容，能正确显示我们设置的按钮背景
            style.theme_use("clam")
        except tk.TclError:
            pass  # 个别平台没这个主题，用默认就行

        # 两套按钮样式：Cartoon 是"主操作"的鲜黄大按钮；Cool 是"次操作"的蓝色小按钮
        style.configure("Cartoon.TButton",
                        font=("Microsoft YaHei UI", 12, "bold"),
                        padding=(16, 10),
                        background="#FFD93D", foreground="#333",
                        borderwidth=0, focusthickness=0)
        style.map("Cartoon.TButton",
                  background=[("active", "#FFE066"), ("pressed", "#E6B800")])
        style.configure("Cool.TButton",
                        font=("Microsoft YaHei UI", 11),
                        padding=(12, 8),
                        background="#A8D8EA", foreground="#114B5F",
                        borderwidth=0)
        style.map("Cool.TButton",
                  background=[("active", "#C4E6F1")])

        # Tab 栏样式（去掉默认边框，加大字号）
        style.configure("TNotebook", background=BG_SOFT[WORK], borderwidth=0)
        style.configure("TNotebook.Tab",
                        font=("Microsoft YaHei UI", 11, "bold"),
                        padding=(18, 8))

        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=10, pady=10)

        # 拆成 4 个独立方法，方便单独看 / 单独改
        self._build_timer_tab(self.nb)
        self._build_tasks_tab(self.nb)
        self._build_history_tab(self.nb)
        self._build_settings_tab(self.nb)

    def _build_timer_tab(self, nb: ttk.Notebook) -> None:
        """主页：头像 + 大字时钟 + 当前任务 + 三个按钮（开始/重置/跳过）。"""
        # 整个 Frame 单独存一下引用，因为 _update_display() 要随阶段切背景
        self.timer_frame = tk.Frame(nb, bg=BG_SOFT[WORK])
        nb.add(self.timer_frame, text="⏰ 计时")

        # 画头像的 Canvas：大小固定 180×180，画图/画手绘都往这里塞
        self.avatar = tk.Canvas(self.timer_frame, width=180, height=180,
                                bg=BG_SOFT[WORK], highlightthickness=0)
        self.avatar.pack(pady=(20, 4))

        # "乐乐 · 专注时间"
        self.phase_label = tk.Label(
            self.timer_frame, text="", font=("Microsoft YaHei UI", 16, "bold"),
            bg=BG_SOFT[WORK])
        self.phase_label.pack(pady=(2, 6))

        # 倒计时大字：Comic Sans 在 Windows 上自带，配上 72pt 卡通感很强
        self.time_label = tk.Label(
            self.timer_frame, text="25:00",
            font=("Comic Sans MS", 72, "bold"), bg=BG_SOFT[WORK])
        self.time_label.pack(pady=2)

        # 当前任务提示
        self.task_label = tk.Label(
            self.timer_frame, text="还没选任务哦~",
            font=("Microsoft YaHei UI", 11), bg=BG_SOFT[WORK], fg="#666")
        self.task_label.pack(pady=(0, 14))

        # 三个主操作按钮一行排开
        btns = tk.Frame(self.timer_frame, bg=BG_SOFT[WORK])
        btns.pack(pady=6)
        # start_btn 的文字要在"开始/暂停/继续"间切换，所以单独留引用
        self.start_btn = ttk.Button(btns, text="▶ 开始", width=10,
                                    style="Cartoon.TButton", command=self.toggle)
        self.start_btn.grid(row=0, column=0, padx=6)
        ttk.Button(btns, text="↺ 重置", width=10, style="Cool.TButton",
                   command=self.reset).grid(row=0, column=1, padx=6)
        ttk.Button(btns, text="⏭ 跳过", width=10, style="Cool.TButton",
                   command=self.skip).grid(row=0, column=2, padx=6)

        # 底部信息条："今天完成 X 个   本轮 Y/4"
        self.today_label = tk.Label(
            self.timer_frame, text="", font=("Microsoft YaHei UI", 11),
            bg=BG_SOFT[WORK])
        self.today_label.pack(pady=(20, 4))

    def _build_tasks_tab(self, nb: ttk.Notebook) -> None:
        """任务页：输入框 + 列表（Treeview）+ 一行操作按钮。"""
        frame = tk.Frame(nb, bg="#FFFCEF")
        nb.add(frame, text="📋 任务")

        # 顶部："今天要做：" + 输入框 + 添加按钮
        top = tk.Frame(frame, bg="#FFFCEF")
        top.pack(fill="x", padx=10, pady=10)
        tk.Label(top, text="今天要做：", bg="#FFFCEF",
                 font=("Microsoft YaHei UI", 11)).pack(side="left")
        self.task_entry = ttk.Entry(top, font=("Microsoft YaHei UI", 11))
        self.task_entry.pack(side="left", fill="x", expand=True, padx=(6, 6))
        # 输入框里按回车 = 点添加按钮，符合用户直觉
        self.task_entry.bind("<Return>", lambda _e: self.add_task())
        ttk.Button(top, text="➕ 添加", style="Cartoon.TButton",
                   command=self.add_task).pack(side="left")

        # Treeview 当成表格用，3 列：完成标记 / 标题 / 番茄数
        cols = ("done", "title", "pomos")
        self.task_tree = ttk.Treeview(frame, columns=cols, show="headings",
                                      height=14)
        self.task_tree.heading("done", text="✔")
        self.task_tree.heading("title", text="任务")
        self.task_tree.heading("pomos", text="🍅")
        self.task_tree.column("done", width=40, anchor="center")
        self.task_tree.column("title", width=340)
        self.task_tree.column("pomos", width=60, anchor="center")
        self.task_tree.pack(fill="both", expand=True, padx=10, pady=(0, 4))

        # 底部操作行
        ops = tk.Frame(frame, bg="#FFFCEF")
        ops.pack(fill="x", padx=10, pady=(0, 10))
        ttk.Button(ops, text="⭐ 选这个", style="Cool.TButton",
                   command=self.set_current_task).pack(side="left")
        ttk.Button(ops, text="✔ 完成/取消", style="Cool.TButton",
                   command=self.toggle_task_done).pack(side="left", padx=4)
        ttk.Button(ops, text="🗑 删除", style="Cool.TButton",
                   command=self.delete_task).pack(side="left")
        ttk.Button(ops, text="清除已完成", style="Cool.TButton",
                   command=self.clear_done).pack(side="right")

    def _build_history_tab(self, nb: ttk.Notebook) -> None:
        """成就页：一行汇总文字 + 近 7 天 Canvas 柱状图。"""
        frame = tk.Frame(nb, bg="#FFFCEF")
        nb.add(frame, text="📊 我的小成就")

        self.history_summary = tk.Label(
            frame, text="", font=("Microsoft YaHei UI", 12, "bold"),
            bg="#FFFCEF", fg="#E67E22")
        self.history_summary.pack(pady=(14, 6))

        # 不引第三方画图库，直接用 Canvas 手绘柱状图（足够简单且零依赖）
        self.chart = tk.Canvas(frame, height=260, bg="white",
                               highlightthickness=2, highlightbackground="#FFD93D")
        self.chart.pack(fill="x", padx=14, pady=8)

        ttk.Button(frame, text="🔄 刷新", style="Cool.TButton",
                   command=self._refresh_history).pack(pady=6)

    def _build_settings_tab(self, nb: ttk.Notebook) -> None:
        """设置页：4 个数字 Spinbox + 3 个 Checkbutton + 保存按钮。"""
        frame = tk.Frame(nb, bg="#FFFCEF")
        nb.add(frame, text="⚙️ 设置")

        # (显示文案, 对应 Settings 字段名)
        rows = [
            ("🍅 专注多久 (分钟)", "work_min"),
            ("☁️ 短休息 (分钟)", "short_break_min"),
            ("🌳 长休息 (分钟)", "long_break_min"),
            ("🎉 几个番茄后大休息", "long_break_every"),
        ]
        # IntVar 是 Tk 的"可观察变量"：绑到 Spinbox 后控件值随之联动
        self.setting_vars: dict[str, tk.IntVar] = {}
        for i, (label, key) in enumerate(rows):
            tk.Label(frame, text=label, bg="#FFFCEF",
                     font=("Microsoft YaHei UI", 11)).grid(
                row=i, column=0, sticky="w", padx=14, pady=10)
            var = tk.IntVar(value=getattr(self.settings, key))
            self.setting_vars[key] = var
            ttk.Spinbox(frame, from_=1, to=180, textvariable=var, width=8,
                        font=("Microsoft YaHei UI", 11)).grid(
                row=i, column=1, sticky="w", pady=10)

        # 三个布尔开关
        self.sound_var = tk.BooleanVar(value=self.settings.sound)
        self.auto_break_var = tk.BooleanVar(value=self.settings.autostart_break)
        self.auto_work_var = tk.BooleanVar(value=self.settings.autostart_work)
        tk.Checkbutton(frame, text="🔔 提示音", variable=self.sound_var,
                       bg="#FFFCEF", font=("Microsoft YaHei UI", 11)).grid(
            row=10, column=0, sticky="w", padx=14, pady=4)
        tk.Checkbutton(frame, text="☁️ 休息自动开始",
                       variable=self.auto_break_var, bg="#FFFCEF",
                       font=("Microsoft YaHei UI", 11)).grid(
            row=11, column=0, sticky="w", padx=14, pady=4)
        tk.Checkbutton(frame, text="🍅 休息完自动开始下一个番茄",
                       variable=self.auto_work_var, bg="#FFFCEF",
                       font=("Microsoft YaHei UI", 11)).grid(
            row=12, column=0, sticky="w", padx=14, pady=4)

        ttk.Button(frame, text="💾 保存设置", style="Cartoon.TButton",
                   command=self.save_settings).grid(
            row=20, column=0, padx=14, pady=18, sticky="w")

    # ============================ 计时逻辑（核心状态机）======================

    def toggle(self) -> None:
        """开始按钮的统一入口：跑着→暂停；停着→开始。"""
        if self.running:
            self.pause()
        else:
            self.start()

    def start(self) -> None:
        """开始计时。设 running=True 并启动 _tick 自递归循环。"""
        if self.running:
            return
        self.running = True
        self.start_btn.config(text="⏸ 暂停")
        self._tick()

    def pause(self) -> None:
        """暂停。除了改状态，还要把待执行的 after 任务取消，否则会多跳一秒。"""
        self.running = False
        self.start_btn.config(text="▶ 继续")
        if self._tick_job is not None:
            self.root.after_cancel(self._tick_job)
            self._tick_job = None

    def reset(self) -> None:
        """重置：先暂停，再把 remaining 拨回当前阶段的初始值。"""
        self.pause()
        self.remaining = self._phase_seconds(self.phase)
        self.start_btn.config(text="▶ 开始")
        self._update_display()

    def skip(self) -> None:
        """手动跳到下一阶段。和"自然结束"的区别是不计入完成番茄数。"""
        self.pause()
        self._advance_phase(completed=False)

    def _tick(self) -> None:
        """计时心跳。每次 -1 秒、刷新显示、用 after(1000) 1 秒后再次调用自己。
        这种"自递归 after"是 tkinter 里做定时器的标准姿势，不开线程，
        所有更新都在 UI 主线程上跑，天然线程安全。
        """
        if not self.running:
            return  # 暂停了就停下；句柄不会被排队，下一次 start() 再开新链
        if self.remaining <= 0:
            self._on_phase_end()
            return
        self.remaining -= 1
        self._update_display()
        self._tick_job = self.root.after(1000, self._tick)

    def _on_phase_end(self) -> None:
        """阶段自然结束的统一处理：
        1) 暂停状态归位
        2) 如果是专注阶段结束 → 记一个番茄（计数 + 当前任务 +1）
        3) 推进到下一阶段
        4) 弹通知（带角色头像）
        5) 按设置决定要不要立刻自动开始下一阶段
        """
        self.running = False
        self.start_btn.config(text="▶ 开始")
        completed_work = self.phase == WORK
        if completed_work:
            self._record_pomodoro()
        prev_phase = self.phase
        self._advance_phase(completed=True)
        toast(self.root, prev_phase, self.phase, self.settings.sound)

        # 自动衔接：休息和工作分开控制，给用户细粒度选择
        autostart = (
            (self.phase in (SHORT, LONG) and self.settings.autostart_break)
            or (self.phase == WORK and self.settings.autostart_work)
        )
        if autostart:
            self.start()

    def _advance_phase(self, completed: bool) -> None:
        """阶段状态机的核心。
        - 从 WORK 出发：
            如果是自然完成，cycle 计数 +1
            cycle 达标 → LONG，cycle 归零
            否则 → SHORT
        - 从 SHORT/LONG 出发：永远回到 WORK
        """
        if self.phase == WORK:
            if completed:
                self.completed_in_cycle += 1
            if self.completed_in_cycle >= self.settings.long_break_every:
                self.phase = LONG
                self.completed_in_cycle = 0
            else:
                self.phase = SHORT
        else:
            self.phase = WORK
        self.remaining = self._phase_seconds(self.phase)
        self._update_display()

    def _phase_seconds(self, phase: str) -> int:
        """把"设置里以分钟存"的时长换算成秒。封一层是为了别在多处写 * 60。"""
        return {
            WORK: self.settings.work_min,
            SHORT: self.settings.short_break_min,
            LONG: self.settings.long_break_min,
        }[phase] * 60

    def _record_pomodoro(self) -> None:
        """完成一个番茄时调用：当天计数 +1，当前任务（如果有）的番茄数 +1，
        然后立刻存盘 + 刷新两个 tab 的显示。"""
        key = date.today().isoformat()
        self.data.history[key] = self.data.history.get(key, 0) + 1
        if self.current_task_index is not None:
            try:
                self.data.tasks[self.current_task_index].pomodoros += 1
            except IndexError:
                # 任务在中途被删掉了，安全清空指针
                self.current_task_index = None
        save_data(self.data)
        self._refresh_tasks()
        self._refresh_history()

    # ============================ 显示刷新 ====================================
    def _update_display(self) -> None:
        """所有"状态变了 → 刷视图"的统一入口。
        每次都重画头像、调整背景色、刷新所有标签，简单粗暴但够用。
        （UI 元素不多，不需要 diff，反正每秒一次开销可以忽略）
        """
        name, main, edge, kind, img_file = CHARACTERS[self.phase]
        bg = BG_SOFT[self.phase]

        # 计时 tab 的所有 widget 背景跟着阶段切色
        self.timer_frame.configure(bg=bg)
        for w in (self.avatar, self.phase_label, self.time_label,
                  self.task_label, self.today_label):
            try:
                w.configure(bg=bg)
            except tk.TclError:
                pass  # 已销毁等罕见情况，忽略

        # 头像：先试加载图片，失败回退到手绘
        if not _load_character_image(self.avatar, 90, 95, 180, kind, img_file):
            draw_character(self.avatar, 90, 95, 55, kind, main, edge)

        # 倒计时大字
        m, s = divmod(max(0, self.remaining), 60)
        self.time_label.config(text=f"{m:02d}:{s:02d}", fg=edge)
        self.phase_label.config(text=f"{name} · {PHASE_LABEL[self.phase]}",
                                fg=edge)
        # 底部小信息
        self.today_label.config(
            text=f"🍅 今天完成了 {self._today_count()} 个    "
                 f"本轮 {self.completed_in_cycle}/{self.settings.long_break_every}",
            fg="#555")
        # 窗口标题也带时间，最小化时一眼能看到
        self.root.title(f"{m:02d}:{s:02d} · {name} · 番茄钟")

        # 当前任务提示
        if self.current_task_index is not None and \
                0 <= self.current_task_index < len(self.data.tasks):
            t = self.data.tasks[self.current_task_index]
            self.task_label.config(text=f"⭐ 正在做：{t.title}", fg="#333")
        else:
            self.task_label.config(text="还没选任务哦~ 去「任务」加一个吧",
                                   fg="#888")

    def _today_count(self) -> int:
        """今天完成了多少个番茄。直接读 history 字典。"""
        return self.data.history.get(date.today().isoformat(), 0)

    # ============================ 任务 CRUD ===================================
    def add_task(self) -> None:
        """从输入框拿到标题加进列表。空白文本忽略，避免误操作产生空任务。"""
        title = self.task_entry.get().strip()
        if not title:
            return
        self.data.tasks.append(Task(title=title))
        self.task_entry.delete(0, tk.END)
        save_data(self.data)
        self._refresh_tasks()

    def _selected_task_index(self) -> int | None:
        """读当前 Treeview 选中的行号。
        添加任务时把 iid 设成了字符串化的下标，所以这里 int() 还原就行。"""
        sel = self.task_tree.selection()
        if not sel:
            return None
        return int(sel[0])

    def set_current_task(self) -> None:
        """把选中任务设为"当前任务"，之后完成番茄时会给它 +1。"""
        idx = self._selected_task_index()
        if idx is None:
            return
        self.current_task_index = idx
        self._update_display()

    def toggle_task_done(self) -> None:
        """完成 ↔ 未完成，来回切换。立即存盘。"""
        idx = self._selected_task_index()
        if idx is None:
            return
        self.data.tasks[idx].done = not self.data.tasks[idx].done
        save_data(self.data)
        self._refresh_tasks()

    def delete_task(self) -> None:
        """删任务前弹个二次确认（防止手滑）。
        删完要修正 current_task_index：
          - 删的就是当前任务 → 置 None
          - 删的在当前任务前面 → 当前任务索引 -1（列表前移了一位）
          - 否则索引不变
        """
        idx = self._selected_task_index()
        if idx is None:
            return
        if not messagebox.askyesno(
                "删掉任务", f"要删掉「{self.data.tasks[idx].title}」吗？"):
            return
        del self.data.tasks[idx]
        if self.current_task_index == idx:
            self.current_task_index = None
        elif self.current_task_index is not None and self.current_task_index > idx:
            self.current_task_index -= 1
        save_data(self.data)
        self._refresh_tasks()
        self._update_display()

    def clear_done(self) -> None:
        """批量删除所有标记完成的任务。
        同样要维护 current_task_index：边过滤边算新位置。"""
        kept: list[Task] = []
        new_current = self.current_task_index
        for i, t in enumerate(self.data.tasks):
            if t.done:
                # 这个任务要被丢掉，影响 new_current
                if self.current_task_index is not None:
                    if i == self.current_task_index:
                        new_current = None
                    elif new_current is not None and i < new_current:
                        new_current -= 1
            else:
                kept.append(t)
        self.data.tasks = kept
        self.current_task_index = new_current
        save_data(self.data)
        self._refresh_tasks()
        self._update_display()

    def _refresh_tasks(self) -> None:
        """把 data.tasks 整个重画到 Treeview。
        效率最差但实现最简单——任务量级远小于让重绘成为瓶颈的程度。"""
        # 先清空
        for item in self.task_tree.get_children():
            self.task_tree.delete(item)
        # 再依次插入；iid 用下标，方便选中后取回原对象
        for i, t in enumerate(self.data.tasks):
            tag = "done" if t.done else ""
            marker = "⭐" if i == self.current_task_index else ""
            self.task_tree.insert(
                "", "end", iid=str(i),
                values=("✔" if t.done else "",
                        f"{marker} {t.title}".strip(),
                        # 番茄数用 🍅 emoji 可视化；超过 5 个就显示 "🍅🍅🍅🍅🍅+N"
                        "🍅" * min(t.pomodoros, 5) +
                        (f"+{t.pomodoros-5}" if t.pomodoros > 5 else "")),
                tags=(tag,))
        # 完成的任务整行灰显
        self.task_tree.tag_configure("done", foreground="#bbb")

    # ============================ 历史柱状图 ==================================
    def _refresh_history(self) -> None:
        """重画近 7 天柱状图。
        步骤：
          1) 算出近 7 天的日期序列（含今天，从最早到今天）
          2) 从 history 字典里取每天的完成数
          3) 用 Canvas 的画矩形/画椭圆原子组合出"圆角柱"
        """
        today = date.today()
        last7 = [today - timedelta(days=i) for i in range(6, -1, -1)]
        counts = [self.data.history.get(d.isoformat(), 0) for d in last7]
        total = sum(self.data.history.values())
        self.history_summary.config(
            text=f"🌟 近 7 天：{sum(counts)} 🍅      🏆 累计：{total} 🍅")

        c = self.chart
        c.delete("all")
        c.update_idletasks()    # 强制完成布局，下一行才能拿到真实宽度
        w = c.winfo_width() or 520
        h = 260

        # padding：左/右/上/下，给 Y 轴标签和 X 轴日期留位置
        pad_l, pad_r, pad_t, pad_b = 40, 16, 20, 36
        plot_w = w - pad_l - pad_r
        plot_h = h - pad_t - pad_b

        # 注意 max(counts + [1])：全 0 时也保证除数 >=1，避免除零
        max_v = max(counts + [1])
        # 柱宽 : 间隔 = 0.62 : 0.38，视觉上柱子比间隔粗一点点
        bar_w = plot_w / len(counts) * 0.62
        gap = plot_w / len(counts) * 0.38

        # X 轴基线
        c.create_line(pad_l, pad_t + plot_h, pad_l + plot_w, pad_t + plot_h,
                      fill="#ccc", width=2)
        # Y 轴两个刻度："0" 和最大值
        c.create_text(pad_l - 6, pad_t + plot_h, anchor="e", text="0",
                      fill="#888", font=("Microsoft YaHei UI", 9))
        c.create_text(pad_l - 6, pad_t, anchor="e", text=str(max_v),
                      fill="#888", font=("Microsoft YaHei UI", 9))

        # 七天用彩虹色循环，每天不同颜色，节日感更强
        colors = ["#FFD93D", "#FF9E1B", "#FF6B81", "#A78BFA",
                  "#5DADE2", "#7BC97E", "#F0B27A"]
        for i, (d, v) in enumerate(zip(last7, counts)):
            x0 = pad_l + i * (bar_w + gap) + gap / 2
            x1 = x0 + bar_w
            bar_h = (v / max_v) * plot_h if max_v else 0
            y0 = pad_t + plot_h - bar_h
            y1 = pad_t + plot_h
            color = colors[i % len(colors)]

            # ---- 模拟圆角矩形 -------------------------------------------------
            # Tk 的 create_rectangle 不支持圆角，所以分两步：
            #   1) 顶部左右各画一个小圆 → 形成两个圆角
            #   2) 中间画两个矩形拼出剩下的主体
            # 当柱子高度 < 圆角半径 r 时就退化成普通矩形，避免画穿
            r = min(10, bar_w / 2)
            if bar_h > r:
                c.create_oval(x0, y0, x0 + 2*r, y0 + 2*r,
                              fill=color, outline="")
                c.create_oval(x1 - 2*r, y0, x1, y0 + 2*r,
                              fill=color, outline="")
                c.create_rectangle(x0 + r, y0, x1 - r, y1,
                                   fill=color, outline="")
                c.create_rectangle(x0, y0 + r, x1, y1,
                                   fill=color, outline="")
            elif bar_h > 0:
                c.create_rectangle(x0, y0, x1, y1, fill=color, outline="")

            # 柱子上方写数字（只有 >0 才写，避免空柱子上方挂个 0）
            if v > 0:
                c.create_text((x0 + x1) / 2, y0 - 10, text=f"{v}🍅",
                              fill="#333",
                              font=("Microsoft YaHei UI", 10, "bold"))
            # X 轴日期：今天那根特别标"·今天"
            label = d.strftime("%m/%d") + ("·今天" if d == today else "")
            c.create_text((x0 + x1) / 2, pad_t + plot_h + 16, text=label,
                          fill="#666", font=("Microsoft YaHei UI", 9))

    # ============================ 设置保存 ====================================
    def save_settings(self) -> None:
        """读取 IntVar/BooleanVar 当前值，校验后写回 settings + 存盘。
        校验失败弹错误框，保留原值不动；成功后如果计时器没在跑，
        把剩余时间重置为新阶段时长，让用户立刻看到效果。
        """
        try:
            for k, var in self.setting_vars.items():
                v = int(var.get())  # 可能 ValueError（用户填了非数字）
                if v < 1:
                    raise ValueError(f"{k} 必须 ≥ 1")
                setattr(self.settings, k, v)
            self.settings.sound = bool(self.sound_var.get())
            self.settings.autostart_break = bool(self.auto_break_var.get())
            self.settings.autostart_work = bool(self.auto_work_var.get())
        except (ValueError, tk.TclError) as e:
            messagebox.showerror("设置无效", str(e))
            return
        save_data(self.data)
        # 不打断跑着的计时；停着才刷新到新的时长
        if not self.running:
            self.remaining = self._phase_seconds(self.phase)
        self._update_display()
        messagebox.showinfo("番茄钟", "💾 设置保存好啦！")

    # ============================ 关闭窗口 ====================================
    def _on_close(self) -> None:
        """钩在 WM_DELETE_WINDOW：
        跑着的时候问一句"真的要关吗？"，给一次后悔机会。
        关之前再存一次盘（双保险，理论上每次写操作都已经存过）。
        """
        if self.running:
            if not messagebox.askyesno(
                    "番茄钟", "计时还在跑哦，真的要关掉吗？"):
                return
        save_data(self.data)
        self.root.destroy()


# ============================================================================
# 入口
# ============================================================================

def main() -> None:
    """标准 Tk 启动三件套：建 root → 实例化应用 → 进入事件循环。"""
    root = tk.Tk()
    PomodoroApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
