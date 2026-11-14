"""
Эталонный набор геометрии (golden corpus), TEST-07.

Только синтетические головы (решение Q10): каждый случай детерминированно
строится из параметров — эллипсоид, локальное уплощение затылка, положение
скана в пространстве (смещение/поворот) и единицы файла. Mesh-файлы в git
не хранятся; в git — только ожидаемые результаты (expected.json).

Обновить эталон после намеренного изменения алгоритма:

    python -m tests.golden.corpus --update

Изменение чисел в expected.json требует новой ALGORITHM_VERSION
(app/services/head_metrics.py): старые измерения в истории посчитаны иначе.
Выгрузить STL для просмотра (в data/, не в git):

    python -m tests.golden.corpus --export ../data/golden
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import trimesh

from app.services.head_metrics import ALGORITHM_VERSION, compute_head_metrics
from app.services.units import (
    ScanUnits,
    convert_landmarks_to_mm,
    convert_mesh_to_mm,
    detect_units,
)

EXPECTED_PATH = Path(__file__).with_name("expected.json")

# Поля compute_head_metrics, которые фиксирует эталон.
METRIC_FIELDS = (
    "slice_height_mm",
    "width_mm",
    "length_mm",
    "cephalic_index",
    "circumference_mm",
    "diag_a_mm",
    "diag_b_mm",
    "cva_mm",
    "cvai_percent",
)
TEXT_FIELDS = ("longer_diagonal", "asymmetry_direction")

UNIT_SCALE = {"mm": 1.0, "cm": 0.1, "m": 0.001}


@dataclass(frozen=True)
class Case:
    name: str
    width: float = 120.0
    length: float = 150.0
    height_semi: float = 65.0
    z_center: float = 30.0
    flatten_mm: float = 0.0
    flatten_side: str = "right_back"
    translate: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotate_z_deg: float = 0.0
    rotate_x_deg: float = 0.0
    units: str = "mm"
    subdivisions: int = 5
    # Случай, с которым результат должен совпасть (инвариантность к позе/единицам).
    same_as: str | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)


CASES: tuple[Case, ...] = (
    Case("sym_120x150", tags=("symmetric",)),
    Case("sym_140x140", width=140.0, length=140.0, tags=("symmetric",)),
    Case("sym_110x160", width=110.0, length=160.0, tags=("symmetric",)),
    Case("plagio_right_6mm", flatten_mm=6.0, flatten_side="right_back"),
    Case("plagio_left_10mm", flatten_mm=10.0, flatten_side="left_back"),
    # Скан не в начале координат и повёрнут (регрессия GEO-01).
    Case(
        "sym_120x150_posed",
        translate=(250.0, -80.0, 40.0),
        rotate_z_deg=35.0,
        rotate_x_deg=10.0,
        same_as="sym_120x150",
    ),
    Case(
        "plagio_right_6mm_posed",
        flatten_mm=6.0,
        translate=(-120.0, 300.0, 15.0),
        rotate_z_deg=-50.0,
        rotate_x_deg=-8.0,
        same_as="plagio_right_6mm",
    ),
    # Файлы в сантиметрах и метрах (Q6): после конвертации — как в мм.
    Case("plagio_right_6mm_cm", flatten_mm=6.0, units="cm", same_as="plagio_right_6mm"),
    Case("sym_120x150_m", units="m", same_as="sym_120x150"),
)


def _rotation(z_deg: float, x_deg: float) -> np.ndarray:
    az, ax = math.radians(z_deg), math.radians(x_deg)
    rz = np.array(
        [[math.cos(az), -math.sin(az), 0], [math.sin(az), math.cos(az), 0], [0, 0, 1]]
    )
    rx = np.array(
        [[1, 0, 0], [0, math.cos(ax), -math.sin(ax)], [0, math.sin(ax), math.cos(ax)]]
    )
    return rz @ rx


def build(case: Case) -> tuple[trimesh.Trimesh, dict[str, list[float]]]:
    """Mesh и ориентиры в координатах «файла» (с позой и единицами случая)."""
    sphere = trimesh.creation.icosphere(subdivisions=case.subdivisions, radius=1.0)
    v = sphere.vertices.copy()
    v[:, 0] *= case.width / 2.0
    v[:, 1] *= case.length / 2.0
    v[:, 2] = v[:, 2] * case.height_semi + case.z_center

    if case.flatten_mm:
        if case.flatten_side == "right_back":
            mask = (v[:, 0] > 25) & (v[:, 1] < -20)
            v[mask, 0] -= case.flatten_mm
        else:
            mask = (v[:, 0] < -25) & (v[:, 1] < -20)
            v[mask, 0] += case.flatten_mm

    landmarks = np.array(
        [
            [0.0, case.length / 2.0, 0.0],  # nasion
            [-case.width / 2.0, 0.0, 0.0],  # tragus_left
            [case.width / 2.0, 0.0, 0.0],  # tragus_right
        ]
    )

    r = _rotation(case.rotate_z_deg, case.rotate_x_deg)
    t = np.asarray(case.translate)
    scale = UNIT_SCALE[case.units]
    v = (v @ r.T + t) * scale
    landmarks = (landmarks @ r.T + t) * scale

    mesh = trimesh.Trimesh(vertices=v, faces=sphere.faces, process=False)
    names = ("nasion", "tragus_left", "tragus_right")
    return mesh, {n: p.tolist() for n, p in zip(names, landmarks)}


def fingerprint(mesh: trimesh.Trimesh) -> str:
    """Хэш сгенерированного mesh: отличает «изменился генератор» от «изменился алгоритм»."""
    h = hashlib.sha256()
    h.update(np.round(mesh.vertices, 4).astype(np.float64).tobytes())
    h.update(np.asarray(mesh.faces, dtype=np.int64).tobytes())
    return h.hexdigest()[:16]


def run(case: Case) -> dict:
    """Конвейер как в сервисе: единицы → конвертация → метрики (знаменатель max)."""
    mesh, landmarks = build(case)
    detection = detect_units(mesh)
    units = detection.detected_units
    if units != ScanUnits.MM:
        mesh = convert_mesh_to_mm(mesh, units)
        landmarks = convert_landmarks_to_mm(landmarks, units)
    metrics = compute_head_metrics(
        mesh,
        nasion=landmarks["nasion"],
        tragus_left=landmarks["tragus_left"],
        tragus_right=landmarks["tragus_right"],
        cvai_denominator="max",
    )
    result = {f: metrics[f] for f in METRIC_FIELDS + TEXT_FIELDS}
    result["detected_units"] = units.value
    result["mesh_sha"] = fingerprint(build(case)[0])
    return result


def compute_all() -> dict:
    return {
        "algorithm_version": ALGORITHM_VERSION,
        "cases": {case.name: run(case) for case in CASES},
    }


def load_expected() -> dict:
    return json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument(
        "--update", action="store_true", help="перезаписать expected.json"
    )
    parser.add_argument("--export", type=Path, help="выгрузить STL случаев в папку")
    args = parser.parse_args()

    if args.export:
        args.export.mkdir(parents=True, exist_ok=True)
        for case in CASES:
            mesh, landmarks = build(case)
            mesh.export(args.export / f"{case.name}.stl")
            (args.export / f"{case.name}.landmarks.json").write_text(
                json.dumps(landmarks), encoding="utf-8"
            )
        print(f"STL и ориентиры: {args.export}")
    if args.update:
        EXPECTED_PATH.write_text(
            json.dumps(compute_all(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Обновлено: {EXPECTED_PATH}")


if __name__ == "__main__":
    main()
