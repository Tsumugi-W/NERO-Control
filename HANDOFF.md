# 开发与设备适配

[中文首页](README.md) · [English](docs/README.en.md) · [测试范围](docs/verification.md)

## 代码入口

| 路径 | 作用 |
| --- | --- |
| `studio.py`、`native/window.m`、`ui/` | 启动本地 WebKit 窗口，在父子进程之间传递命令和画面 |
| `console/controller.py` | 解析用户输入、生成预览、确认一次性目标、处理快照失效 |
| `console/model.py`、`models/` | 关节角映射、MuJoCo 正运动学、独立的左肩显示修正 |
| `nero_control.py`、`实机/` | Python SDK 和终端入口 |
| `core/diagnostics/` | 原生构建参数、操作阶段、回包判断、中文提示 |
| `core/gsusb/` | USB-CAN 通道、身份核对、数据时效检查、位置与速度反馈 |
| `tests/` | 纯内存状态机、模拟时钟、断帧与延迟注入、原生条件检查 |

## 设备绑定

公开配置对应两组虚构的 USB 拓扑，三路分别表示左臂、右臂和底盘。两组示例复用同一组虚构序列号。每组必须整体匹配。底盘只参与身份检查。未登记或混合布局会中止操作。

| 层级 | 核对内容 |
| --- | --- |
| Python 配置 | `core/gsusb/adapters.json` 和 `usb_profiles.py` 中的三路角色、端口、位率和序列号 |
| 原生编译 | `operator_usb.h`、`ack_rx.m` 和 `core/diagnostics/bench_transport.h` 的设备身份与布局 |
| 协议 | `left_sdk.py`、`core/diagnostics/operator_sdk.py`、`left_drive_port.m` 中的双侧固件回包与 NERO V121 档位 |
| 模型 | 机械安装方向、单臂基座坐标、法兰、工具中心点和真实障碍物需要分开核验 |

若要适配自己的设备，请在独立的本地分支维护经过现场核验的配置。先用合成反馈完成测试，再由设备负责人进行硬件验收。保留序列号、左右臂映射、故障、回显、时效与限位检查。仅修改 JSON 不会授权写入。读状态也会参与 CAN 应答。

应用默认打开离线演练。真实硬件不由仓库测试访问。进入实际设备调试前需完成独立急停、防坠承托、运动范围及通信中断处置检查。退出程序无法撤回已经发出的目标。

## 构建

在 [README](README.md) 中的虚拟环境里执行。构建使用 Apple Silicon、Python 3.13 与 Xcode Command Line Tools。

```sh
python -m pip install -r tools/requirements-build.txt
python tools/build_mac.py
python tools/build_sdk.py
python tools/check_wheel.py dist/*.whl
```

生成的 `dist/NERO Control.app` 使用本机临时签名，未经 Apple 公证。SDK Wheel 供 Python 调用，三维界面由 Mac 应用提供。独立应用验证需要图形会话。

```sh
"dist/NERO Control.app/Contents/MacOS/NERO Control" --check-package
"dist/NERO Control.app/Contents/MacOS/NERO Control" --ui-test /tmp/nero-window.png
python tools/check_mount_ui.py /tmp/nero-mount.png
python tools/check_usb_ui.py /tmp/nero-usb.png
```

执行 `python tools/build_demo_model.py` 可根据公开关节定义和通用几何体重新生成 `models/dual_nero.xml`。此模型面向姿态预览。

## 提交更改

请先运行离线测试，提交时注明构建环境、输入、预期结果和实际结果。禁止在公开 issue、测试文件或提交历史中附带设备标识、用户路径、未脱敏的日志、个人配置或非公开模型。发现可能导致意外运动的问题，请先停止对应操作，使用 GitHub 私密漏洞报告渠道（如可用）联系维护者。
