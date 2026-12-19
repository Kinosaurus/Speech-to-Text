"""Plot a matched pair of cable-bracing cases on the Rhino centerlines."""

import argparse
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
from mpl_toolkits.mplot3d import proj3d
from mpl_toolkits.mplot3d.art3d import Line3DCollection


DEFAULT_CASES = (
    "flex_pinned_slack2_weight_right_post_x_neg",
    "flex_pinned_snug_weight_rear_x_neg",
)
DEFAULT_TITLES = ("Right entrance post push · 2 mm slack", "Rear eave push · snug cables")
INK = "#273340"
ACTIVE = "#087f70"
INACTIVE = "#a3afb9"
LOAD = "#d56b23"
HOT = "#9f2e35"
UPLIFT = "#6252a0"
STRESS = LinearSegmentedColormap.from_list(
    "pipe_stress", ["#9daab4", "#ca7c75", HOT]
)


def midpoint(points):
    return tuple(sum(axis) / len(axis) for axis in zip(*points))


def set_view(ax, nodes, front):
    center = midpoint(nodes)
    front_angle = math.degrees(math.atan2(front[1] - center[1], front[0] - center[0]))
    ax.view_init(elev=18, azim=front_angle + 27)
    ranges = []
    for values, set_range in zip(
        zip(*nodes), (ax.set_xlim, ax.set_ylim, ax.set_zlim)
    ):
        low, high = min(values), max(values)
        padding = 0.06 * max(high - low, 1)
        set_range(low - padding, high + padding)
        ranges.append(high - low + 2 * padding)
    ax.set_box_aspect(ranges, zoom=1.12)
    ax.set_axis_off()


def callout(ax, point, label, color, offset):
    view_x, view_y, _ = proj3d.proj_transform(*point, ax.get_proj())
    ax.annotate(
        label, xy=(view_x, view_y), xytext=offset, textcoords="offset points",
        ha="left" if offset[0] > 0 else "right", va="center", color=color,
        fontsize=10, arrowprops={"arrowstyle": "-", "color": color, "linewidth": 0.9},
        bbox={"boxstyle": "round,pad=0.22", "facecolor": "white", "edgecolor": "none"},
    )


def draw_case(ax, data, case, title, norm, maximum_tension):
    nodes = data["nodes_mm"]
    front = midpoint([nodes[node] for node in data["entrance"]["top"]])
    set_view(ax, nodes, front)

    peak_pipe = case["peak_pipe"]
    pipe_segments = [(nodes[pipe["a"]], nodes[pipe["b"]]) for pipe in data["pipes"]]
    pipe_stresses = case["pipe_stress_mpa"]
    pipes = Line3DCollection(
        pipe_segments,
        colors=[STRESS(norm(stress)) for stress in pipe_stresses],
        linewidths=[3.6 if index == peak_pipe else 1.85 for index in range(len(pipe_segments))],
    )
    ax.add_collection3d(pipes)

    for cable, tension in zip(data["cables"], case["cable_tension_n"], strict=True):
        start, end = nodes[cable["a"]], nodes[cable["b"]]
        engaged = tension > 0.01
        ax.plot(
            *zip(start, end),
            color=ACTIVE if engaged else INACTIVE,
            linestyle="-" if engaged else "--",
            linewidth=1.3 + 2.15 * tension / maximum_tension if engaged else 1.05,
            alpha=0.95 if engaged else 0.8,
        )

    load_point = nodes[case["load_node"]]
    ax.scatter(
        *load_point, s=124, color=LOAD, marker="D",
        edgecolors="white", linewidths=1.2, depthshade=False,
    )
    stress_points = case.get("pipe_peak_xyz_mm")
    if stress_points is not None:
        stress_point = stress_points[peak_pipe]
        ax.scatter(
            *stress_point, s=48, color=HOT,
            edgecolors="white", linewidths=1.1, depthshade=False,
        )
        if math.dist(stress_point, load_point) < 1:
            callout(ax, stress_point, "Pipe hotspot at push point", HOT, (22, 16))

    foot_uplift = ""
    foot_reactions = case.get("foot_reaction_n")
    if foot_reactions:
        foot_index = min(range(len(foot_reactions)), key=lambda i: foot_reactions[i][2])
        uplift = -foot_reactions[foot_index][2]
        if uplift > 0.01:
            foot_point = nodes[data["feet"][foot_index]]
            ax.scatter(
                *foot_point, s=102, color=UPLIFT, marker="^", edgecolors="white",
                linewidths=1.1, depthshade=False,
            )
            callout(ax, foot_point, f"Foot {foot_index + 1}", UPLIFT, (19, -12))
            foot_uplift = f"   •   {uplift:.0f} N uplift demand"

    peak_movement = math.dist((0, 0, 0), case["disp_mm"][case["peak_node"]])
    tensions = case["cable_tension_n"]
    peak_cable_label = ""
    if tensions and max(tensions) > 0.01:
        peak_cable_index = max(range(len(tensions)), key=tensions.__getitem__)
        peak_cable = data["cables"][peak_cable_index]
        bay = peak_cable.get("label", "Peak cable").split(",")[0]
        peak_cable_label = f"   •   {tensions[peak_cable_index]:.0f} N peak cable ({bay})"
    peak_label = data["pipes"][peak_pipe].get("label", "Peak pipe stress")
    ax.set_title(title, color=INK, fontsize=16, fontweight="bold", pad=3)
    ax.text2D(
        0.5, 0.045,
        f"{peak_movement:.1f} mm peak movement{foot_uplift}\n"
        f"{pipe_stresses[peak_pipe]:.2f} MPa peak stress ({peak_label}){peak_cable_label}",
        transform=ax.transAxes, ha="center", va="center", color=INK, fontsize=11,
    )


def render(data, keys, titles, output):
    cases = [data["cases"][key] for key in keys]
    highest_stress = max(max(case["pipe_stress_mpa"]) for case in cases)
    maximum_tension = max(max(case["cable_tension_n"], default=0) for case in cases) or 1
    norm = Normalize(0, highest_stress or 1)
    fig, axes = plt.subplots(
        1, 2, figsize=(12, 7.6), subplot_kw={"projection": "3d"}, facecolor="white"
    )
    fig.subplots_adjust(left=0.035, right=0.965, top=0.86, bottom=0.18, wspace=0.035)
    fig.suptitle("Pillowfort cable-bracing check", x=0.5, y=0.978, color=INK,
                 fontsize=25, fontweight="bold")
    fig.text(
        0.5, 0.912, "100 N sideways pushes · 50 × 3.7 mm PVC-U · Pipe self-weight included",
        ha="center", color=INK, fontsize=13,
    )
    for ax, case, title in zip(axes, cases, titles, strict=True):
        draw_case(ax, data, case, title, norm, maximum_tension)

    scale = fig.colorbar(
        plt.cm.ScalarMappable(norm=norm, cmap=STRESS),
        cax=fig.add_axes([0.33, 0.152, 0.34, 0.013]), orientation="horizontal",
    )
    scale.locator = MaxNLocator(nbins=6)
    scale.update_ticks()
    scale.set_label("Modelled peak stress in each pipe (MPa)", color=INK, fontsize=10)
    scale.ax.tick_params(labelsize=9, colors=INK)
    scale.outline.set_visible(False)

    legend = [
        Line2D([], [], color=HOT, lw=3.6, marker="o", label="Highest-stress pipe"),
        Line2D([], [], color=ACTIVE, lw=2.4, label="Cable in tension"),
        Line2D([], [], color=INACTIVE, lw=1.4, linestyle="--", label="Unloaded cable"),
        Line2D([], [], color=LOAD, marker="D", markersize=6, lw=0, label="Load point"),
        Line2D([], [], color=UPLIFT, marker="^", markersize=7, lw=0, label="Foot uplift"),
    ]
    fig.legend(handles=legend, loc="lower center", bbox_to_anchor=(0.5, 0.049),
               frameon=False, ncol=5, labelcolor=INK, fontsize=10)
    fig.text(
        0.5, 0.015,
        "X-braces are in bays 2, 3, 7 and 8. The entrance and three rear bays stay clear.\n"
        "Undeformed frame geometry. Thicker green lines carry more tension.",
        ha="center", va="bottom", color=INK, fontsize=9,
    )
    fig.savefig(output, dpi=170, facecolor="white")
    plt.close(fig)


def main():
    directory = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=directory / "results.json")
    parser.add_argument("--output", type=Path, default=directory / "hotspots.png")
    parser.add_argument("--cases", nargs=2, default=DEFAULT_CASES)
    parser.add_argument("--titles", nargs=2, default=DEFAULT_TITLES)
    args = parser.parse_args()
    data = json.loads(args.results.read_text(encoding="utf-8-sig"))
    render(data, args.cases, args.titles, args.output)


if __name__ == "__main__":
    main()
