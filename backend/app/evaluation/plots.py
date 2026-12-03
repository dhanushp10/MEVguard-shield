"""Static figures for the report, drawn from the exported metrics."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

SURFACE, INK, INK2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
MODE_COLORS = {"baseline": "#2a78d6", "fixed": "#eb6834", "agent_assisted": "#1baf7a"}
MODE_LABELS = {"baseline": "A  Baseline", "fixed": "B  Fixed tolerance", "agent_assisted": "C  Agent-assisted"}
SEQ = ["#cde2fb", "#86b6ef", "#3987e5", "#184f95"]


def _style(ax, title: str, subtitle: str = "") -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=MUTED, length=0, labelsize=9)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_title(title, loc="left", color=INK, fontsize=12, fontweight="bold", pad=22 if subtitle else 10)
    if subtitle:
        ax.text(0, 1.03, subtitle, transform=ax.transAxes, color=INK2, fontsize=9)


def _save(fig, path: Path) -> None:
    fig.patch.set_facecolor(SURFACE)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=160)
    plt.close(fig)


def _grouped(ax, groups: list[str], series: dict[str, list[float | None]], fmt: str) -> None:
    n, width = len(series), 0.8 / len(series)
    for i, (mode, values) in enumerate(series.items()):
        xs = [g + (i - (n - 1) / 2) * width for g in range(len(groups))]
        vals = [v or 0 for v in values]
        ax.bar(xs, vals, width=width * 0.92, color=MODE_COLORS[mode], label=MODE_LABELS[mode])
        for x, v, raw in zip(xs, vals, values):
            ax.text(x, v, "n/a" if raw is None else fmt.format(v), ha="center", va="bottom", fontsize=8, color=INK2)
    ax.set_xticks(range(len(groups)), groups)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK2, loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=3)


def confusion_plot(c: dict, path: Path, subtitle: str) -> None:
    fig, ax = plt.subplots(figsize=(5.2, 4.4))
    grid = [[c["tp"], c["fn"]], [c["fp"], c["tn"]]]
    names = [["True positive", "False negative"], ["False positive", "True negative"]]
    top = max(max(row) for row in grid) or 1
    for i in range(2):
        for j in range(2):
            v = grid[i][j]
            shade = SEQ[min(3, int(4 * v / (top + 1)))]
            ax.add_patch(plt.Rectangle((j + 0.02, 1 - i + 0.02), 0.96, 0.96, color=shade))
            dark = shade in SEQ[2:]
            ax.text(j + 0.5, 1 - i + 0.58, str(v), ha="center", va="center", fontsize=22, fontweight="bold", color="#ffffff" if dark else INK)
            ax.text(j + 0.5, 1 - i + 0.28, names[i][j], ha="center", va="center", fontsize=9, color="#ffffff" if dark else INK2)
    ax.set_xlim(0, 2), ax.set_ylim(0, 2)
    ax.set_xticks([0.5, 1.5], ["Flagged", "Not flagged\n(incl. Uncertain)"])
    ax.set_yticks([1.5, 0.5], ["Labelled\nattack", "Labelled\nbenign"])
    _style(ax, "Detection confusion matrix (test split)", subtitle)
    ax.yaxis.grid(False)
    ax.spines["bottom"].set_visible(False)
    _save(fig, path)


def protection_plot(protection: dict, path: Path) -> None:
    modes = [m for m in MODE_COLORS if m in protection["modes"]]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6))
    loss = {m: [protection["modes"][m]["attack_cases"]["mean_victim_loss_bps_all_cases"]] for m in modes}
    _grouped(axes[0], ["Labelled attack cases"], loss, "{:.1f}")
    _style(axes[0], "Mean victim loss (bps of no-attack output)", "Reverted swaps count as 0 loss - read together with the right panel")
    rates = {m: [protection["modes"][m]["attack_cases"]["success_rate"],
                 protection["modes"][m]["attack_like_unprofitable_cases"]["success_rate"],
                 protection["modes"][m]["benign_cases"]["success_rate"]] for m in modes}
    rates = {m: [None if v is None else v * 100 for v in vals] for m, vals in rates.items()}
    _grouped(axes[1], ["Attack", "Attack-like,\nunprofitable", "Benign\n(no attacker)"], rates, "{:.0f}%")
    axes[1].set_ylim(0, 115)
    _style(axes[1], "Share of victim swaps that executed", "The remainder reverted: the user kept the input but did not trade")
    _save(fig, path)


def ablation_plot(ablation: dict, path: Path) -> None:
    names = list(ablation)
    fig, ax = plt.subplots(figsize=(9.5, 4.6))
    metrics = [("precision", "#2a78d6", "Precision"), ("recall", "#eb6834", "Recall"), ("false_positive_rate", "#1baf7a", "False-positive rate")]
    width = 0.8 / len(metrics)
    for i, (key, color, label) in enumerate(metrics):
        xs = [g + (i - 1) * width for g in range(len(names))]
        raw = [ablation[n][key] for n in names]
        ax.bar(xs, [v or 0 for v in raw], width=width * 0.92, color=color, label=label)
        for x, v in zip(xs, raw):
            ax.text(x, v or 0, "n/a" if v is None else f"{v:.2f}", ha="center", va="bottom", fontsize=8, color=INK2)
    ax.set_xticks(range(len(names)), [n.replace("_", "\n") for n in names])
    ax.set_ylim(0, 1.12)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK2, loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=3)
    _style(ax, "Ablation on the test split", "Single agents and the weighted score use thresholds only; the full system adds the rule table")
    _save(fig, path)


def family_plot(per_family: dict, path: Path) -> None:
    families = list(per_family)
    cats = [("High", "#d03b3b"), ("Medium", "#ec835a"), ("Uncertain", "#898781"), ("Low", "#86b6ef")]
    fig, ax = plt.subplots(figsize=(9.5, 5))
    left = [0] * len(families)
    for cat, color in cats:
        vals = [per_family[f]["categories"].get(cat, 0) for f in families]
        ax.barh(range(len(families)), vals, left=left, color=color, label=cat, height=0.62, edgecolor=SURFACE, linewidth=2)
        for i, (v, l) in enumerate(zip(vals, left)):
            if v:
                ax.text(l + v / 2, i, str(v), ha="center", va="center", fontsize=8, color="#ffffff" if cat in ("High", "Uncertain") else INK)
        left = [l + v for l, v in zip(left, vals)]
    labels = [f"{f.replace('_', ' ')}  ({per_family[f]['labelled_attacks']}/{per_family[f]['n']} attacks)" for f in families]
    ax.set_yticks(range(len(families)), labels)
    ax.invert_yaxis()
    ax.legend(frameon=False, fontsize=9, labelcolor=INK2, loc="upper center", bbox_to_anchor=(0.5, -0.08), ncol=4)
    _style(ax, "Risk category by scenario family (test split)", "Label counts in brackets; text labels carry the category, not colour alone")
    ax.yaxis.grid(False)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    _save(fig, path)


def gas_plot(gas: dict, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(6.4, 4.4))
    modes = [m for m in MODE_COLORS if m in gas]
    vals = [gas[m]["median_gas_used_success"] for m in modes]
    ax.bar(range(len(modes)), [v or 0 for v in vals], color=[MODE_COLORS[m] for m in modes], width=0.5)
    for i, v in enumerate(vals):
        ax.text(i, v or 0, "n/a" if v is None else f"{v:,.0f}", ha="center", va="bottom", fontsize=9, color=INK2)
    ax.set_xticks(range(len(modes)), [MODE_LABELS[m] for m in modes])
    _style(ax, "Median gas used by successful victim swaps", "Local Hardhat network; baseline calls the pool directly, B and C go through the guard")
    _save(fig, path)
