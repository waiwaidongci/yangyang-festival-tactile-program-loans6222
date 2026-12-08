"""Fit complete sets of tactile replicas to transport, installation and exhibit constraints."""
from collections import defaultdict

from . import feeds, operations, planning


REQUIRED = ("stations", "destination", "truck_cm", "load_kg", "install_seconds", "open_at")
OPTIONAL = ("limit",)
TYPE_FIELDS = ("id", "types", "length_cm", "width_cm", "kg", "install_seconds", "destinations", "condition", "crate")


def normalize(row):
    feeds.fields(row, TYPE_FIELDS)
    routes = row["destinations"]
    if not isinstance(routes, dict) or not 1 <= len(routes) <= 6:
        raise ValueError("Catalog destinations must map to nonempty transit durations")
    duration = {feeds.token(key, "destination").lower(): feeds.number(seconds, "transit", 60, 86400 * 7)
                for key, seconds in routes.items()}
    if len(routes) != len(duration):
        raise ValueError("Catalog repeats one destination after normalization")
    identifier = feeds.token(row["id"], "id")
    crate = feeds.token(row["crate"], "crate")
    if identifier == crate:
        raise ValueError("A replica must be stored in a separate shipping crate")
    return {"id": identifier, "types": feeds.tags(row["types"], "types", 6),
            "length_cm": feeds.number(row["length_cm"], "length_cm", 1, 200),
            "width_cm": feeds.number(row["width_cm"], "width_cm", 1, 200), "kg": feeds.number(row["kg"], "kg", 1, 200),
            "install_seconds": feeds.number(row["install_seconds"], "install_seconds", 30, 18000),
            "destinations": duration, "condition": feeds.number(row["condition"], "condition", 1, 5),
            "crate": crate}


def fact(subject, state):
    feeds.fields(state, ("lendable", "condition"))
    return {"lendable": feeds.boolean(state["lendable"], "lendable"),
            "condition": feeds.number(state["condition"], "condition", 1, 5)}


def query(data):
    stations = data["stations"]
    if not isinstance(stations, list) or not 1 <= len(stations) <= 4:
        raise ValueError("Plan 1–4 required stations")
    analyzed = {}
    for item in stations:
        feeds.fields(item, ("station", "touch_type", "surface_cm"))
        key = feeds.token(item["station"], "station")
        if key in analyzed:
            raise ValueError("Station identifiers must be distinct")
        analyzed[key] = {"touch_type": feeds.token(item["touch_type"], "touch_type").lower(),
                         "surface_cm": feeds.number(item["surface_cm"], "surface_cm", 1, 200)}
    return {"stations": analyzed, "destination": feeds.token(data["destination"], "destination").lower(),
            "truck_cm": feeds.number(data["truck_cm"], "truck_cm", 40, 250),
            "load_kg": feeds.number(data["load_kg"], "load_kg", 1, 800),
            "install_seconds": feeds.number(data["install_seconds"], "install_seconds", 30, 24000),
            "open_at": feeds.timestamp(data["open_at"], "open_at"),
            "limit": feeds.number(data.get("limit", 4), "limit", 1, 8)}


def ready(row, state, request, start, end, booked):
    if state is not None and (not state.state["lendable"] or state.state["condition"] < 2):
        return "repair_hold"
    if row["condition"] < 2 and state is None:
        return "condition_below_loan_threshold"
    duration = row["destinations"].get(request["destination"])
    if not duration:
        return "carrier_does_not_serve_destination"
    if min(row["length_cm"], row["width_cm"]) > request["truck_cm"]:
        return "truck_loading_width"
    if start + duration >= request["open_at"] or request["open_at"] >= end:
        return "transit_past_opening"
    claims = [planning.claim(key, start, end) for key in (row["id"], row["crate"])]
    if planning.conflicts(claims, booked):
        return "replica_or_crate_committed"
    return None


def placements(rows, request):
    station_rows = defaultdict(list)
    for row in rows:
        for name, station in request["stations"].items():
            if station["touch_type"] in row["types"] and max(row["length_cm"], row["width_cm"]) <= station["surface_cm"]:
                station_rows[name].append(row)
    ordered = sorted(request["stations"], key=lambda name: (len(station_rows[name]), name))
    return ordered, station_rows


def arrange(rows, request, start):
    ordered, candidates = placements(rows, request)
    if any(not candidates[name] for name in ordered):
        return []
    quality_bound = [max(row["condition"] for row in candidates[name]) for name in ordered]
    weight_bound = [min(row["kg"] for row in candidates[name]) for name in ordered]
    best = []
    def search(allocated, secured, kg, seconds, arrival):
        if len(allocated) == len(ordered):
            total_condition = sum(row["condition"] for row in allocated.values())
            identity = "+".join(allocated[name]["id"] for name in sorted(allocated))
            key = -total_condition, kg, arrival + seconds, identity
            best.append((key, allocated.copy(), seconds, arrival, kg))
            best.sort(key=lambda item: item[0])
            del best[request["limit"]:]
            return
        offset = len(allocated)
        if len(best) == request["limit"]:
            upper = sum(row["condition"] for row in allocated.values()) + sum(quality_bound[offset:])
            lower = kg + sum(weight_bound[offset:])
            if (-upper, lower, arrival + seconds) > best[-1][0][:3]:
                return
        station = ordered[offset]
        for row in candidates[station]:
            resources = {row["id"], row["crate"]}
            total_kg = kg + row["kg"]
            total_install = seconds + row["install_seconds"]
            arrived = max(arrival, start + row["destinations"][request["destination"]])
            if secured.intersection(resources) or total_kg > request["load_kg"]:
                continue
            if total_install > request["install_seconds"] or arrived + total_install > request["open_at"]:
                continue
            allocated[station] = row
            search(allocated, secured | resources, total_kg, total_install, arrived)
            del allocated[station]
    search({}, set(), 0, 0, start)
    return best


def propose(rows, request, states, start, end, booked):
    candidates, omitted = [], {}
    for row in rows:
        actual = states.get(row["id"])
        reason = ready(row, actual, request, start, end, booked)
        if reason:
            omitted[row["id"]] = reason
        else:
            candidates.append(row | {"condition": actual.state["condition"]} if actual else row)
    options = []
    for key, assignment, install, arrival, weight in arrange(candidates, request, start):
        condition, _, _, identity = key
        pieces = {station: row["id"] for station, row in sorted(assignment.items())}
        claims = [planning.claim(asset, start, end) for row in assignment.values() for asset in (row["id"], row["crate"])]
        evidence = {"station_assignment": pieces, "kilograms": weight, "arrival_at": arrival,
                    "ready_at": arrival + install, "slack_seconds": request["open_at"] - arrival - install}
        options.append(planning.option(identity, -condition, claims, evidence, operations.referenced(states, pieces.values())))
    if not options:
        omitted["load-plan"] = "station_coverage_or_combined_loading_limit"
    return options, omitted


ACTIONS = {}


def route_capacity(db, data):
    feeds.fields(data, ("destination", "truck_cm"))
    destination = feeds.token(data["destination"], "destination").lower()
    width = feeds.number(data["truck_cm"], "truck_cm", 40, 250)
    active = feeds.active(db)
    types = defaultdict(int)
    for row in feeds.rows(db, active["feed"]):
        if destination in row["destinations"] and min(row["length_cm"], row["width_cm"]) <= width:
            for touch_type in row["types"]:
                types[touch_type] += 1
    return active | {"destination": destination, "replicas_by_touch_type": dict(types)}


ACTIONS["inspect-replica-carrier-fit"] = route_capacity
