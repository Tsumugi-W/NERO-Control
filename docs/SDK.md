# Python SDK　nero_control 1.0.3

> 公开版使用虚构绑定。实机接口需按设备单独适配和验收。1.0.3 的点动复核规则见[验证范围](verification.md)。

在源码根目录直接导入，或自行构建并安装 Wheel。应用已内置依赖，不需要另装 Wheel。SDK 需要 Python 3.13。建议单独建环境，避免与另一个版本的 pyAgxArm 或同名模块冲突。

## 不接设备的最小示例

```python
from nero_control import NeroArm, rank, rehearsal, status

print(rank("left", [0] * 7))                  # 4
print(rank("left", [0, 2, 2, 2, 2, 0, 0]))  # 6
sim = rehearsal()
line = "nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 1 --percent 1"
print(sim.prepare("left", line)["q"])        # 目标七轴角
print(sim.execute())                        # 仅更新内存模型
print(sim.arms["left"]["q"])
```

`rehearsal()` 的命令处理器禁用真机模式。每个目标只执行一次。取消用 `sim.handle({"kind":"cancel"})`。演练不会推算接触、惯性、碰撞或制动。

## 公开接口

`arm = NeroArm("left", percent=1)` 仅创建句柄。侧别为 `left` 或 `right`。下列读取和控制方法作用于真机，**仅由现场操作员从本机前台终端按需调用**，不同方法独立使用。不要照表顺序运行。

| Python | 含义与返回 |
|---|---|
| `status()` | 双臂 4 秒快照，按 left/right 取值。字段有 q_deg、enable_bits、status、state、motors、flange |
| `arm.read_status()` | 单臂快照。q_deg、enable、status_hex、status、velocity_rad_s、error |
| `arm.read_firmware()` | 查询一次，返回版本字符串 |
| `arm.set_speed_percent(1, persist=False)` | 只改本地默认百分比，可选择保存，返回自身 |
| `arm.enable()` / `arm.disable()` | 单臂上、下使能，分别核对驱动反馈 |
| `arm.go_initial(from_zero=True)` | 从全零附近到 [0,2,2,2,2,0,0]°，默认 from_zero=False |
| `arm.go_zero()` | 七轴绝对零位 |
| `arm.move_joint(1, 1, relative=True)` | J1 相对增加 1°，默认 relative=False 表示单轴绝对角 |
| `arm.move_j(degrees)` | J1–J7 七个绝对角，传 list 或 tuple |
| `arm.offset(delta_mm)` | 沿该臂基座坐标系 XYZ 相对偏移，保持法兰姿态 |
| `arm.move_p(xyz_mm, rpy_deg=None)` | 绝对法兰 XYZ，可指定 RPY。省略姿态则保持当前值 |
| `rank(side, angles_deg)` | 仅离线计算模型雅可比秩，不等同于主控状态 |

运动方法可传 `trial_only=True`，只提交一次短目标。控制方法返回记录字典，重点读取 `message`、`outcome`、`closed` 和 `transaction`。失败抛异常，必要时查看 `getattr(exc, "nero_record", None)`。未知结果下不自动重试。双臂快照的原始 flange 按厂家米和弧度返回，位置控制的输入统一使用毫米和度。

## 1.0.2 预览开关

「左肩显示修正」只供图形界面渲染。API 返回的关节角、单臂基座系下的法兰位置和所有实机运动参数仍按原接口解释。控制层不应把估计的 −90° 加到关节读数或目标上。

## USB 布局

`status()` 每侧的结果及 `arm.read_status()` 均包含 `usb_binding`，返回 `standard-demo` 或 `dock-demo`。适配说明见[设备绑定](../HANDOFF.md#设备绑定)。控制操作不接受自定义 USB 地址。应用在核对目标时保留当前布局，提交前再次检查。终端与 SDK 每次操作都独立核对三路，单次操作中禁止切换布局。

## 实现边界

- [松灵 pyAgxArm](https://github.com/agilexrobotics/pyAgxArm/tree/d90e234ba8e408cfa964b38aa9120b3131fc9f85) 1.0.0 的 Python 包位于 `vendor/pyAgxArm`。协议档位 NERO V121，对应示例 CAN 版本 1.22。原厂代码负责报文编码、解析与正运动学。随附上游许可和模型许可。
- 项目层提供 Mac USB 会话、设备绑定、中文反馈、目标核验和 Jacobian 分析。位置控制用实测起点及厂家正运动学做局部逆解，最终发送 MOVE_J，不能保证直线。GUI 的姿态模型未标定。
- 实机动作由 `core/diagnostics/operator_sdk.py` 分发，`core/gsusb` 处理会话和反馈，`core/nero_rua` 接入 SDK。应用通过私有管道与本地窗口通信，不开放网络接口。
- 上位机「指令输入」接受读取、使能和运动脚本。运动必须明确给 `--percent` 且侧别与当前选择一致。速度持久化、离线预览和帮助使用终端。已安装 Wheel 的命令行把 `python3 实机/nero_ctrl_move_j.py` 改成 `nero-control nero_ctrl_move_j` 即可，参数保持一致。
