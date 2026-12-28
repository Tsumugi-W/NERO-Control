# Orin 接线与相机采购

2026-12-28 · NERO Control 2.0.4 · [从 Mac 登录工控机](../README.md#orin)

<a id="remote"></a>

## 现场连接与部署

本次实际接线为三路 USB-CAN 经 Acer 接入，另有腕摄和 USB 以太网。改由底盘供电后 SSH 可用。两路机械臂使用 1 Mbps，底盘使用 500 kbps 的硬件静默监听。通过 Mac 的 SSH 只读会话连续读到双臂各七轴、夹爪和底盘反馈。三路 TX 计数均为 0。底盘广播符合[松灵 V2 帧定义](https://github.com/agilexrobotics/ugv_sdk/blob/main/src/protocol_v2/agilex_protocol_v2.h)和[解析代码](https://github.com/agilexrobotics/ugv_sdk/blob/main/src/protocol_v2/agilex_msg_parser_v2.c)。0x211 上报电池 26.0 V、故障码 0，0x221 速度为零。具体底盘型号尚未核实。

17:00 双腕 DC1 同时出彩色和深度约 9 秒。两台相机各有一组 0557 和 0657 接口，共用 480M 上游。彩色 640×480、深度 640×400，各约 30 帧/秒。Mac 视频为降帧预览，原始深度另存 16 位 PNG。右腕此前未被枚举，未换线即恢复，原因未定。重连后按序列号确认侧别，仍须验证长时稳定性。

**未决告警**　现场听到滴声。事后 Orin 内核日志未见对应告警，三项 OC 事件计数均为 0，无法确定声源。电池上报值不能用来验收辅助口或降压模块的输出。待现场核实供电、声源后再进行带载与运动测试。

### 在实验室 Orin 上恢复连接

1. 使用配套工作树和 Python 环境。由现场人员核对 `~/.config/nero-control/ports.json` 中 `left`、`right`、`base` 分别绑定的三个 USB-CAN 序列号。每个值是独立的字符串，实际绑定只保留在 Orin 用户目录。不可按 can0、can1、can2 顺序猜测。
2. 工控机用户目录的 `~/.config/nero-control/wrists.json` 用左右键分别记录腕摄的完整序列号，例如 `{"left":"LEFT_SERIAL","right":"RIGHT_SERIAL"}`。实验室主机已按现场实测配置，无须重复写入。换相机时复核物理侧别后更新此文件，再重新连接。缺失或重复的序列号会使预览不可用，不影响双臂独立连接。
3. 仅首次部署或相机程序更新时，在 Orin 仓库执行 `bash tools/build_dc1.sh`。需要系统 OpenCV 4、C++17 和厂家 Orbbec SDK 1.x ARM64。非默认目录通过 `ORBBEC_SDK` 指定，生成 `core/.cache/dc1`。无需启动厂家的整机容器。
4. 重启后在 Mac 双击仓库的「准备 Orin.command」，等价于在 Orin 项目根目录以普通用户运行 `.venv/bin/python -B tools/prepare_orin.py`。按绑定配置尚未启动的 CAN，并对当次枚举的 DC1 设备授予当前用户读写权限。此步骤不采集图像也不发送控制帧。没有安装常驻服务。遇到绑定或模式冲突时先排查，不要强行覆盖其他进程的配置。
5. Mac 选择「Orin 远程」启动 SSH 子进程 `console.orin_server`。同一 Orin 用户只允许一个操作会话。控制和状态使用标准输入输出，相机预览使用另一个 SSH 通道，不对外开放控制端口。远程程序使用项目已有的 Console 和 NeroArm，Linux 适配仅在远程会话内生效。Mac 直连保留原驱动。

**当前按一个 USB 主机口专接三台相机准备。** 保留 Acer 接三只 USB-CAN，另备一只独立供电、至少四个数据口、上行至少 5 Gbit/s 的 USB 3.x Hub 接双腕，给顶摄留一个口。三路彩色加深度能否同时跑满帧率取决于实际链路。[供电方案、采购与现场核对](#power)

## 接线选择

以下是为三台相机准备的目标接线，底盘仅监听反馈。

```text
Mac 上位机 ── 局域网 ── Jetson AGX Orin（设备通信、采集、算法）
                          ├─ 主机口 A ─ Acer ─ 左臂 CAN / 右臂 CAN / 底盘 CAN
                          └─ 主机口 B ─ 供电 Hub ─ 左腕 DC1 / 右腕 DC1 / 预留顶摄
```

| 现场条件 | 建议 |
| --- | --- |
| 有两个可用主机口 | 两个 Hub 分别直插 Orin。优先把相机接到与 CAN 不同的上游分支，避免经 Acer 串接。两个外部插孔仍可能共用机内 Hub。 |
| 两个口中只有一个能给机器人用 | 先看是否有闲置的 USB-C 主机数据口。若确实只有一条上行，选独立供电的七口 USB 3.x Hub，至少六口能传数据。将三只 USB-CAN 和三台相机分别直插，Acer 留作备用。共用上行和供电，Hub 复位可能同时中断所有通道，须先离线评估和现场验收。 |
| 双腕可用，准备买顶摄 | 若只需俯视定位，考虑只采彩色。若要 RGB-D，优先选支持所需模式、Linux ARM64 驱动和实际 USB 3.x 传输的型号。若第三台也跑 USB 2.0，优先给它单独的上游通道，必要时评估独立 USB 控制器或网络相机。 |

标准 AGX Orin 开发套件的 J24（直流电源口上方的 USB-C）支持主机模式，J40（40 针排针旁）可在主机模式下使用。以实际机箱露出的端口、供电占用和系统拓扑为准。不要拔掉供电或正在使用的线来腾口。[NVIDIA 接口图](https://docs.nvidia.com/jetson/agx-orin-devkit/user-guide/latest/hardware_layout.html)

**运行分工**　Orin 负责本地 CAN、带时间戳的图像和状态、算法与控制执行。Mac 走局域网发目标、看状态和压缩预览。原始深度和高频控制留在 Orin。SSH 用于开发维护。当前版本已验证 SSH 与离线开发，Linux CAN 适配和 App 远程后端仍待开发。迁移时保留 Mac 直连回退方案，每路设备只由一个进程占用。

<a id="power"></a>

## 方案一 · 24 V 分路供电与采购待办

底盘的一个 24 V 辅助输出经带分路保险的直流分配盒并联供电。A 路经 DC-DC 降压到 12 V，接 Orin 整机电源口。B 路接宽压 Hub 的 DC IN。Hub 通过一根 USB 3.x 上行线与 Orin 通信。**禁止把 24 V 送入 12 V 设备或 USB 口。** 当前为选型方案，未确认底盘可用功率，未接线。

### 回实验室核对

- [ ] 拍底盘辅助输出标识与针脚图，记录是否稳压、最低和最高电压、瞬态、持续电流、启动峰值及持续时间、共享负载、上游保护和急停断电行为。
- [ ] 拍工控机 DC IN、整机型号及原适配器 OUTPUT，复核允许电压、最大持续功率、启动电流、插头和极性。确认回流、接地、安装空间与散热条件。
- [ ] 拍腕摄铭牌，记录两腕及预留顶摄的峰值和持续用电。核对 Hub 三口同时传数据时单口和合计持续输出、是否防倒灌，以及整机带载输入功率。
- [ ] 用最低供电电压、降压效率和实际负载校核持续电流及启动浪涌。核对接头、线径、压降、分路保护与温升。24 V / 5 A 为早期估算，不能用作采购或保险定值。

### 询价清单

| 数量 | 淘宝选型入口 | 下单前确认 |
| --- | --- | --- |
| 1 个 | [直流分路保险盒](https://s.taobao.com/search?q=%E8%BD%A6%E8%88%B9%204%E8%B7%AF%20%E4%BF%9D%E9%99%A9%E4%B8%9D%E7%9B%92%2032V%20%E5%B8%A6%E8%B4%9F%E6%9E%81%20%E5%B8%A6%E7%9B%96) | 一进至少两出，带盖，按实际电压、分路电流和回流要求选型。[分路保护参考](https://www.victronenergy.com/media/pg/The_Wiring_Unlimited_book/en/dc-wiring.html) |
| 1 台 | [明纬 DDR-120B-12](https://s.taobao.com/search?q=%E6%98%8E%E7%BA%AC%20DDR-120B-12) · [荣普淘宝店](https://shop107459900.taobao.com/) | 输入 16.8～33.6 V，低压段输出降额至 12 V / 9 A。按[厂家安装手册](https://www.meanwell.com.cn/Upload/PDF/DDR-120%2C240%20DIN%20rail%20power%20supply.pdf#page=1)复核整机需求 |
| 1 台 | [微雪 USB3.2-Gen1-HUB-4U](https://s.taobao.com/search?q=%E5%BE%AE%E9%9B%AA%20USB3.2-Gen1-HUB-4U) · [天猫旗舰店](https://weixuesm.tmall.com/) · 备选 [Moxa UPort 404A](https://s.taobao.com/search?q=MOXA%20UPort%20404A) | 微雪外部 DC 输入 7～36 V，[中文](https://www.waveshare.net/wiki/USB3.2-Gen1-HUB-4U)和[英文](https://www.waveshare.com/wiki/USB3.2-Gen1-HUB-4U)资料中的限流表述有差异，核对实物版本和三路持续输出。备选按 [Moxa 数据表](https://www.moxa.com/en/products/industrial-edge-connectivity/usb-to-serial-converters-usb-hubs/industrial-grade-usb-hubs/uport-400a-series/uport-404a)核算 |
| 1 套 | [分路保险丝及备件](https://s.taobao.com/search?q=32V%20%E7%9B%B4%E6%B5%81%20%E6%8F%92%E7%89%87%E4%BF%9D%E9%99%A9%E4%B8%9D) · [定制配套线束](https://s.taobao.com/search?q=%E7%9B%B4%E6%B5%81%E7%BA%BF%E6%9D%9F%20%E5%AE%9A%E5%88%B6%20%E5%B8%A6%E7%AB%AF%E5%AD%90) | 核对两路保险规格、绝缘与固定件、插头针脚、USB 3.x 上行线及是否需要导轨 |

以上为店铺或搜索入口，未核实单品价格与库存。由现场操作员核实参数并完成分路和联合带载测试，记录两路最低电压、温升、Orin 重启与相机断流情况。

## 大白 DC1 的 USB 带宽

此前 Orin 厂家日志记录了一台 DaBai DC1 的彩色和深度帧，路径前缀为 `1-4.4.2`。结合此前主机上 Bus 001 为 USB 2.0 的记录，先按 **USB 2.0** 预算。两次记录并非同时采集，实际协商速率仍需逐台确认。没有找到能确认这批 DC1 最高速率及峰值电流的原厂规格书，不能套用 DCW 2 或其他大白型号的参数。

奥比中光的 [USB 设备表](https://github.com/orbbec/ros2_astra_camera/blob/master/astra_camera/scripts/56-orbbec-usb.rules)将 `2bc5:0657` 标为 DC1，`2bc5:0557` 标为其彩色设备。一台相机可能出现多个 USB 条目，需结合物理插口和序列号确认左右归属。

普通 USB 3.x Hub 内部有 USB 2.0 和 SuperSpeed 两条路径。若两只腕摄都显示 `480M`，且位于同一个 USB 2.0 Hub 的同一条上行之下，它们共享 **480 Mbit/s 标称速率**，可用数据带宽还要扣除开销。换成 10 Gbit/s Hub 也不能把这些流量转到高速路径。真正以 `5000M` 或更高速度连接的顶摄则可走 SuperSpeed 路径。[USB-IF 速率说明](https://www.usb.org/faq) · [USB 3.x Hub 的两条路径](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/usb-faq--introductory-level#why-do-i-see-two-hubs-in-device-manager-when-i-have-connected-only-one-usb-30-hub)

厂家单机脚本配置为深度 640 × 400、30 fps、Y12，彩色 640 × 480、30 fps、MJPG。按像素数 × 帧率 × 每像素位数估算未压缩深度数据，以下仅供选型，未测量 USB 总线流量。

| 同时开启深度的相机数 | 假设 12 位紧密打包 | 假设每像素占 16 位 |
| --- | ---: | ---: |
| 1 | 92.16 Mbit/s | 122.88 Mbit/s |
| 2 | 184.32 Mbit/s | 245.76 Mbit/s |
| 3 | 276.48 Mbit/s | 368.64 Mbit/s |

还要加上每路大小随画面变化的 MJPG、协议开销和设备带宽预留。Y12 格式名无法证明线上打包方式。**双腕先按现有参数试，三台共用一条 480M 上行不能预先承诺 30 fps。** 若不稳，先分开上游路径，再按设备支持的档位调低帧率、分辨率或关闭不用的流。

## 买 Hub 时核对

- **数据口**　上行线、转接头和相机所用下行口均支持 USB 3.x 数据，兼容 USB 2.0。核对相机现有插头。纯充电口不计入，普通数据 Hub 不提供相机曝光同步。
- **电源**　选有独立电源、明确标注多口同时传数据时单口和总持续输出的型号。单口满足对应设备峰值，总输出按所有下游设备峰值之和再留约 25% 余量，这是工程建议。共用 Hub 时要算入三只 CAN。用铭牌或厂商数据核算，不用给笔记本充电的 PD 瓦数代替。车载供电要另核对输入电压范围与接口。
- **线缆和安装**　优先使用原装数据线，减少转接和延长线。固定 Hub，腕部保留弯曲余量并做应力释放。USB 3.x 顶摄的全链路线缆都要支持对应速率。

## 接入待办与验收

- [x] Orin 已配置团队仓库和离线环境。两台 DC1 已同时通过短时采集。
- [ ] 在另一台 Mac 完成独立公钥登记，验证 [Agent 非交互登录](../README.md#orin-key)。若 `.local` 解析失败，先核对局域网与主机地址。
- [ ] 现场操作员确认实际可用接口、相机铭牌、每口供电和接线。连接设备前确认厂家已有服务不会自动接管或使能。**真机接线、采集和 CAN 操作由现场操作员执行。**
- [ ] 现场操作员在 Orin 上用下方命令记录 USB 树。逐台核对左、右及顶摄条目、协商速率和共同上游 Hub，不能仅凭总线编号、接口颜色或 Hub 宣传速率判断。

```sh
lsusb -d 2bc5:
lsusb -t
```

- [ ] 为每路设置独立名称并记录序列号和端口。现有 `start_dc1.sh` 绑定一台相机，不能原样重复启动。对照已安装版本核对 `camera_name`、`usb_port`、`device_num` 及 `serial_number`，逐台验证彩色和深度来自同一物理相机。[大白启动参数](https://github.com/orbbec/OrbbecSDK_ROS2/blob/main/orbbec_camera/launch/dabai.launch.py) · [官方多机示例](https://github.com/orbbec/OrbbecSDK_ROS2/blob/main/orbbec_camera/launch/multi_camera.launch.py)
- [ ] 按单台、双腕、加顶摄的顺序，在目标画质下分别连续采集，建议每档至少 10 分钟。记录每路实际彩色与深度帧率、丢帧、时间戳偏差、USB 复位或带宽报错，以及重叠视野内的深度质量。重连后核对左右归属。三路同时稳定后再定最终接线及标定方案。
- [x] 已实现 Orin 端 SocketCAN 和 Mac 远程后端。读数经 SSH 验证，离线覆盖断线、禁止重放、左右路由和设备页。相机数据通过 SSH 采集，App 主面板已用实时双腕数据验证，左右可分别切换彩色与深度。
- [ ] 排查滴声、复核供电和右腕间歇性未识别问题，确认底盘型号。后续由操作员验证重启恢复、长时间预览、真实断网恢复和受控动作。
