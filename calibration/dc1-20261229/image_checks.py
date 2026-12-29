"""Optional OpenCV checks of raw PNG/IR data and the measured RGB corners."""
import cv2 as cv
import numpy as np


def decode(data):
    image = cv.imdecode(np.frombuffer(data, np.uint8), cv.IMREAD_UNCHANGED)
    if image is None or image.shape != (400, 640) or image.dtype != np.uint16:
        raise ValueError("Expected native 640 x 400, 16-bit depth PNG")
    return image


def increment(delta):
    pose = np.eye(4)
    pose[:3, :3] = cv.Rodrigues(delta[:3])[0]
    pose[:3, 3] = delta[3:]
    return pose


def refine(frames, x, y, camera, points):
    """Refine flange-from-camera and base-from-board on the training set only."""
    k, distortion = np.array(camera["K"]), np.array(camera["D"])
    g = np.array([frame["T_world_link7"] for frame in frames])
    measured = np.array([frame["corners"] for frame in frames])

    def residual(wrist, board):
        transforms = np.linalg.inv(g @ wrist) @ board
        xyz = np.array(points) @ transforms[:, :3, :3].transpose(0, 2, 1) + transforms[:, None, :3, 3]
        if xyz[:, :, 2].min() <= 0:
            raise ValueError("Board behind camera")
        pixels = cv.projectPoints(xyz.reshape(-1, 3), np.zeros(3), np.zeros(3), k, distortion)[0]
        return (pixels.reshape(measured.shape) - measured).ravel()

    def loss(r):
        return np.sum(np.sqrt(1 + (r / .5)**2) - 1)

    damping = 1e-4
    for _ in range(24):
        r = residual(x, y)
        jac = np.column_stack([
            (residual(x @ increment(h[:6]), y @ increment(h[6:])) - r) / 1e-6
            for h in np.eye(12) * 1e-6
        ])
        w = 1 / np.sqrt(1 + (r / .5)**2)
        a = jac.T @ (w[:, None] * jac)
        step = -np.linalg.solve(a + damping * np.diag(np.diag(a)), jac.T @ (w * r))
        if np.linalg.norm(step) < 2e-9:
            break
        xn, yn = x @ increment(step[:6]), y @ increment(step[6:])
        if loss(residual(xn, yn)) < loss(r):
            x, y = xn, yn
            damping = max(damping / 4, 1e-10)
        else:
            damping *= 10
    return x, y


def check_ir(side, archive, index, reference, saved):
    """Estimate IR corner residuals on a stationary target using depth intrinsics as a proxy."""
    frames = []
    for row in index:
        if row["side"] != side or row["kind"] != "ir":
            continue
        if row["sn"] != reference["serial"]:
            raise ValueError("IR frame from a different camera")
        data = archive.read("after_ir/" + row["file"])
        frames.append(np.frombuffer(data, "<u2").reshape(400, 640) * row["scale"])
    if len(frames) != 12:
        raise ValueError("Expected 12 IR observations per camera")
    intensity = np.log1p(np.median(frames, axis=0).astype(np.float32))
    d = np.linalg.inv(reference["depth_to_rgb_m"]) @ np.array(reference["C_rgb_board_m"])
    xyz = np.array(reference["points_m"]) @ d[:3, :3].T + d[:3, 3]
    projected = xyz @ np.array(reference["K"]).T
    xy = projected[:, :2] / projected[:, 2:]
    # Use predicted corners only for framing. Detect measured corners from IR intensities.
    indices = [0, 10, 77, 87]
    target = np.indices((8, 11))[::-1].reshape(2, -1).T * 36 + 72
    h = cv.getPerspectiveTransform(xy[indices].astype("float32"), target[indices].astype("float32"))
    image = cv.warpPerspective(intensity, h, (504, 396), flags=cv.INTER_CUBIC)
    image = cv.GaussianBlur(image, (0, 0), saved["primary"]["sigma"])
    lo, hi = np.percentile(image[49:-49, 49:-49], [.25, 99.75])
    gray = np.clip((image - lo) * 255 / (hi - lo), 0, 255).astype(np.uint8)
    ok, raw = cv.findChessboardCornersSB(gray, (11, 8), cv.CALIB_CB_NORMALIZE_IMAGE | cv.CALIB_CB_ACCURACY)
    if not ok:
        raise ValueError(f"Missing IR corners: {side}")
    observed = cv.perspectiveTransform(raw, np.linalg.inv(h))[:, 0]
    if np.linalg.norm(observed[-1] - xy[0]) < np.linalg.norm(observed[0] - xy[0]):
        observed = observed[::-1]
    rms = np.sqrt(np.mean(np.sum((observed - xy)**2, axis=1)))
    np.testing.assert_allclose(rms, saved["primary"]["rms_px"], atol=.05)
    print(f"{side} IR proxy: {rms:.3f} px RMS")
