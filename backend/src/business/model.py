from math import isfinite

from .dispatch import prepare
from .proximity import discover


def calculate(rows, options):
    radius = options.get("radius_m", 85)
    if set(options) - {"radius_m"}:
        raise ValueError("只支持 radius_m 参数")
    if isinstance(radius, bool) or not isinstance(radius, (float, int)) or not isfinite(radius) or not 40 <= radius <= 200:
        raise ValueError("radius_m 须为 40 至 200 的有限数字")
    if not 12 <= len(rows) <= 1500:
        raise ValueError("联巡分析需要 12 至 1,500 条街区测点")
    if not any(r["cohort"] == "candidate" for r in rows):
        raise ValueError("请提供候查点")
    cases = sorted(rows, key=lambda r: r["case_id"])
    for row in cases:
        start, end = row["access_from_minute"], row["access_until_minute"]
        if not (start == int(start) and end == int(end) and 0 <= start < end <= 1440):
            raise ValueError(f"{row['case_id']} 的访问窗须为同一天内的分钟整数")
        if max(abs(row["x_m"]), abs(row["y_m"])) > 10_000:
            raise ValueError(f"{row['case_id']} 的平面坐标超出单街区量程")
    labels = discover(cases, radius)
    items, packets = prepare(cases, labels)
    return {
        "metrics": {
            "clusters": len(set(labels.tolist()) - {-1}),
            "candidate_count": len(items), "packet_count": len(packets),
            "single_count": sum(item["packet"] is None for item in items),
            "planned_routes": packets,
            "saved_walk_meters": round(sum(p["saved_meters"] for p in packets), 1),
        },
        "items": items,
    }
