# NERO Control 2.0

**松灵 NERO 双臂的轻量级 macOS 控制台与 Python SDK** · Apple Silicon · 原生 `IOUSBHost` gs_usb · WebKit · MuJoCo

支持**单臂/双臂长连接实时控制**、任意 USB 端口接入、后台流式反馈、图形界面预览与脚本化控制，不再强绑 USB 口、底盘或固定固件字节。

## 快速开始

需要 macOS（Apple Silicon）和 Xcode Command Line Tools（`xcode-select --install`），Python 3.10+ 即可。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 1. 扫描并绑定 USB-CAN 适配器（gs_usb）

```sh
python nero_control.py scan
python nero_control.py bind --arm left --serial <左臂适配器序列号>
python nero_control.py bind --arm right --serial <右臂适配器序列号>
```

* 只接**单臂**时，甚至无需预先绑定，`NeroArm("left")` 会自动选择唯一插入的 gs_usb 适配器。
* 不限制插在哪个 USB 口/扩展坞，也不要求连接底盘。

### 2. Python SDK（长连接实时控制）

```python
from nero_control import NeroArm, DualArm

# 单臂长连接控制
with NeroArm("left", speed=15) as arm:
    print("当前关节角:", arm.joints)
    arm.enable()
    arm.move_joint(1, 5.0, relative=True, wait=True)
    arm.move_j([0, 2, 2, 2, 2, 0, 0], wait=True)
    arm.offset([10, 0, 0], wait=True)  # 法兰沿 X 移动 10 mm
    arm.disable()

# 双臂同时控制
with DualArm(speed=15) as robot:
    robot.left.move_joint(1, 5, relative=True)
    robot.right.move_joint(1, -5, relative=True)
```

* `move_j(..., wait=False)`（默认）会立即下发目标，支持高频率连续点动或流式轨迹发送。
* 无硬件也可直接调用 `rehearsal()` 或 `rank()` / `fk_deg()` / `solve_ik()`。

### 3. 启动图形界面

```sh
python studio.py
```

* 支持**离线演练**与**真机实时长连接**两种模式；真机模式下点击右上角 **连接设备** 可直接扫描/下拉绑定序列号。
* 勾选面板右上角 **直接执行** 可跳过二次弹窗，点按 `+`/`−` 直接点动（真机下使能仍保留安全确认）。

### 4. 终端命令

既支持简洁子命令（`scan`、`bind`、`read`、`enable`、`disable`、`joints`、`position`、`initial`、`zero`、`firmware`、`speed`），也完全兼容原有 `实机/nero_*.py` 脚本入口：

```sh
python nero_control.py read --arm left
python nero_control.py enable --arm left
python nero_control.py joints --arm left --joint 1 --delta-deg 5 --percent 15
python 实机/nero_ctrl_move_p.py --arm left --delta-mm 10 0 0 --percent 15
```

## 架构总览

| 路径 | 职责 |
| --- | --- |
| `core/gsusb/gsusb_mac.m` | 单份可复用 macOS `IOUSBHost` gs_usb 驱动（按需编译一次并缓存在 `core/.cache/`） |
| `core/gsusb/bus.py`、`devices.py` | 常驻 CAN 总线封装、内存测试总线、设备扫描与 `config/arms.json` 读写 |
| `core/nero/protocol.py` | NERO CAN 帧编解码与线程安全实时状态容器 `ArmState` |
| `core/nero/kinematics.py` | 纯 NumPy NERO MDH 正运动学、雅可比秩与局部阻尼最小二乘逆解 |
| `core/nero/arm.py`、`cli.py` | 长连接 `NeroArm` / `DualArm` SDK 与终端 CLI |
| `console/`、`studio.py`、`native/window.m`、`ui/` | MuJoCo 无头 3D CPU 渲染、WebKit 本地窗口与实时推送界面 |

## 测试与检查

```sh
python -m unittest discover -s tests -v
python studio.py --check-package
```
