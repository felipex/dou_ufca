"""Liga edital de abertura → homologação → nomeação e exporta planilha/CSV.

Agrupamento: todo edital citado junto com outro na mesma matéria vai para o mesmo
"concurso" (union-find). Ex.: a homologação 030/2019 cita o 012/2019 → mesmo grupo.
Atos de nomeação/contratação não unem grupos (uma portaria junta vários concursos):
cada nomeado vai para o grupo do seu edital_concurso (ou edital_homologacao), ou do edital citado se houver só um.

Cruzamento aprovado × nomeado: matrícula SIAPE, se o aprovado já tiver; CPF (dígitos do meio)
+ nome parecido; senão nome normalizado (sem acento, maiúsculas) dentro do
mesmo grupo; se não achar, fuzzy (rapidfuzz) no grupo; por fim, nome exato em qualquer grupo.
"""
import json
from collections import defaultdict

import pandas as pd
from rapidfuzz import fuzz

import config
from db import conectar
from util import cpf_meio, normaliza_cpf, normaliza_nome, normaliza_ref, normaliza_siape

TIPOS_RESULTADO = {"homologacao_resultado", "resultado_parcial"}
TIPOS_NOMEACAO = {"nomeacao", "tornar_sem_efeito", "contratacao_substituto"}
LIMIAR_FUZZY = 92
LIMIAR_FUZZY_CPF = 70  # com os dígitos do CPF batendo, basta nome razoavelmente parecido


class UniaoBusca:
    def __init__(self):
        self.pai = {}

    def achar(self, x):
        self.pai.setdefault(x, x)
        while self.pai[x] != x:
            self.pai[x] = self.pai[self.pai[x]]
            x = self.pai[x]
        return x

    def unir(self, a, b):
        ra, rb = self.achar(a), self.achar(b)
        if ra != rb:
            # raiz = edital mais antigo (ano, número) -> costuma ser o de abertura
            chave = lambda r: (r.split("/")[1], r.split("/")[0])
            ra, rb = sorted([ra, rb], key=chave)
            self.pai[rb] = ra


def carregar_atos(con) -> list[dict]:
    atos = []
    for r in con.execute(
        "SELECT m.*, e.resposta FROM materias m LEFT JOIN extracoes e ON e.chave=m.chave "
        "WHERE m.relevante=1 ORDER BY m.data_pub"
    ):
        ext = json.loads(r["resposta"]) if r["resposta"] else {}
        refs = {normaliza_ref(x) for x in ext.get("editais_referenciados", [])}
        refs |= set(json.loads(r["editais_citados"] or "[]"))
        proprio = normaliza_ref(ext.get("edital_proprio")) or r["edital_proprio"]
        refs.discard(None)
        refs.discard(proprio)
        atos.append({
            "chave": r["chave"], "data_pub": r["data_pub"], "secao": r["secao"],
            "identifica": r["identifica"], "url_pdf": r["url_pdf"], "emissor_ufca": r["emissor_ufca"],
            "tipo_ato": ext.get("tipo_ato") or r["tipo_ato_regra"],
            "publico": ext.get("publico") or r["publico_regra"],
            "edital_proprio": proprio, "refs": sorted(refs),
            "cargos": ext.get("cargos", []), "vagas_total": ext.get("vagas_total"),
            "pessoas": ext.get("pessoas", []), "resumo": ext.get("resumo"),
            "extraido_llm": bool(ext),
        })
    return atos


def agrupar(atos: list[dict]) -> None:
    uf = UniaoBusca()
    for a in atos:
        nos = ([a["edital_proprio"]] if a["edital_proprio"] else []) + a["refs"]
        for n in nos:
            uf.achar(n)
        # Portarias de nomeação costumam juntar aprovados de vários concursos (ex.: 25 nomeações citando
        # 7 editais): unir seria fundir concursos distintos. A ligação abertura -> homologação vem dos editais.
        if a["tipo_ato"] in TIPOS_NOMEACAO:
            continue
        for n in nos[1:]:
            uf.unir(nos[0], n)
    for a in atos:
        nos = ([a["edital_proprio"]] if a["edital_proprio"] else []) + a["refs"]
        a["grupo"] = uf.achar(nos[0]) if nos else None
        if a["tipo_ato"] in TIPOS_NOMEACAO and len({uf.achar(n) for n in nos}) > 1:
            a["grupo"] = None  # cita vários concursos: o grupo é decidido por pessoa (edital_concurso)
    # pessoa com edital próprio informado vai para o grupo desse edital, se ele aparece em algum ato
    # (sem unir grupos: uma portaria pode nomear gente de concursos diferentes)
    for a in atos:
        for p in a["pessoas"]:
            # abertura primeiro; se vier sem ano (ou fora da base), o edital de homologação
            refs = [r for r in (normaliza_ref(p.get("edital_concurso")), normaliza_ref(p.get("edital_homologacao")))
                    if r and r in uf.pai]
            p["_grupo"] = uf.achar(refs[0]) if refs else a["grupo"]


def montar_tabelas(atos: list[dict]) -> dict[str, pd.DataFrame]:
    tab_atos = pd.DataFrame([{k: (", ".join(v) if isinstance(v, list) and k in ("refs", "cargos") else v)
                              for k, v in a.items() if k != "pessoas"} | {"n_pessoas": len(a["pessoas"])}
                             for a in atos])

    aprovados, nomeacoes = [], []
    for a in atos:
        for p in a["pessoas"]:
            linha = {
                "grupo": p.get("_grupo", a["grupo"]), "nome": p.get("nome"), "nome_norm": normaliza_nome(p.get("nome")),
                "siape": normaliza_siape(p.get("siape")), "cpf": normaliza_cpf(p.get("cpf")), "cargo": p.get("cargo"), "nivel_classe": p.get("nivel_classe"),
                "edital_concurso": normaliza_ref(p.get("edital_concurso")),
                "edital_homologacao": normaliza_ref(p.get("edital_homologacao")), "area_ou_lotacao": p.get("area_ou_lotacao"),
                "classificacao": p.get("classificacao"), "modalidade": p.get("modalidade"),
                "publico": a["publico"], "data_pub": a["data_pub"], "ato": a["identifica"],
                "url_pdf": a["url_pdf"], "chave": a["chave"],
            }
            if a["tipo_ato"] in TIPOS_RESULTADO:
                aprovados.append(linha | {"tipo_resultado": a["tipo_ato"]})
            elif a["tipo_ato"] in TIPOS_NOMEACAO:
                nomeacoes.append(linha | {"tipo_ato": a["tipo_ato"], "documento_ato": p.get("documento_ato")})
    df_apr = pd.DataFrame(aprovados)
    df_nom = pd.DataFrame(nomeacoes)

    # aprovados: se houver resultado parcial e homologação, fica a homologação
    if not df_apr.empty:
        df_apr["_ord"] = (df_apr["tipo_resultado"] == "homologacao_resultado").astype(int)
        df_apr = (df_apr.sort_values(["_ord", "data_pub"])
                  .drop_duplicates(["grupo", "nome_norm", "cargo"], keep="last").drop(columns="_ord"))

    cruz = cruzar(df_apr, df_nom)
    concursos = resumir_concursos(atos, df_apr, cruz)
    return {"concursos": concursos, "aprovados_x_nomeacao": cruz, "nomeacoes": df_nom,
            "aprovados": df_apr, "atos": tab_atos}


def cruzar(df_apr: pd.DataFrame, df_nom: pd.DataFrame) -> pd.DataFrame:
    if df_apr.empty:
        return df_apr
    por_grupo, por_nome, por_siape, por_cpf = (defaultdict(list) for _ in range(4))
    for _, n in df_nom.iterrows():
        por_grupo[n["grupo"]].append(n)
        por_nome[n["nome_norm"]].append(n)
        if isinstance(n.get("siape"), str):
            por_siape[n["siape"]].append(n)
        if meio := cpf_meio(n.get("cpf") if isinstance(n.get("cpf"), str) else None):
            por_cpf[meio].append(n)
    linhas = []
    for _, a in df_apr.iterrows():
        cand, metodo = [], None
        if isinstance(a.get("siape"), str):  # aprovado que já é servidor: a matrícula é mais confiável que o nome
            cand, metodo = por_siape.get(a["siape"], []), "siape"
        meio = cpf_meio(a.get("cpf") if isinstance(a.get("cpf"), str) else None)
        if not cand and meio:  # CPF (mascarado só mostra 6 dígitos): exige também nome parecido
            cand = [n for n in por_cpf.get(meio, [])
                    if fuzz.token_sort_ratio(n["nome_norm"], a["nome_norm"]) >= LIMIAR_FUZZY_CPF]
            metodo = "cpf"
        if not cand:
            cand, metodo = [n for n in por_grupo.get(a["grupo"], []) if n["nome_norm"] == a["nome_norm"]], "exato_grupo"
        if not cand:
            cand = [n for n in por_grupo.get(a["grupo"], [])
                    if fuzz.token_sort_ratio(n["nome_norm"], a["nome_norm"]) >= LIMIAR_FUZZY]
            metodo = "fuzzy_grupo"
        if not cand:
            cand, metodo = por_nome.get(a["nome_norm"], []), "exato_outro_grupo"
        noms = [c for c in cand if c["tipo_ato"] in ("nomeacao", "contratacao_substituto")]
        sem_efeito = [c for c in cand if c["tipo_ato"] == "tornar_sem_efeito"]
        prim = min(noms, key=lambda c: c["data_pub"]) if noms else None
        linhas.append(a.to_dict() | {
            "nomeado_ou_contratado": bool(noms),
            "data_nomeacao": prim["data_pub"] if prim is not None else None,
            "ato_nomeacao": prim["ato"] if prim is not None else None,
            "url_nomeacao": prim["url_pdf"] if prim is not None else None,
            "tornado_sem_efeito": bool(sem_efeito),
            "metodo_vinculo": metodo if cand else None,
        })
    return pd.DataFrame(linhas)


def resumir_concursos(atos, df_apr, cruz) -> pd.DataFrame:
    grupos = defaultdict(list)
    for a in atos:
        if a["grupo"]:
            grupos[a["grupo"]].append(a)
    linhas = []
    for g, lista in grupos.items():
        abertura = next((a for a in lista if a["tipo_ato"] == "edital_abertura"), None)
        homolog = [a for a in lista if a["tipo_ato"] == "homologacao_resultado"]
        publicos = sorted({a["publico"] for a in lista if a["publico"] and a["publico"] != "nao_se_aplica"})
        cargos = sorted({c for a in lista for c in a["cargos"]})
        sub = cruz[cruz["grupo"] == g] if not cruz.empty else cruz
        linhas.append({
            "grupo": g,
            "publico": ", ".join(publicos),
            "edital_abertura": abertura["edital_proprio"] if abertura else None,
            "data_abertura": abertura["data_pub"] if abertura else None,
            "url_abertura": abertura["url_pdf"] if abertura else None,
            "datas_homologacao": ", ".join(a["data_pub"] for a in homolog),
            "editais_do_grupo": ", ".join(sorted({a["edital_proprio"] for a in lista if a["edital_proprio"]})),
            "cargos": "; ".join(cargos)[:1000],
            "vagas_total": abertura["vagas_total"] if abertura else None,
            "n_atos": len(lista),
            "n_aprovados": len(sub),
            "n_nomeados": int(sub["nomeado_ou_contratado"].sum()) if len(sub) else 0,
        })
    return pd.DataFrame(linhas).sort_values("grupo", key=lambda s: s.str[4:] + s.str[:3]) if linhas else pd.DataFrame()


def executar(db_path=None, saida=config.DIR_SAIDA, publico=None):
    con = conectar(db_path)
    atos = carregar_atos(con)
    if publico == "docente":
        atos = [a for a in atos if (a["publico"] or "").startswith("docente") or a["publico"] in (None, "misto")]
    elif publico:
        atos = [a for a in atos if a["publico"] in (publico, None, "misto")]
    agrupar(atos)
    tabelas = montar_tabelas(atos)
    saida.mkdir(parents=True, exist_ok=True)
    sufixo = f"_{publico}" if publico else ""
    xlsx = saida / f"ufca_concursos{sufixo}.xlsx"
    with pd.ExcelWriter(xlsx) as w:
        for nome, df in tabelas.items():
            df.to_excel(w, sheet_name=nome[:31], index=False)
            df.to_csv(saida / f"{nome}{sufixo}.csv", index=False)
    print(f"Gerado {xlsx}")
    for nome, df in tabelas.items():
        print(f"  {nome}: {len(df)} linhas")
    return tabelas
