# NERO 双腕标定 · 2026-12-29

[图文报告](report.md) · [采集流程与参考系](process.md) · [网页过程录像，约 5 分钟](video/NERO-calibration-full.mp4?raw=true) · [纯网页实录，约 3 分 25 秒](video/NERO-calibration-live.mp4?raw=true)

左右腕各装一台 DaBai DC1，使用 11 × 8 内角点、格距 20 mm 的棋盘。**这是一份离线实验记录。** NERO Control 2.0.4 不会自动加载这里的参数。以下结果只覆盖已测的姿态和桌面区域，夹爪落点精度尚未验证。

| 验证项目 | 结果 | 依据 |
|---|---|---|
| 双腕手眼 | 左 2.56 mm，右 1.15 mm | [每腕 24 组拟合、6 组留出的固定板中心 RMS](guided/results.md) |
| 两腕看同一棋盘 | 69.06 → 1.28 mm | [固定双臂后移动棋盘，5 个独立位置的中心差 RMS](validation/results.md) |
| 左腕深度 | 25.05 → 1.55 mm | [4 个留出位置的绝对 Z 误差中位数均值](report.md) |
| 右腕深度 | 4.51 → 0.97 mm | 同上，参考为彩色棋盘估计平面 |
| 红外投影复核 | 左 1.80 px，右 4.72 px | [固定位置，使用深度内参近似红外内参](depth/ir_results.json) |

| 垫高并侧移棋盘，左腕 | 同一板位，右腕 |
|---|---|
| ![左腕 V04](images/raised_left.jpg) | ![右腕 V04](images/raised_right.jpg) |

两份视频均只记录深度验证网页。5 分钟版的前 1 分 35 秒由采集帧、重建提示和网页状态回放组成，其余为实时录屏。纯实录从第 4 步开始。参见[章节时间](video/recording.json)。

## 数据入口

| 资料 | 内容 |
|---|---|
| [棋盘](board_spec.json) · [相机出厂参数](intrinsics.json) · [设备校验](devices.json) | 左右侧使用代号。需要比对设备时，对原序列号的 UTF-8 字节计算 SHA-256，不带换行 |
| [手眼及相对基座候选解](guided/estimates.json) · [实际关节反馈](guided/observations.csv) · [稳定性检查](guided/audit.json) | 平移单位为米，反馈角为度。CSV 是历史观测，不能作为运动程序 |
| [彩色样本](data/rgb.zip?raw=true) · [验证细表](validation/validation.json) | 60 张手眼样本，另有 84 对验证和参照样本 |
| [彩色与深度样本](data/rgbd.zip?raw=true) · [数据分组](depth/split.json) · [局部校正](depth/candidate.json) · [误差指标](depth/scores.json) | 14 组 × 2 腕 × 16 对，含 JPEG、原生 16 位深度 PNG 和角点记录 |
| [红外与彩色样本](data/infrared.zip?raw=true) · [红外投影参考](depth/ir_reference.json) | 最终静止位置每腕各 12 帧红外和 12 帧彩色 |
| [左腕撕膜对比](post_film/README.md) · [左彩色与右彩深联合定位](depth/mixed_rgbd.md) | 前期排障与交叉检查，和本轮正式验证分开统计 |

## 在 Mac 上复算

在完整仓库根目录执行。使用 Python 3.10 以上和 NumPy，压缩包无需解压。全程读取本地文件，不连接 Orin、相机或 CAN。

```sh
python3 -m venv .cache/dc1-venv
.cache/dc1-venv/bin/python -m pip install numpy
.cache/dc1-venv/bin/python calibration/dc1-20261229/verify.py
```

如需重做手眼像素优化、核对 448 张深度 PNG 中的取样值、重新检测两腕红外角点，再执行以下命令。现场复算环境为 Python 3.13、NumPy 2.3.5、OpenCV 4.14.0。

```sh
.cache/dc1-venv/bin/python -m pip install opencv-python-headless
.cache/dc1-venv/bin/python calibration/dc1-20261229/verify.py --images
```

输出以 `Offline verification passed.` 结束表示复核通过。脚本先比对 [SHA256SUMS](SHA256SUMS)，再计算手眼初值、留出误差、双臂一致性及两侧深度模型系数。运行期间不改归档。若重新安装相机、变动关节零位或更改分辨率，请重新验证对应参数。

**待验证**　双臂换姿态后的定位一致性、独立测量的机身基准、关节零位与连杆几何、左右夹爪 TCP、跨距离深度表现和实物抓取。
