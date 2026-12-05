-- 0011: el aviso de una parte de APEX que no se puede leer (fix #60, decisión 161).

-- Una clase de aviso propia, `apex_part`, y no dentro de `source_down`: con una parte de APEX rota
-- varios días, el único `source_down` del día se gastaría en ella y taparía una caída posterior
-- del calendario o de Todoist. SQLite no cambia un CHECK: la tabla se rehace con sus filas.
CREATE TABLE system_notices_new (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL
        CHECK (kind IN ('api_down', 'source_down', 'apex_part', 'budget', 'config_invalid',
                        'memory_clipped')),
    period TEXT NOT NULL
        CHECK (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'
            OR period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    detail TEXT NOT NULL DEFAULT '' CHECK (detail NOT GLOB '*[^a-zA-Z0-9_:,]*'),
    detected_at TEXT NOT NULL
        CHECK (detected_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]+00:00'),
    sent_at TEXT
        CHECK (sent_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]+00:00'),
    UNIQUE (kind, period)
) STRICT;
INSERT INTO system_notices_new (id, kind, period, detail, detected_at, sent_at)
    SELECT id, kind, period, detail, detected_at, sent_at FROM system_notices;
DROP TABLE system_notices;
ALTER TABLE system_notices_new RENAME TO system_notices;
