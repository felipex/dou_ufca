"""Baixa os ZIPs mensais (XML) da 'Base de Dados de Publicações do DOU'.

A página oficial lista os arquivos por Ano > Mês. As URLs reais contêm IDs internos
do portal (não dá para montá-las), então o script descobre os links lendo o HTML.
Se o portal mudar e nada for encontrado, há duas saídas:
  1) passar um arquivo com uma URL por linha (--links arquivo.txt);
  2) baixar manualmente para dados/zips/ e seguir direto para `filtrar`.

Alternativa: --fonte inlabs baixa os ZIPs diários do INLABS (exige login; só os últimos ~4 meses).
Ver executar_inlabs() no fim do arquivo.

Arquivos com sufixo _AtualizadoHHMMSS são versões acumuladas do mesmo mês:
mantém-se só a mais recente.
"""
import calendar
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import requests

import config
from util import info_arquivo, no_periodo

UA = {"User-Agent": "Mozilla/5.0 (pesquisa academica; coleta DOU UFCA)"}
RE_HREF = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)


def _nome(url: str) -> str:
    return unquote(urlparse(url).path.rsplit("/", 1)[-1])


def descobrir_links(sessao: requests.Session, pagina: str = config.PAGINA_BASE_DADOS) -> list[str]:
    """Lê a página principal e as subpáginas de ano/mês (1 nível) procurando .zip de seção."""
    vistos, zips = set(), set()
    fila = [(pagina, 0)]
    while fila:
        url, prof = fila.pop()
        if url in vistos:
            continue
        vistos.add(url)
        try:
            r = sessao.get(url, headers=UA, timeout=60)
            r.raise_for_status()
        except requests.RequestException as e:
            print(f"  ! falha ao ler {url}: {e}", file=sys.stderr)
            continue
        for href in RE_HREF.findall(r.text):
            abs_url = urljoin(url, href)
            if info_arquivo(_nome(abs_url)) or re.search(r"S0[123]\d{6}.*\.zip", abs_url, re.I):
                zips.add(abs_url)
            elif prof < 2 and "base-de-dados" in abs_url and re.search(r"20\d\d", abs_url):
                fila.append((abs_url, prof + 1))
        time.sleep(0.5)
    return sorted(zips)


def escolher_mais_recentes(urls: list[str]) -> dict[tuple, str]:
    """(secao, ano, mes) -> URL da versão mais recente."""
    escolha: dict[tuple, str] = {}
    for u in urls:
        info = info_arquivo(_nome(u))
        if info and (info not in escolha or _nome(u) > _nome(escolha[info])):
            escolha[info] = u
    return escolha


def baixar(url: str, destino: Path, sessao: requests.Session) -> Path:
    alvo = destino / _nome(url)
    if alvo.exists() and alvo.stat().st_size > 0:
        return alvo
    tmp = alvo.with_suffix(".part")
    with sessao.get(url, headers=UA, stream=True, timeout=300) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for bloco in r.iter_content(1 << 20):
                f.write(bloco)
    tmp.rename(alvo)
    return alvo


def executar(de, ate, secoes, links_arquivo: str | None = None, destino: Path = config.DIR_ZIPS):
    destino.mkdir(parents=True, exist_ok=True)
    sessao = requests.Session()
    if links_arquivo:
        urls = [l.strip() for l in Path(links_arquivo).read_text().splitlines() if l.strip()]
    else:
        print("Descobrindo links na página da Base de Dados...")
        urls = descobrir_links(sessao)
    escolha = {
        k: u for k, u in escolher_mais_recentes(urls).items()
        if k[0] in secoes and no_periodo(k[1], k[2], de, ate)
    }
    if not escolha:
        print("Nenhum ZIP encontrado para o período. Baixe manualmente para", destino,
              "ou use --links com a lista de URLs.")
        return
    print(f"{len(escolha)} arquivos a baixar.")
    for (sec, ano, mes), url in sorted(escolha.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0])):
        try:
            p = baixar(url, destino, sessao)
            print(f"  ok {sec} {ano}-{mes:02d}  {p.name}  {p.stat().st_size/1e6:.0f} MB")
        except requests.RequestException as e:
            print(f"  ! {sec} {ano}-{mes:02d}: {e}", file=sys.stderr)


# ---------------------------------------------------------------------------
# INLABS: ZIPs diários por seção, com login (cadastro gratuito em inlabs.in.gov.br).
# Baseado no exemplo oficial: github.com/Imprensa-Nacional/inlabs (public/python).
# ---------------------------------------------------------------------------
INLABS_ORIGEM = {"origem": "736372697074"}  # cabeçalho enviado pelo script oficial


def secoes_inlabs(secoes, extras: bool = config.INLABS_EDICOES_EXTRAS) -> list[str]:
    """('S02', 'S03') -> ['DO2', 'DO3', 'DO2E', 'DO3E']"""
    base = [f"DO{s[-1]}" for s in secoes]
    return base + ([f"{b}E" for b in base] if extras else [])


def dias(de, ate, hoje: date | None = None):
    """Todos os dias de de=(ano, mes) até ate=(ano, mes), sem passar de hoje."""
    hoje = hoje or date.today()
    d = date(de[0], de[1], 1)
    fim = min(date(ate[0], ate[1], calendar.monthrange(*ate)[1]), hoje)
    while d <= fim:
        yield d
        d += timedelta(days=1)


def inlabs_login(sessao: requests.Session, email: str, senha: str) -> None:
    if not email or not senha:
        raise SystemExit("Falta INLABS_EMAIL/INLABS_SENHA: preencha no arquivo .env (copie de .env.example). "
                         "O cadastro é gratuito em https://inlabs.in.gov.br")
    r = sessao.post(config.INLABS_URL_LOGIN, data={"email": email, "password": senha},
                    headers=UA | {"Accept": "text/html,application/xhtml+xml"}, timeout=60)
    r.raise_for_status()
    if not sessao.cookies.get("inlabs_session_cookie"):
        raise SystemExit("Login no INLABS falhou (sem cookie de sessão). Confira INLABS_EMAIL/INLABS_SENHA.")


def _inlabs_get(sessao: requests.Session, params: dict, **kw):
    return sessao.get(config.INLABS_URL_DOWNLOAD, params=params, headers=UA | INLABS_ORIGEM, **kw)


def _checar_html(texto: str, contexto: str) -> None:
    if "Request Rejected" in texto:
        raise requests.RequestException(f"{contexto}: requisição bloqueada pelo firewall do INLABS")
    if "logar.php" in texto or "Esqueci a Senha" in texto:
        raise requests.RequestException(f"{contexto}: sessão do INLABS expirada (voltou a tela de login)")


def inlabs_listar_dia(sessao: requests.Session, dia: date) -> list[str]:
    """Nomes dos ZIPs publicados no dia (a página do dia lista os arquivos). [] = sem edição.
    Pedir um arquivo que não existe não dá 404: o INLABS devolve HTML ou bloqueia no firewall,
    por isso consultamos a lista antes de baixar."""
    r = _inlabs_get(sessao, {"p": dia.isoformat()}, timeout=60)
    r.raise_for_status()
    _checar_html(r.text, f"lista de {dia}")
    padrao = re.compile(rf"{dia.isoformat()}-DO\w+\.zip")
    return sorted(set(padrao.findall(r.text)))


def inlabs_baixar_dia(sessao: requests.Session, dia: date, nome: str, destino: Path) -> Path:
    """Baixa um ZIP listado no dia (ex.: 2026-11-03-DO3.zip). Falha se não vier um ZIP."""
    alvo = destino / nome
    if alvo.exists() and alvo.stat().st_size > 0:
        return alvo
    with _inlabs_get(sessao, {"p": dia.isoformat(), "dl": nome}, stream=True, timeout=300) as r:
        r.raise_for_status()
        blocos = r.iter_content(1 << 20)
        primeiro = next(blocos, b"")
        if not primeiro.startswith(b"PK"):  # HTML de login/erro em vez do ZIP
            _checar_html(primeiro.decode("utf-8", "ignore"), nome)
            raise requests.RequestException(f"{nome}: resposta não é ZIP ({r.headers.get('Content-Type')})")
        tmp = alvo.with_suffix(".part")
        with open(tmp, "wb") as f:
            f.write(primeiro)
            for bloco in blocos:
                f.write(bloco)
    tmp.rename(alvo)
    return alvo


def executar_inlabs(de, ate, secoes, destino: Path = config.DIR_ZIPS, sessao: requests.Session | None = None,
                    email: str | None = None, senha: str | None = None, hoje: date | None = None):
    hoje = hoje or date.today()
    limite = (hoje.year * 12 + hoje.month - 1) - config.INLABS_MESES_DISPONIVEIS
    if de[0] * 12 + de[1] - 1 < limite:
        print(f"  aviso: o INLABS só guarda os últimos ~{config.INLABS_MESES_DISPONIVEIS} meses; "
              "dias mais antigos aparecem sem arquivos. Para eles use a Base de Dados mensal (--fonte base).")
    destino.mkdir(parents=True, exist_ok=True)
    sessao = sessao or requests.Session()
    inlabs_login(sessao, config.INLABS_EMAIL if email is None else email,
                 config.INLABS_SENHA if senha is None else senha)
    quero = set(secoes_inlabs(secoes))
    ok = sem_edicao = falhas = 0
    for dia in dias(de, ate, hoje):
        try:
            nomes = [n for n in inlabs_listar_dia(sessao, dia) if n[11:-4] in quero]
        except requests.RequestException as e:
            print(f"  ! {dia}: {e}", file=sys.stderr, flush=True)
            falhas += 1
            continue
        if not nomes:
            sem_edicao += 1
        for nome in nomes:
            try:
                p = inlabs_baixar_dia(sessao, dia, nome, destino)
                ok += 1
                print(f"  ok {p.name}  {p.stat().st_size/1e6:.1f} MB", flush=True)
            except requests.RequestException as e:
                print(f"  ! {nome}: {e}", file=sys.stderr, flush=True)
                falhas += 1
            time.sleep(0.3)
        time.sleep(0.3)
    print(f"INLABS: {ok} arquivos, {sem_edicao} dias sem arquivos (sem edição ou fora dos ~4 meses guardados), "
          f"{falhas} falhas.")
