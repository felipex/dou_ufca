"""CLI do pipeline. Exemplos:

  uv run pipeline.py baixar   --de 2014-01 --ate 2014-12
  uv run pipeline.py baixar   --fonte inlabs --de 2026-11 --ate 2026-11          # ZIPs diários (login no .env)
  uv run pipeline.py filtrar  --de 2014-01 --apagar-zips
  uv run pipeline.py importar-pdf dados/pdfs/ufca_pdf_*.jsonl                 # matérias recortadas dos PDFs
  uv run pipeline.py classificar
  uv run pipeline.py extrair  --publico TAE --limite 20                       # teste pequeno (provedor do .env)
  uv run pipeline.py extrair  --publico docente --provedor openrouter
  uv run pipeline.py vincular --publico TAE
  uv run pipeline.py tudo     --de 2014-01                                      # baixar→filtrar→classificar (ano a ano)
"""
import argparse
from datetime import date

import config
from util import parse_mes


def main():
    ap = argparse.ArgumentParser(description="DOU → concursos da UFCA")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def periodo(p):
        p.add_argument("--de", default=config.PERIODO_PADRAO[0], help="AAAA-MM (padrão 2014-01)")
        p.add_argument("--ate", default=None, help="AAAA-MM (padrão: mês atual)")

    def fonte(p):
        p.add_argument("--fonte", choices=["base", "inlabs"], default="base",
                       help="base = ZIPs mensais da Base de Dados (padrão); inlabs = ZIPs diários, últimos ~4 meses")

    p = sub.add_parser("baixar"); periodo(p); fonte(p)
    p.add_argument("--secoes", nargs="+", default=list(config.SECOES_PADRAO))
    p.add_argument("--links", help="arquivo .txt com URLs dos ZIPs (uma por linha)")

    p = sub.add_parser("filtrar"); periodo(p)
    p.add_argument("--secoes", nargs="+", default=list(config.SECOES_PADRAO))
    p.add_argument("--origem", default=str(config.DIR_ZIPS))
    p.add_argument("--apagar-zips", action="store_true")

    p = sub.add_parser("importar-pdf", help="importa os JSONL gerados por baixar_pdf.py --recortar")
    p.add_argument("arquivos", nargs="+")

    p = sub.add_parser("classificar")
    p.add_argument("--refazer", action="store_true")

    p = sub.add_parser("extrair"); periodo(p)
    p.add_argument("--provedor", choices=["gemini", "openrouter"], default=config.LLM_PROVEDOR,
                   help=f"padrão: LLM_PROVEDOR do .env (atual: {config.LLM_PROVEDOR})")
    p.add_argument("--modelo", help="padrão: GEMINI_MODEL ou OPENROUTER_MODEL do .env")
    p.add_argument("--publico", help="TAE | docente | docente_efetivo | docente_substituto | docente_visitante")
    p.add_argument("--limite", type=int)
    p.add_argument("--workers", type=int, default=config.EXTRAIR_WORKERS)
    p.add_argument("--refazer-erros", action="store_true")
    p.add_argument("--refazer", action="store_true", help="extrai de novo também o que já foi extraído")

    p = sub.add_parser("vincular")
    p.add_argument("--publico")

    p = sub.add_parser("tudo"); periodo(p); fonte(p)
    p.add_argument("--secoes", nargs="+", default=list(config.SECOES_PADRAO))
    p.add_argument("--manter-zips", action="store_true")

    a = ap.parse_args()
    hoje = date.today()
    de = parse_mes(getattr(a, "de", None), hoje) if hasattr(a, "de") else None
    ate = parse_mes(getattr(a, "ate", None), hoje) if hasattr(a, "de") else None
    secoes = tuple(s.upper() for s in getattr(a, "secoes", config.SECOES_PADRAO))

    if a.cmd == "baixar":
        import baixar
        if a.fonte == "inlabs":
            baixar.executar_inlabs(de, ate, secoes)
        else:
            baixar.executar(de, ate, secoes, a.links)
    elif a.cmd == "filtrar":
        import filtrar; from pathlib import Path
        filtrar.executar(de, ate, secoes, Path(a.origem), apagar_zips=a.apagar_zips)
    elif a.cmd == "importar-pdf":
        import filtrar; filtrar.importar_jsonl(a.arquivos)
    elif a.cmd == "classificar":
        import classificar; classificar.executar(refazer=a.refazer)
    elif a.cmd == "extrair":
        import extrair_llm
        extrair_llm.executar(a.provedor, a.modelo, a.publico, de if a.de else None, ate if a.ate else None,
                             a.limite, a.workers, a.refazer_erros, refazer=a.refazer)
    elif a.cmd == "vincular":
        import vincular; vincular.executar(publico=a.publico)
    elif a.cmd == "tudo":
        import baixar, classificar, filtrar
        # ano a ano: baixa um ano, filtra, apaga os ZIPs -> disco nunca acumula 13 anos de DOU
        for ano in range(de[0], ate[0] + 1):
            d, t = max(de, (ano, 1)), min(ate, (ano, 12))
            print(f"=== {ano} ===")
            if a.fonte == "inlabs":
                baixar.executar_inlabs(d, t, secoes)
            else:
                baixar.executar(d, t, secoes)
            filtrar.executar(d, t, secoes, apagar_zips=not a.manter_zips)
        classificar.executar()


if __name__ == "__main__":
    main()
