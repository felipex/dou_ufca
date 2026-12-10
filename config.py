"""Configurações do pipeline DOU → UFCA.

Valores vêm do arquivo .env na pasta do projeto (copie de .env.example) ou de variáveis
de ambiente. Variável já definida no ambiente tem prioridade sobre o .env.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env", override=False)

RAIZ = Path(os.environ.get("DOU_UFCA_DIR") or Path(__file__).resolve().parent)
DIR_DADOS = RAIZ / "dados"
DIR_ZIPS = DIR_DADOS / "zips"
DIR_SAIDA = RAIZ / "saida"
DB_PATH = Path(os.environ.get("DOU_UFCA_DB") or DIR_DADOS / "ufca_dou.db")

# Seção 2 = atos de pessoal (nomeações, "tornar sem efeito")
# Seção 3 = editais, homologações, extratos de contrato (substitutos/visitantes)
SECOES_PADRAO = ("S02", "S03")
PERIODO_PADRAO = ("2014-01", None)  # None = até o mês atual

# Página oficial da "Base de Dados de Publicações do DOU" (XML mensal por seção)
PAGINA_BASE_DADOS = "https://www.in.gov.br/acesso-a-informacao/dados-abertos/base-de-dados"

# INLABS: ZIPs diários (AAAA-MM-DD-DO3.zip), exige cadastro gratuito em inlabs.in.gov.br.
# Só guarda os últimos ~4 meses; períodos anteriores ficam na Base de Dados mensal.
INLABS_EMAIL = os.environ.get("INLABS_EMAIL") or ""
INLABS_SENHA = os.environ.get("INLABS_SENHA") or ""
INLABS_URL_LOGIN = "https://inlabs.in.gov.br/logar.php"
INLABS_URL_DOWNLOAD = "https://inlabs.in.gov.br/index.php"
INLABS_MESES_DISPONIVEIS = 4
INLABS_EDICOES_EXTRAS = True  # baixa também as edições extras (DO2E, DO3E)

# Como reconhecer a UFCA. O 1º padrão (no campo artCategory) indica que a UFCA é a emissora.
PADRAO_ORGAO = r"universidade\s+federal\s+do\s+cariri"
PADRAO_TEXTO = r"universidade\s+federal\s+do\s+cariri|\bUFCA\b"
# Pré-filtro em bytes (rápido) antes de parsear o XML
BYTES_PREFILTRO = (b"cariri", b"ufca")

# LLM — provedor e modelos padrão (a linha de comando --provedor/--modelo tem prioridade)
LLM_PROVEDOR = os.environ.get("LLM_PROVEDOR") or "gemini"          # gemini | openrouter
GEMINI_MODEL = os.environ.get("GEMINI_MODEL") or "models/gemini-3.5-flash-lite"
OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL") or "google/gemini-2.5-flash"
EXTRAIR_WORKERS = int(os.environ.get("EXTRAIR_WORKERS") or 4)       # chamadas em paralelo
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
LIMITE_CHARS_POR_CHAMADA = 30_000  # textos maiores (listas longas de aprovados) são fatiados
