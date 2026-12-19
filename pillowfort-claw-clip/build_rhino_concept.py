"""Write the editable Pillowfort clip design study using rhino3dm and NumPy."""

import json
import math
from itertools import product
from pathlib import Path

import numpy as np
import rhino3dm as r


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "pillowfort-bracing-check" / "geometry.json"
DESTINATION = HERE / "Pillowfort-claw-clip-concept.3dm"
INWARD = np.array([0.0, 1.0, 0.0])
X = np.array([1.0, 0.0, 0.0])
Z = np.array([0.0, 0.0, 1.0])
CLAW_OUTSIDE = 30.5
ARM_FACE = 22.5
HOOK_FACE = 23.45
LOOP_FACE = 24.4
FABRIC_FACE = 25.0
ACRYLIC_HALF = 1.5
ACRYLIC_INSET = 35.0
RAIL_END_GAP = 90.0
RAIL_ROOT = 32.5
RAIL_NECK = 30.75
TAPE_START = 21.5
TAPE_END = 31.5


def point(values):
    return r.Point3d(*map(float, values))


def vector(values):
    return r.Vector3d(*map(float, values))


def unit(values):
    return values / np.linalg.norm(values)


def outline(points):
    return r.PolylineCurve([point((x, y, 0)) for x, y in (*points, points[0])])


def polar(radius, degrees):
    angle = math.radians(degrees)
    return point((radius * math.cos(angle), radius * math.sin(angle), 0))


def arc(radius, a, b, c):
    return r.ArcCurve.CreateFromArc(r.Arc(polar(radius, a), polar(radius, b), polar(radius, c)))


def claw_profile():
    outside, bore, half_wrap, shoulder = CLAW_OUTSIDE, 25.5, 117.5, 13
    lower = point((RAIL_NECK, -6, 0))
    upper = point((RAIL_NECK, 6, 0))
    curve = r.PolyCurve()
    segments = (
        arc(outside, -half_wrap, -70, -shoulder),
        r.LineCurve(polar(outside, -shoulder), lower),
        r.LineCurve(lower, upper),
        r.LineCurve(upper, polar(outside, shoulder)),
        arc(outside, shoulder, 70, half_wrap),
        r.LineCurve(polar(outside, half_wrap), polar(bore, half_wrap)),
        arc(bore, half_wrap, 0, -half_wrap),
        r.LineCurve(polar(bore, -half_wrap), polar(outside, -half_wrap)),
    )
    if not all(curve.Append(segment) for segment in segments) or not curve.IsClosed:
        raise ValueError("Claw profile did not close")
    return curve


def rail_profile():
    return outline(((21.25, -ARM_FACE), (32, -ARM_FACE), (32, -19), (RAIL_ROOT, -19),
                    (RAIL_ROOT, 19), (32, 19), (32, ARM_FACE), (21.25, ARM_FACE),
                    (24.6, 19), (28.6, 12), (RAIL_NECK, 8), (RAIL_NECK, -8),
                    (28.6, -12), (24.6, -19)))


class Concept:
    def __init__(self, data):
        self.model = r.File3dm()
        self.model.ApplicationName = "Pillowfort clip study"
        self.model.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
        self.model.Settings.ModelAbsoluteTolerance = 0.01
        notes = {
            "Rhino source": f"{data['source']}, first side bay adjacent to the east entrance; nodes 1, 2, 10, 9.",
            "Status": "Concept only. Verify clip body, keeper attachment, material, loads, fit and retention before fabrication.",
            "Pipe and skin": "50 mm OD × 3.7 mm wall. Separate fabric faces at Y = -25 and +25 mm coincide with the nominal tube tangent planes. Toggle layers 08 and 16 independently.",
            "Claw": "Two discrete snap-on collars support each side and upper rail in concept. The wrap extends beyond the fabric planes. Collar and rail attachments require development. No holes in PVC.",
            "Fabric landing": "Two long hook strips run along the edge rail. Both landing faces are recessed 2.5 mm from the exposed skins. The example stack is 0.95 mm hook, 0.95 mm loop and 0.60 mm cloth per face. Measure the real compressed stack.",
            "Panel": "Frosted acrylic is shown at 3 mm solely for illustration. The panel edge is 35 mm off the tube centreline, or 10 mm from plain Ø50 mm PVC. Template the actual joint and corner clearances. Acrylic thickness and support are unsized.",
            "Rail ends": "All rails stop 90 mm from each Rhino corner centre in this concept. Confirm the as-built hubs and print interfaces before cutting.",
            "Bottom": "A continuous padded bottom seat sits on the timber plinth/support concept. Optional lower PVC and alternative collars are on layer 02, hidden by default. Switch off layer 18 to see the alternative. The structure model used no lower PVC.",
            "Removal": "Peel the exterior fabric away and remove the top and side exterior retaining strips. Tilt the acrylic outward from the bottom padded seat, then lift it clear of the short bottom lip. The interior skin can stay attached.",
            "Keeper": "Removable keeper profile is illustrative. Locator or fastener on the clip body requires development.",
            "Brace clearance": "Check actual crossed cables, terminals and turnbuckles against the inner fabric, clip wrap, panel and keeper motion in a physical mock-up.",
        }
        for key, value in notes.items():
            self.model.Strings[key] = value
        self.layers = {}
        self.layer("pipe", "01 PVC 50 × 3.7 mm - bay", (176, 192, 205))
        self.layer("rail", "02 Alternative lower PVC and collars - toggle", (127, 151, 170), False)
        self.layer("body", "03 Discrete exterior snap collars", (234, 131, 50))
        self.layer("saddle", "04 Long rails and fixed inner lips", (237, 152, 60))
        self.layer("keeper", "05 Removable outer retaining rails", (32, 160, 146))
        self.layer("hook", "06 Long hook tape on both rail faces", (103, 81, 156))
        self.layer("acrylic", "07 Frosted acrylic - illustrative 3 mm", (132, 184, 201), transparency=0.35)
        self.layer("fabric_outer", "08 Exterior fabric and loop - toggle", (197, 89, 109), False)
        self.layer("joints", "09 Concept joint keep-out envelopes", (191, 140, 107), False)
        self.layer("ref", "10 Rhino centreline references", (146, 170, 193), False)
        self.layer("detail_pipe", "11 Side detail - PVC pipe", (136, 169, 188))
        self.layer("detail_body", "12 Side detail - fixed components", (233, 136, 54))
        self.layer("detail_keeper", "13 Side detail - detached keeper", (32, 160, 146))
        self.layer("detail_hook", "14 Side detail - hook tape", (103, 81, 156))
        self.layer("label", "15 Side detail - labels", (64, 78, 91))
        self.layer("fabric_inner", "16 Interior fabric and loop - toggle", (214, 135, 91), False)
        self.layer("lining", "17 Soft lining in fixed acrylic saddles", (128, 113, 90))
        self.layer("timber", "18 Timber support under padded bottom seat", (159, 116, 80))

    def layer(self, key, name, rgb, visible=True, transparency=0.0):
        layer = r.Layer()
        layer.Name, layer.Color, layer.Visible = name, (*rgb, 255), visible
        material = r.Material()
        material.Name, material.DiffuseColor = name, (*rgb, 255)
        material.Transparency = transparency
        layer.RenderMaterialIndex = self.model.Materials.Add(material)
        self.layers[key] = self.model.Layers.Add(layer)

    def attributes(self, name, layer, note=""):
        obj = r.ObjectAttributes()
        obj.Name = name
        obj.LayerIndex = self.layers[layer]
        if note:
            obj.SetUserString("Design note", note)
        return obj

    def extrusion(self, solid, origin, u, v, name, layer, note=""):
        to_model = r.Plane(point(origin), vector(u), vector(v))
        if not solid.Transform(r.Transform.PlaneToPlane(r.Plane.WorldXY(), to_model)):
            raise ValueError(f"Could not place {name}")
        if not solid.IsSolid or not solid.IsValid:
            raise ValueError(f"Invalid extrusion for {name}")
        self.model.Objects.AddExtrusion(solid, self.attributes(name, layer, note))

    def pipe(self, start, end, name, layer):
        difference = end - start
        cylinder = r.Cylinder(r.Circle(25), float(np.linalg.norm(difference)))
        solid = r.Extrusion.CreatePipeExtrusion(cylinder, 21.3, True, True)
        assert solid.ProfileCount == 2
        self.extrusion(solid, start, INWARD, np.cross(unit(difference), INWARD), name, layer)

    def collar(self, center, into_bay, name, layer):
        width = 38
        axis = np.cross(into_bay, INWARD)
        solid = r.Extrusion.Create(claw_profile(), width, True)
        self.extrusion(solid, center - axis * width / 2, into_bay, INWARD, name, layer,
                       "One external snap collar. The concept leaves the rail-to-collar attachment unverified.")

    def rail(self, center, into_bay, role, name, width, detail=False):
        saddle = "detail_body" if detail else "saddle"
        keepers = "detail_keeper" if detail else "keeper"
        hook = "detail_hook" if detail else "hook"
        axis = np.cross(into_bay, INWARD)

        def extrude(profile, part, layer, *, length=width, pull=0):
            solid = r.Extrusion.Create(profile, length, True)
            start = center - axis * length / 2 - INWARD * pull
            self.extrusion(solid, start, into_bay, INWARD, f"{name} - {part}", layer)

        def block(radial_a, radial_b, depth_a, depth_b, part, layer, **placement):
            profile = outline(((radial_a, depth_a), (radial_b, depth_a),
                               (radial_b, depth_b), (radial_a, depth_b)))
            extrude(profile, part, layer, **placement)

        extrude(rail_profile(), "fixed rail with two flat hook landings", saddle)
        block(RAIL_ROOT, 43, 4, 9, "fixed inward retaining lip", saddle)
        block(ACRYLIC_INSET, 43, 2, 4, "soft facing on inward lip", "lining")
        if role == "bottom":
            block(RAIL_ROOT, 37, -9, -4, "low exterior capture lip", saddle)
            block(RAIL_ROOT, ACRYLIC_INSET, -4, 4, "continuous soft seat beneath acrylic edge", "lining")
            block(ACRYLIC_INSET, 37, -4, -2, "soft facing on outer cradle lip", "lining")
            block(-25, RAIL_NECK, -7.5, 7.5, "support upstand to bottom rail", "timber")
            block(-58, -25, -39, 39, "plinth reference beneath support", "timber", length=width + 25)
        else:
            pull = 18 if detail else 0
            block(RAIL_ROOT, 43, -9, -6, "removable exterior retaining strip", keepers,
                  length=width - 4, pull=pull)
            block(ACRYLIC_INSET, 43, -6, -2, "soft facing on removable keeper", keepers,
                  length=width - 4, pull=pull)
        block(TAPE_START, TAPE_END, -HOOK_FACE, -ARM_FACE, "continuous outer hook tape", hook)
        block(TAPE_START, TAPE_END, ARM_FACE, HOOK_FACE, "continuous inner hook tape", hook)
        block(TAPE_START, TAPE_END, -LOOP_FACE, -HOOK_FACE, "matching outer loop strip", "fabric_outer")
        block(TAPE_START, TAPE_END, HOOK_FACE, LOOP_FACE, "matching inner loop strip", "fabric_inner")
        if detail:
            block(20.5, 105, -FABRIC_FACE, -LOOP_FACE, "outer fabric sample", "fabric_outer")
            block(20.5, 105, LOOP_FACE, FABRIC_FACE, "inner fabric sample", "fabric_inner")

    def slab(self, polygon, start_y, thickness, name, layer):
        solid = r.Extrusion.Create(outline(polygon), thickness, True)
        self.extrusion(solid, (0, start_y, 0), X, Z, name, layer)

    def view(self, name, location, target, bounds, table):
        view = r.ViewInfo()
        view.Name = name
        viewport = view.Viewport
        target = np.array(target, dtype=float)
        forward = unit(target - location)
        right = unit(np.cross(forward, Z))
        up = np.cross(right, forward)
        projected = (np.array(list(product(*zip(*bounds)))) - target) @ np.column_stack((right, up))
        mid = (projected.min(axis=0) + projected.max(axis=0)) / 2
        target += right * mid[0] + up * mid[1]
        distance = 2 * np.linalg.norm(np.subtract(bounds[1], bounds[0]))
        viewport.SetCameraLocation(point(target - forward * distance))
        viewport.SetCameraDirection(vector(forward))
        viewport.SetCameraUp(vector(up))
        viewport.SetScreenPort((0, 0, 1200, 850, 0, 1))
        aspect = 1200 / 850
        width, height = np.ptp(projected, axis=0) / 2
        height = max(height, width / aspect) * 1.12
        width = height * aspect
        if not viewport.SetFrustum(-width, width, -height, height, 0.1, 2 * distance):
            raise ValueError(f"Could not frame {name}")
        table.Add(view)


def wall_plane(data):
    corners = np.array(data["nodes_mm"])[[1, 2, 10, 9]]
    center = corners.mean(axis=0)
    _, _, basis = np.linalg.svd(corners - center)
    normal = basis[-1]
    horizontal = corners[1] - corners[0] + corners[2] - corners[3]
    horizontal = unit(horizontal - np.dot(horizontal, normal) * normal)
    vertical = np.cross(horizontal, normal)
    if vertical[2] < 0:
        normal, vertical = -normal, -vertical
    projected = (corners - center) @ np.column_stack((horizontal, normal, vertical))
    assert np.max(abs(projected[:, 1])) < 0.44
    projected[:, 1] = 0
    projected[:, 2] -= projected[:2, 2].mean()
    return projected


def inset(corners, radials, gap):
    result = []
    for index, corner in enumerate(corners):
        norms = np.array([radials[index - 1], radials[index]])[:, [0, 2]]
        result.append(tuple(corner[[0, 2]] + np.linalg.solve(norms, [gap, gap])))
    return result


def build(data):
    concept = Concept(data)
    model = concept.model
    corners = wall_plane(data)
    names = ("Bottom rail", "Right post", "Top eave", "Left post")
    roles = ("bottom", "side", "top", "side")
    radials = []
    for index, (start, end, name, role) in enumerate(zip(corners, np.roll(corners, -1, axis=0), names, roles)):
        direction = unit(end - start)
        radial = np.cross(direction, INWARD)
        radials.append(radial)
        concept.pipe(start + direction * 65, end - direction * 65, name, "pipe" if index else "rail")
        rail_length = float(np.linalg.norm(end - start)) - 2 * RAIL_END_GAP
        concept.rail((start + end) / 2, radial, role, name, rail_length)
        for number, fraction in enumerate((0.29, 0.71), start=1):
            concept.collar(start + fraction * (end - start), radial, f"{name} - collar {number}",
                           "body" if index else "rail")
        model.Objects.AddLine(point(start), point(end), concept.attributes(f"{name} - centreline", "ref"))
        model.Objects.AddCircle(r.Circle(point(start), 65), concept.attributes(f"{name} start - corner keep-out in plan", "joints"))
        wall_ring = r.Circle(65)
        wall_ring.Transform(r.Transform.PlaneToPlane(r.Plane.WorldXY(), r.Plane(point(start), vector(X), vector(Z))))
        model.Objects.AddCircle(wall_ring, concept.attributes(f"{name} start - corner keep-out in wall plane", "joints"))

    skin = inset(corners, radials, 20.5)
    concept.slab(inset(corners, radials, ACRYLIC_INSET), ACRYLIC_HALF, 2 * ACRYLIC_HALF,
                 "Frosted acrylic insert - assumed 3 mm", "acrylic")
    concept.slab(skin, -LOOP_FACE, FABRIC_FACE - LOOP_FACE, "Exterior fabric skin", "fabric_outer")
    concept.slab(skin, FABRIC_FACE, FABRIC_FACE - LOOP_FACE, "Interior fabric skin", "fabric_inner")

    detail = np.array([1470.0, 0.0, 850.0])
    concept.pipe(detail - Z * 70, detail + Z * 60, "Side detail - 50 mm OD × 3.7 mm PVC", "detail_pipe")
    concept.collar(detail, X, "Side detail - discrete snap collar", "detail_body")
    concept.rail(detail, X, "side", "Side detail", 102, detail=True)
    acrylic_outline = outline(((ACRYLIC_INSET, -ACRYLIC_HALF), (111, -ACRYLIC_HALF),
                               (111, ACRYLIC_HALF), (ACRYLIC_INSET, ACRYLIC_HALF)))
    acrylic = r.Extrusion.Create(acrylic_outline, 104, True)
    concept.extrusion(acrylic, detail - Z * 52, X, INWARD, "Side detail - assumed 3 mm acrylic edge", "acrylic")
    for label, offset in (
        ("50 × 3.7 mm PVC", (-65, 0, 34)), ("Fixed inner lip", (65, 12, 26)),
        ("3 mm acrylic shown", (109, 0, -8)), ("Lift-off retaining strip", (40, -37, -60)),
        ("Outer hook tape", (28, -25, -33)), ("Inner hook tape", (28, 25, 48)),
        ("External claw mouth", (-43, -12, -18)),
    ):
        model.Objects.AddTextDot(label, point(detail + offset), concept.attributes(label, "label"))

    bounds = ([-590, -40, -60], [590, 40, 1625])
    oblique = ("Bay - exterior oblique", [1750, -4600, 1650], [0, 0, 780], bounds)
    concept.view(*oblique, model.Views)
    concept.view(*oblique, model.NamedViews)
    concept.view("Bay - exterior front", [0, -4600, 790], [0, 0, 790], bounds, model.NamedViews)
    concept.view("Bay - interior oblique", [1750, 4600, 1650], [0, 0, 780], bounds, model.NamedViews)
    concept.view("Side clip - exploded keeper", [1610, -230, 1040], [1510, 0, 850],
                 ([1390, -48, 774], [1615, 38, 914]), model.NamedViews)
    return model


if __name__ == "__main__":
    cad = build(json.loads(SOURCE.read_text(encoding="utf-8")))
    assert cad.Write(str(DESTINATION), 8)
    reopened = r.File3dm.Read(str(DESTINATION))
    assert reopened.Settings.ModelUnitSystem == r.UnitSystem.Millimeters
    assert len(reopened.NamedViews) == 4
    for item in reopened.Objects:
        geometry = item.Geometry
        if isinstance(geometry, r.Extrusion):
            assert geometry.IsSolid and geometry.IsValid, item.Attributes.Name
    print(f"{DESTINATION}: {len(reopened.Objects)} objects, {len(reopened.Layers)} layers, {len(reopened.NamedViews)} named views")
