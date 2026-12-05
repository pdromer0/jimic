"""Contrato del resumen de `/memoria` contra la API real de Anthropic: lento y a mano (H-18).

Solo corre con `JIMIC_CONTRATO=1`, con la clave y el modelo del latido del `.env` de `jimic-dev`.
Hace **una** llamada con los ficheros **inventados** de `tests/memory_data.py`: con el sitio de
antes (1024 tokens y sin esfuerzo), Haiku los gastaba pensando y no respondía. No deja nada en
ningún servicio. Imprime (`-s`) el motivo de parada, recuentos y dólares, nunca el resumen.
"""

import asyncio

import pytest
from conftest import CONTRACT
from memory_data import MARKDOWN

from jimic.execution.summary import FILES, summarize
from jimic.heartbeat.decide import build_client
from jimic.memory.personal import template
from jimic.memory.usage import cost

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not CONTRACT, reason="contrato: solo con JIMIC_CONTRATO=1"),
]


def test_el_resumen_real_vuelve_con_las_cuatro_lineas(contract_env):
    _, settings = contract_env
    texts: dict[str, str | None] = {**MARKDOWN, "intenciones.yaml": template("intenciones.yaml")}

    async def scenario():
        client = build_client(settings)
        try:
            return await summarize(client.messages.create, settings.heartbeat_model, texts)
        finally:
            await client.close()

    lines, usage = asyncio.run(scenario())
    assert usage is not None, "la API no respondió"
    dollars = cost(settings.heartbeat_model, usage)
    print(f"\nresumen: salida {usage.output_tokens} tokens, {dollars:.4f} $")
    assert lines is not None, "el resumen no vale: mira el motivo en el log (memory summary)"
    assert set(lines) == set(FILES.values())
    assert all(line.strip() for line in lines.values()), "una línea del resumen salió vacía"
