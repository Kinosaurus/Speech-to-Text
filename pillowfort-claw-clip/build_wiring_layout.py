"""Build the Rhino concept for the four Pillowfort lighting circuits."""

import json
from itertools import product
from pathlib import Path

import numpy as np
import rhino3dm as r


HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "pillowfort-bracing-check" / "geometry.json"
DEST = HERE / "Pillowfort-four-bay-wiring.3dm"
X = np.array([1.0, 0.0, 0.0])
Y = np.array([0.0, 1.0, 0.0])
Z = np.array([0.0, 0.0, 1.0])
LIT = (2, 3, 7, 8)
COLORS = {2: (39, 160, 176), 3: (75, 162, 91), 7: (123, 105, 198), 8: (204, 144, 49)}
BASE_TOP = -8.0


def p(values):
    return r.Point3d(*map(float, values))


def v(values):
    return r.Vector3d(*map(float, values))


def unit(a):
    return a / np.linalg.norm(a)


def xyz(xy, height):
    return np.array([xy[0], xy[1], height])


def frame_for(direction):
    ref = X if abs(direction @ Z) > 0.99 else Z
    u = unit(np.cross(ref, direction))
    return u, np.cross(direction, u)


class Model:
    def __init__(self, data):
        self.file = r.File3dm()
        self.file.ApplicationName = "Pillowfort lighting and wiring layout"
        self.file.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
        self.file.Settings.ModelAbsoluteTolerance = 0.01
        self.layers = {}
        layers = [
            ("pvc", "01 Exact PVC centreline geometry", (171, 184, 198), 0.0, True),
            ("base", "02 Timber base and protected DC chase", (167, 125, 88), 0.0, True),
            ("projection", "03 Rear projection reference planes", (146, 172, 210), 0.70, False),
            ("channel", "04 Eight aluminium LED channels", (69, 85, 103), 0.0, True),
            ("strip", "05 Eight CCT strips facing the acrylic", (240, 173, 68), 0.0, True),
            ("plugs", "10 Eight keyed 3-pin plug pairs", (248, 233, 200), 0.0, True),
            ("split", "11 Four bay Y splitters", (243, 239, 219), 0.0, True),
            ("clips", "12 Base cable retention and strain relief", (231, 206, 167), 0.0, True),
            ("station", "13 Service station schematic support", (77, 92, 104), 0.0, True),
            ("covers", "14 Service enclosure covers - toggle", (86, 104, 120), 0.67, False),
            ("ac", "15 Type-G AC section at service station", (176, 83, 61), 0.0, True),
            ("adapter", "16 Four concept 24 V 60 W adapters", (52, 67, 83), 0.0, True),
            ("labels", "17 Circuit and bay labels", (50, 68, 82), 0.0, True),
            ("acrylic", "18 Lit acrylic panel references - toggle", (145, 199, 205), 0.70, False),
        ]
        for i, bay in enumerate(LIT, start=6):
            layers.insert(i - 1, (f"b{bay}", f"{i:02} Bay {bay} separate 24 V CCT circuit", COLORS[bay], 0.0, True))
        for key, name, rgb, transparency, visible in layers:
            layer = r.Layer()
            layer.Name, layer.Color, layer.Visible = name, (*rgb, 255), visible
            material = r.Material()
            material.Name, material.DiffuseColor, material.Transparency = name, (*rgb, 255), transparency
            layer.RenderMaterialIndex = self.file.Materials.Add(material)
            self.layers[key] = self.file.Layers.Add(layer)
        data_notes = {
            "Geometry": f"Source {data['source']}. The 48 pipe centerlines retain their original angles and lengths. XY is recentered on the crown; z=0 is mean foot elevation.",
            "Orientation": "Look inward from bay 1. Bays 2 and 3 are on the right and bays 7 and 8 are on the left. Bays 4–6 are rear projection references.",
            "Lighting concept": "One CCT strip on each of the two opposing edge rails for each lit bay. The two strips face the acrylic from opposite edges. Actual strip placement, lengths and channel clearance depend on the fitted panels.",
            "24 V concept": "Separate 24 V CCT supply and dimmer for each bay. Each bay home run ends at one sheltered accessible Y split with two separate keyed 3-pin plugs. Respect the real strip wiring, connector ratings and power budget.",
            "Base route": "Only 24 V wiring reaches the pod. Clip it to the timber. The two left runs follow the rear base to the protected right-flank chase. No wire across bay 1. The transfer to the station is shown enclosed.",
            "AC concept": "A single external ventilated station contains four enclosed adapter bricks, four CCT dimmers and one Type-G power strip. The adjacent venue outlet is assumed. Confirm the station's physical separation, ventilation, and clearance from the actual projector paths.",
            "Teardown": "Turn off and unplug the station from the venue outlet. Unclip the low-voltage loom as needed, disconnect labelled bay feeds and the keyed plugs at the rails, then remove panels or frame pieces.",
            "Views": "The service station is shown open for explanation. Toggle layer 14 for the concept cover and layer 03 for rear projection screens. Dimensions are illustrative except for the source pipe centerlines.",
        }
        for key, value in data_notes.items():
            self.file.Strings[key] = value

    def attr(self, name, layer, note=""):
        a = r.ObjectAttributes()
        a.Name, a.LayerIndex = name, self.layers[layer]
        if note:
            a.SetUserString("Design note", note)
        return a

    def place(self, solid, origin, u, normal_v, name, layer, note=""):
        plane = r.Plane(p(origin), v(u), v(normal_v))
        assert solid.Transform(r.Transform.PlaneToPlane(r.Plane.WorldXY(), plane))
        assert solid.IsValid and solid.IsSolid, name
        self.file.Objects.AddExtrusion(solid, self.attr(name, layer, note))

    def shape(self, polygon, length, origin, u, normal_v, name, layer, note=""):
        contour = r.PolylineCurve([p((a, b, 0)) for a, b in (*polygon, polygon[0])])
        solid = r.Extrusion.Create(contour, length, True)
        self.place(solid, origin, u, normal_v, name, layer, note)

    def bar(self, start, end, width, thickness, orientation, name, layer, note=""):
        difference = end - start
        along = unit(difference)
        width_dir = unit(orientation - along * (orientation @ along))
        w, h = width / 2, thickness / 2
        self.shape(((-w, -h), (w, -h), (w, h), (-w, h)), np.linalg.norm(difference), start,
                   width_dir, np.cross(along, width_dir), name, layer, note)

    def box(self, center, size, name, layer, note=""):
        width, depth, height = size
        self.bar(center - Z * height / 2, center + Z * height / 2, width, depth, X, name, layer, note)

    def tube(self, start, end, radius, name, layer, inside=None):
        delta = end - start
        length = float(np.linalg.norm(delta))
        if length < 0.1:
            return
        cylinder = r.Cylinder(r.Circle(radius), length)
        if inside is None:
            solid = r.Extrusion.CreateCylinderExtrusion(cylinder, True, True)
        else:
            solid = r.Extrusion.CreatePipeExtrusion(cylinder, inside, True, True)
            assert solid.ProfileCount == 2
        self.place(solid, start, *frame_for(unit(delta)), name, layer)

    def cable(self, waypoint, radius, name, layer):
        for i, (a, b) in enumerate(zip(waypoint, waypoint[1:]), 1):
            self.tube(a, b, radius, f"{name} / {i:02}", layer)

    def dot(self, label, location):
        self.file.Objects.AddTextDot(label, p(location), self.attr(label, "labels"))

    def view(self, name, camera, target, bounds, main=False):
        info = r.ViewInfo()
        info.Name = name
        vp = info.Viewport
        target = np.array(target, dtype=float)
        forward = unit(target - camera)
        right = unit(np.cross(forward, Z))
        up = np.cross(right, forward)
        offsets = (np.array(list(product(*zip(*bounds)))) - target) @ np.column_stack((right, up))
        mid = (offsets.min(axis=0) + offsets.max(axis=0)) / 2
        target += right * mid[0] + up * mid[1]
        distance = 2 * np.linalg.norm(np.subtract(bounds[1], bounds[0]))
        vp.SetCameraLocation(p(target - forward * distance))
        vp.SetCameraDirection(v(forward))
        vp.SetCameraUp(v(up))
        vp.SetScreenPort((0, 0, 1200, 850, 0, 1))
        aspect = 1200 / 850
        width, height = np.ptp(offsets, axis=0) / 2
        height = max(height, width / aspect) * 1.10
        width = height * aspect
        assert vp.SetFrustum(-width, width, -height, height, 0.1, 2 * distance)
        self.file.NamedViews.Add(info)
        if main:
            self.file.Views.Add(info)


def connector(model, center, direction, name):
    # Two visible housings mark the accessible pair. This is not a connector specification.
    for suffix, a, b in (("strip", -13, -1.5), ("loom", 1.5, 13)):
        model.bar(center + direction * a, center + direction * b, 16, 12, Z,
                  f"{name} / {suffix} housing", "plugs")


def lit_bay(model, bay, feet, eaves):
    i, j = bay - 1, bay % 8
    edge = unit(feet[j] - feet[i])
    inward = np.cross(Z, edge)
    split = xyz((feet[i] + feet[j]) / 2 + inward * 39, 9)
    layer = f"b{bay}"
    for side, post, sign in (("A", i, 1), ("B", j, -1)):
        into = sign * edge
        post_span = eaves[post] - feet[post]
        lo = feet[post] + post_span * 0.11 + into * 31
        hi = feet[post] + post_span * 0.89 + into * 31
        name = f"B{bay} rail {side}"
        model.bar(lo, hi, 18, 12, np.cross(post_span, into), f"{name} aluminium channel", "channel")
        model.bar(lo + into * 6, hi + into * 6, 11, 2, np.cross(post_span, into),
                  f"{name} CCT strip facing opposite edge", "strip")
        plug = xyz(feet[post] + into * 103 + inward * 43, 13)
        transition = xyz(feet[post] + into * 36 + inward * 14, 32)
        model.cable((lo + into * 5, transition, plug - into * 13), 2.2, f"{name} supported pigtail", layer)
        connector(model, plug, into, f"{name} keyed 3-pin plug")
        branch = plug + into * 13
        model.cable((branch, xyz(branch, 9), split + sign * edge * 14), 2.2,
                    f"{name} base branch to Y split", layer)
        model.dot(f"B{bay} {side} plug", plug + Z * 22)
    model.bar(split - edge * 17, split + edge * 17, 16, 19, Z, f"B{bay} accessible Y splitter", "split")
    model.dot(f"B{bay} · Y split", split + Z * 39)
    return split


def station(model, center, junction):
    wall = center - Y * 133
    model.box(center + Z * -17, (570, 365, 70), "Station stand on outboard support", "station")
    for z, label in ((80, "Lower AC shelf"), (251, "AC and DC partition reference"), (472, "Ventilated service top")):
        model.box(center + Z * z, (540, 310, 13), label, "station")
    model.box(wall + Z * 276, (540, 14, 390), "Ventilated station back", "covers")
    for sign in (-1, 1):
        model.box(center + X * sign * 270 + Z * 276, (15, 310, 390), "Vent side cover", "covers")
    model.box(center + Y * 155 + Z * 274, (540, 12, 393), "Accessible service cover - conceptual", "covers")
    model.box(center + Y * 45 + Z * 123, (470, 45, 28), "Enclosed Type-G power strip - four adapter inputs", "ac")
    outlet = center + X * 295 + Y * 140 + Z * 133
    model.box(outlet + X * 14, (43, 84, 84), "Adjacent venue Type-G outlet - location assumed", "ac")
    model.cable((center + X * 235 + Y * 44 + Z * 123, center + X * 270 + Y * 44 + Z * 123,
                 center + X * 270 + Y * 140 + Z * 123, outlet), 4, "Type-G plug lead at station only", "ac")
    model.dot("Adjacent outlet assumed", outlet + Z * 67)
    model.dot("AC · Type-G strip", center + Y * 132 + Z * 101)
    model.dot("4 enclosed 24 V adapters · 60 W each", center + Y * 124 + Z * 235)
    model.dot("4 CCT dimmers · separate bays", center + Y * 118 + Z * 382)
    model.dot("External ventilated service station", center + Z * 510)
    near_entry = center - Y * 183 + Z * 45
    transition = xyz(junction, -32)
    model.bar(transition, near_entry, 84, 53, Z, "Protected DC-only transition chase to service station", "base")
    model.box(center - Y * 190 + Z * 239, (466, 34, 396), "Dedicated rear DC chase cover", "covers")
    model.dot("Covered 24 V chase", transition * 0.58 + near_entry * 0.42 + Z * 33)
    ports = {}
    for i, bay in enumerate(LIT):
        layer = f"b{bay}"
        x_offset = -186 + 124 * i
        adapter = center + X * x_offset - Y * 35 + Z * 193
        dimmer = center + X * x_offset + Z * 341
        model.box(adapter, (95, 124, 38), f"B{bay} enclosed 24 V 60 W adapter", "adapter")
        model.box(dimmer, (87, 55, 30), f"B{bay} CCT dimmer", layer)
        model.cable((center + X * x_offset + Y * 45 + Z * 136, adapter + Y * 44 - Z * 9), 3,
                    f"B{bay} adaptor AC input inside service section", "ac")
        model.cable((adapter - Y * 60 + Z * 10, center + X * x_offset - Y * 95 + Z * 287,
                     dimmer - Y * 28), 3, f"B{bay} 24 V adapter output to dimmer", layer)
        lead_end = dimmer + Y * 25
        tail = center + X * x_offset + Y * 93 + Z * 433
        loom_entry = near_entry + X * (i - 1.5) * 10
        model.cable((lead_end, dimmer + Y * 51 + Z * 50, tail), 3,
                    f"B{bay} labelled dimmer output tail", layer)
        connector(model, tail, -Y, f"B{bay} service disconnect")
        model.dot(f"B{bay} service tail", tail + Z * 20)
        ports[bay] = (loom_entry, tail - Y * 13)
    return ports


def add_home_runs(model, feet, starts, ports, station_corner):
    routes = {2: (2,), 3: (2,), 7: (6, 5, 4, 3, 2), 8: (7, 6, 5, 4, 3, 2)}
    for bay, order in routes.items():
        assert 0 not in order and all(abs(a - b) == 1 for a, b in zip(order, order[1:]))
        inset = 24 + LIT.index(bay) * 13
        layer = f"b{bay}"
        base_points = [xyz(feet[i] - unit(xyz(feet[i], 0)) * inset, 4) for i in order]
        port, tail = ports[bay]
        chase_start = xyz(station_corner, -27) + X * (LIT.index(bay) - 1.5) * 10
        internal = np.array([tail[0], port[1] - 8, 42.0])
        model.cable((starts[bay], *base_points, chase_start, port, internal,
                     xyz(internal, tail[2]), tail), 3.2, f"B{bay} separate 24 V CCT home run", layer)
        for counter, (a, b) in enumerate(zip((starts[bay], *base_points), base_points), 1):
            for t in (0.24, 0.74):
                point = a * (1 - t) + b * t
                model.bar(point - Z * 6, point + Z * 7, 15, 9, unit(b - a),
                          f"B{bay} base harness clip {counter}.{t}", "clips")
        model.dot(f"B{bay} 24 V home run", starts[bay] + Z * 67)


def panel(model, corners, name, layer):
    # Triangle pair preserves the exact Rhino reference corners while showing the screen plane.
    mesh = r.Mesh()
    for corner in corners:
        mesh.Vertices.Add(*map(float, corner))
    mesh.Faces.AddFace(0, 1, 2)
    mesh.Faces.AddFace(0, 2, 3)
    model.file.Objects.AddMesh(mesh, model.attr(name, layer))


def build(data):
    model = Model(data)
    nodes = np.array(data["nodes_mm"])
    nodes -= np.array([nodes[-1, 0], nodes[-1, 1], np.mean(nodes[:8, 2])])
    feet, eaves = nodes[:8], nodes[8:16]
    for i, (a, b) in enumerate(data["edges"], 1):
        model.tube(nodes[a], nodes[b], 25, f"Source PVC member {i:02}", "pvc", inside=21.3)
    for bay in range(1, 9):
        i, j = bay - 1, bay % 8
        mid = (feet[i] + feet[j]) / 2
        if bay != 1:
            model.bar(xyz(feet[i], BASE_TOP - 28), xyz(feet[j], BASE_TOP - 28), 57, 137, Z,
                      f"Bay {bay} timber base reference", "base")
        if bay in LIT:
            panel(model, (feet[i], feet[j], eaves[j], eaves[i]), f"B{bay} lit acrylic reference", "acrylic")
        if bay in (4, 5, 6):
            panel(model, (feet[i], feet[j], eaves[j], eaves[i]), f"B{bay} projection screen reference", "projection")
        use = "entrance · no cable crossing" if bay == 1 else "lit acrylic" if bay in LIT else "rear projection"
        label_pt = xyz(mid + unit(xyz(mid, 0)) * (145 if bay == 1 else 27), 1370 if bay == 1 else 1450)
        model.dot(f"Bay {bay} · {use}", label_pt)
    starts = {bay: lit_bay(model, bay, feet, eaves) for bay in LIT}
    station_corner = xyz(feet[2], 0)
    center = station_corner + unit(station_corner) * 480
    ports = station(model, center, station_corner)
    add_home_runs(model, feet, starts, ports, station_corner)
    model.view("Overview - exterior from entry/right", [4800, 6200, 3600], [0, 160, 800],
               ([-1440, -1430, -90], [1510, 1950, 2440]), True)
    model.view("Plan - all four base home runs", [365, 430, 8500], [0, 170, 0],
               ([-1420, -1430, -80], [1490, 1960, 70]))
    model.view("Bay 2 - opposing rails, two plugs and Y", [3300, 4100, 1650], [980, 900, 620],
               ([490, 470, -85], [1460, 1320, 1585]))
    model.view("Service station - AC below, 24 V above", [1600, 3450, 1120], center + Z * 210,
               (center + [-315, -220, -80], center + [355, 220, 530]))
    return model.file


if __name__ == "__main__":
    cad = build(json.loads(SRC.read_text(encoding="utf-8")))
    assert cad.Write(str(DEST), 8)
    readback = r.File3dm.Read(str(DEST))
    assert readback and readback.Settings.ModelUnitSystem == r.UnitSystem.Millimeters
    assert len(readback.NamedViews) == 4
    assert all(item.Geometry.IsValid for item in readback.Objects)
    names = [item.Attributes.Name for item in readback.Objects]
    assert sum("CCT strip facing" in name for name in names) == 8
    assert sum("keyed 3-pin plug / strip" in name for name in names) == 8
    assert sum("accessible Y splitter" in name for name in names) == 4
    assert sum(name.endswith("CCT dimmer") for name in names) == 4
    print(f"{DEST}: {len(readback.Objects)} objects, {len(readback.Layers)} layers, {len(readback.NamedViews)} named views")
