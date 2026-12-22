"""Público atendido e potencial de ganho de cada oportunidade (18/12/2026).

Pedido do dono: não confundir os habitantes da cidade-sede com a população de um consórcio,
e ordenar pelo potencial (pacientes x valor por cirurgia).

- Consórcio: as cidades consorciadas vêm da lista de municípios do próprio edital (PDF do PNCP),
  ou da tabela manual `consorcios_manual.json`. Sem lista, a população fica "não identificada".
- Potencial: quantidade de cirurgias prevista no edital x valor por catarata. Sem quantidade,
  estimativa de 3 cirurgias por 1.000 habitantes por ano (ordem de grandeza da produção SUS);
  sem valor, a tabela SUS (R$ 771,60).
"""
import time
import json
import os
import re
import unicodedata

import analise_editais

PASTA = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(PASTA, "cache_consorcios.json")
MANUAL = os.path.join(PASTA, "consorcios_manual.json")
SUS = 771.60
TAXA = 3 / 1000            # cirurgias de catarata por habitante por ano (estimativa)
UF_COD = {"RO": "11", "AC": "12", "AM": "13", "RR": "14", "PA": "15", "AP": "16", "TO": "17", "MA": "21",
          "PI": "22", "CE": "23", "RN": "24", "PB": "25", "PE": "26", "AL": "27", "SE": "28", "BA": "29",
          "MG": "31", "ES": "32", "RJ": "33", "SP": "35", "PR": "41", "SC": "42", "RS": "43", "MS": "50",
          "MT": "51", "GO": "52", "DF": "53"}
# Nomes de cidade que também são palavras comuns, sobrenomes ou nomes de estado no texto dos editais.
COMUNS = {"saude", "central", "registro", "socorro", "datas", "oliveira", "coluna", "contagem", "manga",
          "barbosa", "cunha", "dourado", "castilho", "esperanca", "vitoria", "uniao", "planalto", "bonito",
          "paraiso", "estrela", "liberdade", "progresso", "presidente", "independencia", "sao paulo",
          "rio de janeiro", "goias", "parana", "amazonas", "tocantins", "acre", "brasil", "lagoa", "ipiranga",
          "jardim", "palmeiras", "caridade", "salvador", "natal", "belem", "vista alegre", "boa vista",
          "conceicao", "sertao", "cristal", "aurora", "alianca", "triunfo", "pedras", "areia", "serra",
          "rodeio", "palestina", "macedonia", "nazare", "santana", "maravilha",
          "medicina", "cardoso", "fernandes", "moreira", "pinheiro", "ribeiro", "porto", "ouro",
          "santo antonio", "sao jose", "santa maria", "campo", "gloria", "dores", "pires"}
RE_CONSORCIO = re.compile(r"cons[oó]rcio|intermunicipal|interfederativ|cooperac", re.I)
RE_ESTADUAL = re.compile(r"\bestad|secretaria de saude do estado|governo do|universidade|federal|instituto de assistencia", re.I)
RE_CIRURGIA = re.compile(r"catarat|facoem|facectom|cirurgi|mutir|multir", re.I)


def _sa(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def _carregar(caminho, padrao):
    try:
        return json.load(open(caminho, encoding="utf-8"))
    except Exception:
        return padrao


def cidades_no_texto(texto, uf, mun):
    """Lista de municípios (IBGE) que aparecem juntos, em sequência, no texto (lista de consorciados).
    Só aceita grupos de 4 ou mais cidades próximas umas das outras, para não pegar citações soltas."""
    cod = UF_COD.get((uf or "").upper())
    if not cod or not texto:
        return []
    t = _sa(re.sub(r"\s+", " ", texto))
    nomes = {}
    for ib, v in mun.items():
        n = _sa(v[0])
        if ib[:2] == cod and len(n) > 3 and n not in COMUNS:
            nomes[n] = ib
    achados = []
    for n, ib in nomes.items():
        for m in re.finditer(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", t):
            achados.append((m.start(), m.end(), ib, n))
    # nomes contidos em outros maiores no mesmo ponto (ex.: "Altinópolis" x "Altinópolis do Sul")
    achados.sort(key=lambda a: (a[0], -(a[1] - a[0])))
    limpos, fim = [], -1
    for a in achados:
        if a[0] >= fim:
            limpos.append(a)
            fim = a[1]
    grupos, atual = [], []
    for a in limpos:
        if atual and a[0] - atual[-1][1] > 60:
            grupos.append(atual)
            atual = []
        atual.append(a)
    if atual:
        grupos.append(atual)
    escolhidos = []
    for g in grupos:
        distintos = {a[2] for a in g}
        if len(distintos) >= 4:
            escolhidos += [a[2] for a in g]
    return sorted(set(escolhidos))


def _cnpj(item):
    m = re.search(r"\d{14}", item.get("id") or "")
    return m.group(0) if m else ""


def aplicar(itens, cache_pncp, mun, hoje, orcamento_s=None):
    """Lê (uma vez) a lista de cidades consorciadas nos editais do PNCP e guarda em cache_consorcios.json.
    Só busca na internet consórcio ainda sem lista e edital ainda não tentado."""
    manual = _carregar(MANUAL, {})
    cache = _carregar(CACHE, {})
    lidos = 0
    # orcamento_s: limite de tempo; o que não der tempo de ler fica para a próxima rodada
    prazo = time.time() + orcamento_s if orcamento_s else None
    for i in itens:
        if prazo and time.time() > prazo:
            break
        if not RE_CONSORCIO.search(i.get("orgao") or "") or not (i.get("id") or "").startswith("pncp:"):
            continue
        chave = i["id"].split(":", 1)[1]
        cnpj = chave.split("/")[0]
        c = cache.get(cnpj) or {}
        if cnpj in manual or c.get("municipios") or chave in c.get("tentados", []):
            continue
        texto = ""
        for a in ((cache_pncp.get(chave) or {}).get("arquivos") or [])[:4]:
            if not a.get("url"):
                continue
            try:
                texto += "\n" + analise_editais._texto_arquivo(analise_editais._curl(a["url"]))
            except Exception:
                continue
            if len(texto) > 600000:
                break
        cidades = cidades_no_texto(texto, i.get("uf"), mun)
        c = {"municipios": cidades, "em": hoje, "tentados": (c.get("tentados", []) + [chave])[-10:]}
        if cidades:
            c["fonte"] = "lista de municípios do edital (PNCP " + chave + ")"
        cache[cnpj] = c
        lidos += 1
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    return lidos


def publico(item, mun, pop_ibge, sede_ibge=None, cache=None, manual=None):
    """Quem a oportunidade atende: cidade, consórcio (soma das cidades consorciadas) ou órgão estadual."""
    org = item.get("orgao") or ""
    if RE_CONSORCIO.search(org):
        cnpj = _cnpj(item)
        reg = (manual or {}).get(cnpj) or (cache or {}).get(cnpj) or {}
        cidades = set(reg.get("municipios") or [])
        if cidades and sede_ibge:
            cidades.add(sede_ibge)       # a cidade-sede faz parte do consórcio
        cidades = sorted(cidades)
        pop = sum(pop_ibge.get(ib, 0) for ib in cidades)
        out = {"tipo": "consorcio", "cidades": len(cidades), "pop": pop or None}
        if cidades:
            out["fonte"] = reg.get("fonte", "")
            out["nomes"] = [mun[ib][0] for ib in cidades if ib in mun]
        return out
    if RE_ESTADUAL.search(org):
        return {"tipo": "estadual", "pop": None}
    return {"tipo": "municipio", "pop": item.get("habitantes")}


def potencial(item):
    """Pacientes x valor por cirurgia. None quando não é cirurgia ou não dá para estimar."""
    faco = dict(item.get("faco") or {})
    if (faco.get("valor") or 0) and faco["valor"] < 200:
        faco = {}                        # preço baixo demais: não é a cirurgia (consulta, material...)
    cirurgia = bool(faco) or item.get("categoria") in ("Catarata", "Mutirão cirúrgico") \
        or bool(RE_CIRURGIA.search(item.get("objeto") or ""))
    if not cirurgia or item.get("fonte") == "Mapeamento" or item.get("categoria") == "Material/compra":
        return None
    qtd = faco.get("qtd") or 0
    if qtd > 1:
        pacientes, base = int(round(qtd)), "edital"
    else:
        pop = (item.get("publico") or {}).get("pop")
        if not pop:
            return None
        pacientes, base = max(1, int(round(pop * TAXA))), "estimativa"
    valor = faco.get("valor") or 0
    valor_base = "edital" if valor else "SUS"
    valor = valor or SUS
    return {"pacientes": pacientes, "base": base, "valor": round(valor, 2), "valor_base": valor_base,
            "total": round(pacientes * valor)}
