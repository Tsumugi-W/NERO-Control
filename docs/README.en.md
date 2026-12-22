# NERO Control for macOS

[中文](../README.md) · [Build notes](../HANDOFF.md) · [Tests](verification.md) · [Licenses](../THIRD_PARTY_NOTICES.md)

A local WebKit console for two seven-axis AgileX NERO arms. It includes a Python SDK, CLI, a MuJoCo pose viewer, and a Mac USB-CAN implementation. The interface is in Chinese. You can explore the example without hardware.

![Offline rehearsal](console.png)

## Run the demo

Use Apple Silicon macOS, Python 3.13, and the Xcode Command Line Tools.

```sh
git clone https://github.com/Tsumugi-W/NERO-Control.git
cd NERO-Control
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python studio.py
```

Stay in **离线演练** (offline rehearsal). Select **左臂** (left arm), choose a 1° step and click the plus sign on J1. Review the proposed target with **演练关节目标**, then click **执行演练** to update the in-memory model. The optional **左肩显示修正** switch rotates the display mount only.

```sh
python -m unittest discover -s tests -v
python studio.py --check-package
python studio.py --ui-test /tmp/nero-preview.png
```

## Hardware scope

This independent project uses synthetic serial numbers, port layouts, firmware replies, a generic stand and illustrative grippers. No private rig files or field logs are included. The public configuration is for evaluation. The application starts offline, and hardware integration requires separate commissioning. Display poses do not verify collision clearance or braking. Quitting the app cannot cancel a previously submitted hardware target. Each write is scoped to one arm.

Version 1.0.3 includes a bounded standstill check for isolated velocity samples before a low-speed left-arm jog. Feedback timing, joint positions and all seven motor velocities must pass verification. The offline tests do not certify real-world operation.

Project code uses the [MIT license](../LICENSE). The upstream SDK and robot meshes retain their respective licenses.
