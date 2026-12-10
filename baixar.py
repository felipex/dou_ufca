"""Baixa os ZIPs mensais (XML) da 'Base de Dados de Publicações do DOU'.

A página oficial lista os arquivos por Ano > Mês. As URLs reais contêm IDs internos
do portal (não dá para montá-las), então o script descobre os links lendo o HTML.
Se o portal mudar e nada for encontrado, há duas saídas:
  1) passar um arquivo com uma URL por linha (--links arquivo.txt);
  2) baixar manualmente para dados/zips/ e seguir direto para `filtrar`.

Arquivos com sufixo _AtualizadoHHMMSS são versões acumuladas do mesmo mês:
mantém-se só a mais recente.
"""
import re
import sys
import time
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
