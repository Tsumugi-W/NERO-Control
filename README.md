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
    arm.offset([10, 0, 0], wait=True)  # 法兰沿单臂基座 X 轴移动 10 mm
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

上位机与终端的 `read`、`position` 和对应脚本统一使用**机身坐标系**。从机器人自身看，+X 向右、+Y 向前、+Z 向上。法兰绝对位置以模型底盘中心在地面的投影为原点。旧的单臂基座坐标不能直接填入 `--xyz-mm` 或 `--rpy-deg`。底层 Python 接口 `NeroArm.status()`、`move_p()` 和 `offset()` 仍使用各臂基座坐标系。

双臂同向时两侧法兰执行相同位移或转角。镜像以左臂为准，右臂反转 X 位移以及 Pitch、Yaw 转角。姿态点动绕各自法兰中心、沿机身 X、Y、Z 轴方向旋转。

* 支持**离线演练**与**真机实时长连接**两种模式；真机模式下点击右上角 **连接设备** 可直接扫描/下拉绑定序列号。
* 勾选面板右上角 **直接执行** 可跳过二次弹窗，点按 `+`/`−` 直接点动（真机下使能仍保留安全确认）。

### 4. 终端命令

终端支持 `scan`、`bind`、`read`、`enable`、`disable`、`joints`、`position`、`initial`、`park`、`ready`、`gripper`、`zero`、`firmware`、`speed` 和 `实机/nero_*.py` 脚本入口。

```sh
python nero_control.py read --arm left
python nero_control.py enable --arm left
python nero_control.py joints --arm left --joint 1 --delta-deg 5 --percent 15
python 实机/nero_ctrl_move_p.py --arm left --delta-mm 10 0 0 --percent 15
```

### 下使能位和准备位

`park` 只回下使能位，**不会失能**。左右臂分别使用 2026 年 12 月 14 日记录的下垂关节角，尚未做实机卸力验证。`ready` 使用上位机原有的左右准备位。四个点位均可在「预设位姿」中选择。以下命令只离线显示目标。

```sh
python nero_control.py park --arm left --preview
python nero_control.py park --arm right --preview
python nero_control.py ready --arm left --preview
python nero_control.py ready --arm right --preview
```

去掉 `--preview` 会发出真实运动指令。与 `initial` 共用原有关节控制和速度设置，支持 `--percent`、`--timeout` 和 `--no-wait`。Python 接口为 `arm.go_park()` 和 `arm.go_ready()`。

### AGX 夹爪

上位机「夹爪」可分侧操作。终端用 `--arm left` 或 `--arm right`，按需单独执行。开合指令会使能对应夹爪，默认夹持力为 1 N。目标发送后可用 `read` 另查反馈。

| 功能 | 左臂示例 |
|---|---|
| 读取开度或角度、夹持力和状态 | `python nero_control.py gripper read --arm left` |
| 张开到 70 mm | `python nero_control.py gripper open --arm left` |
| 闭合到 0 mm | `python nero_control.py gripper close --arm left` |
| 指定开度和夹持力 | `python nero_control.py gripper --width-mm 30 --force-n 1 --arm left` |
| 指定角度 | `python nero_control.py gripper --angle-deg 5 --arm left` |
| 单独失能夹爪，可能释放所夹物体 | `python nero_control.py gripper disable --arm left` |

Python 提供 `arm.get_gripper_status()`、`arm.move_gripper_m(value, force)`、`arm.move_gripper_deg(value, force)` 和 `arm.disable_gripper()`。按松灵 SDK 约定，Python 宽度单位为米，角度为度，力为牛顿。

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
