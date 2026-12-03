# human-mouse

零第三方依赖的 Windows 拟人化鼠标控制库与命令行工具，基于 Windows 原生 `SendInput` API 实现。

## 核心特性

1. **费茨定律（Fitts's Law）耗时建模**：根据移动距离与目标尺寸估算自然耗时，并叠加高斯微波动。
2. **非对称最小急动度曲线（Asymmetric Minimum-Jerk）**：起步迅速加速，中段平稳推进，接近目标时延长减速瞄准阶段，消除匀速机械感。
3. **三次贝塞尔弧线与 S 型路径**：自动生成手腕自然的横向偏移弧度，长距离偶发温和 S 形微弯。
4. **过冲与回拉微调（Overshoot & Pullback）**：较长距离移动时按概率轻微冲过目标数像素，随后停顿并短弧线拉回精确落点。
5. **生理微抖动（Windowed Hand Tremor）**：使用正弦包络的平滑低频抖动，确保起点和终点误差恒为 `0`。
6. **拟真点击、拖拽与拨动滚轮**：
   - 按下与抬起间随机保留 `40–145ms` 真实按压时长，双击具有独立按键与间隔节律。
   - 拖拽时略微放慢速度，并在抓取前、释放前加入自然停顿，禁用过冲。
   - 滚轮按手指“拨动（flick）”分段发送，段内先快后慢，段间带停顿。
7. **Per-Monitor DPI v2 与高精度计时**：自动启用 `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)` 与多媒体 `1ms` 定时器精度，支持多显示器及负坐标虚拟桌面映射。
8. **多重安全保护**：随时按 `ESC` 或快速移动物理鼠标（接管检测）立即中止，并在 `try/finally` 中自动释放未抬起的鼠标按键。

---

## 桌面图形应用（HumanMouse Studio）

本项目内置了 **Windows 11 Fluent Design** 风格的桌面可视化工具 **HumanMouse Studio**（基于标准库 `tkinter`，支持浅色 / 深色 / 跟随系统主题无缝切换、圆角卡片布局与原生窗口标题栏适配），无需任何额外依赖即可定制鼠标点击坐标、输入文本、组合键、拖拽与滚轮流程：

### 方式 A：独立单文件 EXE（推荐，目标电脑无需安装 Python）

- 直接使用已打包好的单文件程序 **`dist\HumanMouseStudio.exe`**，可复制到任意 **64 位 Windows 10/11** 电脑上直接双击运行。
- 如需在本机重新打包生成最新 EXE，执行构建脚本即可（脚本会在独立的 `.build-venv` 中安装 PyInstaller 并生成 `dist\HumanMouseStudio.exe`，不污染系统 Python）：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
  ```
- **系统提示说明**：本地自编译的未签名单文件 EXE 首次在部分电脑打开时，可能会触发 Windows SmartScreen 提示，点击「仍要运行」即可；若需操作以管理员权限运行的窗口，请右键 EXE 选择「以管理员身份运行」。

### 方式 B：源码启动（本机已安装 Python）

- **双击启动**：直接双击项目根目录下的 `启动应用.bat` 或 `launch_app.pyw`
- **命令行启动**：
  ```powershell
  python -m human_mouse gui
  # 也可以直接载入已有工作流或默认开启演练模式：
  python -m human_mouse gui examples/sample_workflow.json --dry-run
  ```

**主要功能：**
1. **3 秒坐标拾取**：点击 `🎯 3秒后拾取坐标` 后将鼠标移到目标按钮上，倒计时结束自动填入当前物理像素坐标（支持拖拽起点/终点分别拾取）。
2. **步骤编辑器与列表**：支持点击、双击、右键、移动、拖拽、中文/英文输入、单键、组合键、滚轮、等待、打开网址、循环组合共 13 种动作，可随时上移、下移、复制、修改或删除。
3. **局部步骤组合循环**：按住 `Ctrl`/`Shift` 多选右侧连续步骤后，点击 **`🔁 组合为循环`** 即可打包成循环组（可设名称、循环次数、每轮间隔与随机波动，支持嵌套循环）；还可通过 **`↳ 加入选中循环`** 往循环内追加步骤，或点击 **`📤 拆分循环`** 还原为普通步骤。
4. **预设模板与 JSON 导入导出**：内置「打开浏览器搜索 antigravity」「定点点击并输入文本」「组合步骤循环示例」模板，支持导出为标准 JSON 文件复用或交给命令行 `python -m human_mouse run` 执行。
5. **一键检查更新与免编译热更新**：顶部标题栏提供 **`🌙/☀` 主题切换**、**`🔄 检查更新`** 与 **`⚙ 设置`** 按钮，支持从 `version.json` 网址、`github:用户名/仓库名` 或本地/局域网共享目录检查更新；发现新版本后直接点击该按钮即可自动下载校验并重启更新（`.zip` 热更新无需重新编译 EXE，也支持 `.exe` 整包自替换，并可随时在设置中一键恢复内置版本）。
6. **安全与最小化**：支持设置启动倒计时、总循环次数、执行时自动最小化窗口，随时按 `ESC`、点击停止按钮或晃动物理鼠标立即安全中止。

#### 如何发布免编译热更新包

当源码更新（如修改 `human_mouse/` 下的 Python 文件并提高 `human_mouse/version.py` 版本号）后，无需重新编译打包 EXE，只需生成热更新包并放到你的更新目录或 GitHub Release：

```powershell
# 生成免编译热更新 ZIP 包与 version.json 到 release/ 目录
python scripts/make_release.py --mode patch --notes "修复与新功能说明"

# 或生成完整 EXE 更新包（需先运行 build_exe.ps1）
python scripts/make_release.py --mode exe --notes "底层依赖或图标更新"
```

---

## 快速开始

无需安装外部包，直接在项目目录下使用 Python 3.10+ 运行：

```powershell
# 查看 DPI 模式、屏幕分辨率和当前坐标（只读，不移动鼠标）
python -m human_mouse info

# 实时查看鼠标坐标，方便记录点击点位（Ctrl+C 退出）
python -m human_mouse pos --watch

# 先用 --dry-run 在内存中演练（不会移动真实鼠标）
python -m human_mouse demo --dry-run --seed 42

# 真实运行无点击曲线演示（2 秒倒计时后开始，按 ESC 可随时中断）
python -m human_mouse demo
```

可选：以可编辑模式安装，获得全局 `human-mouse` 命令：

```powershell
pip install -e .
```

---

## 命令行（CLI）用法

常用全局参数（支持放在子命令前或后）：

- `--profile {casual,normal,fast,precise}`：行为风格预设（默认 `normal`）
- `--seed <整数>`：固定随机种子，复现轨迹
- `--dry-run`：仅在内存中模拟并打印统计，不触发系统输入
- `--delay <秒>`：执行真实操作前的倒计时秒数
- `--no-failsafe`：禁用 `ESC` 急停
- `--no-takeover`：禁用物理鼠标接管检测

子命令示例：

```powershell
# 移动鼠标到 (800, 500)，带 5px 随机瞄准落点半径
python -m human_mouse move 800 500 --radius 5 --profile casual

# 移动到 (800, 500) 并左键单击 / 右键 / 双击
python -m human_mouse click 800 500
python -m human_mouse click 800 500 --button right
python -m human_mouse click 800 500 --double

# 从 (300, 300) 拖拽到 (900, 450)
python -m human_mouse drag 900 450 --from-x 300 --from-y 300

# 向下滚动 6 格（正数向上/向右，负数向下/向左）
python -m human_mouse scroll -6

# 运行 JSON 工作流文件
python -m human_mouse run examples/sample_workflow.json --delay 2

# 拟人化键盘输入（支持中文 Unicode 逐字输入、单键、组合键）
python -m human_mouse type "搜索antigravity" --dry-run
python -m human_mouse hotkey ctrl l --dry-run
python -m human_mouse press enter --dry-run

# 打开浏览器并拟人化移动鼠标、输入“搜索antigravity”（建议先 --dry-run 演练，再在正常桌面终端实操）
python examples/open_browser_search.py --dry-run --seed 42
python examples/open_browser_search.py
```

---

## JSON 工作流格式

工作流文件可以是动作数组，或包含 `"profile"` 与 `"actions"` 的对象：

```json
{
  "profile": "normal",
  "actions": [
    { "action": "move", "x": 640, "y": 420, "radius": 4 },
    { "action": "pause", "seconds": 0.3, "jitter": 0.08 },
    { "action": "click", "x": 640, "y": 420, "button": "left", "radius": 3 },
    { "action": "double_click", "x": 700, "y": 420 },
    { "action": "drag", "from_x": 300, "from_y": 300, "to_x": 850, "to_y": 500 },
    { "action": "scroll", "clicks": -5 },
    { "action": "hotkey", "keys": ["ctrl", "l"] },
    { "action": "type", "text": "搜索antigravity" },
    { "action": "press", "key": "enter" },
    {
      "action": "loop",
      "name": "翻页浏览",
      "repeat": 3,
      "interval": 0.5,
      "jitter": 0.1,
      "actions": [
        { "action": "scroll", "clicks": -4 },
        { "action": "pause", "seconds": 0.6, "jitter": 0.15 }
      ]
    },
    { "action": "move_rel", "dx": -120, "dy": 60 }
  ]
}
```

支持的 `action` 类型：`move`、`move_rel`、`click`、`double_click`、`right_click`、`middle_click`、`drag`、`scroll`、`pause`、`type`、`press`、`hotkey`、`open_url`、`loop`。

---

## Python API 示例

```python
from dataclasses import replace
from human_mouse import DryRunBackend, FailsafeTriggered, HumanMouse, PROFILES

# 测试时可传入 DryRunBackend()；真实操作时省略 backend 参数即可
mouse = HumanMouse(profile="normal")

try:
    mouse.move_to(800, 450, radius=4)
    mouse.click(800, 450)
    mouse.hotkey("ctrl", "l")
    mouse.type_text("搜索antigravity")
    mouse.press_key("enter")
    mouse.drag_to(1100, 600, start_x=800, start_y=450)
    mouse.scroll(-4)
    mouse.pause(0.5, jitter=0.1)
except FailsafeTriggered as err:
    print("已安全中止:", err)

# 自定义行为参数
gentle = replace(PROFILES["casual"], overshoot_prob=0.3, tremor_amplitude_px=1.0)
custom_mouse = HumanMouse(profile=gentle, backend=DryRunBackend())
```

---

## 安全机制与注意事项

- **按下 `ESC` 急停**：轨迹每一步及等待期间都会检测 `ESC` 键实时状态，一旦按下立即抛出 `FailsafeTriggered` 中止。
- **物理鼠标接管自动停止**：若真实光标与脚本上一帧发送坐标偏移超过 `50px`（说明你在手动抢回鼠标），脚本会立刻让出控制权并中止。
- **防止按键卡死**：点击或拖拽期间发生异常或中止时，会在 `finally` 中自动补发对应按键的抬起事件。
- **活动桌面会话要求**：实时鼠标读取与控制需在已解锁的活动 Windows 桌面会话中运行；锁屏、UAC 弹窗或隔离后台桌面会返回 `winerror=5`。
- **Windows UIPI 权限提示**：受 Windows 用户界面特权隔离（UIPI）限制，普通权限终端运行本脚本无法向**以管理员身份运行**的窗口发送鼠标输入；如需操作管理员窗口，请以管理员身份运行终端后再执行脚本。
