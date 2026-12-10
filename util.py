"""Funções auxiliares: nomes de arquivo, períodos, normalização de nomes e números de edital."""
import html
import re
import unicodedata
from datetime import date

# Base de Dados mensal: S03052019.zip, S03112026_Atualizado171929.zip
RE_ARQ_MENSAL = re.compile(r"S0?([123])(\d{2})(\d{4})(?:_.*)?\.zip$", re.I)
# INLABS diário: 2026-12-10-DO3.zip
RE_ARQ_INLABS = re.compile(r"(\d{4})-(\d{2})-\d{2}-DO([123])E?.*\.zip$", re.I)


def info_arquivo(nome: str) -> tuple[str, int, int] | None:
    """Retorna (secao 'S0X', ano, mes) a partir do nome do ZIP, ou None se não reconhecer."""
    base = nome.rsplit("/", 1)[-1]
    if m := RE_ARQ_MENSAL.search(base):
        return f"S0{m.group(1)}", int(m.group(3)), int(m.group(2))
    if m := RE_ARQ_INLABS.search(base):
        return f"S0{m.group(3)}", int(m.group(1)), int(m.group(2))
    return None


def parse_mes(txt: str | None, padrao: date) -> tuple[int, int]:
    if not txt:
        return padrao.year, padrao.month
    a, m = txt.split("-")
    return int(a), int(m)


def no_periodo(ano: int, mes: int, de: tuple[int, int], ate: tuple[int, int]) -> bool:
    return de <= (ano, mes) <= ate


def meses(de: tuple[int, int], ate: tuple[int, int]):
    a, m = de
    while (a, m) <= ate:
        yield a, m
        m += 1
        if m == 13:
            a, m = a + 1, 1


def html_para_texto(h: str | None) -> str:
    if not h:
        return ""
    h = re.sub(r"(?i)<\s*br\s*/?>", "\n", h)
    h = re.sub(r"(?i)</\s*(p|div|tr|li|h\d|table)\s*>", "\n", h)
    h = re.sub(r"(?i)</\s*t[dh]\s*>", " | ", h)
    h = re.sub(r"<[^>]+>", "", h)
    h = html.unescape(h).replace("\xa0", " ")
    h = re.sub(r"[ \t]+", " ", h)
    return re.sub(r"\n\s*\n+", "\n", h).strip()


def normaliza_nome(nome: str | None) -> str:
    if not nome:
        return ""
    s = unicodedata.normalize("NFKD", nome)
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    s = re.sub(r"[^A-Z ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_MESES = r"janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro"
# "Edital nº 12/2019", "EDITAL Nº 12, DE 2 DE MAIO DE 2019", "Edital n.º 05/2019/PROGEP"
RE_EDITAL = re.compile(
    r"edita(?:l|is)\s*(?:n\s*[º°o]?\s*\.?\s*[º°]?|n[úu]mero)?\s*(\d{1,4})\s*"
    r"(?:/\s*(\d{4}|\d{2})\b|,?\s*de\s+\d{1,2}\s*[º°]?\s+de\s+(?:" + _MESES + r")\s+de\s+(\d{4}))",
    re.I,
)
# Para strings já isoladas pelo LLM: "12/2019", "Edital 12 de 2019", "nº 12, de 2 de maio de 2019"
RE_REF_SOLTA = re.compile(
    r"(\d{1,4})\s*(?:/\s*(\d{4}|\d{2})\b|,?\s*de\s+(?:\d{1,2}\s*[º°]?\s+de\s+(?:" + _MESES + r")\s+de\s+)?(\d{4}))",
    re.I,
)


def _fmt(num: str, ano: str) -> str:
    ano_i = int(ano)
    if ano_i < 100:
        ano_i += 2000
    return f"{int(num):03d}/{ano_i}"


def editais_no_texto(texto: str | None) -> list[str]:
    """Todos os números de edital citados, normalizados como '012/2019'."""
    if not texto:
        return []
    out = []
    for m in RE_EDITAL.finditer(texto):
        ano = m.group(2) or m.group(3)
        ref = _fmt(m.group(1), ano)
        if ref not in out:
            out.append(ref)
    return out


def normaliza_ref(ref: str | None) -> str | None:
    if not ref:
        return None
    achados = editais_no_texto(ref)
    if achados:
        return achados[0]
    if m := RE_REF_SOLTA.search(ref):
        return _fmt(m.group(1), m.group(2) or m.group(3))
    return None


def normaliza_siape(siape: str | int | None) -> str | None:
    """'1.208.083' / 'SIAPE 1208083' -> '1208083'; zeros à esquerda removidos."""
    digitos = re.sub(r"\D", "", str(siape or "")).lstrip("0")
    return digitos or None


def normaliza_cpf(cpf: str | None) -> str | None:
    """Padroniza para 'NNN.NNN.NNN-NN', mantendo '*' onde o DOU mascarou (LGPD): '***.123.456-**'.
    Se não tiver 11 posições, devolve o texto original sem espaços."""
    if not cpf or not re.search(r"\d", cpf):
        return None
    pos = re.sub(r"[xX]", "*", re.sub(r"[^\d*xX]", "", cpf))
    if len(pos) != 11:
        return cpf.strip()
    return f"{pos[:3]}.{pos[3:6]}.{pos[6:9]}-{pos[9:]}"


def cpf_meio(cpf: str | None) -> str | None:
    """Os 6 dígitos do meio, que aparecem tanto no CPF completo quanto no mascarado: chave de comparação."""
    c = normaliza_cpf(cpf)
    if not c or len(c) != 14:
        return None
    meio = c[4:7] + c[8:11]
    return meio if meio.isdigit() else None
