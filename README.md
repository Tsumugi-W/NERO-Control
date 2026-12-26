# NERO Control 2.0.2

**松灵 NERO 双臂上位机与 Python SDK** · Apple 芯片 Mac（团队使用 M5） · 2026-12-25 13:32

[另一台 Mac 接入 Orin](#orin) · [机器人接线、相机选型与待办](docs/orin-usb.md) · [SDK 与源码开发](#sdk-与源码开发)

## 在另一台 Mac 上打开 App

**[下载 NERO Control 2.0.2 · Mac App（约 20 MB）](macOS/NERO-Control-2.0.2-macOS-arm64.zip?raw=true)**

1. 解压下载的 ZIP，将 `NERO Control.app` 拖到「应用程序」。
2. 双击打开。窗口标题应为 **NERO Control 2.0.2**，右上角显示 `v2.0.2` 和 `2026-12-25 13:32`。默认进入「离线演练」，左右两侧是各自的控制面板，中间是整机模型和公共设置。无需安装 Python、Xcode 或连接机械臂。
3. 如果已经下载整个仓库，解压仓库后直接双击根目录的 `启动上位机.command`，它会在没有项目虚拟环境时自动解压并打开随附的 App。也可以手动解压 [macOS 目录](macOS/) 中的同一份 ZIP。

此包使用本地签名，未做 Apple 公证。若系统提示无法验证开发者，请先确认文件来自本仓库，再按 [Apple 的首次打开说明](https://support.apple.com/zh-cn/guide/mac-help/mh40616/mac) 在「系统设置 → 隐私与安全性」中处理。无需关闭系统安全保护。

![NERO Control 2.0.2 独立 App 的左右臂面板](docs/console-2.0.2.png)

### 两侧面板怎么用

默认独立控制。左右面板各有机身坐标 XYZ、姿态、J1–J7、夹爪和预设位，直接操作相应的一侧即可。

| 操作 | 单击 | 按住约 0.3 秒后 |
| --- | --- | --- |
| 关节 − / + | 按中间选定的 1°、5° 或 15° 走一步 | 每步 0.5°，一次长按可整次撤销 |
| 夹爪 − 收拢 / ＋ 张开 | 按本侧反馈开度减 / 加 1 mm | 每步 1 mm，到 0 或 70 mm 停止追加 |
| 全闭合 / 全张开 | 直接发送 0 / 70 mm 的目标 | 只执行一次 |

松开、移出按钮、切换窗口或按 Esc 会停止追加微调，已发出的一步仍可能完成。连续微调使用位置增量，不提供力控或阻抗控制。长按关节需要对应机械臂已使能，夹爪微调需要正常的宽度反馈。相关位置反馈超过 0.5 秒会中止微调。夹爪开合会使能该侧夹爪，独立的「夹爪失能」可能释放所夹物体。

在「双臂同向」或「左右镜像」下，位置、姿态和关节联动，预设位会调用左右臂各自保存的角度。夹爪始终分侧操作。初始位、准备位和下使能位沿用已有角度，下使能位只回位。

### 第一次使用真机前

App 不携带开发电脑的设备序列号。由现场操作员在「真机操控 → 连接设备」中核对左右臂对应的 USB-CAN 序列号并分侧绑定。独立 App 和已安装的 SDK 使用 `~/Library/Application Support/NERO-Control/arms.json`，源码运行使用仓库内的 `config/arms.json`。

> **2.0.1 更新（2026-12-25 11:51）**
> - **矫正左臂下使能位（Park）**：左臂重新标零后已与右臂零位对称，将 `PARK_DEG["left"]` 的 `J1` 减去 90°（`94.286° → 4.286°`），使左右双臂在下使能位均自然垂直下垂（首次真机测试仍建议选 `1%` 速度并在旁监护）。
> - **修复非 CAN 模式无法上使能**：`NeroArm.enable()` 对齐官方 `pyAgxArm` 逻辑，上使能前自动发 `0x151` 从 `以太网控制/待机` 切入 `CAN 控制`，并新增 `0x150` 状态复位与电源弹窗实时状态诊断。
> - **修复单关节操作无响应**：真机 150 ms 实时推送改为就地更新文本与状态，不再重建「单轴关节」和读数表按钮 DOM。
> - **优化低速控制可靠性**：UI 速度档位调整为 `1% / 5% / 15% / 30%`（默认 `5%`）；交互点动每次显式下发 `0x151` 速度/模式帧并保留 `20 ms` 缓冲再发关节目标；`enable()` 与 `stop` 均会重置速度缓存，避免沿用旧速度。
> - **新增版本与更新时间标识**：UI 顶栏右上角常驻显示当前版本号和更新时间（统一读取自 `core/nero/version.py`）。

> **安全提示**　下使能位（Park）仅执行运动到位，不会自动失能；现场首次调用下使能位、准备位或点到点路径时请先用 `1%` 低速验证净空，失能前做好机械承托。

<a id="orin"></a>

## 从另一台 Mac 通过 SSH 接入 Orin

团队的 Jetson AGX Orin 运行 Ubuntu 20.04 ARM64，项目在 `/home/j/NERO-Control`，使用项目内的 `.venv`。另一台 Mac 或其 AI Agent 可以通过 SSH 开发、看日志和离线测试。**2.0.2 的 Mac App 仍用本机 USB-CAN，尚未接入 Orin 远程控制服务。** 只使用 Mac App 可以跳过本节。

### 新 Mac 首次接入

1. 两机接入同一可互访的局域网。先请现场人员在 Orin 本机或已信任的 ToDesk 桌面运行 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`，取得主机指纹。
2. 在 Mac 终端执行下方命令。首次连接时对照 **ED25519 的 SHA256 指纹**，一致再接受，由账号持有人在终端完成登录。指纹变化时先核实主机身份。命令在 Orin 上检查仓库和版本后自动返回 Mac。

```sh
ssh -o HostKeyAlgorithms=ssh-ed25519 -o ForwardAgent=no j@j-agx.local 'cd /home/j/NERO-Control && git --no-optional-locks status -sb && .venv/bin/python -B -c "import nero_control as n; print(n.__version__)"'
```

以后手动登录用 `ssh j@j-agx.local`。登录后执行 `cd /home/j/NERO-Control && source .venv/bin/activate`，工作结束用 `exit` 返回 Mac。

若出现 `Could not resolve hostname`，先核实 Orin 开机、Wi-Fi 客户端间可互访，且网络允许解析 `.local`。也可由现场人员在 Orin 用 `hostname -I` 核对当前局域网地址，将下文的 `j-agx.local` 换成该地址，先重新核对指纹。不要将临时 IP 写进仓库。

### 让这台 Mac 的 AI Agent 复用授权

每台 Mac 单独生成一把有口令的密钥，只把公钥登记到 Orin 的 `j` 账号。由账号持有人在 **Mac** 执行一次。若目标文件已存在，先确认归属，勿覆盖。已有该专用密钥可跳过第一行。

```sh
ssh-keygen -t ed25519 -f ~/.ssh/nero_orin_ed25519 -C "nero-orin-$(hostname -s)"
ssh-add --apple-use-keychain ~/.ssh/nero_orin_ed25519
ssh-copy-id -i ~/.ssh/nero_orin_ed25519.pub -o StrictHostKeyChecking=yes -o ForwardAgent=no j@j-agx.local
```

如没有 `ssh-copy-id`，可让管理员把该 `.pub` 文件的完整一行追加到 Orin 上 `j` 用户的 `~/.ssh/authorized_keys`。私钥只留在本机，密码、密钥口令和远程桌面凭据均不交给 Agent 或提交到 Git。撤销某台 Mac 的权限时只删除它对应的公钥行。

在 Mac 的 `~/.ssh/config` 中将下段放在通配的 `Host *` 前。已有同名条目时合并。该别名只用于此工控机。

```sshconfig
Host nero-orin
    HostName j-agx.local
    User j
    IdentityFile ~/.ssh/nero_orin_ed25519
    IdentitiesOnly yes
    UseKeychain yes
    AddKeysToAgent yes
    ForwardAgent no
    StrictHostKeyChecking yes
```

**在 Mac 上验收非交互登录**。下方命令只查看主机、仓库和 SDK 版本。部署基线为 `j-agx` 和 `2.0.2`，分支及改动以实际输出为准。

```sh
ssh -o BatchMode=yes nero-orin 'cd /home/j/NERO-Control && hostname && git --no-optional-locks status -sb && .venv/bin/python -B -c "import nero_control as n; print(n.__version__)"'
```

如出现 `Permission denied (publickey)`，先在这台 Mac 上核对公钥已登记、密钥已解锁、Agent 可使用当前用户的 SSH 环境。可用 `ssh-add -l` 核对已加载的指纹。仅下载本仓库不会授予工控机账号权限。

**可复制给另一台 Mac 的 Agent**

> 使用本机 SSH 别名 `nero-orin` 和 `BatchMode=yes`，先执行 README 的非交互登录检查并报告主机名、分支、未提交改动与 SDK 版本。后续在 Orin 的 `/home/j/NERO-Control` 内用 `.venv/bin/python` 执行我指定的开发任务。保留已有工作，避免两台 Mac 同时修改同一工作树。不要改权限、使用 sudo、启动厂家容器或设备节点。真机连接、采集、CAN 收发、使能和运动只由现场操作员执行。

需要回归时可从 Mac 执行 `ssh -o BatchMode=yes nero-orin '~/.local/share/nero-control/check-offline'`。这是该 Orin 已安装的离线脚本，会构建预览缓存。2026-12-25 已通过 38 项 Linux 离线测试和双臂 Ready 预览，另有 1 项 macOS 驱动测试未在 Linux 上运行。设备接入进度见[接线与待办](docs/orin-usb.md)。

## SDK 与源码开发

只使用 App 可跳过本节。仓库包含完整的 Python SDK、上位机界面、Mac 窗口和构建脚本。源码开发使用 Apple 芯片 Mac、Python 3.10+（本次使用 3.13）和 Xcode Command Line Tools。以下命令均在仓库根目录执行。

**只安装 SDK** 时，在 Python 虚拟环境中执行以下命令。安装包也可以[单独下载](macOS/nero_control-2.0.2-py3-none-any.whl?raw=true)。

```sh
python -m pip install macOS/nero_control-2.0.2-py3-none-any.whl
nero-control ready --arm right --preview
```

**从源码运行上位机** 时，先准备项目虚拟环境。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python studio.py
```

此后可双击 `启动上位机.command` 使用项目的 `.venv` 启动最新源码。重新打包见[开发与构建说明](HANDOFF.md)。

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

### 3. 上位机坐标与操作

上位机与终端的 `read`、`position` 和对应脚本统一使用**机身坐标系**。从机器人自身看，+X 向右、+Y 向前、+Z 向上。法兰绝对位置以模型底盘中心在地面的投影为原点。旧的单臂基座坐标不能直接填入 `--xyz-mm` 或 `--rpy-deg`。底层 Python 接口 `NeroArm.status()`、`move_p()` 和 `offset()` 仍使用各臂基座坐标系。

双臂同向时两侧法兰执行相同位移或转角。镜像以点击的面板为准，另一臂反转 X 位移以及 Pitch、Yaw 转角。关节镜像时另一臂的 J1、J3、J5 反向，其余关节同向。姿态点动绕各自法兰中心、沿机身 X、Y、Z 轴方向旋转。

* 支持**离线演练**与**真机实时长连接**两种模式；真机模式下点击右上角 **连接设备** 可直接扫描/下拉绑定序列号。
* 运动速度提供 `1% / 5% / 15% / 30%` 四档，默认 `5%`。中间底部的 **停止运动 (`Space`)** 取消连续微调并请求机械臂保持当前位置，不能替代硬件急停。**撤销运动 (`Cmd+Z`)** 仅撤销机械臂运动，不恢复夹爪开度。
* 点击臂名旁的「键盘」或按 1、2 选择左臂、右臂，按 3、4 切换同向、镜像。W/S 前后、A/D 左右、E/Q 上下，键盘镜像以左臂为准。正视图里机器人的右侧在画面左侧。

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
| `core/nero/body.py` | 左右臂基座与机身间的坐标变换、同向与镜像增量 |
| `console/`、`studio.py` | 上位机控制逻辑、MuJoCo 预览与实时反馈 |
| `ui/`、`native/window.m` | HTML、CSS、JavaScript 操作界面和 macOS WebKit 窗口 |
| `tools/build_mac.py`、`tools/build_sdk.py`、`macOS/` | App 和 SDK 打包脚本及可下载的版本文件 |

## 测试与检查

```sh
python -m unittest discover -s tests -v
python studio.py --check-package
```
