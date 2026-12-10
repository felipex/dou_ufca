# DOU → Concursos da UFCA (2014–hoje)

Extrai do Diário Oficial da União os **editais**, **resultados/homologações** e **nomeações/contratações**
da Universidade Federal do Cariri, e cruza aprovado × nomeado.

## Ideia central

Em vez de consultar a busca do portal (lenta, paginada e frágil para 13 anos), baixa-se a
**Base de Dados de Publicações do DOU** (Imprensa Nacional): um ZIP de XML por **seção** e **mês**.
Cada matéria traz `artCategory` (órgão emissor), `artType`, `pubDate`, `Identifica`, `Texto` e o link do PDF.

```
baixar ──► filtrar ──► classificar ──► extrair (LLM) ──► vincular
 ZIPs S02/S03   SQLite só UFCA   regras/regex     Gemini/OpenRouter   Excel/CSV
 (pesado: rede)  (pesado: CPU)    (instantâneo)    (só ~milhares)      (instantâneo)
```

- **Seção 3**: editais de abertura, retificações, homologações, extratos de contrato de substitutos/visitantes.
- **Seção 2**: portarias de nomeação e de "tornar sem efeito".

A parte pesada é baixar/varrer os ZIPs, e ela é **a mesma para TAE e docentes**. Por isso, divida por
**período** (o comando `tudo` já processa ano a ano e apaga os ZIPs). A divisão TAE × docente só faz
sentido na etapa de LLM (`--publico`), para controlar custo e revisar por partes.

## Execução

### Onde rodar

Na sua máquina. Ela está no Brasil, então o risco de o in.gov.br bloquear o download é menor
do que em servidores no exterior (Colab, nuvem), e a execução pode durar horas sem a sessão cair.

### 1. Instalação e configuração

Requer o [uv](https://docs.astral.sh/uv/). As dependências ficam no `pyproject.toml` (versões travadas no
`uv.lock`); para adicionar uma, use `uv add pacote` (ou `uv add --dev pacote` para ferramentas de teste).

```bash
uv sync                                               # cria .venv e instala as dependências do uv.lock
cp .env.example .env                                  # Windows: copy .env.example .env
```

Preencha o `.env`:

| variável | para quê | padrão |
|---|---|---|
| `LLM_PROVEDOR` | provedor usado pelo `extrair` quando você não passa `--provedor` | `gemini` |
| `GEMINI_API_KEY` | chave do Google AI Studio | — |
| `GEMINI_MODEL` | modelo do Gemini | `models/gemini-3.5-flash-lite` |
| `OPENROUTER_API_KEY` | chave do OpenRouter | — |
| `OPENROUTER_MODEL` | modelo no OpenRouter | `google/gemini-2.5-flash` |
| `EXTRAIR_WORKERS` | chamadas ao LLM em paralelo (baixe se der erro 429) | `4` |
| `INLABS_EMAIL` / `INLABS_SENHA` | login do INLABS, só para `baixar --fonte inlabs` | — |

Só a chave do provedor que você for usar é obrigatória. Uma variável exportada no terminal tem
prioridade sobre o `.env`, e uma opção na linha de comando tem prioridade sobre as duas.

### 2. Coleta: sem LLM

`baixar`, `filtrar`, `classificar` e `vincular` são Python puro e não chamam nenhum modelo.

```bash
uv run pipeline.py baixar  --de 2014-03 --ate 2014-03     # teste: 1 mês
uv run pipeline.py filtrar --de 2014-03 --ate 2014-03
uv run pipeline.py tudo    --de 2014-01                   # tudo: ano a ano, apagando os ZIPs
```

**Fonte alternativa: INLABS.** Para meses recentes dá para baixar os ZIPs **diários** do
[INLABS](https://inlabs.in.gov.br) (cadastro gratuito; preencha `INLABS_EMAIL`/`INLABS_SENHA` no `.env`).
O INLABS só guarda os **últimos ~4 meses**; para períodos anteriores, a única fonte é a Base de Dados mensal.

```bash
uv run pipeline.py baixar --fonte inlabs --de 2026-11 --ate 2026-11   # DO2, DO3 e extras (DO2E, DO3E)
uv run pipeline.py filtrar --de 2026-11 --ate 2026-11
```

Se o download automático não encontrar os links (o portal muda o HTML de vez em quando), baixe os ZIPs
`S02MMAAAA.zip` / `S03MMAAAA.zip` manualmente para `dados/zips/` e rode `filtrar`. Também aceita os ZIPs
diários do INLABS (`AAAA-MM-DD-DO3.zip`).

### 2b. Períodos sem XML: PDFs completos (2015 em diante)

Quando nem a Base de Dados nem o INLABS cobrem o período, `baixar_pdf.py` baixa os PDFs completos das Seções 2 e 3
pela "Leitura do Jornal" (pesquisa.in.gov.br) e recorta as matérias da UFCA. Os PDFs completos existem a partir de
~fev/2015; antes disso, só o visualizador página a página (com CAPTCHA).

O script é independente do projeto: copie só `baixar_pdf.py` para outra máquina (precisa do `uv` e, para recortar,
do `pdftotext`, do pacote poppler-utils) e divida os anos entre as máquinas:

```bash
uv run baixar_pdf.py 2015 --recortar --apagar-pdf          # máquina A
uv run baixar_pdf.py 2016 2017 --recortar --apagar-pdf     # máquina B
```

Também dá para separar as fases: primeiro só baixar, depois recortar (sem internet) e apagar:

```bash
uv run baixar_pdf.py 2018                         # só baixa os PDFs para dados/pdfs/
uv run baixar_pdf.py --so-recortar --apagar-pdf   # recorta todos os PDFs da pasta e apaga cada um
uv run baixar_pdf.py 2018 --so-recortar           # ou só os de 2018, mantendo os PDFs
```

Cada máquina devolve só `dados/pdfs/ufca_pdf_<período>.jsonl` (pequeno). Rodar de novo continua de onde parou:
PDF já presente na pasta não é baixado de novo e `recortados.txt` lista o que já foi recortado. Traga os JSONL
para cá e importe:

```bash
uv run pipeline.py importar-pdf ufca_pdf_*.jsonl   # pula o que já veio do XML
uv run pipeline.py classificar
```

Limitações: o recorte pega só os blocos emitidos pela UFCA (não as menções em atos de outros órgãos, como
aproveitamento de aprovados) e, às vezes, a continuação de uma matéria de outro órgão cai dentro do bloco da UFCA.
O download é lento (~0,25 MB/s por conexão); PDFs de 2015 têm ~5 MB/dia, os de 2026, ~80 MB/dia.

### 3. Extração: a única etapa com LLM

```bash
uv run pipeline.py extrair --publico TAE --limite 20      # teste pequeno: confira antes de gastar
uv run pipeline.py extrair --publico TAE                  # usa LLM_PROVEDOR e o modelo do .env
uv run pipeline.py extrair --publico docente
```

Para escolher o provedor ou o modelo numa execução, sem mexer no `.env`:

```bash
uv run pipeline.py extrair --provedor openrouter
uv run pipeline.py extrair --provedor gemini --modelo models/gemini-3.5-flash-lite
uv run pipeline.py extrair --refazer-erros --provedor openrouter   # só os que falharam
uv run pipeline.py extrair --refazer                              # tudo de novo (após mudar prompt/esquema)
```

- **Gemini direto** é o padrão recomendado: um intermediário a menos e saída JSON com schema nativa.
- **OpenRouter** serve de reserva (quando bater limite de requisições) ou para comparar modelos numa amostra.
- Os dois gravam na mesma tabela. Dá para começar com um e terminar com o outro, porque atos já
  extraídos são pulados. Interromper com Ctrl+C e rodar de novo continua de onde parou.

### 4. Planilha final

```bash
uv run pipeline.py vincular                  # saida/ufca_concursos.xlsx
uv run pipeline.py vincular --publico TAE    # saida/ufca_concursos_TAE.xlsx
```

### Usando o Claude Code

O Claude Code não só corrige os scripts: ele também **executa** os comandos no seu terminal (pedindo
permissão), acompanha a saída e ajusta o código quando algo quebra. Pedidos que funcionam bem:

- "Rode o pipeline para 2014, abra 10 atos de nomeação no SQLite e compare com o texto original."
- "A homologação X ficou sem pessoas extraídas; descubra por quê e ajuste."
- "Revise os vínculos `fuzzy_grupo` da planilha e me diga quais parecem errados."

Para a extração em volume (milhares de atos), use o Gemini/OpenRouter pela API: é mais barato e
paralelo. Se o Claude Code lesse cada ato, o limite de uso do plano acabaria rápido.

## Saída (`saida/ufca_concursos.xlsx`)

| aba | conteúdo |
|---|---|
| concursos | um grupo por concurso: edital de abertura, homologações, cargos, nº aprovados, nº nomeados |
| aprovados_x_nomeacao | cada aprovado, se foi nomeado/contratado, data e link do ato, se foi tornado sem efeito |

Cada pessoa traz nome, SIAPE, CPF (como publicado, inclusive mascarado), cargo, nível/classe, editais de abertura
e de homologação do concurso, área/lotação, classificação, modalidade
de concorrência e nº da portaria/contrato, quando o ato informa.
| nomeacoes | todas as nomeações/contratações extraídas (inclui aproveitamento de outras IFES) |
| aprovados | todas as pessoas de resultados/homologações |
| atos | todas as matérias relevantes, com tipo, público e link do PDF |

## Pontos de atenção

- **Substitutos/visitantes** não são "nomeados": o equivalente é o extrato de contrato (Seção 3), que nem
  sempre é publicado por pessoa. Espere cobertura menor nessa ponta.
- **2014–2017**: esses XMLs foram gerados a partir de PDFs pela Imprensa Nacional; metadados podem vir
  menos limpos. O filtro também busca "Universidade Federal do Cariri"/"UFCA" no texto, não só no `artCategory`.
- **Números de edital** podem colidir entre unidades (ex.: 5/2019 da PROGEP e 5/2019 da PROGRAD).
  Confira grupos com `n_atos` alto ou públicos misturados.
- **Vínculo**: matrícula SIAPE (quando o aprovado já é servidor) → CPF (os 6 dígitos do meio, que aparecem
  mesmo no CPF mascarado) + nome parecido (≥ 70) → nome exato no grupo → fuzzy (≥ 92) no grupo →
  exato em outro grupo. Quem tem o edital do próprio concurso informado no ato (`edital_concurso`, ou `edital_homologacao` quando a
  abertura vem sem ano) vai para o grupo desse edital. Portarias de nomeação não fundem grupos. A coluna
  `metodo_vinculo` diz qual foi usado; revise os `fuzzy_grupo` e `exato_outro_grupo`.
- **Dados pessoais**: SIAPE e CPF vão para o SQLite e para a planilha. `dados/` e `saida/` ficam fora do git;
  trate esses arquivos conforme a LGPD antes de compartilhar.
- Valide uma amostra contra a busca do portal (in.gov.br → Pesquisa) antes de usar os números.

## Testes

```bash
uv run pytest -q    # XML sintético + LLM simulado, ponta a ponta
```
