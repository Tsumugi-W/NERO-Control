"""Offline fixed-board geometry. Translations are in metres."""

import numpy as np


def transform(R, t):
    T = np.eye(4)
    T[:3, :3], T[:3, 3] = R, t
    return T


def check(raw, name):
    T = np.asarray(raw, dtype=float)
    if T.shape != (4, 4) or not np.isfinite(T).all():
        raise ValueError(f"{name} 需要有限的 4×4 矩阵")
    R = T[:3, :3]
    if (not np.allclose(T[3], [0, 0, 0, 1], atol=1e-8, rtol=0)
            or np.linalg.norm(R.T @ R - np.eye(3)) > 1e-4
            or abs(np.linalg.det(R) - 1) > 1e-4):
        raise ValueError(f"{name} 非有效刚体变换，请核对旋转、坐标系与最后一行")
    # 把存储时舍入的微小偏差投影回 SO(3)，避免小角度误差被放大。
    return transform(rotation(R), T[:3, 3])


def rotation(M):
    u, _, vt = np.linalg.svd(M)
    return u @ np.diag([1., 1., np.linalg.det(u @ vt)]) @ vt


def mean_pose(poses):
    avg = np.mean(poses, axis=0)
    return transform(rotation(avg[:3, :3]), avg[:3, 3])


def fit(G, C):
    # G_i X C_i = Y。将旋转块按列展开后，每一帧 M_i vec(R_X) 均等于 vec(R_Y)。
    # 减去均值消掉未知板姿态，取最小奇异向量，消除符号歧义后投影至 SO(3)。
    M = np.stack([np.kron(c[:3, :3].T, g[:3, :3]) for g, c in zip(G, C)])
    D = (M - M.mean(axis=0)).reshape(-1, 9)
    _, s, vt = np.linalg.svd(D, full_matrices=False)
    s /= np.sqrt(len(G))
    if s[-2] < 0.02 or s[-1] > 0.8 * s[-2]:
        raise ValueError("旋转激励不足或姿态不一致，请增加绕不同轴的转动并核对矩阵方向")
    raw = vt[-1].reshape(3, 3, order="F")
    R = rotation(raw if np.linalg.det(raw) > 0 else -raw)
    # R_G t_X - t_Y = -t_G - R_G R_X t_C，联合求两个平移。
    A = np.vstack([np.hstack((g[:3, :3], -np.eye(3))) for g in G])
    b = np.concatenate([-g[:3, 3] - g[:3, :3] @ R @ c[:3, 3] for g, c in zip(G, C)])
    t, _, rank, sv = np.linalg.lstsq(A, b, rcond=None)
    if rank < 6 or sv[0] / sv[-1] > 100:
        raise ValueError("平移求解退化，检查是否仅平移或仅绕单轴旋转")
    X = transform(R, t[:3])
    Y = mean_pose([g @ X @ c for g, c in zip(G, C)])
    return X, Y


def metrics(poses, ref):
    # 误差相对训练集确定的板位姿，留出集不参与拟合，也不重新居中。
    distance, angle = [], []
    for T in poses:
        distance.append(1000 * np.linalg.norm(T[:3, 3] - ref[:3, 3]))
        R = ref[:3, :3].T @ T[:3, :3]
        angle.append(np.degrees(np.arctan2(np.linalg.norm(R - R.T) / np.sqrt(2), np.trace(R) - 1)))
    result = {"n": len(poses)}
    for key, values in (("position_mm", distance), ("rotation_deg", angle)):
        result[key] = {"rmse": float(np.sqrt(np.mean(np.square(values)))),
                       "p95": float(np.percentile(values, 95)), "max": float(max(values))}
    return result
