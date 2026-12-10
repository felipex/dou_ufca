"""Teste ponta a ponta com XML sintético no formato da Base de Dados/INLABS e LLM simulado.
Rode: uv run pytest -q
"""
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import baixar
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
                                               documento_ato="Portaria 500/2019", siape="1.208.083",
                                               nivel_classe="Nível D", edital_concurso="Edital nº 12/2019")],
                               resumo="Nomeação")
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
    nom = tab["nomeacoes"].iloc[0]
    assert (nom["siape"], nom["nivel_classe"], nom["edital_concurso"], nom["grupo"]) == \
        ("1208083", "Nível D", "012/2019", "012/2019")
    conc = tab["concursos"]
    assert len(conc) == 1 and conc.iloc[0]["edital_abertura"] == "012/2019" and conc.iloc[0]["n_nomeados"] == 1
    assert (tmp_path / "saida" / "ufca_concursos.xlsx").exists()


def test_fatiamento():
    texto = "\n".join(f"{i}º FULANO {i}" for i in range(1, 5000))
    partes = extrair_llm.fatiar(texto, limite=10_000)
    assert len(partes) > 1 and all(len(p) < 13_000 for p in partes)


class SessaoInlabsFalsa:
    """Imita o INLABS: login põe o cookie; a página do dia lista os ZIPs; dia 3 devolve HTML no DO2."""
    LISTAS = {"2026-11-01": [], "2026-11-02": ["2026-11-02-DO1.zip", "2026-11-02-DO3.zip"],
              "2026-11-03": ["2026-11-03-DO2.zip", "2026-11-03-DO2E.zip"]}

    class Resp:
        def __init__(self, status, corpo=b"", tipo="application/zip"):
            self.status_code, self._corpo, self.headers = status, corpo, {"Content-Type": tipo}
            self.text = corpo.decode("utf-8", "ignore")

        def raise_for_status(self):
            if self.status_code >= 400:
                raise baixar.requests.HTTPError(str(self.status_code))

        def iter_content(self, _n):
            yield self._corpo

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def __init__(self):
        self.cookies, self.downloads = {}, []

    def post(self, url, data, headers, timeout):
        assert data == {"email": "a@b.c", "password": "x"}
        self.cookies["inlabs_session_cookie"] = "abc"
        return self.Resp(200, b"ok", "text/html")

    def get(self, url, params, headers, timeout, stream=False):
        assert headers["origem"] == "736372697074"
        if "dl" not in params:
            links = "".join(f'<a href="?p={params["p"]}&dl={n}">{n}</a>' for n in self.LISTAS[params["p"]])
            return self.Resp(200, f"<html>Sair {links}</html>".encode(), "text/html")
        self.downloads.append(params["dl"])
        if params["dl"] == "2026-11-03-DO2.zip":
            return self.Resp(200, b"<html>Request Rejected</html>", "text/html")
        return self.Resp(200, b"PK\x03\x04conteudo")


def test_inlabs(tmp_path):
    from datetime import date
    s = SessaoInlabsFalsa()
    baixar.executar_inlabs((2026, 11), (2026, 11), ("S02", "S03"), destino=tmp_path, sessao=s,
                           email="a@b.c", senha="x", hoje=date(2026, 11, 3))
    # só baixa o que a lista do dia oferece, nas seções pedidas (DO1 fica de fora), e não passa de "hoje"
    assert s.downloads == ["2026-11-02-DO3.zip", "2026-11-03-DO2.zip", "2026-11-03-DO2E.zip"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2026-11-02-DO3.zip", "2026-11-03-DO2E.zip"]
    assert info_arquivo("2026-11-02-DO3E.zip") == ("S03", 2026, 11)


def test_nomeacao_cargo_em_comissao_nao_e_concurso():
    comissao = ("Art. 1º Nomear a servidora FULANA, matrícula SIAPE: 1, para exercer o cargo de Coordenadora da "
                "Coordenadoria de Concursos e Processos Seletivos (CCPS), código CD-04.")
    assert classificar.classificar("PORTARIA Nº 372", "", comissao, "Portaria")["relevante"] == 0
    concurso = ("Nomear FULANA, habilitada em concurso público, Edital nº 12/2019, para o cargo de Assistente em "
                "Administração. Designar BELTRANO para a função de Chefe, código FG-01.")
    c = classificar.classificar("PORTARIA Nº 500", "", concurso, "Portaria")
    assert c["relevante"] == 1 and c["tipo_ato_regra"] == "nomeacao"


def test_vinculo_por_edital_da_pessoa_e_siape():
    from util import normaliza_siape
    assert normaliza_siape("SIAPE: 0.261.137") == "261137" and normaliza_siape(None) is None
    from util import cpf_meio, normaliza_cpf
    assert normaliza_cpf("CPF nº ***.123.456-**") == "***.123.456-**"
    assert normaliza_cpf("12345678901") == "123.456.789-01" and cpf_meio("123.456.789-01") == "456789"
    assert cpf_meio("XXX.456.789-XX") == "456789" and cpf_meio(None) is None

    def ato(chave, tipo, proprio, refs, pessoas):
        return {"chave": chave, "data_pub": "2020-01-0" + chave, "secao": "DO2", "identifica": chave, "url_pdf": "",
                "emissor_ufca": 1, "tipo_ato": tipo, "publico": "TAE", "edital_proprio": proprio, "refs": refs,
                "cargos": [], "vagas_total": None, "pessoas": pessoas, "resumo": "", "extraido_llm": True}

    atos = [
        ato("1", "homologacao_resultado", "030/2019", ["012/2019"], [{"nome": "ANA LIMA", "cargo": "X"}]),
        ato("4", "homologacao_resultado", "050/2015", ["045/2015"],
            [{"nome": "CARLOS ANTONIO PEREIRA", "cargo": "Z", "cpf": "***.456.789-**"}]),
        ato("5", "nomeacao", None, ["045/2015"],  # nome abreviado, mas CPF completo bate com o mascarado
            [{"nome": "Carlos A. Pereira", "cpf": "123.456.789-01"}]),
        ato("2", "homologacao_resultado", "040/2019", ["020/2019"],
            [{"nome": "BIA SOUSA", "cargo": "Y", "siape": "777"}]),  # aprovada que já é servidora
        # uma portaria nomeia gente dos dois concursos: cada pessoa vai para o grupo do seu edital
        ato("3", "nomeacao", None, [], [{"nome": "Ana Lima", "edital_concurso": "12/2019"},
                                        {"nome": "Beatriz Sousa", "siape": "0777", "edital_concurso": "20/2019"}]),
    ]
    vincular.agrupar(atos)
    tab = vincular.montar_tabelas(atos)
    assert sorted(tab["nomeacoes"]["grupo"]) == ["012/2019", "020/2019", "045/2015"]
    cruz = tab["aprovados_x_nomeacao"].set_index("nome")
    assert cruz.loc["ANA LIMA", "metodo_vinculo"] == "exato_grupo"
    assert cruz.loc["BIA SOUSA", "metodo_vinculo"] == "siape" and bool(cruz.loc["BIA SOUSA", "nomeado_ou_contratado"])
    assert cruz.loc["CARLOS ANTONIO PEREIRA", "metodo_vinculo"] == "cpf"
    assert tab["nomeacoes"].set_index("nome").loc["Carlos A. Pereira", "cpf"] == "123.456.789-01"


def test_selecao_de_alunos_nao_e_concurso():
    pos = ("O Colegiado do Programa de Pós-Graduação torna público o processo seletivo para o Exame de Seleção "
           "de Candidatos ao Mestrado e Doutorado. Vagas: 10. Corpo docente do programa...")
    assert classificar.classificar("EDITAL DE SELEÇÃO Nº 2", "", pos, "Edital")["relevante"] == 0
    subst = "Processo seletivo simplificado para professor substituto do curso de Mestrado em ..."
    assert classificar.classificar("EDITAL Nº 58/2026", "", subst, "Edital")["relevante"] == 1


def test_portaria_com_varios_concursos_nao_funde_grupos():
    def ato(chave, tipo, proprio, refs, pessoas=()):
        return {"chave": chave, "data_pub": "2026-08-1" + chave, "secao": "DO3", "identifica": chave, "url_pdf": "",
                "emissor_ufca": 1, "tipo_ato": tipo, "publico": "TAE", "edital_proprio": proprio, "refs": refs,
                "cargos": [], "vagas_total": None, "pessoas": list(pessoas), "resumo": "", "extraido_llm": True}

    atos = [
        ato("1", "homologacao_resultado", "044/2026", ["001/2025"]),
        ato("2", "homologacao_resultado", "045/2026", ["002/2025"]),
        ato("3", "nomeacao", None, ["001/2025", "044/2026", "002/2025", "045/2026"],
            [{"nome": "A", "edital_concurso": "44/2026"}, {"nome": "B", "edital_concurso": "02/2025"},
             # abertura sem ano (vazio) -> usa a homologação
             {"nome": "C", "edital_concurso": None, "edital_homologacao": "Edital n. 45/2026/UFCA"}]),
    ]
    vincular.agrupar(atos)
    assert atos[0]["grupo"] == "001/2025" and atos[1]["grupo"] == "002/2025"  # não fundiu
    assert atos[2]["grupo"] is None
    assert [p["_grupo"] for p in atos[2]["pessoas"]] == ["001/2025", "002/2025", "002/2025"]


def test_importar_jsonl_dos_pdfs(tmp_path):
    import json
    montar_zips(tmp_path)
    db = tmp_path / "t.db"
    filtrar.executar((2014, 1), (2026, 12), ("S02", "S03"), tmp_path, db_path=db)
    base = {"secao": "DO3", "tipo_artigo": "Edital", "orgao": UFCA, "emissor_ufca": 1, "arquivo_origem": "x.pdf"}
    jsonl = tmp_path / "ufca_pdf_2019.jsonl"
    jsonl.write_text("\n".join(json.dumps(base | r, ensure_ascii=False) for r in [
        # mesma matéria que já veio do XML (só muda caixa/pontuação): é pulada
        {"chave": "pdf:a:001", "data_pub": "2019-05-03", "identifica": "EDITAL Nº 12, de 2 de maio de 2019", "texto": "..."},
        # matéria só do PDF: entra e fica para o classificar
        {"chave": "pdf:a:002", "data_pub": "2018-05-03", "secao": "DO3E", "identifica": "EDITAL Nº 7, DE 2 DE MAIO DE 2018",
         "texto": "Concurso público para Assistente em Administração."},
    ]), encoding="utf-8")
    assert filtrar.importar_jsonl([jsonl], db_path=db) == 1
    con = conectar(db)
    assert tuple(con.execute("SELECT secao, relevante FROM materias WHERE chave='pdf:a:002'").fetchone()) == ("DO3E", None)
    classificar.executar(db_path=db)
    assert con.execute("SELECT relevante FROM materias WHERE chave='pdf:a:002'").fetchone()[0] == 1
