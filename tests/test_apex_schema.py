"""El contrato de la API de APEX y la foto del día: qué se valida, qué se ignora y qué sale."""

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from apex_data import (
    MADRID,
    SECRET_EXERCISE,
    SECRET_VALUE,
    SECRET_WORKOUT,
    invented,
    invented_with_secrets,
    madrid,
)
from pydantic import ValidationError

from jimic.tools.apex_schema import (
    AGENT_ONLY,
    ApexData,
    ApexSnapshot,
    PlanFile,
    TodayWorkout,
    build_snapshot,
    parse_part,
)


def snapshot_of(data: dict, now: str = "2030-01-07 09:00") -> ApexSnapshot:
    return build_snapshot(ApexData.model_validate(data), madrid(now), MADRID)


def with_sessions(dates: list[str]) -> dict:
    data = invented()
    data["ejecutado"]["sesiones"] = [
        {"fecha": d, "tipo": "fuerza", "nombre": "Sesión", "duracion_min": 30} for d in dates
    ]
    return data


def planned(data: dict, today: str) -> tuple:
    foto = snapshot_of(data, f"{today} 09:00")
    return foto.planned_today, foto.planned_today_provisional, foto.planned_today_unknown


# --- El entreno de un día, por su fecha ------------------------------------------------------


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        ("2030-01-07", ("Empuje · fuerza", None, None)),  # lunes, primer día de S2
        ("2030-01-13", ("Paseo largo", None, None)),  # domingo, último día de S2
        ("2030-01-02", ("Tracción · fuerza", None, None)),  # primer día de S1, la corta
        ("2030-01-06", ("Descanso", None, None)),  # último día de S1
        ("2030-01-12", (None, None, None)),  # sábado que falta en S2: sin entreno
        ("2030-01-14", ("Empuje · fuerza", True, None)),  # S3, de relleno: provisional
        ("2030-01-16", (None, True, None)),  # falta en S3: sin entreno, provisional
        ("2030-01-20", (None, True, None)),  # último día de S3, sin día
        ("2030-01-21", (None, None, True)),  # después de todas las semanas: desconocido
        ("2030-01-01", (None, None, True)),  # antes de todas las semanas
    ],
)
def test_el_entreno_de_cada_dia_sale_de_su_semana_por_desde_y_hasta(today, expected):
    """Pilla contar semanas desde el inicio (versión 6: el lunes 7 caería en S1, la corta), no
    mirar `plantilla` (versión 2) y dar «sin entreno» fuera de las semanas."""
    assert planned(invented(), today) == expected


def test_hoy_y_manana_salen_por_fecha_aunque_el_plan_se_generara_ayer():
    """Criterio del issue: `plan.json` del domingo 6 (`dia_hoy` del 6) y hoy lunes 7. Pilla usar
    `dia_hoy` (versión 1), que daría el descanso del domingo."""
    foto = snapshot_of(invented())
    assert (foto.planned_today, foto.planned_tomorrow) == ("Empuje · fuerza", "Movilidad")
    assert not foto.planned_tomorrow_provisional
    assert not foto.planned_tomorrow_unknown


@pytest.mark.parametrize(
    ("today", "tomorrow", "provisional", "unknown"),
    [
        ("2030-01-12", "Paseo largo", False, False),
        ("2030-01-13", "Empuje · fuerza", True, False),  # el lunes 14 es de S3
        ("2030-01-15", None, True, False),  # el 16 falta en S3
        ("2030-01-20", None, False, True),  # el 21 no está en ninguna semana
    ],
)
def test_el_entreno_de_manana_con_su_marca_y_su_desconocido(today, tomorrow, provisional, unknown):
    foto = snapshot_of(invented(), f"{today} 21:00")
    assert (
        foto.planned_tomorrow,
        foto.planned_tomorrow_provisional,
        foto.planned_tomorrow_unknown,
    ) == (tomorrow, provisional, unknown)


def test_una_fecha_repetida_gana_la_primera_del_fichero():
    data = invented()
    week = data["plan"]["semanas"][1]
    week["dias"].insert(1, week["dias"][0] | {"titulo": "Otro lunes"})
    data["plan"]["semanas"].insert(0, week | {"plantilla": True, "dias": []})
    # La primera semana que contiene el lunes no tiene días: sin entreno, provisional.
    assert planned(data, "2030-01-07") == (None, True, None)
    del data["plan"]["semanas"][0]
    assert planned(data, "2030-01-07") == ("Empuje · fuerza", None, None)


def test_el_dia_se_cuenta_en_la_zona_de_la_configuracion_y_no_en_utc():
    """A las 23:30 UTC del lunes 7 ya es martes 8 en Madrid (valor a mano)."""
    now = datetime(2030, 1, 7, 23, 30, tzinfo=ZoneInfo("UTC"))
    foto = build_snapshot(ApexData.model_validate(invented()), now, MADRID)
    assert foto.planned_today == "Movilidad"


def test_sin_plan_hoy_y_manana_son_desconocidos():
    data = ApexData.model_validate(invented()).model_copy(update={"plan": None})
    foto = build_snapshot(data, madrid("2030-01-07 09:00"), MADRID)
    assert (foto.planned_today, foto.planned_today_unknown) == (None, True)
    assert foto.planned_tomorrow_unknown


# --- El detalle: lo ve Sonnet y no Haiku -----------------------------------------------------


def test_el_detalle_del_dia_lleva_fuerza_foco_y_ejercicios_por_bloque():
    detail = snapshot_of(invented()).planned_today_detail
    assert detail is not None
    assert detail.model_dump() == {
        "strength": True,
        "focus": "Empuje horizontal",
        "blocks": [
            {"name": "Bloque A", "exercises": ["Press inventado", "Fondos inventados"]},
            {"name": "Bloque B", "exercises": ["Elevaciones inventadas"]},
        ],
    }


def test_el_detalle_nunca_lleva_la_ficha_tecnica_ni_la_prescripcion():
    text = snapshot_of(invented()).to_json()
    for word in ("setup", "ejecucion", "errores", "prescripcion", "zq1", "zq2", "zq3", "zq4"):
        assert word not in text


def test_un_dia_de_relleno_sin_foco_ni_bloques_da_un_detalle_corto():
    """Como en la API real: en los días de relleno falta la clave `foco` y `bloques` es nulo."""
    detail = snapshot_of(invented(), "2030-01-14 09:00").planned_today_detail
    assert detail is not None
    assert json.loads(detail.model_dump_json(exclude_none=True)) == {"strength": True}


def test_el_detalle_solo_va_al_agente():
    """`AGENT_ONLY` es lo que quita el latido; el agente lo ve en el JSON de `to_json`."""
    assert AGENT_ONLY == {"planned_today_detail"}
    sent = json.loads(snapshot_of(invented()).to_json())
    assert sent["planned_today_detail"]["blocks"][0]["name"] == "Bloque A"


def test_el_detalle_en_texto_para_el_resumen_del_cierre():
    foto = snapshot_of(invented(), "2030-01-06 21:00")
    assert foto.planned_tomorrow_detail is not None
    assert foto.planned_tomorrow_detail.to_text() == (
        "fuerza; foco: Empuje horizontal; Bloque A: Press inventado, Fondos inventados;"
        " Bloque B: Elevaciones inventadas"
    )
    movilidad = snapshot_of(invented()).planned_tomorrow_detail
    assert movilidad is not None
    assert movilidad.to_text() == "no es de fuerza; foco: Cadera"


# --- El entreno hecho: APEX solo confirma ----------------------------------------------------


@pytest.mark.parametrize(
    ("dates", "state"),
    [
        (["2030-01-07"], TodayWorkout.TRAINED),
        (["2030-01-06", "2030-01-07"], TodayWorkout.TRAINED),
        (["2030-01-06"], TodayWorkout.PENDING_SYNC),
        (["2030-01-08"], TodayWorkout.PENDING_SYNC),  # una sesión de mañana no es de hoy
        ([], TodayWorkout.PENDING_SYNC),
    ],
)
def test_sin_sesion_de_hoy_es_pendiente_de_sincronizar_y_nunca_no_entreno(dates, state):
    """Pilla deducir «no entrenó» sin sesión (versión 3): APEX se sincroniza por la noche."""
    assert snapshot_of(with_sessions(dates)).today_workout is state


def test_el_entreno_hecho_no_depende_de_cuando_se_genero_la_api():
    """La regla 1.6-a desaparece: con la API generada anoche, una sesión de hoy es entrenado."""
    data = with_sessions(["2030-01-07"])
    data["manifiesto"]["generado"] = "2030-01-01T00:00:00"
    assert snapshot_of(data).today_workout is TodayWorkout.TRAINED


def test_sin_ejecutado_el_entreno_hecho_es_desconocido():
    data = ApexData.model_validate(invented()).model_copy(update={"ejecutado": None})
    foto = build_snapshot(data, madrid("2030-01-07 09:00"), MADRID)
    assert foto.today_workout is TodayWorkout.UNKNOWN
    assert foto.recent_workouts == []


def test_la_foto_lleva_la_hora_del_manifiesto_con_la_zona_de_la_configuracion():
    assert snapshot_of(invented()).last_sync == madrid("2030-01-06 22:14:05")


@pytest.mark.parametrize(
    ("generado", "expected"),
    [
        ("2030-01-06T22:14:05", datetime(2030, 1, 6, 22, 14, 5)),
        ("2030-01-06T22:14:05.5", datetime(2030, 1, 6, 22, 14, 5, 500000)),
        ("2030-01-06 22:14:05", datetime(2030, 1, 6, 22, 14, 5)),
    ],
)
def test_la_hora_del_manifiesto_es_iso_local(generado, expected):
    data = invented()
    data["manifiesto"]["generado"] = generado
    assert snapshot_of(data).last_sync == expected.replace(tzinfo=MADRID)


# --- Los entrenos recientes ------------------------------------------------------------------


def test_los_entrenos_recientes_son_hoy_y_los_seis_dias_anteriores_en_orden():
    """Pilla una ventana de 6 u 8 días, un entreno de mañana y un orden distinto al del tiempo."""
    dates = ["2030-01-07", "2029-12-31", "2030-01-01", "2030-01-08", "2030-01-04", "2030-01-04"]
    data = with_sessions(dates)
    for index, session in enumerate(data["ejecutado"]["sesiones"]):
        session["nombre"] = f"n{index}"
    names = [w.name for w in snapshot_of(data).recent_workouts]
    assert names == ["n2", "n4", "n5", "n0"]  # 01-01, 01-04, 01-04 (orden del fichero) y 01-07


def test_el_entreno_reciente_lleva_fecha_tipo_nombre_y_duracion():
    (workout,) = snapshot_of(invented()).recent_workouts
    assert (workout.day, workout.type, workout.name, workout.duration_min) == (
        date(2030, 1, 6),
        "fuerza",
        "Pierna A",
        62.0,
    )


# --- Los objetivos ---------------------------------------------------------------------------


def test_los_objetivos_en_curso_van_por_prioridad_y_los_empates_en_el_orden_del_fichero():
    data = invented()
    base = data["objetivos"]["objetivos"][0]
    data["objetivos"]["objetivos"] = [
        base | {"id": "c", "prioridad": 3},
        base | {"id": "paused", "prioridad": 1, "estado": "pausado"},
        base | {"id": "a", "prioridad": 2},
        base | {"id": "b", "prioridad": 2},
        base | {"id": "d", "prioridad": 10**30},
    ]
    assert [g.id for g in snapshot_of(data).goals] == ["a", "b", "c", "d"]


def test_un_objetivo_lleva_nombre_descripcion_meta_y_prioridad_y_no_el_progreso_ni_el_veto():
    first, second = snapshot_of(invented()).goals
    assert first.model_dump() == {
        "id": "obj_fuerza",
        "name": "Subir la fuerza",
        "description": "Ganar fuerza en las básicas",
        "target": "Sentadilla 100 kg",
        "priority": 1,
        "status": "en curso",
    }
    assert second.id == "obj_pasos"


# --- Los biométricos -------------------------------------------------------------------------


def with_sleep(readings: list[tuple[str, float]]) -> dict:
    data = invented()
    data["biometria"]["series"] = {"sueno_horas": [{"fecha": f, "valor": v} for f, v in readings]}
    return data


def test_la_media_de_siete_dias_divide_entre_las_lecturas_que_hay():
    """Valores a mano: dentro 7.0, 6.0 y 5.0 dan 6.0; entre 7 daría 2.57; con el 31-dic, 6.975."""
    data = with_sleep(
        [("2029-12-31", 9.9), ("2030-01-01", 7.0), ("2030-01-03", 6.0), ("2030-01-06", 5.0)]
    )
    summary = snapshot_of(data).biometrics["sueno_horas"]
    assert summary.average_7d == 6.0
    assert (summary.last_date, summary.last_value) == (date(2030, 1, 6), 5.0)


def test_una_serie_sin_datos_recientes_conserva_el_ultimo_valor_y_no_tiene_media():
    """Con hoy el 10-ene la ventana empieza el 4 y el peso del 2 queda fuera."""
    summary = snapshot_of(invented(), "2030-01-10 09:00").biometrics["peso"]
    assert summary.average_7d is None
    assert (summary.last_date, summary.last_value) == (date(2030, 1, 2), 70.0)


def test_una_media_que_se_sale_de_los_numeros_no_pasa_a_la_foto_como_infinito():
    """Dos lecturas de 1e308 son finitas, pero su suma no: la media queda vacía, el resto sale."""
    data = with_sleep([("2030-01-05", 1e308), ("2030-01-06", 1e308)])
    summary = snapshot_of(data).biometrics["sueno_horas"]
    assert summary.average_7d is None
    assert summary.last_value == 1e308


def test_una_serie_vacia_no_sale_una_nueva_si_y_la_lectura_de_manana_se_ignora():
    data = invented()
    data["biometria"]["series"]["vacia"] = []
    data["biometria"]["series"]["serie_nueva"] = [{"fecha": "2030-01-05", "valor": 1.0}]
    data["biometria"]["series"]["futura"] = [{"fecha": "2030-01-08", "valor": 1.0}]
    assert set(snapshot_of(data).biometrics) == {"sueno_horas", "peso", "serie_nueva"}


def test_dos_lecturas_del_mismo_dia_el_ultimo_valor_es_el_ultimo_del_fichero():
    data = with_sleep([("2030-01-06", 5.0), ("2030-01-06", 8.0), ("2030-01-05", 1.0)])
    assert snapshot_of(data).biometrics["sueno_horas"].last_value == 8.0


# --- El contrato -----------------------------------------------------------------------------


def mutated(path: list, value) -> dict:
    data = invented()
    target = data
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = value
    return data


S2_MONDAY = ["plan", "semanas", 1, "dias", 0]


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (["ejecutado", "sesiones", 0, "fecha"], "2030-1-6"),
        (["ejecutado", "sesiones", 0, "fecha"], "20300106"),
        (["ejecutado", "sesiones", 0, "fecha"], "٢٠٣٠-٠١-٠٦"),
        (["ejecutado", "sesiones", 0, "fecha"], "2030-02-30"),
        (["ejecutado", "sesiones", 0, "fecha"], "2030-01-06\n"),
        (["ejecutado", "sesiones", 0, "fecha"], 20300106),
        (["ejecutado", "sesiones", 0, "duracion_min"], "62"),
        (["ejecutado", "sesiones", 0, "duracion_min"], True),
        (["ejecutado", "sesiones", 0, "duracion_min"], float("nan")),
        (["ejecutado", "sesiones", 0, "duracion_min"], float("inf")),
        (["ejecutado", "sesiones", 0, "duracion_min"], 10**400),
        (["ejecutado", "sesiones", 0, "nombre"], None),
        (["ejecutado", "sesiones"], {}),
        (["objetivos", "objetivos", 0, "prioridad"], "1"),
        (["objetivos", "objetivos", 0, "prioridad"], True),
        (["objetivos", "objetivos", 0, "prioridad"], 1.0),
        (["objetivos", "objetivos", 0, "descripcion"], None),
        (["biometria", "series", "peso", 0, "valor"], "70"),
        (["manifiesto", "generado"], "2030-01-06T22:14:05+01:00"),
        (["manifiesto", "generado"], "2030-01-06T22:14"),
        (["manifiesto", "generado"], "2030-01-06"),
        (["manifiesto", "ficheros", "plan.json", "sha256"], 5),
        (["plan", "semanas", 0, "desde"], "mañana"),
        (["plan", "semanas", 0, "plantilla"], "no"),
        (["plan", "semanas", 0, "plantilla"], 0),
        ([*S2_MONDAY, "titulo"], None),
        ([*S2_MONDAY, "es_fuerza"], "sí"),
        ([*S2_MONDAY, "foco"], 3),
        ([*S2_MONDAY, "bloques"], "ninguno"),
        ([*S2_MONDAY, "bloques", 0, "ejercicios", 0, "nombre"], None),
        (["plan", "semanas"], {}),
    ],
)
def test_un_campo_usado_con_otro_tipo_rompe_el_contrato(path, value):
    """Pilla un campo usado que se acepta con otro tipo o con un formato de fecha laxo."""
    with pytest.raises(ValidationError):
        ApexData.model_validate(mutated(path, value))


@pytest.mark.parametrize("missing", ["manifiesto", "plan", "ejecutado", "objetivos", "biometria"])
def test_los_cinco_ficheros_son_obligatorios_en_el_contrato(missing):
    data = invented()
    del data[missing]
    with pytest.raises(ValidationError) as caught:
        ApexData.model_validate(data)
    assert caught.value.errors()[0]["loc"] == (missing,)


def test_lo_que_no_se_usa_puede_cambiar_sin_romper_nada():
    """Pilla un modelo que prohíbe claves desconocidas o valida campos que no lee: claves `_`,
    tipos de día y campos nuevos, la ficha técnica y la nutrición."""
    data = invented()
    data["_nota"] = "una nota"
    data["nutricion"] = {"lo": "que sea"}
    data["manifiesto"]["version"] = "dos"
    data["manifiesto"]["esquema"] = None
    data["plan"]["hoy"] = 7
    data["plan"]["_nota"] = {"x": 1}
    data["plan"]["semanas"][1]["n"] = "dos"
    data["plan"]["semanas"][1]["dias"][0]["tipo"] = "un_tipo_nuevo"
    data["plan"]["semanas"][1]["dias"][0]["campo_nuevo"] = [1]
    data["plan"]["semanas"][1]["dias"][0]["bloques"][0]["ejercicios"][0]["prescripcion"] = None
    data["ejecutado"]["sesiones"][0]["ejercicios"] = "ninguno"
    data["ejecutado"]["sesiones"][0]["fuente"] = 7
    data["objetivos"]["objetivos"][0]["veto"] = None
    data["objetivos"]["objetivos"][0]["progreso_pct"] = "mucho"
    data["biometria"]["series"]["peso"][0]["fuente"] = None
    assert snapshot_of(data) == snapshot_of(invented())


def test_un_dia_de_un_tipo_desconocido_con_menos_campos_no_rompe_nada():
    data = invented()
    data["plan"]["semanas"][1]["dias"][0] = {
        "fecha": "2030-01-07",
        "tipo": "un_tipo_nuevo",
        "titulo": "Algo nuevo",
    }
    foto = snapshot_of(data)
    assert foto.planned_today == "Algo nuevo"
    assert foto.planned_today_detail is not None
    assert json.loads(foto.planned_today_detail.model_dump_json(exclude_none=True)) == {}


def test_un_dia_sin_es_fuerza_no_se_da_por_no_de_fuerza():
    """Revisión propia: sin `es_fuerza`, ni el agente ni el resumen del cierre leen «no es de
    fuerza»; se calla lo que APEX no dice."""
    data = invented()
    del data["plan"]["semanas"][1]["dias"][1]["es_fuerza"]  # el martes 8, mañana
    foto = snapshot_of(data)
    assert foto.planned_tomorrow_detail is not None
    assert foto.planned_tomorrow_detail.strength is None
    assert foto.planned_tomorrow_detail.to_text() == "foco: Cadera"


def test_el_contrato_no_exige_una_sesion_un_objetivo_ni_una_semana():
    data = invented()
    data["ejecutado"]["sesiones"] = []
    data["objetivos"]["objetivos"] = []
    data["plan"]["semanas"] = []
    foto = snapshot_of(data)
    assert (foto.recent_workouts, foto.goals, foto.planned_today_unknown) == ([], [], True)


# --- Cada fichero por separado (`parse_part`) ------------------------------------------------


@pytest.mark.parametrize("part", ["manifiesto", "plan", "ejecutado", "objetivos", "biometria"])
def test_cada_fichero_se_valida_solo(part):
    assert not isinstance(parse_part(part, invented()[part]), str)
    assert parse_part(part, None) == "invalid_format"
    assert parse_part(part, []) == "invalid_format"


def test_un_plan_con_error_esta_a_medias_aunque_sus_semanas_valgan():
    plan = invented()["plan"]
    assert parse_part("plan", plan | {"error": "reiniciando"}) == "in_progress"
    assert parse_part("plan", {"error": {"codigo": 1}}) == "in_progress"
    assert isinstance(parse_part("plan", plan | {"error": None}), PlanFile)


@pytest.mark.parametrize(
    ("today", "in_progress"),
    [
        ("2030-01-07", True),  # hoy en una semana del fichero y sin `dia_hoy`: contradicción
        ("2030-01-20", True),
        ("2030-01-21", False),  # entre bloques: `dia_hoy` nulo es lo normal
        ("2030-01-01", False),
    ],
)
def test_dia_hoy_nulo_solo_esta_a_medias_si_hoy_cae_en_una_semana(today, in_progress):
    """Pilla tratar como a medias un `dia_hoy` nulo entre bloques (versión 10)."""
    plan = invented()["plan"]
    for document in (plan | {"dia_hoy": None}, {k: v for k, v in plan.items() if k != "dia_hoy"}):
        parsed = parse_part("plan", document)
        assert isinstance(parsed, PlanFile)
        assert parsed.in_progress(date.fromisoformat(today)) is in_progress
    full = parse_part("plan", plan)
    assert isinstance(full, PlanFile)
    assert not full.in_progress(date.fromisoformat(today))


# --- Lo que llega al modelo ------------------------------------------------------------------


def test_la_foto_con_los_datos_fijos_cabe_en_unos_pocos_cientos_de_bytes():
    """Parar si pasa de ~4 KB (notas de la 1.6)."""
    size = len(snapshot_of(invented()).to_json().encode())
    assert 0 < size < 4096


def test_el_json_de_la_foto_no_lleva_campos_vacios_ni_los_de_solo_codigo():
    sent = json.loads(snapshot_of(invented()).to_json())
    assert set(sent) == {
        "available",
        "last_sync",
        "planned_today",
        "planned_today_detail",
        "today_workout",
        "recent_workouts",
        "goals",
        "biometrics",
    }
    provisional = json.loads(snapshot_of(invented(), "2030-01-14 09:00").to_json())
    assert provisional["planned_today_provisional"] is True
    unknown = json.loads(snapshot_of(invented(), "2030-01-21 09:00").to_json())
    assert unknown["planned_today_unknown"] is True
    assert "planned_today" not in unknown


def test_el_repr_de_la_foto_no_deja_ver_entrenos_ejercicios_ni_biometricos():
    """Pilla un `logger.info("%s", foto)` que sacaría los datos personales al log."""
    foto = snapshot_of(invented_with_secrets())
    text = f"{foto!r} {foto!s}"
    for secret in (SECRET_WORKOUT, str(SECRET_VALUE), SECRET_EXERCISE, "Subir la fuerza"):
        assert secret not in text
    assert "Empuje" not in text  # tampoco el título de hoy ni el de mañana
    assert "Movilidad" not in text


def test_la_foto_de_apex_no_disponible_solo_lleva_el_codigo():
    foto = ApexSnapshot.unavailable("file_missing:plan")
    assert json.loads(foto.to_json()) == {
        "available": False,
        "unavailable_reason": "file_missing:plan",
        "recent_workouts": [],
        "goals": [],
        "biometrics": {},
    }
