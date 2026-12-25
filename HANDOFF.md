# 开发与构建说明 (2.0 简化架构)

## 架构简化要点

相比 1.0.x 版本，2.0 移除了以下过度设计：
* **移除每次操作动态编译 `.dylib`**：改为单份可复用原生驱动 [core/gsusb/gsusb_mac.m](core/gsusb/gsusb_mac.m)，首次调用时编译一次并缓存在 `core/.cache/`。
* **移除硬编码 USB 拓扑/端口位置/底盘绑定/固定固件回复**：改为在 [config/arms.json](config/arms.json) 或 GUI「连接设备」弹窗中按适配器序列号灵活绑定，支持单臂独立运行与任意 USB 口接入。
* **移除 C/Python 双重状态机与毫秒级抖动误杀**：`NeroArm` 维护后台长连接 CAN 接收线程，支持实时状态读取、连续流式下发与可配置到位等待，保留关节软限位与单次最大行程保护。
* **移除前台 TTY 锁与 Python 3.13 硬锁**：可在任意 Python 3.10+ 脚本、IDE、Jupyter 或后台服务中调用。
* **零 `python-can` 强依赖**：SDK 核心仅依赖 `numpy`，GUI 3D 渲染额外依赖 `mujoco`。

## 构建独立应用与 Wheel

在 Apple 芯片 Mac 的 Python 3.13 虚拟环境中执行。仅使用上位机可直接[下载独立 App](README.md#在另一台-mac-上打开-app)。

```sh
python -m pip install -r requirements.txt -r tools/requirements-build.txt
python tools/build_mac.py
python tools/build_sdk.py
python tools/check_wheel.py dist/nero_control-2.0.2-py3-none-any.whl
dist/NERO\ Control.app/Contents/MacOS/NERO\ Control --check-package
dist/NERO\ Control.app/Contents/MacOS/NERO\ Control --ui-test /tmp/nero-ui.png
```

版本号由 `core/nero/version.py` 提供。发布时同步更新 `启动上位机.command` 的版本、README 下载链接和本页的文件名。将验证过的 ZIP 和 wheel 从 `dist/` 复制到 `macOS/`。构建过程不读取本机设备绑定和自定义预设。面向团队分发的是解压后可独立运行的 App，使用本地签名，未公证。
