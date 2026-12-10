# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## O que é

Pipeline em Python que extrai do Diário Oficial da União (DOU) os editais, resultados/homologações e
nomeações/contratações da Universidade Federal do Cariri (UFCA), de 2014 até hoje, e cruza aprovado × nomeado.
Gerenciado com uv (`package = false`: módulos soltos na raiz, sem pacote instalável).
Código, identificadores, comentários e mensagens estão em português: mantenha esse padrão.

## Comandos

```bash
uv sync                         # cria .venv a partir de pyproject.toml/uv.lock (inclui o grupo dev: pytest)
cp .env.example .env            # só a chave do provedor de LLM usado é obrigatória
uv add pacote / uv add --dev pacote   # nova dependência: nunca use pip nem edite um requirements.txt

uv run pytest -q                                           # todos os testes (XML sintético + LLM simulado)
uv run pytest -q tests/test_pipeline.py::test_ponta_a_ponta # um teste

uv run pipeline.py baixar      --de 2014-03 --ate 2014-03   # ZIPs da Base de Dados do DOU -> dados/zips/
uv run pipeline.py baixar      --fonte inlabs --de 2026-11  # ZIPs diários do INLABS (login no .env, só ~4 meses)
uv run pipeline.py filtrar     --de 2014-03 --ate 2014-03   # ZIPs -> SQLite (só matérias da UFCA)
uv run pipeline.py classificar [--refazer]                  # regras/regex, sem LLM
uv run pipeline.py extrair     --publico TAE --limite 20 [--provedor gemini|openrouter] [--modelo X] [--refazer-erros | --refazer]
uv run pipeline.py vincular    [--publico TAE]              # -> saida/ufca_concursos[_TAE].xlsx
uv run pipeline.py tudo        --de 2014-01                 # baixar→filtrar ano a ano (apaga ZIPs) + classificar
```

`extrair` chama uma API paga: teste com `--limite` antes de rodar em volume. Não processe atos em volume
lendo-os você mesmo; isso é trabalho do Gemini/OpenRouter.

## Arquitetura

Etapas independentes, cada uma num módulo com `executar(...)`, ligadas por um único SQLite
(`dados/ufca_dou.db`, esquema em `db.py`). `pipeline.py` é só o CLI (argparse) que importa o módulo da etapa.

1. **`baixar.py`**: raspa a página de dados abertos do in.gov.br (`config.PAGINA_BASE_DADOS`) atrás dos ZIPs
   mensais `S02MMAAAA.zip`/`S03MMAAAA.zip`; se houver várias versões ("_Atualizado..."), fica a mais recente.
   Seção 2 = portarias de nomeação/"tornar sem efeito"; Seção 3 = editais, homologações, extratos de contrato.
   `--fonte inlabs` (`executar_inlabs`) loga no INLABS com `INLABS_EMAIL`/`INLABS_SENHA` e baixa dia a dia
   `AAAA-MM-DD-DO{2,3}[E].zip`. Arquivo inexistente não dá 404 (vem HTML ou "Request Rejected" do firewall), por
   isso `inlabs_listar_dia` lê antes a página do dia (`index.php?p=AAAA-MM-DD`) e só baixa o que ela lista.
   O INLABS só guarda os últimos ~4 meses.
   **`baixar_pdf.py`** (script avulso, PEP 723, sem imports do projeto: é copiado para outras máquinas) baixa os PDFs
   completos via pesquisa.in.gov.br (links assinados, obtidos dia a dia; nomes antigos `DO3_2015_03_10.pdf`, atuais
   `2026_10_20_ASSINADO_do3.pdf`) e, com `--recortar`, extrai os blocos "UNIVERSIDADE FEDERAL DO CARIRI" via
   `pdftotext -raw` (o modo padrão mistura colunas) para JSONL; `pipeline.py importar-pdf` (`filtrar.importar_jsonl`)
   grava em `materias` com chave `pdf:...`, pulando o que o XML já trouxe.
2. **`filtrar.py`**: varre os XMLs dos ZIPs com pré-filtro em bytes (`BYTES_PREFILTRO`) antes de parsear com lxml;
   guarda na tabela `materias` as que mencionam a UFCA (`emissor_ufca=1` quando `artCategory` é da UFCA).
   `arquivos_processados` evita reprocessar ZIPs. Também aceita ZIPs diários do INLABS (`AAAA-MM-DD-DO3.zip`);
   `util.info_arquivo` reconhece os dois formatos de nome.
3. **`classificar.py`**: regras regex preenchem `relevante`, `tipo_ato_regra` (lista `TIPOS`: a **ordem importa**,
   o primeiro que casar vence), `publico_regra` (TAE / docente_efetivo / docente_substituto / docente_visitante /
   misto) e os números de edital (`edital_proprio`, `editais_citados`). O pipeline funciona só com isso, com menos precisão.
4. **`extrair_llm.py`**: só sobre `relevante=1` sem extração. Saída validada pelo modelo Pydantic `AtoExtraido`
   (tipo, público, editais, cargos, `pessoas` com nome, SIAPE, CPF, cargo, `nivel_classe`, `edital_concurso`, `edital_homologacao`...). Dois provedores com interface `.chamar(prompt) -> AtoExtraido` e
   atributo `.modelo` (Gemini com `response_schema` nativo; OpenRouter via SDK `openai`). Textos acima de
   `LIMITE_CHARS_POR_CHAMADA` são fatiados por linha e mesclados. Resultado ou erro vai para `extracoes`;
   reexecutar continua de onde parou (`--refazer-erros` retenta só os que falharam; `--refazer` reextrai tudo,
   necessário depois de mudar `PROMPT` ou `Pessoa`). O Gemini às vezes devolve 503 (alta demanda): basta `--refazer-erros`.
5. **`vincular.py`**: junta `materias` + `extracoes` (o LLM tem prioridade sobre as regras), agrupa atos em
   "concursos" por union-find sobre números de edital citados juntos (raiz = edital mais antigo, que costuma ser
   o de abertura). Atos de nomeação não unem grupos; pessoa com `edital_concurso` (ou `edital_homologacao`, pois a abertura
   costuma vir sem ano) vai para o grupo desse edital, sem unir grupos (uma portaria pode
   nomear gente de concursos diferentes). Cruza aprovados × nomeados: SIAPE (`util.normaliza_siape`) → CPF (`util.cpf_meio`: 6 dígitos do meio, presentes
   também no CPF mascarado pós-LGPD) + nome fuzzy ≥ `LIMIAR_FUZZY_CPF` → nome exato no grupo → fuzzy ≥ `LIMIAR_FUZZY` (92) no grupo →
   exato em outro grupo (`metodo_vinculo`). Exporta abas `concursos`, `aprovados_x_nomeacao`, `nomeacoes`,
   `aprovados`, `atos`.

Números de edital são normalizados como `NNN/AAAA` (`util.normaliza_ref`, `util.editais_no_texto`); é a chave de
todo o vínculo edital → homologação → nomeação.

## Configuração e testes

- `config.py` carrega `.env` sem sobrescrever variáveis já exportadas; opção de CLI vence as duas.
  `DOU_UFCA_DIR` e `DOU_UFCA_DB` mudam a raiz de dados e o caminho do banco.
- Toda função `executar` aceita `db_path=` e `extrair_llm.executar` aceita `provedor=` (objeto injetado): é assim
  que `tests/test_pipeline.py` roda ponta a ponta com ZIPs sintéticos em `tmp_path` e o `LLMFalso`, sem rede.
  Ao mudar o formato de XML, regras ou o esquema `AtoExtraido`, ajuste os fixtures desse teste.

## Pontos de atenção (do README)

- XMLs de 2014–2017 vieram de PDFs: metadados menos limpos, por isso o filtro também busca "UFCA" no texto.
- Números de edital colidem entre unidades (ex.: 5/2019 da PROGEP e da PROGRAD), o que pode fundir concursos
  distintos num grupo.
- Substitutos/visitantes não são nomeados: o equivalente é o extrato de contrato (Seção 3), nem sempre publicado por pessoa.
- Em dez/2026 todo o domínio in.gov.br redirecionava (302) para a home da Imprensa Nacional no gov.br, inclusive
  no navegador; com isso o `baixar` padrão não acha nenhum ZIP. Para meses recentes, use `--fonte inlabs`.
- O HTML da página de download muda às vezes; nesse caso os ZIPs podem ser postos à mão em `dados/zips/`
  ou passados via `baixar --links arquivo.txt`.
