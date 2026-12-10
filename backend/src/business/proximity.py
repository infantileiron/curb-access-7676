import numpy as np
from sklearn.cluster import OPTICS

TIME_SCALE_MINUTES = 50
MIN_SAMPLES = 4


def discover(rows, radius_m):
    coordinates = np.array([(r["x_m"], r["y_m"]) for r in rows], dtype=float)
    centers = np.array([
        (r["access_from_minute"] + r["access_until_minute"]) / 2 for r in rows
    ])
    districts = np.array([r["district"] for r in rows])
    out = np.full(len(rows), -1, dtype=int)
    offset = 0
    for district in sorted(set(districts)):
        indices = np.flatnonzero(districts == district)
        if len(indices) < MIN_SAMPLES:
            continue
        points = coordinates[indices]
        windows = centers[indices]
        location = np.hypot(
            points[:, None, 0] - points[None, :, 0],
            points[:, None, 1] - points[None, :, 1],
        ) / radius_m
        time = abs(windows[:, None] - windows[None, :]) / TIME_SCALE_MINUTES
        distances = np.ascontiguousarray(np.maximum(location, time))
        labels = OPTICS(
            metric="precomputed", min_samples=MIN_SAMPLES, max_eps=1.0,
            cluster_method="dbscan", eps=1.0,
        ).fit_predict(distances)
        out[indices] = np.where(labels < 0, -1, labels + offset)
        offset += int(labels.max()) + 1
    return out
