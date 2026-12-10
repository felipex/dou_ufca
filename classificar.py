"""Classificação barata por regras (sem LLM). Serve para:
  1) descartar o que não é concurso/seleção/pessoal (licitações, contratos de serviço...);
  2) separar TAE x docente efetivo x substituto x visitante;
  3) puxar números de edital — base do vínculo edital → homologação → nomeação.
O LLM depois confirma/refina, mas o pipeline funciona (com menos precisão) só com estas regras.
"""
import json
import re

from db import conectar
from util import editais_no_texto

I = re.I | re.S

RE_RELEVANTE = re.compile(
    r"concurso\s+p[úu]blico|processo\s+seletivo|\bnomear\b|nomea[çc][ãa]o|professor\s+substitut|"
    r"professor\s+visitante|8\.745|torna(?:r)?\s+sem\s+efeito|aproveitamento\s+de\s+candidat",
    I,
)
RE_DESCARTE = re.compile(r"preg[ãa]o|licita[çc][ãa]o|dispensa\s+de|inexigibilidade|ata\s+de\s+registro", I)
# "Nomear ... para o cargo de Coordenador..., código CD-04" é cargo em comissão/função, não concurso.
# Só descarta se não houver nenhum sinal de concurso (a matéria pode juntar várias portarias).
RE_COMISSAO = re.compile(
    r"\b(?:CD|FG|FCC|FUC|CCE|FCE)\s*-\s*\d|cargo\s+de\s+dire[çc][ãa]o|cargo\s+em\s+comiss[ãa]o|"
    r"fun[çc][ãa]o\s+(?:gratificada|comissionada)",
    I,
)
# Seleção de alunos (mestrado, doutorado, residência...) também é "processo seletivo", mas não é de pessoal.
RE_SELECAO_ALUNOS = re.compile(
    r"mestrado|doutorado|p[óo]s-gradua[çc][ãa]o|discentes?|resid[êe]ncia\s+(?:m[ée]dica|multiprofissional)|"
    r"monitoria|alunos?\s+(?:regulares|especiais)",
    I,
)
RE_SINAL_PESSOAL = re.compile(
    r"professor|\bcargo|concurso\s+p[úu]blico|\bservidor|\bnomear\b|magist[ée]rio|8\.745|t[ée]cnico[s]?[- ]administrativ",
    I,
)
RE_SINAL_CONCURSO = re.compile(
    r"concurso\s+p[úu]blico|processo\s+seletivo\s+(?:simplificado|p[úu]blico)|classificad[oa]|habilitad[oa]|"
    r"aprovad[oa]|\bedital\b|8\.745|aproveitamento\s+de\s+candidat|professor(?:es)?\s+(?:substitut|visitante)",
    I,
)

# ordem importa: o primeiro que casar vence
TIPOS = [
    ("tornar_sem_efeito", r"torna(?:r)?\s+sem\s+efeito"),
    ("nomeacao", r"\bnomear\b|\bnomeia\b"),
    ("contratacao_substituto", r"extrato\s+de\s+contrato.{0,2000}?(substitut|visitante|8\.745)"),
    ("prorrogacao_validade", r"prorroga\w*.{0,200}validade|validade.{0,200}prorroga"),
    ("homologacao_resultado", r"homolog\w*.{0,300}resultado|resultado\s+final|homologa[çc][ãa]o"),
    ("retificacao", r"\bretifica"),
    ("edital_abertura", r"(abertura|torna\s+p[úu]blic\w+).{0,600}(inscri[çc]|concurso\s+p[úu]blico|processo\s+seletivo)"),
    ("resultado_parcial", r"\bresultado\b"),
]
TIPOS = [(t, re.compile(p, I)) for t, p in TIPOS]

PUBLICOS = {
    "docente_substituto": r"professor(?:es)?\s+substitut",
    "docente_visitante": r"professor(?:es)?\s+visitante",
    "docente_efetivo": r"magist[ée]rio\s+superior|professor(?:es)?\s+(?:adjunto|assistente|auxiliar|efetivo)|"
                       r"carreira\s+(?:do|de)\s+magist[ée]rio|docente",
    "TAE": r"t[ée]cnico[s]?[- ]administrativ|pcctae|n[íi]vel\s+de\s+classifica[çc][ãa]o|"
           r"assistente\s+em\s+administra[çc][ãa]o|t[ée]cnico\s+em\s+\w+|t[ée]cnico\s+de\s+laborat[óo]rio|"
           r"analista\s+de\s+tecnologia|auxiliar\s+em\s+administra[çc][ãa]o",
}
PUBLICOS = {k: re.compile(v, I) for k, v in PUBLICOS.items()}


def classificar(identifica: str, ementa: str, texto: str, tipo_artigo: str) -> dict:
    corpo = f"{identifica}\n{ementa}\n{texto}"
    relevante = bool(RE_RELEVANTE.search(corpo))
    if relevante and RE_DESCARTE.search(corpo[:600]) and not re.search(r"concurso|seletivo|nomear", corpo, I):
        relevante = False
    if relevante and RE_COMISSAO.search(corpo) and not RE_SINAL_CONCURSO.search(corpo):
        relevante = False
    if relevante and RE_SELECAO_ALUNOS.search(corpo[:1500]) and not RE_SINAL_PESSOAL.search(corpo):
        relevante = False
    tipo = next((t for t, rx in TIPOS if rx.search(corpo)), "outro") if relevante else None
    achados = [k for k, rx in PUBLICOS.items() if rx.search(corpo)]
    # substituto/visitante também casam "docente": prioriza o mais específico
    if {"docente_substituto", "docente_visitante"} & set(achados):
        achados = [a for a in achados if a != "docente_efetivo"]
    publico = achados[0] if len(achados) == 1 else ("misto" if achados else None)
    proprios = editais_no_texto(identifica)
    citados = [e for e in editais_no_texto(corpo) if e not in proprios]
    return {
        "relevante": int(relevante),
        "tipo_ato_regra": tipo,
        "publico_regra": publico,
        "edital_proprio": proprios[0] if proprios else None,
        "editais_citados": json.dumps(citados),
    }


def executar(db_path=None, refazer=False):
    con = conectar(db_path)
    filtro = "" if refazer else "WHERE relevante IS NULL"
    linhas = con.execute(f"SELECT chave, identifica, ementa, texto, tipo_artigo FROM materias {filtro}").fetchall()
    for r in linhas:
        c = classificar(r["identifica"] or "", r["ementa"] or "", r["texto"] or "", r["tipo_artigo"] or "")
        con.execute(
            "UPDATE materias SET relevante=?, tipo_ato_regra=?, publico_regra=?, edital_proprio=?, editais_citados=? "
            "WHERE chave=?",
            (*c.values(), r["chave"]),
        )
    con.commit()
    print(f"{len(linhas)} matérias classificadas.")
    for r in con.execute(
        "SELECT publico_regra, tipo_ato_regra, COUNT(*) n FROM materias WHERE relevante=1 "
        "GROUP BY 1,2 ORDER BY 1,2"
    ):
        print(f"  {str(r['publico_regra']):20} {str(r['tipo_ato_regra']):25} {r['n']}")
