from collections import defaultdict

from .walking import route

MIN_SHARED_MINUTES = 15


def _share_window(rows):
    return min(r["access_until_minute"] for r in rows) - max(
        r["access_from_minute"] for r in rows
    ) >= MIN_SHARED_MINUTES


def _groups(members):
    packets = []
    for row in sorted(members, key=lambda r: (r["access_until_minute"], r["case_id"])):
        for packet in packets:
            proposed = packet + [row]
            if _share_window(proposed) and route(proposed):
                packet.append(row)
                break
        else:
            packets.append([row])
    return packets


def prepare(cases, labels):
    groups = defaultdict(list)
    singles, packets, items = [], [], []
    for row, label in zip(cases, labels):
        if row["cohort"] != "candidate":
            continue
        if label < 0:
            singles.append((row, "无相邻密度簇"))
        else:
            groups[int(label)].append(row)
    for label, members in sorted(groups.items()):
        for offset, packet in enumerate(_groups(members), 1):
            if len(packet) == 1:
                singles.append((packet[0], "簇内缺少时段和到场时间兼容的候查点"))
                continue
            packet_id = f"YR-{label + 1:02d}-{offset:02d}"
            plan = route(packet)
            packets.append({
                "packet": packet_id, "visit_order": [r["case_id"] for r, _ in plan["stops"]],
                "depart_minute": plan["departed"], "return_minute": plan["returned"],
                "walk_meters": plan["meters"], "travel_minutes": plan["travel_minutes"],
                "inspection_minutes": plan["inspection_minutes"],
                "saved_meters": plan["saved_meters"],
            })
            for i, (row, arrival) in enumerate(plan["stops"], 1):
                items.append({
                    "case_id": row["case_id"], "district": row["district"], "asset_kind": row["asset_kind"],
                    "x_m": row["x_m"], "y_m": row["y_m"],
                    "action": "签发联巡", "packet": packet_id, "visit_order": i,
                    "arrival_minute": int(arrival), "reason": "时空密度与进场窗口均匹配",
                    "depart_minute": plan["departed"], "return_minute": plan["returned"],
                    "walk_meters": plan["meters"],
                })
    for row, reason in singles:
        solo = route([row])
        items.append({
            "case_id": row["case_id"], "district": row["district"], "asset_kind": row["asset_kind"],
            "x_m": row["x_m"], "y_m": row["y_m"],
            "action": "安排单点巡检" if solo else "补确认可访问时段",
            "packet": None, "visit_order": None, "arrival_minute": int(solo["stops"][0][1]) if solo else None,
            "depart_minute": solo["departed"] if solo else None,
            "return_minute": solo["returned"] if solo else None,
            "walk_meters": solo["meters"] if solo else None,
            "reason": reason if solo else "按步速和查验耗时来不及在窗口内完成",
        })
    return sorted(items, key=lambda r: r["case_id"]), packets
