"""Alerta Licitação (alertalicitacao.com.br): API paga por uso, com chave (token) presa ao IP do servidor.

Cobre prefeituras que não publicam no PNCP (o Alerta diz que só 35-40% do que tem vem do PNCP).
Sem a chave (por exemplo no GitHub Actions), esta fonte é pulada em silêncio.

Regras da API, lidas em 23/12/2026 na página /!desenvolvedores, na documentação /!api e no
contrato por adesão (versão 24.1). Seguir para não ter a chave bloqueada:
- só consultas com filtro (palavra-chave); nunca varrer todas as licitações abertas, página por página;
- manter o link do Alerta Licitação junto dos dados mostrados (campo "link_alerta");
- chave enviada no cabeçalho HTTP, nunca na URL; nada de robôs no site, só a API;
- a API fica fora do ar todo dia das 02h50 às 03h10 (Brasília): não consultar nesse horário;
- preço: 100 licitações por dia grátis, depois R$ 0,01 por licitação e R$ 0,01 por consulta;
  a mesma consulta repetida no mesmo dia não é cobrada de novo; a contagem zera às 03h00 UTC.
Medição de 23/12/2026: CONSULTAS abaixo trazem ~47 + ~76 licitações (~R$ 0,25 por dia).
"""
import json
import os
import re
import subprocess
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import plataformas

NOME = "Alerta Licitação"
API = "https://alertalicitacao.com.br/api/v1/licitacoesAbertas/"
ARQ_ENV = "/etc/radar-catarata/env"
VAR = "ALERTA_LICITACAO_TOKEN"
BRT = timezone(timedelta(hours=-3))
# A busca ignora acentos, vírgula soma as palavras (OU), "-palavra" exclui e "oftalmol" pega as variações.
CONSULTAS = [
    {"palavra_chave": "catarata,facoemulsificacao,intraocular,pterigio"},
    {"palavra_chave": "oftalmol,-aquisicao,-oculos,-colirio,-medicamento,-medicamentos,-equipamento,-equipamentos",
     "uf": "SP,MG,GO,MS,PR"},
]
POR_PAGINA = 100
MAX_PAGINAS = 3                # por consulta; acima disso a palavra-chave está larga demais
INTERVALO_MIN = 110            # uma consulta a cada ~2 h basta (o PNCP já é lido de hora em hora)
TETO_CONSULTAS_DIA = 20        # consultas cobradas por dia (R$ 0,01 cada)
TETO_LICITACOES_DIA = 400      # licitações retornadas por dia (100 grátis; depois R$ 0,01 cada)
MANUTENCAO = ("02:45", "03:15")  # API fora do ar das 02h50 às 03h10, com folga
CACHE_DIAS = 10


def chave():
    """Lê a chave da variável de ambiente ou do arquivo de configuração do servidor (sem imprimir)."""
    v = (os.environ.get(VAR) or "").strip()
    if v:
        return v
    try:
        with open(ARQ_ENV, encoding="utf-8") as f:
            for linha in f:
                if linha.startswith(VAR + "="):
                    return linha.split("=", 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return ""


def _get(params, token, timeout=40):
    """Chave pelo stdin (-H @-): não aparece na lista de processos nem nos registros."""
    url = API + "?" + urllib.parse.urlencode(params, safe=",")
    for tentativa in range(2):
        r = subprocess.run(["curl", "-s", "-m", str(timeout), "-A", "RadarLicitacoes/1.0", "-H", "@-", url],
                           input=f"Token: {token}\n", capture_output=True, text=True, errors="replace")
        if r.returncode == 0 and r.stdout.strip():
            try:
                d = json.loads(r.stdout)
            except ValueError:
                d = None
            if isinstance(d, dict):
                if d.get("totalErros"):
                    erros = "; ".join(str(e.get("descricao") or e.get("codigo") or "") for e in d.get("erros") or [])
                    raise RuntimeError(f"API recusou a consulta: {erros}"[:200])
                return d
        if tentativa == 0:
            time.sleep(5)
    raise RuntimeError("Fonte indisponível ou resposta inválida")


def em_manutencao(agora):
    hm = agora.astimezone(BRT).strftime("%H:%M")
    return MANUTENCAO[0] <= hm <= MANUTENCAO[1]


def id_pncp(id_alerta):
    """'PNCP-08923971000115-1-000001-2026' -> 'pncp:08923971000115/2026/1' (mesmo formato do radar)."""
    m = re.fullmatch(r"PNCP-(\d{14})-\d+-0*(\d+)-(\d{4})", id_alerta or "")
    return f"pncp:{m.group(1)}/{m.group(3)}/{m.group(2)}" if m else None


def _uso_do_dia(cache, agora):
    dia = (agora.astimezone(timezone.utc) - timedelta(hours=3)).strftime("%Y-%m-%d")  # zera às 03h00 UTC
    uso = cache.get("uso") or {}
    if uso.get("dia") != dia:
        uso = {"dia": dia, "consultas": [], "licitacoes": 0}
    cache["uso"] = uso
    return uso


def consultar(cache, token, agora):
    """Faz as CONSULTAS e guarda as licitações no cache. Retorna (n_consultas_cobradas_agora, n_licitacoes)."""
    uso = _uso_do_dia(cache, agora)
    guardadas = cache.setdefault("licitacoes", {})
    novas_cobradas, recebidas = 0, 0
    hoje = agora.astimezone(BRT).strftime("%Y-%m-%d")
    for consulta in CONSULTAS:
        pagina = 1
        while pagina <= MAX_PAGINAS:
            params = dict(consulta, pagina=pagina, licitacoesPorPagina=POR_PAGINA)
            assinatura = urllib.parse.urlencode(sorted(params.items()))
            repetida = assinatura in uso["consultas"]
            if not repetida and (len(uso["consultas"]) >= TETO_CONSULTAS_DIA
                                 or uso["licitacoes"] >= TETO_LICITACOES_DIA):
                raise RuntimeError("teto diário de gasto atingido; volta amanhã")
            d = _get(params, token)
            lic = d.get("licitacoes") or []
            if not repetida:
                uso["consultas"].append(assinatura)
                uso["licitacoes"] += len(lic)
                novas_cobradas += 1
            recebidas += len(lic)
            for l in lic:
                iid = str(l.get("id_licitacao") or "").strip()
                if not iid:
                    continue
                antigo = guardadas.get(iid) or {}
                l["primeira_vez"] = antigo.get("primeira_vez") or hoje
                l["visto"] = hoje
                l["termos"] = sorted(set(antigo.get("termos") or []) | {consulta["palavra_chave"].split(",-")[0]})
                guardadas[iid] = l
            paginas = int(d.get("paginas") or 1)
            if pagina >= paginas:
                break
            pagina += 1
            time.sleep(1)
    cache["ultima_consulta"] = agora.astimezone(BRT).strftime("%Y-%m-%dT%H:%M")
    return novas_cobradas, recebidas


def podar(cache, hoje):
    limite = (datetime.fromisoformat(hoje) - timedelta(days=CACHE_DIAS)).strftime("%Y-%m-%d")
    lic = cache.get("licitacoes") or {}
    for k in [k for k, l in lic.items() if (l.get("visto") or "") < limite]:
        del lic[k]


def _valor(v):
    try:
        x = float(str(v).replace(",", "."))
        return x if x > 0 else None
    except (TypeError, ValueError):
        return None


def montar(cache, hoje, mun, dist_km, ja_no_radar, links_no_radar, numeros_pncp):
    """Licitações guardadas -> itens do radar (só catarata/oftalmologia, abertas e fora do PNCP já lido)."""
    itens = []
    for iid, l in sorted((cache.get("licitacoes") or {}).items()):
        enc = plataformas._br_para_iso(l.get("aberturaComHora") or l.get("abertura") or "")
        if not enc or enc[:10] < hoje:
            continue
        objeto = re.sub(r"\s+", " ", str(l.get("objeto") or "")).strip()
        cat = plataformas._categoria(objeto)
        if not cat:
            continue
        pid = id_pncp(iid)
        if pid and pid in ja_no_radar:
            continue
        externo = str(l.get("linkExterno") or "").strip()
        if externo and externo.rstrip("/") in links_no_radar:
            continue
        uf = str(l.get("uf") or "").upper()
        cidade = str(l.get("municipio") or "").strip()
        num = plataformas._num(l.get("titulo"))
        if num and (uf, plataformas._sem_acento(cidade), num[0], num[1]) in numeros_pncp:
            continue
        ibge = str(l.get("municipio_IBGE") or "").strip()
        ibge = ibge if ibge in mun else plataformas.ibge7(cidade, uf, plataformas.indice_municipios(mun))
        proprio = str(l.get("link") or f"https://alertalicitacao.com.br/!licitacao/{iid}")
        titulo = str(l.get("titulo") or "").strip()
        it = plataformas._item(
            "alerta:" + iid, NOME, cat, uf, cidade, l.get("orgao"), l.get("tipo") or "",
            (titulo + " – " if titulo else "") + objeto, _valor(l.get("valor")), "", enc, "",
            externo or proprio, ibge, dist_km, l.get("primeira_vez") or hoje, l.get("termos") or [])
        it["link_alerta"] = proprio      # exigência dos termos de uso: manter o link do Alerta Licitação
        it["plataforma"] = proprio
        itens.append(it)
    return itens


def coletar(cache, hoje, agora, mun, dist_km, pncp_itens, cache_pncp, outros_itens):
    """Retorna (itens, status). Sem chave: ([], [])."""
    token = chave()
    if not token:
        return [], []
    status = {"nome": NOME, "ok": True}
    ultima = cache.get("ultima_consulta") or ""
    try:
        try:
            pode = datetime.fromisoformat(ultima).replace(tzinfo=BRT) <= agora - timedelta(minutes=INTERVALO_MIN)
        except ValueError:
            pode = True
        if em_manutencao(agora):
            status["obs"] = f"API em manutenção (02h50–03h10); usando a consulta de {ultima[-5:] or '—'}"
        elif not pode:
            status["obs"] = f"consultado às {ultima[-5:]}; próxima consulta em até 2 h"
        else:
            cobradas, recebidas = consultar(cache, token, agora)
            uso = cache["uso"]
            gasto = 0.01 * len(uso["consultas"]) + 0.01 * max(0, uso["licitacoes"] - 100)
            status["obs"] = (f"{recebidas} licitações recebidas; hoje {len(uso['consultas'])} consulta(s) cobrada(s), "
                             f"gasto estimado R$ {gasto:.2f}".replace(".", ","))
    except Exception as erro:
        status = {"nome": NOME, "ok": False, "erro": f"{erro}; dados anteriores preservados"[:240]}
    podar(cache, hoje)
    ja = {i.get("id") for i in pncp_itens}
    links = {str(i.get("link") or "").rstrip("/") for i in list(pncp_itens) + list(outros_itens) if i.get("link")}
    _, numeros = plataformas.chaves_pncp(pncp_itens, cache_pncp)
    itens = montar(cache, hoje, mun, dist_km, ja, links, numeros)
    status["itens"] = len(itens)
    return itens, [status]
