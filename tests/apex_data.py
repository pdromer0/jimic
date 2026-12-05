"""Datos fijos e inventados con la forma de la API de APEX (`api/v1`), y ayudas para escribirlos.

Ningún valor es real: solo la forma de los ficheros (notas del #62). Viven aquí, en Python, y no
en `tests/data/`: esa carpeta es el disparador del módulo `datos-de-referencia`.
"""

import copy
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from jimic.tools.apex_schema import ApexData, ApexSnapshot, build_snapshot, file_name

MADRID = ZoneInfo("Europe/Madrid")


def _day(fecha: str, titulo: str, tipo: str, strength: bool, foco: str, bloques) -> dict:
    return {
        "fecha": fecha,
        "fecha_corta": "inventada",
        "tipo": tipo,
        "es_fuerza": strength,
        "titulo": titulo,
        "foco": foco,
        "bloques": bloques,
    }


def _block(nombre: str, *ejercicios: str) -> dict:
    return {
        "nombre": nombre,
        "ejercicios": [
            {
                "nombre": e,
                "setup": "Ficha zq1",
                "ejecucion": "Ficha zq2",
                "errores": ["Ficha zq3"],
                "prescripcion": {"series": 3, "reps": "zq4"},
            }
            for e in ejercicios
        ],
    }


def _filler(fecha: str, titulo: str, tipo: str, strength: bool) -> dict:
    """A day of a filler week, as the real API writes it: `bloques` null and no `foco`."""
    return {"fecha": fecha, "tipo": tipo, "es_fuerza": strength, "titulo": titulo, "bloques": None}


INVENTED_API: dict = {
    "manifiesto": {
        "_nota": "inventado",
        "esquema": "apex.api/v1",
        "version": 1,
        "generado": "2030-01-06T22:14:05",
        "ficheros": {
            file_name(part): {"bytes": 1, "sha256": f"inventado-{part}-1", "esquema": f"{part}/1"}
            for part in ("plan", "ejecutado", "objetivos", "biometria", "nutricion")
        },
    },
    "plan": {
        "esquema": "plan/1",
        "hoy": "2030-01-06",
        "dia_hoy": {"fecha": "2030-01-06", "titulo": "Descanso"},
        "semanas": [
            {
                "n": 1,
                "desde": "2030-01-02",
                "hasta": "2030-01-06",
                "plantilla": False,
                "dias": [
                    _day("2030-01-02", "Tracción · fuerza", "sup", True, "Espalda", []),
                    _day("2030-01-04", "Pierna · fuerza", "inf", True, "Sentadilla", []),
                    _day("2030-01-06", "Descanso", "descanso", False, "Recuperar", None),
                ],
            },
            {
                "n": 2,
                "desde": "2030-01-07",
                "hasta": "2030-01-13",
                "plantilla": False,
                "_nota": "semana cerrada",
                "dias": [
                    _day(
                        "2030-01-07",
                        "Empuje · fuerza",
                        "sup",
                        True,
                        "Empuje horizontal",
                        [
                            _block("Bloque A", "Press inventado", "Fondos inventados"),
                            _block("Bloque B", "Elevaciones inventadas"),
                        ],
                    ),
                    _day("2030-01-08", "Movilidad", "movilidad", False, "Cadera", []),
                    _day("2030-01-09", "Tracción · fuerza", "sup", True, "Espalda", []),
                    _day("2030-01-10", "Cardio suave", "cardio", False, "Zona 2", []),
                    _day("2030-01-11", "Pierna · fuerza", "inf", True, "Sentadilla", []),
                    # Sin el sábado 12: ese día no hay entreno previsto.
                    _day("2030-01-13", "Paseo largo", "cardio", False, "Caminar", []),
                ],
            },
            {
                "n": 3,
                "desde": "2030-01-14",
                "hasta": "2030-01-20",
                "plantilla": True,
                "dias": [
                    _filler("2030-01-14", "Empuje · fuerza", "sup", True),
                    _filler("2030-01-15", "Movilidad", "movilidad", False),
                    # Sin el miércoles 16.
                    _filler("2030-01-17", "Pierna · fuerza", "inf", True),
                ],
            },
        ],
    },
    "ejecutado": {
        "esquema": "ejecutado/1",
        "sesiones": [
            {
                "fecha": "2030-01-06",
                "tipo": "fuerza",
                "nombre": "Pierna A",
                "duracion_min": 62.0,
                "fuente": "inventada",
                "ejercicios": [],
            }
        ],
    },
    "objetivos": {
        "esquema": "objetivos/1",
        "objetivos": [
            {
                "id": "obj_fuerza",
                "nombre": "Subir la fuerza",
                "descripcion": "Ganar fuerza en las básicas",
                "meta": "Sentadilla 100 kg",
                "prioridad": 1,
                "estado": "en curso",
                "veto": "inventado",
                "progreso_pct": 40,
                "tabla_hitos": [],
            },
            {
                "id": "obj_pasos",
                "nombre": "Moverse más",
                "descripcion": "Caminar más cada día",
                "meta": "8000 pasos de media",
                "prioridad": 2,
                "estado": "en curso",
            },
            {
                "id": "obj_viejo",
                "nombre": "Un objetivo cumplido",
                "descripcion": "Ya no cuenta",
                "meta": "Nada",
                "prioridad": 0,
                "estado": "cumplido",
            },
        ],
    },
    "biometria": {
        "esquema": "biometria/1",
        "series": {
            "sueno_horas": [{"fecha": "2030-01-06", "valor": 6.5, "fuente": "inventada"}],
            "peso": [{"fecha": "2030-01-02", "valor": 70.0, "fuente": "inventada"}],
        },
    },
}
"""La API generada el domingo 2030-01-06 a las 22:14. El lunes 7 toca «Empuje · fuerza» (S2,
cerrada); el martes 8, «Movilidad»; la S1 es corta (miércoles 2 a domingo 6) y la S3, de relleno
(`plantilla`). El último entreno hecho es del domingo 6."""

SECRET_WORKOUT = "Zq7 Remo inventado"
SECRET_VALUE = 6.1375
SECRET_EXERCISE = "Zq8 Ejercicio inventado"
"""Un título, un valor y un ejercicio que no pueden aparecer en ningún log."""


def invented() -> dict:
    """A copy of `INVENTED_API` that a test can change."""
    return copy.deepcopy(INVENTED_API)


def invented_with_secrets() -> dict:
    """The invented API with a workout title, a biometric value and an exercise easy to find."""
    data = invented()
    data["ejecutado"]["sesiones"][0]["nombre"] = SECRET_WORKOUT
    data["biometria"]["series"]["sueno_horas"][0]["valor"] = SECRET_VALUE
    data["plan"]["semanas"][1]["dias"][0]["bloques"][0]["ejercicios"][0]["nombre"] = SECRET_EXERCISE
    return data


def madrid(moment: str) -> datetime:
    """`"2030-01-07 09:00"` as a moment in Madrid."""
    return datetime.fromisoformat(moment).replace(tzinfo=MADRID)


def write_part(folder: Path, part: str, content: object) -> Path:
    path = folder / file_name(part)
    path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return path


def write_api(folder: Path, data: dict) -> Path:
    """Each part of `data` as its file in `folder` (created if needed)."""
    folder.mkdir(parents=True, exist_ok=True)
    for part, content in data.items():
        write_part(folder, part, content)
    return folder


def invented_snapshot(now: str = "2030-01-07 09:00", data: dict | None = None) -> ApexSnapshot:
    """The snapshot of the invented API (or of `data`) at `now`, for the tests of what reads
    APEX."""
    document = INVENTED_API if data is None else data
    return build_snapshot(ApexData.model_validate(document), madrid(now), MADRID)


class FixedApexReader:
    """The third implementation of the reader: it returns a snapshot given at the start."""

    def __init__(self, snapshot: ApexSnapshot | None = None) -> None:
        self._snapshot = snapshot if snapshot is not None else invented_snapshot()

    def read_today(self) -> ApexSnapshot:
        return self._snapshot
