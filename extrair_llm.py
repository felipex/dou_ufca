"""Extração estruturada com LLM, só sobre as matérias relevantes (poucos milhares, não milhões).

Provedores:
  gemini      -> SDK google-genai, saída JSON garantida por response_schema (env GEMINI_API_KEY)
  openrouter  -> API compatível com OpenAI (env OPENROUTER_API_KEY)

Textos longos (homologações com centenas de nomes) são fatiados por linhas e os
resultados mesclados, para não estourar o limite de tokens de SAÍDA do modelo.
"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, ValidationError

import config
from db import conectar


class TipoAto(str, Enum):
    edital_abertura = "edital_abertura"
    retificacao = "retificacao"
    resultado_parcial = "resultado_parcial"
    homologacao_resultado = "homologacao_resultado"
    prorrogacao_validade = "prorrogacao_validade"
    nomeacao = "nomeacao"
    tornar_sem_efeito = "tornar_sem_efeito"
    contratacao_substituto = "contratacao_substituto"
    outro = "outro"


class Publico(str, Enum):
    TAE = "TAE"
    docente_efetivo = "docente_efetivo"
    docente_substituto = "docente_substituto"
    docente_visitante = "docente_visitante"
    misto = "misto"
    nao_se_aplica = "nao_se_aplica"


class Pessoa(BaseModel):
    nome: str = Field(description="Nome completo exatamente como no texto")
    cargo: str | None = Field(None, description="Cargo ou classe, ex.: 'Assistente em Administração', 'Professor do Magistério Superior'")
    area_ou_lotacao: str | None = Field(None, description="Área de conhecimento, setor ou campus")
    classificacao: int | None = Field(None, description="Posição de classificação, se houver")
    modalidade: str | None = Field(None, description="Ampla concorrência, PcD, cota racial etc., se informado")
    documento_ato: str | None = Field(None, description="Para nomeações: nº da portaria; para contratos: nº do contrato")
    siape: str | None = Field(None, description="Matrícula SIAPE, só os dígitos, se informada")
    cpf: str | None = Field(None, description="CPF exatamente como no texto, inclusive mascarado (ex.: '***.123.456-**')")
    nivel_classe: str | None = Field(None, description="Nível de classificação, classe e padrão, ex.: 'Classe D, Padrão 101', "
                                                       "'Nível E', 'Classe A, Adjunto A, Nível 1'")
    edital_concurso: str | None = Field(None, description="Edital de abertura/inscrição do concurso em que esta pessoa foi "
                                                          "aprovada, formato N/AAAA. Se o texto não trouxer o ano, deixe vazio")
    edital_homologacao: str | None = Field(None, description="Edital que homologou o resultado desse concurso, formato N/AAAA")


class AtoExtraido(BaseModel):
    tipo_ato: TipoAto
    publico: Publico
    edital_proprio: str | None = Field(None, description="Número deste ato, se for edital, no formato N/AAAA")
    editais_referenciados: list[str] = Field(default_factory=list, description="Outros editais citados, formato N/AAAA")
    cargos: list[str] = Field(default_factory=list)
    vagas_total: int | None = None
    pessoas: list[Pessoa] = Field(default_factory=list)
    resumo: str = Field(description="Uma frase descrevendo o ato")


PROMPT = """Você extrai dados de atos do Diário Oficial da União publicados pela Universidade Federal do Cariri (UFCA).
Regras:
- Use apenas o que está no texto. Não invente nomes, números ou cargos.
- tipo_ato: edital_abertura (abre concurso/seleção), retificacao, resultado_parcial, homologacao_resultado (resultado final/homologação),
  prorrogacao_validade, nomeacao (portaria que nomeia aprovado), tornar_sem_efeito (anula nomeação),
  contratacao_substituto (extrato de contrato de professor substituto/visitante, Lei 8.745/93), outro.
- publico: TAE (técnico-administrativo em educação), docente_efetivo (magistério superior), docente_substituto, docente_visitante, misto, nao_se_aplica.
- pessoas: liste TODAS as pessoas aprovadas/classificadas/nomeadas/contratadas que aparecem neste trecho, com cargo, área e classificação quando houver.
  Não liste autoridades que assinam o ato (reitor, pró-reitor), nem pessoas citadas por outro motivo: vacância,
  exoneração, aposentadoria, falecimento, redistribuição ou ocupante anterior da vaga.
  Para cada pessoa, preencha também, quando o texto informar: siape (matrícula, só dígitos), cpf (como aparece,
  mantendo os asteriscos se vier mascarado), nivel_classe
  (nível de classificação/classe/padrão do cargo), edital_concurso (edital de abertura/inscrição do concurso em que
  ELA foi aprovada) e edital_homologacao (edital que homologou esse resultado). Numa portaria com pessoas de
  concursos diferentes, cada uma recebe os seus.
- Nunca invente o ano de um edital: "Edital n. 1/UFCA/CCV/UFC" (sem ano) -> deixe o campo vazio.
- Números de edital no formato N/AAAA (ex.: "Edital nº 12, de 2 de maio de 2019" -> "12/2019").
{continua}
IDENTIFICAÇÃO: {identifica}
DATA DE PUBLICAÇÃO: {data}
TEXTO:
{texto}
"""
AVISO_TRECHO = "- ATENÇÃO: este é o trecho {i} de {n} de um ato longo; extraia as pessoas deste trecho.\n"


def fatiar(texto: str, limite: int = config.LIMITE_CHARS_POR_CHAMADA) -> list[str]:
    if len(texto) <= limite:
        return [texto]
    partes, atual = [], ""
    for linha in texto.splitlines(keepends=True):
        if len(atual) + len(linha) > limite and atual:
            partes.append(atual)
            atual = ""
        atual += linha
    if atual:
        partes.append(atual)
    cabecalho = partes[0][:2000]  # contexto do início (cargo, edital) para os trechos seguintes
    return [partes[0]] + [f"[INÍCIO DO ATO, para contexto]\n{cabecalho}\n[...]\n{p}" for p in partes[1:]]


def mesclar(resultados: list[AtoExtraido]) -> AtoExtraido:
    base = resultados[0].model_copy(deep=True)
    vistos = {(p.nome, p.cargo) for p in base.pessoas}
    for r in resultados[1:]:
        for p in r.pessoas:
            if (p.nome, p.cargo) not in vistos:
                base.pessoas.append(p)
                vistos.add((p.nome, p.cargo))
        base.cargos += [c for c in r.cargos if c not in base.cargos]
        base.editais_referenciados += [e for e in r.editais_referenciados if e not in base.editais_referenciados]
    return base


class ProvedorGemini:
    def __init__(self, modelo: str = config.GEMINI_MODEL):
        from google import genai  # uv add google-genai
        self.modelo = modelo
        self.cliente = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

    def chamar(self, prompt: str) -> AtoExtraido:
        r = self.cliente.models.generate_content(
            model=self.modelo,
            contents=prompt,
            config={"response_mime_type": "application/json", "response_schema": AtoExtraido, "temperature": 0},
        )
        return AtoExtraido.model_validate_json(r.text)


class ProvedorOpenRouter:
    def __init__(self, modelo: str = config.OPENROUTER_MODEL):
        from openai import OpenAI  # uv add openai
        self.modelo = modelo
        self.cliente = OpenAI(base_url=config.OPENROUTER_BASE_URL, api_key=os.environ.get("OPENROUTER_API_KEY"))
        self.schema = AtoExtraido.model_json_schema()

    def chamar(self, prompt: str) -> AtoExtraido:
        r = self.cliente.chat.completions.create(
            model=self.modelo,
            temperature=0,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_schema", "json_schema": {"name": "ato", "schema": self.schema}},
        )
        txt = r.choices[0].message.content.strip().removeprefix("```json").removesuffix("```")
        return AtoExtraido.model_validate_json(txt)


CHAVES = {"gemini": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY"}


def criar_provedor(nome: str, modelo: str | None = None):
    if nome not in CHAVES:
        raise ValueError(f"Provedor desconhecido: {nome!r} (use gemini ou openrouter)")
    if not os.environ.get(CHAVES[nome]):
        raise SystemExit(f"Falta {CHAVES[nome]}: preencha no arquivo .env (copie de .env.example) "
                         f"ou exporte a variável no terminal.")
    if nome == "gemini":
        return ProvedorGemini(modelo or config.GEMINI_MODEL)
    return ProvedorOpenRouter(modelo or config.OPENROUTER_MODEL)


def extrair_materia(provedor, linha, tentativas: int = 4) -> AtoExtraido:
    trechos = fatiar(linha["texto"] or "")
    resultados = []
    for i, trecho in enumerate(trechos, 1):
        aviso = AVISO_TRECHO.format(i=i, n=len(trechos)) if len(trechos) > 1 else ""
        prompt = PROMPT.format(continua=aviso, identifica=linha["identifica"], data=linha["data_pub"], texto=trecho)
        for t in range(tentativas):
            try:
                resultados.append(provedor.chamar(prompt))
                break
            except ValidationError:
                if t == tentativas - 1:
                    raise
            except Exception:  # rate limit / rede: backoff exponencial
                if t == tentativas - 1:
                    raise
                time.sleep(2 ** (t + 1))
    return mesclar(resultados)


def executar(provedor_nome=config.LLM_PROVEDOR, modelo=None, publico=None, de=None, ate=None,
             limite=None, workers=config.EXTRAIR_WORKERS, refazer_erros=False, db_path=None, provedor=None,
             refazer=False):
    """publico: filtra por classificação de regras ('TAE', 'docente' = efetivo+substituto+visitante, ...)."""
    con = conectar(db_path)
    provedor = provedor or criar_provedor(provedor_nome, modelo)
    nome_modelo = getattr(provedor, "modelo", provedor_nome)
    where = ["m.relevante = 1"]
    params: list = []
    if refazer:
        pass  # todas as matérias do filtro, inclusive as já extraídas (ex.: depois de mudar o prompt/esquema)
    elif refazer_erros:
        where.append("(e.chave IS NULL OR e.erro IS NOT NULL)")
    else:
        where.append("e.chave IS NULL")
    if publico == "docente":
        where.append("(m.publico_regra LIKE 'docente%' OR m.publico_regra = 'misto' OR m.publico_regra IS NULL)")
    elif publico:
        where.append("(m.publico_regra = ? OR m.publico_regra = 'misto' OR m.publico_regra IS NULL)")
        params.append(publico)
    if de:
        where.append("m.data_pub >= ?")
        params.append(f"{de[0]:04d}-{de[1]:02d}-01")
    if ate:
        where.append("m.data_pub <= ?")
        params.append(f"{ate[0]:04d}-{ate[1]:02d}-31")
    sql = (f"SELECT m.* FROM materias m LEFT JOIN extracoes e ON e.chave = m.chave "
           f"WHERE {' AND '.join(where)} ORDER BY m.data_pub")
    if limite:
        sql += f" LIMIT {int(limite)}"
    linhas = con.execute(sql, params).fetchall()
    print(f"{len(linhas)} matérias para extrair com {nome_modelo}")

    ok = erro = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futuros = {pool.submit(extrair_materia, provedor, l): l["chave"] for l in linhas}
        for f in as_completed(futuros):
            chave = futuros[f]
            agora = datetime.now().isoformat(timespec="seconds")
            try:
                ato = f.result()
                con.execute("INSERT OR REPLACE INTO extracoes VALUES (?,?,?,?,?)",
                            (chave, nome_modelo, ato.model_dump_json(), None, agora))
                ok += 1
            except Exception as e:  # registra e segue; rode de novo com --refazer-erros
                con.execute("INSERT OR REPLACE INTO extracoes VALUES (?,?,?,?,?)",
                            (chave, nome_modelo, None, f"{type(e).__name__}: {e}"[:2000], agora))
                erro += 1
            if (ok + erro) % 20 == 0:
                con.commit()
                print(f"  {ok + erro}/{len(linhas)} (erros: {erro})")
    con.commit()
    print(f"Concluído: {ok} ok, {erro} com erro.")
