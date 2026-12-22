# NERO Control

**松灵 NERO 双臂的 macOS 控制台** · Apple Silicon · Python 3.13 · WebKit · MuJoCo

用一个窗口对照左右臂的 14 个关节，预览下一步姿态，核对准备提交的目标。没有机械臂也能运行。仓库同时提供图形界面、Python SDK 和终端工具。

[English](docs/README.en.md) · [Python SDK](docs/SDK.md) · [终端命令](docs/命令集.md) · [开发与设备适配](HANDOFF.md) · [验证范围](docs/verification.md)

![NERO Control 离线演练窗口](docs/console.png)

> **开源版使用合成设备标识和通用展示架。** 首次启动进入离线演练。仓库保留 Mac USB-CAN 通信与控制源码，未包含现场设备绑定、标定参数、原始日志或定制机架 CAD。不要将示例配置用于实机验收。

## 先试一次离线演练

准备 Apple Silicon Mac、Python 3.13 和 Xcode Command Line Tools。用 `xcode-select -p` 检查开发工具。若本机未安装，可运行 `xcode-select --install`。

```sh
git clone https://github.com/Tsumugi-W/NERO-Control.git
cd NERO-Control
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python studio.py
```

1. 保持顶栏的 **离线演练**。选择左臂，步长选 1°。
2. 点 J1 旁的加号，检查目标角度。此时模型仍停在原姿态。
3. 点 **演练关节目标**，核对左臂与目标，再点 **执行演练**。左臂 J1 增加 1°，右臂读数保持原样。
4. 切换斜视、正视和俯视。试着打开 **左肩显示修正**，比较安装方向对画面的影响。这个开关只旋转预览中的左臂安装座，不改任何关节读数或运动目标。

| 两臂关节预览 | 合成下垂姿态，左肩显示修正开启 |
| --- | --- |
| ![双臂预览](docs/preview.png) | ![下垂姿态示例](docs/mount-demo.png) |

两张图使用不同的示例角度。蓝色为机器人左臂，绿色为机器人右臂。展示架、夹爪和左肩 −90° 修正均为示例。模型用于查看姿态，不推算接触、惯性、碰撞或制动。

## 只用 Python 试一次

```python
from nero_control import rehearsal

panel = rehearsal()
before = panel.arms["left"]["q"][0]
target = panel.prepare(
    "left", "nero_ctrl_move_j.py --arm left --joint 1 --delta-deg 1 --percent 1"
)
print("预览目标", target["q"])
print(panel.execute())
print("J1 实际演练增量", panel.arms["left"]["q"][0] - before)
```

`rehearsal()` 仅使用内存模型，不能切换到真机。GUI 中的真机控制、CLI 实机入口和 `NeroArm` 需要单独适配与验收。

## 功能范围

| 模块 | 当前行为 |
| --- | --- |
| 关节与位置 | 单关节增量、绝对角、七轴目标、法兰位置预览和局部逆解，位置目标最终采用 MOVE_J |
| 操作核对 | 区分预览、提交、回显、到位与停稳。单次写入只选一臂，不自动重发 |
| USB-CAN | 两种示例拓扑，核对左右臂与底盘的角色、序列号和端口。底盘只参与身份核对 |
| 反馈 | 真机接口返回带时间的采样快照。查看历史快照无法确认当前是否停稳 |
| 1.0.3 | 增加左臂低速点动的单次波动复核，保留速度、位置、时效与故障检查。[查看规则与测试](docs/verification.md) |

## 验证与构建

```sh
python -m unittest discover -s tests -v
python studio.py --check-package
python studio.py --ui-test /tmp/nero-preview.png
```

以上检查使用内存数据或只编译原生组件。窗口测试需要 Mac 图形会话。构建独立应用或 Wheel 见[构建说明](HANDOFF.md#构建)。

## 使用边界

本项目独立开发。实机接入必须由设备负责人核对控制器、两臂安装关系、运动区域、承托和独立急停。关闭窗口无法撤回已提交的目标。底盘、升降柱、相机和夹爪没有接入实机控制。提交问题前请移除现场日志、设备标识与个人路径。

项目代码采用 [MIT](LICENSE) 许可。松灵 SDK 和机械臂网格保留各自许可，详见[第三方声明](THIRD_PARTY_NOTICES.md)。
