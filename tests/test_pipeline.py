"""Teste ponta a ponta com XML sintético no formato da Base de Dados/INLABS e LLM simulado.
Rode: uv run pytest -q
"""
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import classificar
import extrair_llm
import filtrar
import vincular
from db import conectar
from extrair_llm import AtoExtraido, Pessoa
from util import editais_no_texto, info_arquivo, normaliza_ref

UFCA = "Ministério da Educação/Universidade Federal do Cariri/Pró-Reitoria de Gestão de Pessoas"


def artigo(id_, secao, data, tipo, orgao, identifica, texto):
    return f"""<xml><article id="{id_}" name="x" idOficio="1" pubName="{secao}" artType="{tipo}"
 pubDate="{data}" artClass="" artCategory="{orgao}" artSize="12" artNotes="" numberPage="10"
 pdfPage="http://pesquisa.in.gov.br/imprensa/jsp/visualiza/index.jsp?data={data}&amp;jornal=530&amp;pagina=10"
 editionNumber="85" highlightType="" highlightPriority="" highlight="" highlightimage="" highlightimagename=""
 idMateria="9{id_}"><body><Identifica><![CDATA[{identifica}]]></Identifica><Data><![CDATA[]]></Data>
 <Ementa><![CDATA[]]></Ementa><Titulo /><SubTitulo /><Texto><![CDATA[{texto}]]></Texto></body><Midias /></article></xml>"""


def montar_zips(pasta: Path):
    s3 = {
        "a1.xml": artigo(1, "DO3", "03/05/2019", "Edital", UFCA, "EDITAL Nº 12, DE 2 DE MAIO DE 2019",
                         "<p>O REITOR DA UNIVERSIDADE FEDERAL DO CARIRI torna pública a abertura de inscrições para o "
                         "Concurso Público de provas para cargos Técnico-Administrativos em Educação: "
                         "Assistente em Administração (2 vagas).</p>"),
        "a2.xml": artigo(2, "DO3", "10/08/2019", "Edital", UFCA, "EDITAL Nº 30, DE 9 DE AGOSTO DE 2019",
                         "<p>Homologar o resultado final do concurso público regido pelo Edital nº 12/2019.</p>"
                         "<p>Assistente em Administração: 1º MARIA DA SILVA; 2º JOSÉ SOUZA</p>"),
        "a3.xml": artigo(3, "DO3", "10/08/2019", "Edital", "Ministério da Educação/Universidade Federal do Ceará",
                         "EDITAL Nº 99, DE 9 DE AGOSTO DE 2019", "<p>Concurso público UFC.</p>"),
        "a4.xml": artigo(4, "DO3", "12/08/2019", "Aviso", UFCA, "AVISO DE LICITAÇÃO PREGÃO Nº 5/2019",
                         "<p>Objeto: aquisição de material de limpeza.</p>"),
    }
    s2 = {
        "b1.xml": artigo(5, "DO2", "16/09/2019", "Portaria", UFCA, "PORTARIA Nº 500, DE 12 DE SETEMBRO DE 2019",
                         "<p>Nomear MARIA DA SILVA, classificada em 1º lugar no concurso público, Edital nº 12/2019, "
                         "homologado pelo Edital nº 30/2019, para o cargo de Assistente em Administração.</p>"),
    }
    for nome, conteudo in (("S03082019.zip", s3), ("S02092019.zip", s2)):
        with zipfile.ZipFile(pasta / nome, "w") as zf:
            for arq, xml in conteudo.items():
                zf.writestr(arq, xml.encode("utf-8"))


class LLMFalso:
    """Devolve o que um LLM devolveria, para testar o resto do pipeline sem chamar API."""
    modelo = "falso"

    def chamar(self, prompt: str) -> AtoExtraido:
        if "EDITAL Nº 30" in prompt:
            return AtoExtraido(tipo_ato="homologacao_resultado", publico="TAE", edital_proprio="30/2019",
                               editais_referenciados=["12/2019"], cargos=["Assistente em Administração"],
                               pessoas=[Pessoa(nome="MARIA DA SILVA", cargo="Assistente em Administração", classificacao=1),
                                        Pessoa(nome="JOSÉ SOUZA", cargo="Assistente em Administração", classificacao=2)],
                               resumo="Homologação")
        if "PORTARIA Nº 500" in prompt:
            return AtoExtraido(tipo_ato="nomeacao", publico="TAE", editais_referenciados=["12/2019", "30/2019"],
                               pessoas=[Pessoa(nome="Maria da Silva", cargo="Assistente em Administração",
                                               documento_ato="Portaria 500/2019")], resumo="Nomeação")
        return AtoExtraido(tipo_ato="edital_abertura", publico="TAE", edital_proprio="12/2019",
                           cargos=["Assistente em Administração"], vagas_total=2, resumo="Abertura")


def test_utilidades():
    assert info_arquivo("S03112026_Atualizado171929.zip") == ("S03", 2026, 11)
    assert info_arquivo("2026-12-10-DO2.zip") == ("S02", 2026, 12)
    assert editais_no_texto("EDITAL Nº 12, DE 2 DE MAIO DE 2019 ... Edital n.º 5/2019/PROGEP") == ["012/2019", "005/2019"]
    assert normaliza_ref("12/2019") == "012/2019"
    assert normaliza_ref("Edital nº 7, de 1º de março de 2021") == "007/2021"


def test_ponta_a_ponta(tmp_path):
    montar_zips(tmp_path)
    db = tmp_path / "t.db"
    filtrar.executar((2014, 1), (2026, 12), ("S02", "S03"), tmp_path, db_path=db)
    con = conectar(db)
    assert con.execute("SELECT COUNT(*) FROM materias").fetchone()[0] == 4  # UFC fica de fora

    classificar.executar(db_path=db)
    rel = {r["identifica"][:12]: (r["relevante"], r["tipo_ato_regra"], r["publico_regra"])
           for r in con.execute("SELECT * FROM materias")}
    assert rel["AVISO DE LIC"][0] == 0
    assert rel["EDITAL Nº 12"] == (1, "edital_abertura", "TAE")
    assert rel["EDITAL Nº 30"][1] == "homologacao_resultado"
    assert rel["PORTARIA Nº "][1] == "nomeacao"

    extrair_llm.executar(provedor=LLMFalso(), publico="TAE", db_path=db, workers=1)
    tab = vincular.executar(db_path=db, saida=tmp_path / "saida")
    cruz = tab["aprovados_x_nomeacao"].set_index("nome")
    assert bool(cruz.loc["MARIA DA SILVA", "nomeado_ou_contratado"]) is True
    assert bool(cruz.loc["JOSÉ SOUZA", "nomeado_ou_contratado"]) is False
    conc = tab["concursos"]
    assert len(conc) == 1 and conc.iloc[0]["edital_abertura"] == "012/2019" and conc.iloc[0]["n_nomeados"] == 1
    assert (tmp_path / "saida" / "ufca_concursos.xlsx").exists()


def test_fatiamento():
    texto = "\n".join(f"{i}º FULANO {i}" for i in range(1, 5000))
    partes = extrair_llm.fatiar(texto, limite=10_000)
    assert len(partes) > 1 and all(len(p) < 13_000 for p in partes)
