# 番茄钟 (Pomodoro)

一个用 Python + Tkinter 写的桌面番茄钟。零依赖，单文件，Windows 上 `py pomodoro.py` 就能跑。

## 功能

- **计时**：可配置专注 / 短休息 / 长休息时长；每 N 个番茄后进入长休息
- **任务**：添加任务、设为当前、记录每个任务消耗的番茄数
- **统计**：今日完成 / 累计 / 近 7 天柱状图
- **通知**：阶段结束弹窗 + 提示音（Windows `winsound`）
- **持久化**：数据保存在 `%USERPROFILE%\.pomodoro\data.json`

## 运行

```bash
cd C:\Users\Evan\pomodoro
py pomodoro.py
```

## 打包成 .exe（可选）

```bash
pip install pyinstaller
pyinstaller --noconsole --onefile --name 番茄钟 pomodoro.py
# 输出在 dist\番茄钟.exe
```

## 快捷操作

- 任务输入框按 **Enter** 添加任务
- 关闭按钮在计时器运行时会确认一次
- 窗口标题会实时显示剩余时间，最小化也能瞄一眼

## 数据位置

`C:\Users\Evan\.pomodoro\data.json` —— 直接编辑/备份/迁移都可以。坏掉会自动备份成 `data.json.bak.<时间戳>`。
