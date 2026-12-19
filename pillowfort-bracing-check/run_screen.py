"""Small-displacement, 3D frame screen with unilateral cable braces.

Units: N, mm, MPa. Input contains Rhino centreline endpoints in millimetres.
Run: python run_screen.py geometry.json --entrance BAY
"""
import argparse
import csv
import itertools
import json
from pathlib import Path

import numpy as np


RHO = 1400e-9  # kg/mm³, representative rigid PVC-U
E, POISSON = 3000.0, 0.38  # representative short-term properties
CABLE_EA = 405_000.0  # N, illustrative 3 mm 7x7, 57.3 GPa × gross area
HUB_SPRING = 120_000.0  # N mm/rad, illustrative; no calibrated hub stiffness


def unit(vector):
    return vector / np.linalg.norm(vector)


def section(wall):
    inner = 50.0 - 2.0 * wall
    area = np.pi / 4 * (50.0**2 - inner**2)
    inertia = np.pi / 64 * (50.0**4 - inner**4)
    return area, inertia


def beam_matrix(length, area, inertia):
    k = np.zeros((12, 12))
    for indices, scale in [
        ([0, 6], E * area / length),
        ([3, 9], E / (2 * (1 + POISSON)) * 2 * inertia / length),
    ]:
        k[np.ix_(indices, indices)] = scale * np.array([[1, -1], [-1, 1]])
    L = length
    bending = E * inertia / L**3 * np.array(
        [[12, 6*L, -12, 6*L],
         [6*L, 4*L*L, -6*L, 2*L*L],
         [-12, -6*L, 12, -6*L],
         [6*L, 2*L*L, -6*L, 4*L*L]]
    )
    k[np.ix_([1, 5, 7, 11], [1, 5, 7, 11])] = bending
    sense = np.array([1, -1, 1, -1])
    k[np.ix_([2, 4, 8, 10], [2, 4, 8, 10])] = bending * np.outer(sense, sense)
    return k


def gravity_load(rotation, area, length):
    q = rotation @ np.array([0.0, 0.0, -RHO * area * 9.81])
    f = np.zeros(12)
    f[:3] = f[6:9] = q * length / 2
    f[[4, 5]] = np.array([-q[2], q[1]]) * length**2 / 12
    f[[10, 11]] = -f[[4, 5]]
    return f, q


class Beam:
    def __init__(self, xyz, a, b, parent, area, inertia, hub_nodes):
        self.a, self.b, self.parent = a, b, parent
        self.indices = np.r_[np.arange(a*6, a*6+6), np.arange(b*6, b*6+6)]
        delta = xyz[b] - xyz[a]
        self.length = np.linalg.norm(delta)
        x = unit(delta)
        reference = np.eye(3)[np.argmin(np.abs(x))]
        y = unit(np.cross(reference, x))
        z = np.cross(x, y)
        rotation = np.array([x, y, z])
        self.transform = np.kron(np.eye(4), rotation)
        self.k = beam_matrix(self.length, area, inertia)
        self.gravity, self.q = gravity_load(rotation, area, self.length)

        # Condense the member-end rotations connected to the common hub by springs.
        released = []
        for node, offset in [(a, 0), (b, 6)]:
            if node in hub_nodes:
                released.extend(range(offset + 3, offset + 6))
        mapping = np.eye(12 + len(released))[:12]
        aug = np.zeros((12 + len(released), 12 + len(released)))
        for n, dof in enumerate(released, start=12):
            mapping[dof, dof] = 0
            mapping[dof, n] = 1
            aug[np.ix_([dof, n], [dof, n])] += HUB_SPRING * np.array([[1, -1], [-1, 1]])
        aug += mapping.T @ self.k @ mapping
        if released:
            self.end_from_hub = mapping[:, :12] - mapping[:, 12:] @ np.linalg.solve(
                aug[12:, 12:], aug[12:, :12]
            )
            self.end_from_gravity = mapping[:, 12:] @ np.linalg.solve(
                aug[12:, 12:], (mapping.T @ self.gravity)[12:]
            )
        else:
            self.end_from_hub = np.eye(12)
            self.end_from_gravity = np.zeros(12)
        extended = self.end_from_hub @ self.transform
        self.global_k = self.transform.T @ (
            aug[:12, :12] + aug[:12, 12:] @ self.end_from_hub[released, :]
        ) @ self.transform
        self.global_gravity = extended.T @ self.gravity

    def demands(self, u, area, inertia, gravity_factor):
        end_displacements = self.end_from_hub @ self.transform @ u[self.indices]
        end_displacements += gravity_factor * self.end_from_gravity
        action = self.k @ end_displacements - gravity_factor * self.gravity
        t = np.linspace(0, self.length, 41)
        qx, qy, qz = self.q * gravity_factor
        axial = -action[0] - qx * t
        my = -action[4] - action[2] * t - qz * t**2 / 2
        mz = -action[5] + action[1] * t + qy * t**2 / 2
        moment = np.hypot(my, mz)
        stress = np.abs(axial) / area + 25.0 * moment / inertia
        i = int(np.argmax(stress))
        # Endpoint checks independently verify moment signs and distributed-load recovery.
        assert np.allclose([axial[-1], my[-1], mz[-1]], action[[6, 10, 11]], atol=1e-6)
        return float(stress[i]), float(t[i]), float(np.max(moment)), float(max(0, -np.min(axial)))


def cable_response(frame_inv, cable_b, cable_k, unbraced, gap):
    """Exact piecewise-linear solve over 8 cable engagement states."""
    if gap is None:
        return unbraced, np.zeros(len(cable_k))
    response = frame_inv @ cable_b.T
    compliance = cable_b @ response
    opening = cable_b @ unbraced - gap
    for count in range(len(cable_k) + 1):
        for subset in itertools.combinations(range(len(cable_k)), count):
            active = np.asarray(subset, dtype=int)
            force = np.zeros(len(cable_k))
            if count:
                force[active] = np.linalg.solve(
                    compliance[np.ix_(active, active)] + np.diag(1 / cable_k[active]),
                    opening[active],
                )
            if min(force) < -1e-7:
                continue
            modeled_force = cable_k * np.maximum(opening - compliance @ force, 0)
            if np.allclose(force, modeled_force, atol=1e-6, rtol=1e-8):
                return unbraced - response @ force, np.maximum(force, 0)
    raise RuntimeError("No consistent cable engagement state found")


def order_rings(raw, entrance):
    xyz = np.asarray(raw["nodes_mm"], dtype=float)
    members = [tuple(pair) for pair in raw["edges"]]
    feet = np.flatnonzero(xyz[:, 2] < xyz[:, 2].min() + 20)
    assert len(feet) == 8
    # Use actual paired post endpoints and preserve the roof centreline network.
    foot_set = set(feet)
    tops = {}
    for a, b in members:
        if a in foot_set and b not in foot_set:
            tops[a] = b
        if b in foot_set and a not in foot_set:
            tops[b] = a
    assert len(tops) == 8 and len(set(tops.values())) == 8
    center = xyz[feet, :2].mean(axis=0)
    angles = np.arctan2(xyz[feet, 1] - center[1], xyz[feet, 0] - center[0])
    feet = np.roll(feet[np.argsort(angles)], -entrance).tolist()
    eave = [tops[f] for f in feet]
    assert all(tuple(sorted(pair)) in {tuple(sorted(p)) for p in members}
               for pair in zip(eave, eave[1:] + eave[:1]))
    # Reorient the coordinate system from the entrance to aid interpretation.
    outside = np.mean(xyz[eave[:2], :2], axis=0)
    inward = unit(center - outside)
    right = np.array([inward[1], -inward[0]])
    order = np.argsort(xyz[feet[:2], :2] @ right)
    if list(order) != [0, 1]:
        feet = [feet[(1 - i) % 8] for i in range(8)]
        eave = [eave[(1 - i) % 8] for i in range(8)]
    origin = np.r_[center, xyz[feet, 2].min()]
    xyz = (xyz - origin) @ np.array([[right[0], inward[0], 0],
                                    [right[1], inward[1], 0], [0, 0, 1]])
    return xyz, members, feet, eave, origin, right, inward


def build_geometry(raw, entrance):
    xyz, members, feet, eave, origin, right, inward = order_rings(raw, entrance)
    base_count = len(xyz)
    labels = {tuple(sorted((f, u))): f"Post {i+1}"
              for i, (f, u) in enumerate(zip(feet, eave))}
    labels.update({tuple(sorted((eave[i], eave[(i+1) % 8]))): f"Eave rail, bay {i+1}"
                   for i in range(8)})
    crown = int(xyz[:, 2].argmax())
    roof_ids = {"Upper roof ring": 0, "Roof diagonal": 0, "Crown spoke": 0}
    pipes = []
    sections = []
    midpoint = {}
    for a, b in members:
        label = labels.get(tuple(sorted((a, b))))
        if label is None:
            if crown in (a, b):
                category = "Crown spoke"
            elif a in eave or b in eave:
                category = "Roof diagonal"
            else:
                category = "Upper roof ring"
            roof_ids[category] += 1
            label = f"{category} {roof_ids[category]}"
        pipes.append({"a": a, "b": b, "label": label})
        halfway = len(xyz)
        xyz = np.vstack([xyz, (xyz[a] + xyz[b]) / 2])
        midpoint[tuple(sorted((a, b)))] = halfway
        parent = len(pipes) - 1
        sections.extend([(a, halfway, parent), (halfway, b, parent)])
    assert roof_ids == {"Upper roof ring": 8, "Roof diagonal": 16, "Crown spoke": 8}, roof_ids
    cables = []
    for j in [1, 2, 6, 7]:
        after = (j + 1) % 8
        cables.extend([
            {"a": feet[j], "b": eave[after], "label": f"Bay {j+1}, foot {j+1} → eave {after+1}"},
            {"a": feet[after], "b": eave[j], "label": f"Bay {j+1}, foot {after+1} → eave {j+1}"},
        ])
    entrance_mid = midpoint[tuple(sorted(eave[:2]))]
    right_mid = midpoint[tuple(sorted((feet[1], eave[1])))]
    rear_mid = midpoint[tuple(sorted((eave[4], eave[5])))]
    return {
        "xyz": xyz, "pipes": pipes, "sections": sections, "cables": cables,
        "feet": feet, "eave": eave, "hub_nodes": set(range(base_count)) - set(feet),
        "entrance": {"posts": feet[:2], "top": eave[:2], "rail_mid": entrance_mid},
        "loads": {"entrance": entrance_mid, "right_post": right_mid, "rear": rear_mid,
                  "crown": crown},
        "rhino_axes": {"origin_mm": origin.tolist(), "right": right.tolist(), "inward": inward.tolist()},
    }


def load_cases(geom):
    loads = []
    for key in ["entrance", "right_post", "rear", "crown"]:
        for axis, axis_name in enumerate(["x", "y"]):
            for sign, sign_name in [(1, "pos"), (-1, "neg")]:
                force = np.eye(3)[axis] * 100 * sign
                loads.append((f"{key}_{axis_name}_{sign_name}", geom["loads"][key], force))
    loads.append(("entrance_z_neg", geom["loads"]["entrance"], np.array([0, 0, -100.])))
    return loads


def equilibrate(k, bc, cables, cable_k, gap, f, inverse):
    u = np.zeros(len(f))
    u[bc], tension = cable_response(inverse, cables[:, bc], cable_k, inverse @ f[bc], gap)
    reaction = k @ u + cables.T @ tension - f
    if np.linalg.norm(reaction[bc], np.inf) > 1e-5:
        raise RuntimeError(f"Unbalanced free DOFs: {np.linalg.norm(reaction[bc], np.inf)}")
    return u, tension, reaction


def run(geom):
    xyz = geom["xyz"]
    n = len(xyz) * 6
    cable_b = np.zeros((8, n))
    cable_k = np.zeros(8)
    for i, c in enumerate(geom["cables"]):
        a, b = c["a"], c["b"]
        vector = xyz[b] - xyz[a]
        direction = unit(vector)
        cable_b[i, a*6:a*6+3] = -direction
        cable_b[i, b*6:b*6+3] = direction
        cable_k[i] = CABLE_EA / np.linalg.norm(vector)

    results = {}
    for support, wall, soft in [
        ("held_fixed", 3.0, False), ("held_pinned", 3.0, False),
        ("held_fixed", 3.7, False), ("held_pinned", 3.7, False),
        ("flex_pinned", 3.7, True),
    ]:
        area, inertia = section(wall)
        beams = [Beam(xyz, a, b, parent, area, inertia, geom["hub_nodes"] if soft else set())
                 for a, b, parent in geom["sections"]]
        k = np.zeros((n, n))
        weight = np.zeros(n)
        for beam in beams:
            k[np.ix_(beam.indices, beam.indices)] += beam.global_k
            weight[beam.indices] += beam.global_gravity
        fixed = [f*6+d for f in geom["feet"] for d in range(6 if support == "held_fixed" else 3)]
        free = np.setdiff1d(np.arange(n), fixed)
        sub = k[np.ix_(free, free)]
        np.linalg.cholesky(sub)
        inverse = np.linalg.solve(sub, np.eye(len(free)))
        scenarios = [("bare30", None, 0)] if wall == 3.0 else [
            ("bare", None, 0), ("snug", 0.0, 0), ("slack2", 2.0, 0),
            ("snug_weight", 0.0, 1), ("slack2_weight", 2.0, 1),
        ]
        for name, gap, gravity_factor in scenarios:
            background = weight * gravity_factor
            for load_name, load_node, load in load_cases(geom):
                f = background.copy()
                f[load_node*6:load_node*6+3] += load
                u, tension, reactions = equilibrate(k, free, cable_b, cable_k, gap, f, inverse)
                resultant = (reactions + f).reshape(-1, 6)
                # Internal forces must give zero net force and moment about the origin.
                assert np.linalg.norm(resultant[:, :3].sum(axis=0)) < 1e-5
                assert np.linalg.norm(
                    (np.cross(xyz, resultant[:, :3]) + resultant[:, 3:]).sum(axis=0)
                ) < 0.01
                pipe_stress = np.zeros(len(geom["pipes"]))
                pipe_moment = np.zeros(len(geom["pipes"]))
                pipe_compression = np.zeros(len(geom["pipes"]))
                stress_location = np.zeros((len(geom["pipes"]), 3))
                for beam in beams:
                    stress, where, moment, compression = beam.demands(u, area, inertia, gravity_factor)
                    pipe_moment[beam.parent] = max(pipe_moment[beam.parent], moment)
                    pipe_compression[beam.parent] = max(pipe_compression[beam.parent], compression)
                    if stress > pipe_stress[beam.parent]:
                        pipe_stress[beam.parent] = stress
                        stress_location[beam.parent] = xyz[beam.a] + (xyz[beam.b] - xyz[beam.a]) * where / beam.length
                displacements = u.reshape(-1, 6)[:, :3]
                magnitude = np.linalg.norm(displacements, axis=1)
                foot_force = reactions.reshape(-1, 6)[geom["feet"], :3]
                endpoint_pull = (-(cable_b.T @ tension)).reshape(-1, 6)[:, :3]
                foot_shear = np.linalg.norm(foot_force[:, :2], axis=1)
                peak_pipe = int(pipe_stress.argmax())
                results[f"{support}_{name}_{load_name}"] = {
                    "load_node": load_node, "load_n": load.tolist(),
                    "loaded_node_mm": float(magnitude[load_node]),
                    "peak_node": int(magnitude.argmax()), "peak_mm": float(magnitude.max()),
                    "disp_mm": displacements.tolist(), "pipe_stress_mpa": pipe_stress.tolist(),
                    "pipe_peak_xyz_mm": stress_location.tolist(),
                    "pipe_bending_nm": (pipe_moment / 1000).tolist(),
                    "pipe_compression_n": pipe_compression.tolist(),
                    "peak_pipe": peak_pipe,
                    "cable_tension_n": tension.tolist(),
                    "cable_attachment_pull_n": endpoint_pull.tolist(),
                    "foot_reaction_n": foot_force.tolist(),
                    "foot_max_shear_n": float(foot_shear.max()),
                    "foot_max_uplift_n": float(max(0, -foot_force[:, 2].min())),
                    "equilibrium_residual_n": float(np.linalg.norm(reactions[free], np.inf)),
                }
    return results


def save(geom, cases, output, source):
    output.mkdir(parents=True, exist_ok=True)
    public = {
        "source": source, "nodes_mm": geom["xyz"].tolist(), "pipes": geom["pipes"],
        "cables": geom["cables"], "feet": geom["feet"], "eave": geom["eave"],
        "entrance": geom["entrance"], "rhino_axes": geom["rhino_axes"], "cases": cases,
        "short_term_pvc_e_mpa": E, "cable_ea_n": CABLE_EA,
        "illustrative_hub_spring_n_mm_rad": HUB_SPRING,
    }
    (output / "results.json").write_text(json.dumps(public, separators=(",", ":")), encoding="utf-8")
    with (output / "cases.csv").open("w", newline="", encoding="utf-8") as destination:
        writer = csv.writer(destination)
        writer.writerow(["Case", "Peak displacement (mm)", "Loaded point displacement (mm)",
                         "Peak PVC nominal normal stress (MPa)", "Peak stress pipe",
                         "Peak bending moment (N m)", "Peak pipe compression (N)",
                         "Peak cable tension (N)", "Peak uplift demand at one foot (N)",
                         "Peak shear demand at one foot (N)"])
        for name, case in cases.items():
            i = case["peak_pipe"]
            writer.writerow([name, round(case["peak_mm"], 3), round(case["loaded_node_mm"], 3),
                             round(case["pipe_stress_mpa"][i], 3), geom["pipes"][i]["label"],
                             round(max(case["pipe_bending_nm"]), 3),
                             round(max(case["pipe_compression_n"]), 3),
                             round(max(case["cable_tension_n"]), 3),
                             round(case["foot_max_uplift_n"], 3), round(case["foot_max_shear_n"], 3)])


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry", type=Path)
    parser.add_argument("--entrance", type=int, required=True, choices=range(8),
                        help="Zero-based entrance bay in counterclockwise foot order from −X")
    parser.add_argument("--output", type=Path, default=Path(__file__).parent)
    args = parser.parse_args()
    raw = json.loads(args.geometry.read_text(encoding="utf-8"))
    geom = build_geometry(raw, args.entrance)
    cases = run(geom)
    save(geom, cases, args.output, raw.get("source", str(args.geometry)))
    print(f"{len(geom['pipes'])} pipes, {len(geom['cables'])} cables, {len(cases)} load cases")


if __name__ == "__main__":
    cli()
