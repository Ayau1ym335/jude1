"""
backend/app/core/clinical_defaults.py

Клинические значения по умолчанию для расчёта метрик головы младенца и проектирования краниального шлема.
Все числовые константы (зазоры, пороги, углы) собраны в этом модуле.
"""

# ─── Пороги краниальной асимметрии (CVAI - Cranial Vault Asymmetry Index, %) ───
CVAI_THRESHOLD_NORMAL: float = 3.5  # < 3.5% — норма
CVAI_THRESHOLD_MILD: float = 7.0  # 3.5% .. 7.0% — лёгкая степень
CVAI_THRESHOLD_MODERATE: float = 10.0  # 7.0% .. 10.0% — средняя степень
# > 10.0% — тяжёлая степень

# ─── Знаменатель CVAI (решение Q3) ───────────────────────────────────────────
# CVAI = |A − B| / знаменатель × 100 %.
#   "max" — большая диагональ (протокол CHOA), по умолчанию;
#   "min" — меньшая диагональ (прежнее поведение, algorithm_version "v0.1").
# [КЛИНИКА] Значение по умолчанию утверждается ведущим специалистом клиники.
DEFAULT_CVAI_DENOMINATOR: str = "max"
CVAI_DENOMINATORS: tuple[str, ...] = ("max", "min")

# Разница диагоналей, ниже которой направление асимметрии не указывается
# («симметрично»). [КЛИНИКА] Значение и формулировку утверждает клиника.
SYMMETRY_DIFF_THRESHOLD_MM: float = 0.5

# ─── Лимиты локальной коррекции позитива за одну операцию (решение Q8) ───────
# [КЛИНИКА] Утверждаются ведущим специалистом; клиника может изменить в протоколе.
CORRECTION_MAX_ADD_MM: float = 10.0
CORRECTION_MAX_REMOVE_MM: float = 5.0

# ─── Инженерные границы проверки скана ───────────────────────────────────────
SCAN_MIN_FACES: int = 1000  # меньше — недостаточное разрешение
SCAN_SANITY_MIN_MM: float = 50.0  # габарит после перевода в мм: меньше — не голова
SCAN_SANITY_MAX_MM: float = 5000.0  # больше — заведомо не голова

# ─── Цефалический индекс (CI - Cephalic Index, %) ─────────────────────────────
CI_REFERENCE_MIN: float = 75.0  # Долихоцефалия / брахицефалия границы
CI_REFERENCE_MAX: float = 85.0  # Нормоцефалический диапазон

# ─── Параметры сечения головы для измерения асимметрии ────────────────────────
DEFAULT_Z_MIN_MM: float = (
    20.0  # Нижняя граница поиска максимального периметра (мм от tragus)
)
DEFAULT_Z_MAX_MM: float = 60.0  # Верхняя граница поиска (мм)
DEFAULT_STEP_MM: float = 2.0  # Шаг сканирования по высоте сечения (мм)
DEFAULT_DIAG_ANGLE_DEG: float = (
    30.0  # Угол расчёта диагоналей свода черепа (30 градусов от продольной оси)
)

# ─── Порог цветовой карты асимметрии (мм) ────────────────────────────────────
ASYMMETRY_THRESHOLD_MM: float = (
    3.0  # Инженерный ориентир для цветовой шкалы на экране (±3 мм)
)

# ─── Параметры локальной коррекции объёма (сглаживания) ──────────────────────
DEFAULT_SMOOTHING_RADIUS_MM: float = 15.0  # Инженерный радиус пятна коррекции (мм)
DEFAULT_SMOOTHING_INTENSITY: float = 0.5  # Интенсивность коррекции
DEFAULT_SMOOTHING_ITERATIONS: int = 3  # Итерации лапласиана

# ─── Ориентировочные диапазоны для справки (подтвердить у клиники до исп.) ─────
CI_TENTATIVE_REFERENCE = {
    "tentative_dolicho_max": 76.0,  # % (ориентировочно, подтвердить у клиники)
    "tentative_brachy_min": 83.0,  # % (ориентировочно, подтвердить у клиники)
    "note": "Ориентировочные пороги по литературе, подтвердить у клиники до использования",
}

CVAI_TENTATIVE_REFERENCE = {
    "tentative_mild_pct": 3.5,  # % (ориентировочно, подтвердить у клиники)
    "tentative_moderate_pct": 7.0,  # % (ориентировочно, подтвердить у клиники)
    "tentative_severe_pct": 12.0,  # % (ориентировочно, подтвердить у клиники)
    "note": "Ориентировочные пороги CVAI по литературе, подтвердить у клиники до использования",
}

# ─── Возрастные ориентиры для терапии краниальным шлемом младенца ───────────
# Шлем-реформер применяется в период активного роста черепа младенца
HELMET_AGE_MIN_WEEKS: int = 12  # TODO: подтвердить у клиники (обычно от ~3 месяцев)
HELMET_AGE_MAX_WEEKS: int = 78  # TODO: подтвердить у клиники (обычно до ~18 месяцев)
HELMET_AGE_OPTIMAL_MIN_WEEKS: int = (
    16  # TODO: подтвердить у клиники (золотой стандарт от ~4 месяцев)
)
HELMET_AGE_OPTIMAL_MAX_WEEKS: int = 34  # TODO: подтвердить у клиники (до ~8 месяцев)
HELMET_AGE_MIN_MONTHS: int = 3  # TODO: подтвердить у клиники (от 3 месяцев)
HELMET_AGE_MAX_MONTHS: int = 18  # TODO: подтвердить у клиники (до 18 месяцев)

# ─── Диапазоны правдоподобия для определения единиц скана ─────────────────────
# Окружность головы младенца: 300–500 мм (норматив ВОЗ 0-18 мес)
# TODO: подтвердить у клиники — нижнюю и верхнюю границы
HEAD_CIRCUMFERENCE_MIN_MM: float = 270.0  # минимальная правдоподобная окружность (мм)
HEAD_CIRCUMFERENCE_MAX_MM: float = 560.0  # максимальная правдоподобная окружность (мм)

# Габаритная ширина головы: приблизительно diameter ≈ circumference / π
# 270 / π ≈ 86 мм, 560 / π ≈ 178 мм — используем bbox (±20% запас)
SCAN_BBOX_MIN_MM: float = 70.0  # минимальный правдоподобный bbox (мм)
SCAN_BBOX_MAX_MM: float = 220.0  # максимальный правдоподобный bbox (мм)

# Пороги для автоматического определения единиц по bbox
# bbox < UNITS_M_MAX_M → скан в метрах (типичный bbox ~ 0.10..0.18 м)
UNITS_M_THRESHOLD: float = 1.0  # bbox в исходных единицах < 1.0 → похоже на метры
# bbox в диапазоне (UNITS_MM_MIN, UNITS_MM_MAX) → уже мм
UNITS_CM_THRESHOLD: float = 30.0  # bbox < 30 в исходных единицах → возможно см

# ─── Анатомические зоны головы младенца (Head Zones) ─────────────────────────
# Зоны определяются в системе координат головы (origin = midpoint tragus, +Y = nose, +X = right, +Z = up/vertex).
# Все угловые границы заданы в градусах от оси Y (носа) в плоскости XY:
#   0° = нос (anterior), +90° = правый козелок, ±180° = затылок (posterior), -90° = левый козелок.

# Базовый уровень сечения (нижняя граница 5 периметральных зон)
DEFAULT_ZONE_SLICE_Z_MM: float = (
    20.0  # TODO: подтвердить у клиники (уровень сечения над козелками)
)

# Высота границы темени (нижняя граница зоны темени / купола черепа)
DEFAULT_ZONE_VERTEX_Z_MM: float = (
    65.0  # TODO: подтвердить у клиники (высота перехода свода в темя)
)

# Угловые границы 5 периметральных зон черепа
# 1. Лоб (forehead)
ZONE_FOREHEAD_ANGLE_MIN_DEG: float = -45.0  # TODO: подтвердить у клиники
ZONE_FOREHEAD_ANGLE_MAX_DEG: float = 45.0  # TODO: подтвердить у клиники

# 2. Висок правый (temple_right)
ZONE_TEMPLE_RIGHT_ANGLE_MIN_DEG: float = 45.0  # TODO: подтвердить у клиники
ZONE_TEMPLE_RIGHT_ANGLE_MAX_DEG: float = 110.0  # TODO: подтвердить у клиники

# 3. Затылок правый (occiput_right)
ZONE_OCCIPUT_RIGHT_ANGLE_MIN_DEG: float = 110.0  # TODO: подтвердить у клиники
ZONE_OCCIPUT_RIGHT_ANGLE_MAX_DEG: float = 180.0  # TODO: подтвердить у клиники

# 4. Затылок левый (occiput_left)
ZONE_OCCIPUT_LEFT_ANGLE_MIN_DEG: float = -180.0  # TODO: подтвердить у клиники
ZONE_OCCIPUT_LEFT_ANGLE_MAX_DEG: float = -110.0  # TODO: подтвердить у клиники

# 5. Висок левый (temple_left)
ZONE_TEMPLE_LEFT_ANGLE_MIN_DEG: float = -110.0  # TODO: подтвердить у клиники
ZONE_TEMPLE_LEFT_ANGLE_MAX_DEG: float = -45.0  # TODO: подтвердить у клиники

# Идентификаторы зон (slugs)
ZONE_NAME_FOREHEAD: str = "forehead"
ZONE_NAME_TEMPLE_LEFT: str = "temple_left"
ZONE_NAME_TEMPLE_RIGHT: str = "temple_right"
ZONE_NAME_OCCIPUT_LEFT: str = "occiput_left"
ZONE_NAME_OCCIPUT_RIGHT: str = "occiput_right"
ZONE_NAME_VERTEX: str = "vertex"

# Русские наименования для UI
ZONE_LABELS_RU: dict[str, str] = {
    ZONE_NAME_FOREHEAD: "Лоб",
    ZONE_NAME_OCCIPUT_LEFT: "Затылок Л",
    ZONE_NAME_OCCIPUT_RIGHT: "Затылок П",
    ZONE_NAME_TEMPLE_LEFT: "Висок Л",
    ZONE_NAME_TEMPLE_RIGHT: "Висок П",
    ZONE_NAME_VERTEX: "Темя",
}

# Цвета зон по умолчанию для 3D-визуализации
ZONE_COLOR_FOREHEAD: str = "#3B82F6"  # Синий (лоб)
ZONE_COLOR_TEMPLE_LEFT: str = "#10B981"  # Зелёный (висок Л)
ZONE_COLOR_TEMPLE_RIGHT: str = "#06B6D4"  # Бирюзовый (висок П)
ZONE_COLOR_OCCIPUT_LEFT: str = "#EF4444"  # Красный (затылок Л)
ZONE_COLOR_OCCIPUT_RIGHT: str = "#F97316"  # Оранжевый (затылок П)
ZONE_COLOR_VERTEX: str = "#8B5CF6"  # Фиолетовый (темя)
