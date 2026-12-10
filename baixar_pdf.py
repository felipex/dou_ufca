# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]
# ///
"""Baixa os PDFs completos do DOU (Seções 2 e 3, com extras) pela "Leitura do Jornal" do
pesquisa.in.gov.br e, opcionalmente, recorta na hora as matérias da UFCA.

Independente do resto do projeto: copie só este arquivo para outra máquina e rode com o uv
(o uv instala o Python e o requests sozinho). Para --recortar é preciso o pdftotext (poppler-utils):
  Ubuntu/Debian: sudo apt install poppler-utils    macOS: brew install poppler
  Windows: instale o Poppler e ponha a pasta bin no PATH

Exemplos:
  uv run baixar_pdf.py 2019                         # um ano inteiro (só baixa os PDFs)
  uv run baixar_pdf.py 2019-03                      # um mês
  uv run baixar_pdf.py 2016-01 2017-06              # um intervalo de meses
  uv run baixar_pdf.py 2019 --recortar --apagar-pdf # recorta UFCA e apaga cada PDF (recomendado)
  uv run baixar_pdf.py --so-recortar --apagar-pdf   # depois: recorta (e apaga) os PDFs já baixados, sem internet
  uv run baixar_pdf.py 2019 --so-recortar           # idem, só os PDFs de 2019 que estão na pasta

Saída (pasta --saida, padrão dados/pdfs):
  AAAA_MM_DD_ASSINADO_do3.pdf    PDFs (se não usar --apagar-pdf)
  ufca_pdf_<período>.jsonl       uma matéria da UFCA por linha (com --recortar)
  recortados.txt                 PDFs já recortados: rodar de novo continua de onde parou
                                 (PDF já presente na pasta não é baixado de novo)

Os PDFs completos só existem a partir de ~fev/2015; antes disso o site só tem o visualizador
página a página (com CAPTCHA), que este script não usa.
"""
import argparse
import calendar
import html
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

import requests

UA = {"User-Agent": "Mozilla/5.0 (pesquisa academica; coleta DOU UFCA)"}
LISTA = "https://pesquisa.in.gov.br/imprensa/core/jornalList.action"
RE_LINK = re.compile(r"redirecionaSelect\('(https://download\.in\.gov\.br/[^']+?\.pdf\?[^']*)'")
TENTATIVAS = 5
_trava = threading.Lock()


def log(msg: str) -> None:
    with _trava:
        print(msg, flush=True)


# ---------------------------------------------------------------- período

def periodo(de: str, ate: str | None) -> tuple[date, date]:
    """'2019' -> ano inteiro; '2019-03' -> mês; dois argumentos -> intervalo. Não passa de ontem."""
    def inicio(t):
        a, *m = t.split("-")
        return date(int(a), int(m[0]) if m else 1, 1)

    def fim(t):
        a, *m = t.split("-")
        mes = int(m[0]) if m else 12
        return date(int(a), mes, calendar.monthrange(int(a), mes)[1])

    d0, d1 = inicio(de), fim(ate or de)
    return d0, min(d1, date.today() - timedelta(days=1))


# ---------------------------------------------------------------- download

def links_do_dia(s: requests.Session, d: date, secoes: set[str], extras: bool) -> list[str]:
    params = {"edicao.dtInicio": d.strftime("%d/%m"), "edicao.dtFim": d.strftime("%d/%m"),
              "edicao.ano": d.year, "d-7825134-p": 1}
    for t in range(TENTATIVAS):
        try:
            r = s.get(LISTA, params=params, headers=UA, timeout=60)
            r.raise_for_status()
            break
        except requests.RequestException as e:
            if t == TENTATIVAS - 1:
                raise
            log(f"  ! lista {d}: {e}; tentando de novo")
            time.sleep(5 * 2 ** t)
    out = []
    for u in (html.unescape(x) for x in RE_LINK.findall(r.text)):
        m = re.search(r"/secao(\d)/", u)
        if m and m.group(1) in secoes and (extras or "/extra/" not in u):
            out.append(u)
    return out


def nome_pdf(url: str) -> str:
    return url.split("?")[0].rsplit("/", 1)[-1]


def baixar_pdf(s: requests.Session, url: str, alvo: Path) -> None:
    """Baixa para .part e renomeia no fim; retoma do ponto onde parou se o servidor aceitar Range."""
    tmp = alvo.with_suffix(".part")
    for t in range(TENTATIVAS):
        try:
            ja = tmp.stat().st_size if tmp.exists() else 0
            cab = UA | ({"Range": f"bytes={ja}-"} if ja else {})
            with s.get(url, headers=cab, stream=True, timeout=(30, 120)) as r:
                if r.status_code == 416:  # já estava completo
                    break
                r.raise_for_status()
                if ja and r.status_code != 206:  # servidor ignorou o Range: recomeça
                    ja = 0
                it = r.iter_content(1 << 20)
                primeiro = next(it, b"")
                if not ja and not primeiro.startswith(b"%PDF"):
                    raise requests.RequestException(f"resposta não é PDF ({r.headers.get('Content-Type')})")
                with open(tmp, "ab" if ja else "wb") as f:
                    f.write(primeiro)
                    for bloco in it:
                        f.write(bloco)
            break
        except requests.RequestException as e:
            if t == TENTATIVAS - 1:
                raise
            log(f"  ! {alvo.name}: {e}; tentando de novo ({t + 2}/{TENTATIVAS})")
            time.sleep(5 * 2 ** t)
    tmp.rename(alvo)


# ---------------------------------------------------------------- recorte da UFCA

RODAPE = re.compile(r"^(Documento assinado digitalmente conforme MP|que institui a Infraestrutura de Chaves|"
                    r"Este documento pode ser verificado no endere|http://www\.in\.gov\.br/autenticidade|ISSN 1677-|"
                    r"Seção [123]$|\d{1,4}$|Nº \d+(-[A-Z])?, (segunda|terça|quarta|quinta|sexta|sábado|domingo)-feira)")
ORGAO_NOVO = re.compile(r"^(UNIVERSIDADE|INSTITUTO|FUNDAÇÃO|MINISTÉRIO|CENTRO FEDERAL|COLÉGIO|HOSPITAL|EMPRESA|AGÊNCIA|"
                        r"CONSELHO|COMANDO|BANCO|CAIXA|PODER|TRIBUNAL|ENTIDADES|PRESIDÊNCIA|ADVOCACIA|CONTROLADORIA|"
                        r"DEFENSORIA|SERVIÇO|COMISSÃO)\b[^a-z0-9]{0,100}$")
UFCA = re.compile(r"^UNIVERSIDADE FEDERAL DO CARIRI$")
IDENTIFICA = re.compile(r"^(EDITA(L|IS)|PORTARIAS?|EXTRATOS?|AVISOS?|RESULTADOS?|RETIFICAÇ(ÃO|ÕES)|DESPACHOS?|"
                        r"RESOLUÇ(ÃO|ÕES)|HOMOLOGAÇ(ÃO|ÕES)|ERRATA|ATOS?|DECIS(ÃO|ÕES)|TERMOS?|ACÓRDÃOS?)\b")
SUBUNIDADE = re.compile(r"^[A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-ZÁÉÍÓÚÂÊÔÃÕÇ\s\-/(),]{3,110}$")
INICIO_SUBUNIDADE = ("PRÓ-REITORIA", "GABINETE", "DIRETORIA", "SUPERINTENDÊNCIA", "SECRETARIA", "CENTRO",
                     "INSTITUTO", "FACULDADE", "COORDENADORIA", "REITORIA", "PROCURADORIA")


def linhas_do_pdf(pdf: Path) -> list[str]:
    # -raw segue a ordem interna do PDF, que no DOU é a ordem de leitura (o modo padrão mistura colunas).
    # Limitação conhecida: às vezes a continuação de uma matéria de outro órgão cai dentro do bloco.
    txt = subprocess.run(["pdftotext", "-raw", "-enc", "UTF-8", str(pdf), "-"],
                         capture_output=True, text=True, check=True).stdout
    return [l.rstrip() for l in txt.splitlines() if l.strip() and not RODAPE.match(l.strip())]


def materias_ufca(pdf: Path) -> list[dict]:
    """Matérias emitidas pela UFCA: do cabeçalho 'UNIVERSIDADE FEDERAL DO CARIRI' até o próximo órgão,
    cortadas a cada identificação (EDITAL..., PORTARIA..., EXTRATO...)."""
    out, linhas, i = [], linhas_do_pdf(pdf), 0
    while i < len(linhas):
        if not UFCA.match(linhas[i].strip()):
            i += 1
            continue
        orgao, sub, atual, i = "Ministério da Educação/Universidade Federal do Cariri", None, None, i + 1
        while i < len(linhas) and not ORGAO_NOVO.match(linhas[i].strip()):
            l = linhas[i].strip()
            if IDENTIFICA.match(l):
                if atual:
                    out.append(atual)
                atual = {"orgao": orgao + (f"/{sub}" if sub else ""), "identifica": l, "linhas": [l]}
            elif (SUBUNIDADE.match(l) and l.split()[0] in INICIO_SUBUNIDADE
                  and (atual is None or len(atual["linhas"]) > 3) and not re.search(r"\b(DE|DA|DO)\s*$", l)):
                if atual:
                    out.append(atual)
                    atual = None
                sub = l.title()
            elif atual:
                atual["linhas"].append(l)
            i += 1
        if atual:
            out.append(atual)
    for m in out:
        m["texto"] = "\n".join(m.pop("linhas"))
    return out


def data_secao(nome: str) -> tuple[date, str] | None:
    """Data e seção pelo nome do PDF. Atuais: 2026_10_20_ASSINADO_do3[_extra_A].pdf;
    antigos (2015-...): DO3_2015_03_10[_Extra].pdf. None se o nome não for de PDF do DOU."""
    if m := re.match(r"(\d{4})_(\d{2})_(\d{2})_ASSINADO_do(\d)(_extra)?.*\.pdf$", nome, re.I):
        a, mes, dia, sec, extra = m.groups()
    elif m := re.match(r"DO(\d)_(\d{4})_(\d{2})_(\d{2})(_extra)?.*\.pdf$", nome, re.I):
        sec, a, mes, dia, extra = m.groups()
    else:
        return None
    return date(int(a), int(mes), int(dia)), f"DO{sec}" + ("E" if extra else "")


def registros(pdf: Path) -> list[dict]:
    """Converte para o formato da tabela materias do pipeline (secao DO2/DO3/DO3E, data ISO...)."""
    ds = data_secao(pdf.name)
    if not ds:
        raise ValueError(f"nome de PDF inesperado: {pdf.name}")
    data_pub, secao = ds[0].isoformat(), ds[1]
    out = []
    for n, mat in enumerate(materias_ufca(pdf), 1):
        out.append({
            "chave": f"pdf:{pdf.stem}:{n:03d}", "secao": secao, "data_pub": data_pub,
            "tipo_artigo": mat["identifica"].split()[0].title(), "orgao": mat["orgao"], "emissor_ufca": 1,
            "identifica": mat["identifica"], "texto": mat["texto"], "arquivo_origem": pdf.name, "fonte": "pdf",
        })
    return out


# ---------------------------------------------------------------- execução

def recortar_arquivo(pdf: Path, jsonl: Path, saida: Path, apagar: bool) -> int:
    regs = registros(pdf)
    with _trava:
        with open(jsonl, "a", encoding="utf-8") as f:
            for r in regs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        with open(saida / "recortados.txt", "a") as f:
            f.write(pdf.name + "\n")
    if apagar:
        pdf.unlink()
    return len(regs)


def processar(url: str, saida: Path, recortar: bool, apagar: bool, recortados: set[str], jsonl: Path) -> tuple[int, int]:
    nome = nome_pdf(url)
    alvo = saida / nome
    if nome in recortados:  # já recortado (e talvez apagado): nada a fazer
        return 0, 0
    if not alvo.exists():
        baixar_pdf(requests.Session(), url, alvo)
    mb = alvo.stat().st_size / 1e6
    n = recortar_arquivo(alvo, jsonl, saida, apagar) if recortar else 0
    log(f"  ok {nome}  {mb:.1f} MB" + (f"  ({n} matérias UFCA)" if recortar else ""))
    return 1, n


def so_recortar(saida: Path, d0: date | None, d1: date | None, apagar: bool, recortados: set[str], jsonl: Path,
                workers: int) -> None:
    """Recorta os PDFs que já estão na pasta (sem internet), opcionalmente só os do período."""
    pdfs = []
    for p in sorted(saida.glob("*.pdf")):
        ds = data_secao(p.name)
        if ds and p.name not in recortados and (d0 is None or d0 <= ds[0] <= d1):
            pdfs.append(p)
    log(f"{len(pdfs)} PDFs para recortar em {saida.resolve()} -> {jsonl.name}")
    total = falhas = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futuros = {pool.submit(recortar_arquivo, p, jsonl, saida, apagar): p for p in pdfs}
        for f in as_completed(futuros):
            p = futuros[f]
            try:
                n = f.result()
                total += n
                log(f"  ok {p.name}  ({n} matérias UFCA)" + ("  [apagado]" if apagar else ""))
            except Exception as e:  # PDF corrompido/incompleto: fica na pasta para baixar de novo
                log(f"  ! {p.name}: {e}")
                falhas += 1
    log(f"Concluído: {len(pdfs) - falhas} PDFs recortados, {total} matérias UFCA, {falhas} falhas.")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("de", nargs="?", help="AAAA ou AAAA-MM (opcional com --so-recortar)")
    ap.add_argument("ate", nargs="?", help="AAAA ou AAAA-MM (padrão: igual a 'de')")
    ap.add_argument("--saida", default="dados/pdfs", help="pasta de saída (padrão: dados/pdfs)")
    ap.add_argument("--secoes", nargs="+", default=["2", "3"], help="seções do DOU (padrão: 2 3)")
    ap.add_argument("--sem-extras", action="store_true", help="não baixar edições extras")
    ap.add_argument("--workers", type=int, default=2, help="downloads/recortes simultâneos (padrão 2)")
    ap.add_argument("--recortar", action="store_true", help="baixar e já extrair as matérias da UFCA para JSONL")
    ap.add_argument("--so-recortar", action="store_true", help="não baixar: só recortar os PDFs que já estão na pasta")
    ap.add_argument("--apagar-pdf", action="store_true", help="apagar cada PDF depois de recortar")
    a = ap.parse_args()
    recortar = a.recortar or a.so_recortar
    if a.apagar_pdf and not recortar:
        ap.error("--apagar-pdf só faz sentido com --recortar ou --so-recortar")
    if not a.de and not a.so_recortar:
        ap.error("informe o período (AAAA ou AAAA-MM)")
    if recortar and not shutil.which("pdftotext"):
        sys.exit("pdftotext não encontrado: instale o poppler-utils (veja o cabeçalho do script).")

    d0, d1 = periodo(a.de, a.ate) if a.de else (None, None)
    saida = Path(a.saida)
    saida.mkdir(parents=True, exist_ok=True)
    rec_txt = saida / "recortados.txt"
    recortados = set(rec_txt.read_text().split()) if rec_txt.exists() else set()
    rotulo = f"{a.de}{'_' + a.ate if a.ate else ''}" if a.de else "pasta"
    jsonl = saida / f"ufca_pdf_{rotulo}.jsonl"

    if a.so_recortar:
        so_recortar(saida, d0, d1, a.apagar_pdf, recortados, jsonl, a.workers)
        return

    log(f"Período {d0} a {d1} | seções {' '.join(a.secoes)} | saída {saida.resolve()}"
        + (f" | recorte -> {jsonl.name}" if recortar else ""))
    s = requests.Session()
    total_pdf = total_mat = falhas = 0
    inicio = time.time()
    d = d0
    while d <= d1:  # todo dia é consultado: fim de semana quase nunca tem edição, mas pode ter extra
        try:
            urls = links_do_dia(s, d, set(a.secoes), not a.sem_extras)
        except requests.RequestException as e:
            log(f"  ! {d}: lista indisponível ({e})")
            falhas += 1
            urls = []
        # os links são assinados (arg1/arg2) e podem expirar: baixa logo após listar o dia
        with ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
            futuros = [pool.submit(processar, u, saida, recortar, a.apagar_pdf, recortados, jsonl) for u in urls]
            for f in as_completed(futuros):
                try:
                    p, n = f.result()
                    total_pdf += p
                    total_mat += n
                except Exception as e:
                    log(f"  ! falha: {e}")
                    falhas += 1
        time.sleep(0.5)
        d += timedelta(days=1)
    mins = (time.time() - inicio) / 60
    log(f"Concluído em {mins:.0f} min: {total_pdf} PDFs, {total_mat} matérias UFCA, {falhas} falhas."
        + (" Rode de novo para retentar as falhas." if falhas else ""))


if __name__ == "__main__":
    main()
