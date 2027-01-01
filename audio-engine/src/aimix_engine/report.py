"""Plain-language and machine-readable reports of what was done and measured."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .dsp import levels
from .plan import SessionPlan


def measure(audio: np.ndarray, rate: int) -> dict:
    left, right = audio.T
    energy = np.sqrt((left @ left) * (right @ right))
    stereo = levels.integrated_loudness(audio, rate)
    mono = levels.integrated_loudness(np.repeat(audio.mean(axis=1, keepdims=True), 2, axis=1), rate)
    return {
        "integrated_lufs": stereo,
        "loudness_range_lu": levels.loudness_range(audio, rate),
        "true_peak_dbtp": levels.true_peak_db(audio),
        "sample_peak_dbfs": levels.sample_peak_db(audio),
        "stereo_correlation": float(left @ right / energy) if energy > 0 else None,
        "mono_loss_lu": stereo - mono if stereo is not None and mono is not None else None,
    }


def _number(value: float | None, unit: str) -> str:
    return "not measurable" if value is None else f"{value:.1f} {unit}".strip()


def describe(op) -> str:
    match op.op:
        case "high_pass" | "low_pass":
            action = f"{op.op.replace('_', '-').capitalize()} filter at {op.freq_hz:.0f} Hz"
        case "compressor":
            action = f"Compression, {op.ratio:g}:1 from {op.threshold_db:.0f} dB"
        case "gaps":
            rests = sum(b - a for (_, a), (b, _) in zip(op.playing_s, op.playing_s[1:]))
            action = f"Turned down by {op.reduce_db:.0f} dB between {len(op.playing_s)} phrases, {rests:.0f} seconds in all"
        case "ride":
            action = f"Level automation within {op.range_db:g} dB"
        case "de_esser":
            action = f"De-esser above {op.freq_hz:.0f} Hz"
        case _:
            where = {"high_shelf": "above", "low_shelf": "below"}.get(op.op, "at")
            action = f"{op.gain_db:+.1f} dB {where} {op.freq_hz:.0f} Hz"
    return f"{action}. {op.reason}"


def write(folder: Path, plan: SessionPlan, measured: dict[str, dict], context: dict) -> None:
    mix = measured["Mix (unmastered)"]
    warnings = list(context["warnings"])
    if mix["mono_loss_lu"] is not None and mix["mono_loss_lu"] > 3:
        warnings.append(f"The mix loses {mix['mono_loss_lu']:.1f} LU in mono. Check it on a phone speaker.")
    data = {"measurements": measured, **context, "warnings": warnings}
    (folder / "report.json").write_text(json.dumps(data, indent=2), "utf-8")

    lines = [f"# Mix report: {folder.name.removesuffix('.partial')}", "",
             f"Style: {plan.style}. Delivery: {plan.delivery}. Engine {plan.engine_version}. "
             f"{plan.mix.sample_rate} Hz.", ""]
    if warnings:
        lines += ["## Warnings", "", *[f"- {w}" for w in warnings], ""]
    if context.get("request"):
        lines += ["## You asked", "", f"> {context['request']}", "", *[f"- {c}" for c in context["changes"]], ""]
    lines += ["## Mix decisions", "", *[f"- {d}" for d in context["mix_decisions"]]]
    if plan.mix.reverb:
        lines.append(f"- {plan.mix.reverb.reason}")
    lines.append("")
    for part in plan.mix.parts:
        side = "centre" if abs(part.pan) < 0.01 else f"{abs(part.pan) * 100:.0f}% {'left' if part.pan < 0 else 'right'}"
        lines += [f"### {part.name}", "", f"- Position: {side}"]
        for mic in part.mics if len(part.mics) > 1 else []:
            lines += [f"- {mic.name}: {describe(op)}" for op in mic.operations]
        lines += [*[f"- {describe(op)}" for op in part.operations], ""]
    lines += ["## Mastering decisions", "", *[f"- {describe(op)}" for op in plan.master.operations],
              *[f"- {d}" for d in context["master_decisions"]], ""]
    lines += ["## Measurements", "", "| | Mix (unmastered) | Master |", "|---|---|---|"]
    for key, label, unit in (("integrated_lufs", "Integrated loudness", "LUFS"),
                             ("loudness_range_lu", "Loudness range", "LU"), ("true_peak_dbtp", "True peak", "dBTP"),
                             ("sample_peak_dbfs", "Sample peak", "dBFS"), ("stereo_correlation", "Stereo correlation", ""),
                             ("mono_loss_lu", "Loudness lost in mono", "LU")):
        lines.append(f"| {label} | {_number(mix[key], unit)} | {_number(measured['Master'][key], unit)} |")
    lines += ["", "Loudness follows ITU-R BS.1770 (gated), loudness range follows EBU Tech 3342, and true peak uses "
              "4x oversampling.", "",
              "These numbers show the files are technically sound. They do not show that the mix sounds good. "
              "Use the blind test for that.", "",
              "`Processed tracks` contain mic blend, EQ, compression, level and pan, without the shared reverb. Added to "
              "`Effect returns`, they make up the unmastered mix.", ""]
    (folder / "report.md").write_text("\n".join(lines), "utf-8")
