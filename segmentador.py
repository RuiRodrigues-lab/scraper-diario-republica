"""
Segmentador de atos legislativos do Diário da República em unidades normativas contextuais.

Implementa as regras do desenho metodológico:
- Separação de preâmbulo, articulado e tabelas/anexos;
- Segmentação por número de artigo (mantendo alíneas ligadas ao número) ou artigo completo;
- Injeção de epígrafe/cabeçalho do artigo para preservar contexto;
- Divisão de passagens > 450 palavras em janelas com preservação do cabeçalho
  (as tabelas são partidas por linhas, repetindo a primeira linha como cabeçalho);
- Sinalização auxiliar de normas alteradoras/revogatórias e transposições europeias,
  na grafia anterior e posterior ao Acordo Ortográfico («Directiva» e «Diretiva»);
- Identificação dos anexos: os artigos de um anexo que republica um diploma anterior
  vão para a secção «republicacao», para não contarem como fluxo novo; os de outros
  anexos (regulamentos, estatutos) ficam no articulado, com o anexo indicado;
- Descarte dos números que um ato alterador reproduz só como «[…]» ou «[Revogado.]».
"""

import re
from bs4 import BeautifulSoup

MAX_PALAVRAS_PASSAGEM = 450

RE_ARTIGO = re.compile(
    r"^\s*(Artigo\s+(?:\d+(?:\.\s*º|º)?(?:\s*-[A-Za-z])?|único))\b\.?\s*(.*)$",
    re.IGNORECASE,
)
RE_NUMERO = re.compile(r"^\s*(\d+)\s*[-–.]\s+(.+)$")
RE_ALINEA = re.compile(r"^\s*([a-z]{1,3}|[ivxlcdm]+)\)\s+", re.IGNORECASE)
RE_ALT_REV = re.compile(
    r"\b(é alterado|são alterados|é aditado|são aditados|é revogado|são revogados|"
    r"norma revogatória|entrada em vigor|entra em vigor|republicação)\b",
    re.IGNORECASE,
)
# Sinal de associação ao direito da UE. Aceita «Directiva» (antes do AO90, que o DR usa
# até cerca de 2011) e «Diretiva», e formulações como «transpõe para a ordem jurídica
# interna a Directiva». Nos regulamentos exige a marca (UE), (CE) ou (CEE), para não
# apanhar regulamentos nacionais como «Regulamento n.º 12/2026».
RE_UE = re.compile(
    r"\btranspõe\b[^.;]{0,120}?\bdirec?tiva\b"
    r"|\btransposição\b[^.;]{0,60}?\bdirec?tiva\b"
    r"|\bexecu(?:ta|ção)\b[^.;]{0,60}?\bregulamento\s+\((?:UE|CE|CEE)\)"
    r"|\bdirec?tiva\s+(?:\((?:UE|CE|CEE)\)\s*)?(?:n\.?\s*º\s*)?\d{2,4}/\d+"
    r"|\bregulamento\s+\((?:UE|CE|CEE|Euratom)\)\s*(?:n\.?\s*º\s*)?\d+/\d+",
    re.IGNORECASE,
)


RE_ASSINATURA_OU_FIM = re.compile(
    r"^(?:\d{6,11}$|Visto e aprovado em Conselho de Ministros\b|Promulgado em\b|"
    r"Publique-se\.?$|Referendado em\b|Assinado em\b|O Presidente da República\b|"
    r"O Primeiro-Ministro\b|Pelo Ministro\b|O Ministro\b|A Ministra\b|"
    r"O Secretário de Estado\b|A Secretária de Estado\b|O Presidente da Assembleia\b|"
    r"ANEXO(?:\s+[IVXLCDM\d]+)?\b)",
    re.IGNORECASE,
)

# Título de anexo no DR: «ANEXO» ou «ANEXO III», em maiúsculas, no início do bloco.
RE_TITULO_ANEXO = re.compile(r"^(ANEXO(?:\s+(?:[IVXLCDM]+|\d+))?)\b\s*(.*)$")
# Remissão que costuma seguir o título: «(a que se refere o artigo 7.º)».
RE_REMISSAO_ANEXO = re.compile(r"^[(\[]\s*a que se refere", re.IGNORECASE)
RE_ARTIGO_REMETIDO = re.compile(r"\bartigo\s+(\d+)\.?\s*º", re.IGNORECASE)
RE_REPUBLICACAO = re.compile(r"\brepublica", re.IGNORECASE)
# Linha sem conteúdo próprio num ato alterador: «2 - […]», «b) [...]», «5 - [Revogado.]»,
# «(Revogado.)», eventualmente seguida das aspas que fecham o texto alterado.
RE_LINHA_VAZIA = re.compile(
    r"^\s*(?:\d+\s*[-–.]\s*|[a-z]{1,3}\)\s*)?"
    r"(?:\[\s*(?:…|\.\.\.)\s*\]|[\[(]\s*Revogad[oa]s?\s*\.?\s*[\])])"
    r"[\s.,;:…»”\"']*$",
    re.IGNORECASE,
)


def _linhas_da_tabela(tabela) -> list[str]:
    """
    Devolve o texto de cada linha de uma tabela HTML, com as células separadas por «; ».

    Só conta as linhas da própria tabela: uma tabela dentro de outra entra no texto da
    linha exterior que a contém, e não é repetida.
    """
    linhas = []
    for tr in tabela.find_all("tr"):
        if tr.find_parent("table") is not tabela:
            continue
        celulas = [
            re.sub(r"\s+", " ", celula.get_text(" ", strip=True)).strip()
            for celula in tr.find_all(["td", "th"], recursive=False)
        ]
        texto = "; ".join(celula for celula in celulas if celula)
        if texto:
            linhas.append(texto)
    if not linhas:
        texto = re.sub(r"\s+", " ", tabela.get_text(" ", strip=True)).strip()
        if texto:
            linhas.append(texto)
    return linhas


def _extrair_blocos_html(texto_formatado: str, texto_simples: str) -> list[dict]:
    """Extrai blocos ordenados (parágrafo ou tabela) a partir de TextoFormatado ou Texto."""
    blocos = []
    if texto_formatado and texto_formatado.strip():
        soup = BeautifulSoup(texto_formatado, "html.parser")
        for el in soup.find_all(["p", "h1", "h2", "h3", "h4", "table", "li"], recursive=True):
            if el.name == "table":
                # Uma tabela dentro de outra já entra no texto da tabela exterior.
                if el.find_parent("table") is not None:
                    continue
                linhas_tabela = _linhas_da_tabela(el)
                if linhas_tabela:
                    blocos.append({"tipo": "tabela", "texto": "\n".join(linhas_tabela), "linhas": linhas_tabela})
                continue
            # Evitar processar parágrafos duplicados dentro de tabelas
            if el.find_parent("table") is not None:
                continue
            if el.name == "p" and el.find_parent("li") is not None:
                continue
            txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
            if not txt:
                continue
            blocos.append({"tipo": "texto", "texto": txt})
        if blocos:
            return blocos

    for linha in (texto_simples or "").splitlines():
        txt = re.sub(r"\s+", " ", linha).strip()
        if txt:
            blocos.append({"tipo": "texto", "texto": txt})
    return blocos


def _contar_palavras(texto: str) -> int:
    return len(texto.split())


def _numero_vazio(linhas: list[str]) -> bool:
    """Indica se todas as linhas de um número são marcadores sem conteúdo («[…]», «[Revogado.]»)."""
    return bool(linhas) and all(RE_LINHA_VAZIA.match(linha) for linha in linhas)


def _numero_do_artigo(rotulo: str) -> str:
    """Devolve o número de um rótulo como «Artigo 10.º» («10»), ou "" se não tiver."""
    m = re.match(r"Artigo\s+(\d+)", rotulo, re.IGNORECASE)
    return m.group(1) if m else ""


def _marcar_republicacoes(anexos: list[dict], artigos_corpo: list[dict]) -> None:
    """
    Marca os anexos que republicam um diploma anterior.

    Um anexo é republicação se o título começar por «Republicação» ou se a remissão
    apontar para um artigo do corpo do ato cuja epígrafe fale em republicação
    (por exemplo, «(a que se refere o artigo 4.º)» com o artigo 4.º «Republicação»).
    """
    # Um ato alterador cita artigos do diploma alterado, por isso o mesmo número pode
    # aparecer várias vezes no corpo: guardam-se todas as epígrafes de cada número.
    epigrafes = {}
    for art in artigos_corpo:
        numero = _numero_do_artigo(art["artigo"])
        if numero:
            epigrafes.setdefault(numero, []).append(art["epigrafe"])
    for anexo in anexos:
        if re.match(r"^\s*Republica", anexo["titulo"], re.IGNORECASE):
            anexo["republicacao"] = True
            continue
        remissao = anexo["remissao"]
        if remissao and "do anexo" not in remissao.lower():
            remetidos = RE_ARTIGO_REMETIDO.findall(remissao)
            anexo["republicacao"] = any(
                RE_REPUBLICACAO.search(epigrafe) for n in remetidos for epigrafe in epigrafes.get(n, [])
            )


def _partir_texto_longo(cabecalho: str, texto: str, max_palavras: int) -> list[str]:
    """Parte um bloco único longo em fatias <= max_palavras mantendo o cabeçalho."""
    palavras = texto.split()
    cab_pal = _contar_palavras(cabecalho)
    passo = max(80, max_palavras - cab_pal - 2)
    if len(palavras) + cab_pal <= max_palavras:
        return [f"{cabecalho}\n{texto}".strip() if cabecalho else texto]
    partes = []
    for i in range(0, len(palavras), passo):
        fatia = " ".join(palavras[i : i + passo])
        partes.append(f"{cabecalho}\n{fatia}".strip() if cabecalho else fatia)
    return partes


def _dividir_janela(cabecalho: str, blocos_texto: list[str], max_palavras: int) -> list[str]:
    """Divide uma unidade longa (> max_palavras) mantendo o cabeçalho contextual."""
    if not blocos_texto:
        return []
    completo = f"{cabecalho}\n" + "\n".join(blocos_texto) if cabecalho else "\n".join(blocos_texto)
    if _contar_palavras(completo) <= max_palavras:
        return [completo]

    chunks = []
    # Só usar a primeira linha como prefixo repetido se for uma introdução curta (< 150 palavras)
    usar_intro = len(blocos_texto) > 1 and _contar_palavras(blocos_texto[0]) <= 150
    intro = blocos_texto[0] if usar_intro else ""
    prefixo_base = f"{cabecalho}\n{intro}".strip() if cabecalho and intro else cabecalho
    palavras_base = _contar_palavras(prefixo_base)

    itens = blocos_texto[1:] if usar_intro else blocos_texto
    atual = []
    for item in itens:
        if palavras_base + _contar_palavras(item) > max_palavras:
            if atual:
                chunks.append(f"{prefixo_base}\n" + "\n".join(atual) if prefixo_base else "\n".join(atual))
                atual = []
            chunks.extend(_partir_texto_longo(prefixo_base, item, max_palavras))
            continue

        tentativa = "\n".join(atual + [item])
        if atual and (palavras_base + _contar_palavras(tentativa)) > max_palavras:
            chunks.append(f"{prefixo_base}\n" + "\n".join(atual) if prefixo_base else "\n".join(atual))
            atual = [item]
        else:
            atual.append(item)

    if atual:
        chunks.append(f"{prefixo_base}\n" + "\n".join(atual) if prefixo_base else "\n".join(atual))
    return chunks


def segmentar_ato(ato: dict, max_palavras: int = MAX_PALAVRAS_PASSAGEM, contagem: dict | None = None) -> list[dict]:
    """
    Segmenta um ato recolhido em lista de passagens estruturadas.

    Parâmetros: o ato, no formato do dicionário que o poc_scraper_dr.py monta a partir das
    respostas do portal (chaves texto, texto_formatado, titulo, sumario, has_direito_ue,
    tipo_diploma, ...; não é uma linha da base), o limite de palavras por passagem e,
    opcionalmente, um dicionário onde se acumula o número de números de artigo
    descartados por não terem conteúdo (chave «numeros_vazios»).
    Devolve uma lista de passagens com metadados, incluindo a secção e o anexo.
    """
    blocos = _extrair_blocos_html(ato.get("texto_formatado", ""), ato.get("texto", ""))
    diploma_id = str(ato.get("id", ""))
    titulo = (ato.get("titulo") or "").strip()
    sumario = (ato.get("sumario") or "").strip()
    ue_meta = bool(ato.get("has_direito_ue") or ato.get("eli_transpose_text"))
    ue_texto = bool(RE_UE.search(sumario + "\n" + (ato.get("texto") or "")[:4000]))
    eh_ue = ue_meta or ue_texto

    passagens = []
    seq = 0

    def registar(secao: str, artigo_rotulo: str, epígrafe: str, numero_rotulo: str, texto: str,
                 tem_tabela: bool = False, anexo: str = ""):
        nonlocal seq
        seq += 1
        passagens.append({
            "passagem_id": f"{diploma_id}_P{seq:04d}",
            "diploma_id": diploma_id,
            "titulo_ato": titulo,
            "tipo_diploma": ato.get("tipo_diploma", ""),
            "data_publicacao": ato.get("data_publicacao", ""),
            "emissor": ato.get("emissor", ""),
            "secao": secao,
            "anexo": anexo,
            "artigo": artigo_rotulo,
            "epigrafe": epígrafe,
            "numero": numero_rotulo,
            "texto": texto,
            "palavras": _contar_palavras(texto),
            "tem_tabela": tem_tabela,
            "sinal_alteracao_revogacao": bool(RE_ALT_REV.search(texto)),
            "sinal_transposicao_ue": eh_ue,
        })

    # Separar preâmbulo vs artigos vs tabelas vs fecho/anexos
    preambulo_linhas = []
    artigos = []
    fecho_linhas = []
    anexos = []
    anexo_atual = None  # anexo em curso: os artigos seguintes pertencem-lhe
    artigo_atual = None
    em_fecho_ou_anexo = False
    i = 0
    while i < len(blocos):
        b = blocos[i]
        if b["tipo"] == "tabela":
            if anexo_atual is not None:
                anexo_atual["a_espera_titulo"] = False
            linhas_tabela = b.get("linhas") or [b["texto"]]
            if em_fecho_ou_anexo:
                fecho_linhas.extend(linhas_tabela)
            elif artigo_atual is not None:
                artigo_atual["tabelas"].append(linhas_tabela)
            else:
                cab_tabela = f"[{titulo} — Tabela]" if titulo else "[Tabela]"
                for chunk in _dividir_janela(cab_tabela, linhas_tabela, max_palavras):
                    registar("tabela_inicial", "", "", "", chunk, tem_tabela=True)
            i += 1
            continue

        m = RE_ARTIGO.match(b["texto"])
        if m:
            em_fecho_ou_anexo = False
            if anexo_atual is not None:
                anexo_atual["a_espera_titulo"] = False
            if artigo_atual is not None:
                artigos.append(artigo_atual)
            art_nome = re.sub(r"\s+", " ", m.group(1)).strip()
            resto = m.group(2).strip()
            epigrafe = resto
            # Se não houver epígrafe na mesma linha, verificar se a próxima linha é epígrafe curta
            if not epigrafe and i + 1 < len(blocos) and blocos[i + 1]["tipo"] == "texto":
                prox = blocos[i + 1]["texto"]
                if (
                    len(prox) <= 120
                    and not RE_ARTIGO.match(prox)
                    and not RE_NUMERO.match(prox)
                    and not RE_ALINEA.match(prox)
                    and not RE_ASSINATURA_OU_FIM.match(prox)
                    and not prox.endswith(".")
                ):
                    epigrafe = prox
                    i += 1
            artigo_atual = {
                "artigo": art_nome,
                "epigrafe": epigrafe,
                "linhas": [],
                "tabelas": [],
                "anexo": anexo_atual,
            }
        else:
            m_anexo = RE_TITULO_ANEXO.match(b["texto"]) if artigo_atual is not None else None
            if m_anexo:
                # Novo anexo: guardar o rótulo e procurar a remissão e o título nos blocos seguintes.
                anexo_atual = {"rotulo": m_anexo.group(1), "remissao": "", "titulo": "",
                               "republicacao": False, "a_espera_titulo": True}
                anexos.append(anexo_atual)
                resto = m_anexo.group(2).strip()
                if resto:
                    if RE_REMISSAO_ANEXO.match(resto):
                        anexo_atual["remissao"] = resto
                    else:
                        anexo_atual["titulo"] = resto
                        anexo_atual["a_espera_titulo"] = False
            elif anexo_atual is not None and anexo_atual["a_espera_titulo"]:
                if RE_REMISSAO_ANEXO.match(b["texto"]) and not anexo_atual["remissao"]:
                    anexo_atual["remissao"] = b["texto"]
                else:
                    anexo_atual["titulo"] = b["texto"]
                    anexo_atual["a_espera_titulo"] = False

            if artigo_atual is None:
                # Ignorar repetição literal do título ou data no topo
                if b["texto"] != titulo:
                    preambulo_linhas.append(b["texto"])
            elif m_anexo or em_fecho_ou_anexo or RE_ASSINATURA_OU_FIM.match(b["texto"]):
                em_fecho_ou_anexo = True
                fecho_linhas.append(b["texto"])
            else:
                artigo_atual["linhas"].append(b["texto"])
        i += 1

    if artigo_atual is not None:
        artigos.append(artigo_atual)
    _marcar_republicacoes(anexos, [art for art in artigos if art["anexo"] is None])

    # Emitir preâmbulo (em blocos <= max_palavras)
    if preambulo_linhas:
        cab_pre = f"[{titulo} — Preâmbulo]" if titulo else "[Preâmbulo]"
        for chunk in _dividir_janela(cab_pre, preambulo_linhas, max_palavras):
            registar("preambulo", "", "", "", chunk)

    # Emitir cada artigo segmentado por número (ou artigo completo se sem números)
    for art in artigos:
        cab_art = f"[{art['artigo']} — {art['epigrafe']}]" if art["epigrafe"] else f"[{art['artigo']}]"
        anexo = art["anexo"]
        # Artigos de um anexo de republicação são texto já em vigor, e não fluxo novo.
        secao_art = "republicacao" if anexo is not None and anexo["republicacao"] else "articulado"
        rotulo_anexo = ""
        if anexo is not None:
            rotulo_anexo = f"{anexo['rotulo']} — {anexo['titulo']}" if anexo["titulo"] else anexo["rotulo"]
            rotulo_anexo = rotulo_anexo[:150]
        grupos_num = []
        grupo_atual = None

        for linha in art["linhas"]:
            m_num = RE_NUMERO.match(linha)
            if m_num:
                if grupo_atual is not None:
                    grupos_num.append(grupo_atual)
                grupo_atual = {"num": m_num.group(1), "linhas": [linha]}
            else:
                if grupo_atual is None:
                    grupo_atual = {"num": "", "linhas": [linha]}
                else:
                    grupo_atual["linhas"].append(linha)
        if grupo_atual is not None:
            grupos_num.append(grupo_atual)

        for grp in grupos_num:
            if _numero_vazio(grp["linhas"]):
                # Número que o ato alterador não muda («2 - […]») ou que revoga: sem nada para anotar.
                if contagem is not None:
                    contagem["numeros_vazios"] = contagem.get("numeros_vazios", 0) + 1
                continue
            num_rot = f"n.º {grp['num']}" if grp["num"] else ""
            cab = f"{cab_art} ({num_rot})" if num_rot else cab_art
            for chunk in _dividir_janela(cab, grp["linhas"], max_palavras):
                registar(secao_art, art["artigo"], art["epigrafe"], num_rot, chunk, anexo=rotulo_anexo)

        secao_tabela = "republicacao" if secao_art == "republicacao" else "tabela_artigo"
        for linhas_tabela in art["tabelas"]:
            for chunk in _dividir_janela(cab_art, linhas_tabela, max_palavras):
                registar(secao_tabela, art["artigo"], art["epigrafe"], "", chunk, tem_tabela=True,
                         anexo=rotulo_anexo)

    if fecho_linhas:
        cab_fecho = f"[{titulo} — Assinaturas/Anexo]" if titulo else "[Assinaturas/Anexo]"
        for chunk in _dividir_janela(cab_fecho, fecho_linhas, max_palavras):
            registar("assinatura_ou_anexo", "", "", "", chunk)

    return passagens
