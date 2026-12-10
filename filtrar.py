"""Etapa pesada: varre cada ZIP em streaming e guarda no SQLite só as matérias da UFCA.

- Cada ZIP é lido membro a membro (nada é extraído para o disco).
- Pré-filtro em bytes ("cariri"/"ufca") evita parsear 99% dos XMLs.
- Checkpoint por arquivo: rodar de novo pula o que já foi processado.
- --apagar-zips remove cada ZIP depois de processado (economiza disco).
"""
import io
import re
import zipfile
from datetime import datetime
from pathlib import Path

from lxml import etree

import config
from db import conectar
from util import html_para_texto, info_arquivo, no_periodo

RE_ORGAO = re.compile(config.PADRAO_ORGAO, re.I)
RE_TEXTO = re.compile(config.PADRAO_TEXTO, re.I)
PARSER = etree.XMLParser(recover=True, huge_tree=True, resolve_entities=False, no_network=True)


def _xmls_do_zip(zf: zipfile.ZipFile):
    for info in zf.infolist():
        nome = info.filename.lower()
        if nome.endswith(".xml"):
            yield info.filename, zf.read(info)
        elif nome.endswith(".zip"):  # zips aninhados, por garantia
            with zipfile.ZipFile(io.BytesIO(zf.read(info))) as interno:
                yield from _xmls_do_zip(interno)


def _filho(el, nome: str) -> str:
    """Texto do primeiro descendente com a tag `nome` (case-insensitive)."""
    alvo = nome.lower()
    for d in el.iter():
        if isinstance(d.tag, str) and d.tag.lower() == alvo:
            return (d.text or "").strip()
    return ""


def _data_iso(d: str) -> str:
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(d.strip(), fmt).date().isoformat()
        except (ValueError, AttributeError):
            pass
    return d or ""


def artigos_ufca(xml_bytes: bytes):
    """Gera dicts das matérias do XML que mencionam a UFCA."""
    minus = xml_bytes.lower()
    if not any(b in minus for b in config.BYTES_PREFILTRO):
        return
    raiz = etree.fromstring(xml_bytes, PARSER)
    if raiz is None:
        return
    for art in raiz.iter():
        if not (isinstance(art.tag, str) and art.tag.lower() == "article"):
            continue
        a = {k.lower(): v for k, v in art.attrib.items()}
        orgao = a.get("artcategory", "")
        identifica, ementa = _filho(art, "Identifica"), _filho(art, "Ementa")
        texto_html = _filho(art, "Texto")
        texto = html_para_texto(texto_html)
        emissor = bool(RE_ORGAO.search(orgao))
        if not (emissor or RE_TEXTO.search(identifica) or RE_TEXTO.search(texto)):
            continue
        id_mat = a.get("idmateria") or ""
        id_art = a.get("id") or ""
        secao = a.get("pubname", "")
        yield {
            "chave": f"{secao}:{id_mat or id_art}",
            "id_materia": id_mat,
            "id_artigo": id_art,
            "secao": secao,
            "data_pub": _data_iso(a.get("pubdate", "")),
            "edicao": a.get("editionnumber", ""),
            "tipo_artigo": a.get("arttype", ""),
            "orgao": orgao,
            "emissor_ufca": int(emissor),
            "identifica": identifica,
            "ementa": ementa,
            "texto": texto,
            "texto_html": texto_html,
            "url_pdf": a.get("pdfpage", ""),
        }


COLS = ["chave", "id_materia", "id_artigo", "secao", "data_pub", "edicao", "tipo_artigo", "orgao",
        "emissor_ufca", "identifica", "ementa", "texto", "texto_html", "url_pdf", "arquivo_origem"]
SQL_UPSERT = (
    f"INSERT INTO materias ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))}) "
    "ON CONFLICT(chave) DO UPDATE SET " + ",".join(f"{c}=excluded.{c}" for c in COLS[1:])
)


def processar_zip(caminho: Path, con) -> int:
    n = 0
    with zipfile.ZipFile(caminho) as zf:
        for _nome, xml in _xmls_do_zip(zf):
            for art in artigos_ufca(xml):
                art["arquivo_origem"] = caminho.name
                con.execute(SQL_UPSERT, [art[c] for c in COLS])
                n += 1
    con.execute(
        "INSERT OR REPLACE INTO arquivos_processados VALUES (?,?,?,?)",
        (caminho.name, caminho.stat().st_size, n, datetime.now().isoformat(timespec="seconds")),
    )
    con.commit()
    return n


def executar(de, ate, secoes, origem: Path = config.DIR_ZIPS, db_path=None, apagar_zips=False):
    con = conectar(db_path)
    feitos = {r["arquivo"]: r["tamanho"] for r in con.execute("SELECT arquivo, tamanho FROM arquivos_processados")}
    arquivos = []
    for p in sorted(Path(origem).glob("*.zip")):
        info = info_arquivo(p.name)
        if info and info[0] in secoes and no_periodo(info[1], info[2], de, ate):
            arquivos.append(p)
    print(f"{len(arquivos)} ZIPs no período em {origem}")
    total = 0
    for p in arquivos:
        if feitos.get(p.name) == p.stat().st_size:
            continue
        try:
            n = processar_zip(p, con)
        except zipfile.BadZipFile:
            print(f"  ! ZIP corrompido: {p.name} (apague e baixe de novo)")
            continue
        total += n
        print(f"  {p.name}: {n} matérias UFCA")
        if apagar_zips:
            p.unlink()
    print(f"Total novo: {total}. Na base: {con.execute('SELECT COUNT(*) FROM materias').fetchone()[0]}")


def importar_jsonl(arquivos, db_path=None) -> int:
    """Importa matérias recortadas dos PDFs por baixar_pdf.py --recortar (um JSON por linha).
    Pula a matéria se o XML do mesmo dia/seção já trouxe uma com a mesma identificação (XML é melhor)."""
    import json

    con = conectar(db_path)
    norm = lambda s: re.sub(r"\W+", "", (s or "").upper())
    xml = {(r["data_pub"], r["secao"].rstrip("E"), norm(r["identifica"]))
           for r in con.execute("SELECT data_pub, secao, identifica FROM materias WHERE chave NOT LIKE 'pdf:%'")}
    novas = puladas = 0
    for arq in arquivos:
        for linha in Path(arq).read_text(encoding="utf-8").splitlines():
            if not linha.strip():
                continue
            m = json.loads(linha)
            if (m["data_pub"], m["secao"].rstrip("E"), norm(m["identifica"])) in xml:
                puladas += 1
                continue
            con.execute(SQL_UPSERT, [m.get(c) for c in COLS])
            novas += 1
        con.execute("INSERT OR REPLACE INTO arquivos_processados VALUES (?,?,?,?)",
                    (Path(arq).name, Path(arq).stat().st_size, novas, datetime.now().isoformat(timespec="seconds")))
    con.commit()
    print(f"{novas} matérias importadas dos PDFs, {puladas} puladas (já vieram do XML). "
          f"Na base: {con.execute('SELECT COUNT(*) FROM materias').fetchone()[0]}")
    return novas
