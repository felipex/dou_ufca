"""Esquema SQLite. Uma linha por matéria do DOU que menciona a UFCA."""
import sqlite3
from pathlib import Path

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS materias (
    chave            TEXT PRIMARY KEY,   -- idMateria (ou id do artigo) + seção
    id_materia       TEXT,
    id_artigo        TEXT,
    secao            TEXT,               -- DO2, DO3, DO2E...
    data_pub         TEXT,               -- AAAA-MM-DD
    edicao           TEXT,
    tipo_artigo      TEXT,               -- artType: Edital, Portaria, Extrato de Contrato...
    orgao            TEXT,               -- artCategory
    emissor_ufca     INTEGER,            -- 1 se artCategory é da UFCA
    identifica       TEXT,               -- ex.: "EDITAL Nº 12, DE 2 DE MAIO DE 2019"
    ementa           TEXT,
    texto            TEXT,               -- texto puro
    texto_html       TEXT,
    url_pdf          TEXT,
    arquivo_origem   TEXT,
    -- preenchidos por classificar.py (regras)
    relevante        INTEGER,
    tipo_ato_regra   TEXT,
    publico_regra    TEXT,
    edital_proprio   TEXT,
    editais_citados  TEXT               -- JSON
);
CREATE INDEX IF NOT EXISTS ix_materias_data ON materias(data_pub);
CREATE INDEX IF NOT EXISTS ix_materias_rel ON materias(relevante, publico_regra);

CREATE TABLE IF NOT EXISTS arquivos_processados (
    arquivo        TEXT PRIMARY KEY,
    tamanho        INTEGER,
    materias_ufca  INTEGER,
    processado_em  TEXT
);

CREATE TABLE IF NOT EXISTS extracoes (
    chave      TEXT PRIMARY KEY REFERENCES materias(chave),
    modelo     TEXT,
    resposta   TEXT,     -- JSON validado (AtoExtraido)
    erro       TEXT,
    criado_em  TEXT
);
"""


def conectar(caminho: Path | str | None = None) -> sqlite3.Connection:
    caminho = Path(caminho or config.DB_PATH)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(caminho)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con
