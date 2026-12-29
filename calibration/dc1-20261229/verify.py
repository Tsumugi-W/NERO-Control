"""Offline replay of the published DC1 session, using only Python and NumPy."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

import handeye

ROOT = Path(__file__).resolve().parent
SIDES = ("left", "right")


def read(name):
    return json.loads((ROOT / name).read_bytes())


def check_digest(data, expected, name):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch: {name}")


def verify_files():
    for line in (ROOT / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        check_digest((ROOT / name).read_bytes(), digest, name)
    for name, digest in read("validation/frozen.json")["hashes"].items():
        check_digest((ROOT / name).read_bytes(), digest, name)


def pose(frame, side, archive, folder):
    name = folder + "/" + frame["file"]
    check_digest(archive.read(name), frame["sha256"], name)
    if frame["side"] != side or frame["serial"] != "DC1-" + side.upper() or frame["issue"]:
        raise ValueError(f"Wrong or invalid frame: {name}")
    if np.shape(frame["corners"]) != (88, 2):
        raise ValueError(f"Missing corner: {name}")
    return (handeye.check(frame["T_world_link7"], name),
            handeye.check(frame["T_camera_board"], name))


def check_rgb(archive, images):
    est = read("guided/estimates.json")
    nominal = read("validation/frozen.json")["nominal"]
    wrist, board = {}, {}
    for side in SIDES:
        result = est["cameras"][side]
        wrist[side] = np.array(result["T_link7_camera"])
        board[side] = np.array(result["T_base_board"])
        frames = read(f"guided/{side}.json")["frames"]
        groups = {"train": [], "holdout": []}
        for frame in frames:
            groups[frame["split"]].append(pose(frame, side, archive, "guided"))
        if len(groups["train"]) != 24 or len(groups["holdout"]) != 6:
            raise ValueError("Unexpected hand-eye split")
        x, y = handeye.fit(*zip(*groups["train"]))
        start = read(f"guided/{side}_fit.json")
        np.testing.assert_allclose(x, start["T_link7_camera"], atol=1e-7)
        np.testing.assert_allclose(y, start["T_world_board"], atol=1e-7)
        if images:
            from image_checks import refine
            train = [f for f in frames if f["split"] == "train"]
            camera = read("intrinsics.json")["cameras"][side]["rgb"]
            x, y = refine(train, x, y, camera, read("board_spec.json")["object_points_m"])
            np.testing.assert_allclose(x, wrist[side], atol=2e-5)
            np.testing.assert_allclose(y, board[side], atol=2e-5)
        held = [g @ wrist[side] @ c for g, c in groups["holdout"]]
        errors = handeye.metrics(held, board[side])
        for key in ("position_mm", "rotation_deg"):
            np.testing.assert_allclose(errors[key]["rmse"], result["holdout"][key]["rmse"], atol=1e-6)
        print(f'{side} hand-eye RMS: {errors["position_mm"]["rmse"]:.3f} mm')
    bases = {"pixel": board["left"] @ np.linalg.inv(board["right"]),
             "pixel_nominal": np.linalg.inv(nominal["left"]) @ nominal["right"]}
    np.testing.assert_allclose(bases["pixel"], est["T_left_base_right_base"], atol=1e-8)
    validation = read("validation/validation.json")
    for key, transform in bases.items():
        centers = []
        for i in range(6):
            rows = json.loads(archive.read(f"validation/pos{i:02d}/pairs.json"))["pairs"]
            if len(rows) != 14:
                raise ValueError("Wrong number of validation pairs")
            views = {}
            for side in SIDES:
                pairs = [pose(r["frames"][side], side, archive, "validation") for r in rows]
                views[side] = handeye.mean_pose([g @ wrist[side] @ c for g, c in pairs])
            diff = views["left"] - transform @ views["right"]
            center = 1000 * np.linalg.norm(diff[:3, 3])
            np.testing.assert_allclose(center, validation["poses"][i]["scores"][key]["center_mm"], atol=1e-6)
            if i != 0:  # position zero is the reference, never a test position
                centers.append(center)
        rms = np.sqrt(np.mean(np.square(centers)))
        np.testing.assert_allclose(rms, validation["summary"][key]["center_mm"], atol=1e-6)
        print(f"Five fixed-arm validation positions ({key}): {rms:.3f} mm RMS")


def design(x, y):
    return np.column_stack((np.ones(len(x)), (x - 320.) / 100, (y - 200.) / 100))


def fit_depth(rows, inverse):
    # Equal total weight per placement, iteratively downweight errors above 3 mm.
    matrices, targets, weights = [], [], []
    for x, y, z, ref in rows:
        scale = z ** 2 / 1e6 if inverse else np.ones_like(z)
        bias = (1 / ref - 1 / z) * 1e6 if inverse else ref - z
        matrices.append(design(x, y) * scale[:, None])
        targets.append(bias * scale)
        weights.append(np.full(len(z), 1 / len(z)))
    a, b, base = map(np.concatenate, (matrices, targets, weights))
    w = base
    for _ in range(8):
        coef = np.linalg.solve(a.T @ (w[:, None] * a), a.T @ (w * b))
        w = base * np.minimum(1, 3 / np.maximum(abs(a @ coef - b), 1e-8))
    return coef


def check_depth(archive, numeric, images):
    config, split, scores = [read("depth/" + name + ".json") for name in ("candidate", "split", "scores")]
    ids = split["train"] + split["test"] + split["repeat"]
    if len(ids) != len(set(ids)) or len(ids) != 14 or len(split["test"]) != 4:
        raise ValueError("Invalid or overlapping split")
    if config["applied_to_robot"] or any(scores[k] != v for k, v in split.items()):
        raise ValueError("Unexpected deployment metadata or score split")
    for side in SIDES:
        model = config["cameras"][side]
        if model["serial"] != "DC1-" + side.upper() or model["model"] not in ("reciprocal_uv", "uv"):
            raise ValueError(f"Wrong profile for {side}")
        inverse = model["model"] == "reciprocal_uv"
        planes = {}
        for view in ids:
            prefix = f"{side}_{view}_"
            x, y, z, ref, raw = (numeric[prefix + k] for k in ("x", "y", "z", "t", "a"))
            np.testing.assert_allclose(z, np.nanmedian(raw, axis=0))
            frames = json.loads(archive.read(f"poses/{view}/capture.json"))[side]
            if len(frames["rows"]) != 16 or not np.isfinite(z).all() or not (z > 0).all():
                raise ValueError(f"Invalid depth data: {prefix}")
            for i, row in enumerate(frames["rows"]):
                if row["serial"] != model["serial"] or row["side"] != side:
                    raise ValueError("Frame belongs to another camera")
                for ext in ("jpg", "png"):
                    name = f'poses/{view}/{row["key"]}.{ext}'
                    data = archive.read(name)
                    check_digest(data, row[ext], name)
                    if images and ext == "png":
                        from image_checks import decode
                        np.testing.assert_array_equal(decode(data)[y, x], raw[i])
            k = read("intrinsics.json")["cameras"][side]["depth"]["K"]
            rays = np.column_stack((x, y, np.ones(len(x)))) @ np.linalg.inv(k).T
            d = np.array(frames["D"])
            normal = d[:3, 2]
            np.testing.assert_allclose(1000 * (normal @ d[:3, 3]) / (rays @ normal), ref, atol=1e-6)
            planes[view] = (x, y, z, ref)
        beta = fit_depth([planes[v] for v in split["train"]], inverse)
        np.testing.assert_allclose(beta, model["coefficients"], atol=1e-7)
        results = []
        for view, (x, y, z, ref) in planes.items():
            shift = design(x, y) @ beta
            corrected = 1 / (1 / z + shift * 1e-6) if inverse else z + shift
            np.testing.assert_allclose(corrected, numeric[f"{side}_{view}_mm"], atol=1e-6)
            p50, p95 = np.percentile(abs(corrected - ref), [50, 95])
            if view in split["test"]:
                results.append([np.median(abs(z - ref)), p50, p95])
        before, after, tail = np.mean(results, axis=0)
        candidates = scores[side]["candidates"]
        target = candidates[model["model"]]["test_mean"]
        np.testing.assert_allclose([before, after, tail],
            [candidates["raw"]["test_mean"]["abs50"], target["abs50"], target["abs95"]], atol=1e-6)
        print(f"{side} depth: {before:.3f} -> {after:.3f} mm, P95 {tail:.3f} mm")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", action="store_true", help="also run OpenCV checks")
    args = parser.parse_args()
    verify_files()
    with ZipFile(ROOT / "data/rgb.zip") as archive:
        check_rgb(archive, args.images)
    with ZipFile(ROOT / "data/rgbd.zip") as archive, np.load(ROOT / "depth/regions.npz", allow_pickle=False) as values:
        check_depth(archive, values, args.images)
    with ZipFile(ROOT / "data/infrared.zip") as archive:
        index = json.loads(archive.read("after_ir/frames.json"))
        for item in index:
            check_digest(archive.read("after_ir/" + item["file"]), item["sha256"], item["file"])
        if args.images:
            from image_checks import check_ir
            for side in SIDES:
                check_ir(side, archive, index, read("depth/ir_reference.json")[side],
                         read("depth/ir_results.json")[side])
    print("Offline verification passed.")


if __name__ == "__main__":
    main()
