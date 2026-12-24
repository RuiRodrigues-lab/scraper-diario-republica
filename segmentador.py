"""
Segmentador de atos legislativos do Diário da República em unidades normativas contextuais.

Implementa as regras do desenho metodológico:
- Separação de preâmbulo, articulado e tabelas/anexos;
- Segmentação por número de artigo (mantendo alíneas ligadas ao número) ou artigo completo;
- Injeção de epígrafe/cabeçalho do artigo para preservar contexto;
- Divisão de passagens > 450 palavras em janelas com preservação do cabeçalho
  (as tabelas são partidas por linhas, repetindo a primeira linha como cabeçalho; no
  preâmbulo e no fecho o primeiro parágrafo não se repete, porque não introduz os seguintes);
- Sinalização auxiliar de normas alteradoras/revogatórias e transposições europeias,
  na grafia anterior e posterior ao Acordo Ortográfico («Directiva» e «Diretiva»);
- Identificação dos anexos: os artigos de um anexo que republica um diploma anterior
  vão para a secção «republicacao», para não contarem como fluxo novo; os de outros
  anexos (regulamentos, estatutos) ficam no articulado, com o anexo indicado;
- Descarte dos números que um ato alterador reproduz só como «[…]», «...» ou «[Revogado.]»;
- Artigos citados numa alteração («Artigo 12.º ...», entre aspas): cada um é um artigo próprio;
  o texto a seguir às aspas que fecham a citação volta ao artigo que faz a alteração. Os números
  de um texto citado sem «Artigo» («1 - ...», «2 - ...») ficam no ponto que o cita;
- Campo artigo_citado: diz se o artigo é citado de outro diploma ou é do próprio;
- Parte dispositiva dos actos sem artigos (resoluções, decretos do Presidente da República,
  portarias antigas com «1.º»): depois da fórmula que a abre («o Conselho de Ministros
  resolve:», «manda o Governo ... o seguinte:»), cada ponto, com as alíneas, é uma passagem
  do articulado, como um número de artigo; a assinatura e os anexos sem artigos, com as suas
  tabelas, vão para o fecho. Os avisos e as declarações de rectificação sem artigos ficam no
  preâmbulo;
- Os acórdãos ficam sempre todos no preâmbulo: os artigos que lá aparecem são citações da lei
  em causa, e não artigos do acórdão;
- Cada texto do HTML entra num só bloco, mesmo quando o portal põe uma tabela dentro de um
  parágrafo, como faz em muitos actos desde 2023.
"""

import re
from bs4 import BeautifulSoup
from bs4.element import CData, NavigableString

MAX_PALAVRAS_PASSAGEM = 450
# Uma epígrafe mais comprida do que isto é texto do artigo, e não um título: no cabeçalho, que se
# repete em cada passagem, fazia as passagens passarem de MAX_PALAVRAS_PASSAGEM.
MAX_PALAVRAS_EPIGRAFE = 100

# Início de um artigo: «Artigo 3.º», «Artigo 145.º-AK», «Artigo 11.º - A», «Artigo único» e, em
# alguns acordos internacionais, «Artigo IV» (a numeração só em maiúsculas). Aceita
# as gralhas do portal «Artigo11.º» e «Artigo 3 º», e as aspas que abrem um artigo citado. O sufixo
# de várias letras é só em maiúsculas, e o separado por espaços só no fim da linha, para não apanhar
# «Artigo 1.º - Definições».
RE_ARTIGO = re.compile(
    r"^\s*[«“\"'‘]?\s*(Artigo\s*(?:\d+(?:\.?\s*[ºª]+)?"
    r"(?:\s*-(?:(?-i:[A-Z]{1,4})|[a-z])(?:\s*º)?(?!\w)|\s+-\s+[A-Z](?=\s*$))?|único|(?-i:[IVXLC]+)))"
    r"(?!\w)[.:]?\s*(.*)$",
    re.IGNORECASE,
)
# O que vem a seguir ao número quando a linha só cita um artigo: «Artigo 12.º, n.º 3 da Diretiva
# ...», «Artigo 29.º do acto relativo ...», ou só o número entre aspas.
RE_RESTO_DE_CITACAO = re.compile(r"^(?:[,;»”\"'’]|d[aeo]s?\s|n\.º)")

# Aspas que podem abrir uma citação no começo de uma linha.
ASPAS_DE_ABERTURA = "«“\"'‘"
# «1 - Texto», «1. Texto» e também «1 -Texto», sem o segundo espaço (mas não «6 -APB»). Até três
# algarismos: «2019 - (euro) 2 398 373» é a verba de um ano, e não o ponto 2019.
RE_NUMERO = re.compile(r"^\s*(\d{1,3})(?:\s*[-–.]\s+|\s+[-–](?=[A-ZÀ-Ý][a-zà-ÿ\s]|[.…\[(«]))(.+)$")
RE_ALINEA = re.compile(r"^\s*([a-z]{1,3}|[ivxlcdm]+)\)\s+", re.IGNORECASE)
RE_ALT_REV = re.compile(
    r"\b((?:é|são) (?:alterad|aditad|revogad)[oa]s?|passam? a ter a seguinte redac?ção|"
    r"norma revogatória|entrada em vigor|entra em vigor|republicação)\b",
    re.IGNORECASE,
)
# Sinal de associação ao direito da UE. Aceita «Directiva» (antes do AO90, que o DR usa
# até cerca de 2011) e «Diretiva», e formulações como «transpõe para a ordem jurídica
# interna a Directiva», o plural e «Diretiva UE 2018/1972», sem parênteses. Nos regulamentos,
# incluindo os de execução e os delegados, exige a marca (UE), (CE) ou (CEE), para não apanhar
# regulamentos nacionais como «Regulamento n.º 12/2026».
RE_UE = re.compile(
    r"\btranspõe\b[^.;]{0,120}?\bdirec?tivas?\b"
    r"|\btransposição\b[^.;]{0,60}?\bdirec?tivas?\b"
    r"|\bexecu(?:ta|ção)\b[^.;]{0,60}?\bregulamento\s+\((?:UE|CE|CEE)\)"
    r"|\bdirec?tivas?\s+(?:\(?(?:UE|CE|CEE)\)?\s*)?(?:n\.?\s*º\s*)?\d{2,4}/\d+"
    r"|\bregulamentos?\s+(?:de\s+execução\s+|delegados?\s+)?\((?:UE|CE|CEE|Euratom)\)"
    r"\s*(?:n\.?\s*º\s*)?\d+/\d+",
    re.IGNORECASE,
)

# Linha que abre o fecho de um acto: aprovação, promulgação, referenda, assinaturas (dos decretos
# e leis, dos diplomas regionais e, com dois pontos no fim, dos tratados), só a data que vem antes
# delas nas portarias («Em 24 de março de 2022.») ou anexo.
RE_ASSINATURA_OU_FIM = re.compile(
    r"^(?:\d{6,11}$|Vist[ao] e aprovad[ao]\b|Promulgad[ao] em\b|Publique-se\.?$|"
    r"Referendad[ao] em\b|Assinad[ao] em\b|Em \d{1,2}\.?º? de [a-zç]+ de \d{4}\s*\.?$|"
    r"Aprovad[ao] em (?:\d{1,2}\.?º? de|Conselho|sessão|reunião|plenário)\b|"
    r"Aprovad[ao] pela Assembleia Legislativa\b|"
    r"[OA] Presidente da (?:República|Assembleia)\b|[OA] Vice-Presidente da Assembleia\b|"
    r"(?:[OA]|Pel[oa]) (?:Vice-)?Presidente do Governo\b|[OA] Representante da República\b|"
    r"[OA] Primeir[oa]-Ministr[oa]\b|(?:[OA]|Pel[oa]) Ministr[oa]\b|"
    r"[OA] Secretári[oa] (?:de Estado|Regional)\b|"
    r"Pel[oa] (?:Governo|República|Reino|Principado|União|Ucrânia|Estado|Conselho de Ministros)\b[^:]{0,120}:$|"
    r"ANEXO(?:\s+[IVXLCDM\d]+)?\b)",
    re.IGNORECASE,
)

# Verbo conjugado, que distingue uma frase do articulado («O Primeiro-Ministro procede à
# nomeação ...») de uma assinatura («O Primeiro-Ministro, José ...», «Pelo Ministro ..., por
# delegação, ...»). São os verbos que aparecem nestas frases nos actos de 2008 a 2026, mais os
# futuros («definirá») e os passados («requereu», «deferiu»). Só em minúsculas, para não apanhar
# nomes de pessoas.
RE_VERBO_CONJUGADO = re.compile(
    r"\b(?:é|são|está|estão|tem|têm|pode|podem|deve|devem|fica|ficam|passa|passam|entra|entram|"
    r"aplica|aplicam|aprova|assegura|acompanha|chama|comunica|compete|compromete|coordena|decide|"
    r"conclui|declara|decreta|define|delega|deseja|designa|detém|determina|dirige|dispõe|elabora|emite|envia|"
    r"estabelece|exerce|fixa|inclui|informa|marca|nomeia|possui|possuem|preside|procede|produz|promove|"
    r"providencia|publica|remete|representa|requer|submete|toma|"
    r"[a-zà-ÿ]+(?:ará|erá|irá|arão|erão|irão)|[a-zà-ÿ]{2,}(?:ou|eu|iu))\b"
)

# Título de anexo no DR: «ANEXO» ou «ANEXO III», em maiúsculas, no início do bloco.
RE_TITULO_ANEXO = re.compile(r"^(ANEXO(?:\s+(?:[IVXLCDM]+|\d+))?)\b\s*(.*)$")
# Remissão que costuma seguir o título: «(a que se refere o artigo 7.º)».
RE_REMISSAO_ANEXO = re.compile(r"^[(\[]\s*a que se refere", re.IGNORECASE)
RE_ARTIGO_REMETIDO = re.compile(r"(\d+)\.?\s*º", re.IGNORECASE)
# Remissão para um ponto de uma resolução: «(a que se refere o n.º 4)».
RE_PONTO_REMETIDO = re.compile(r"\bn\.?\s*º\s*(\d{1,3})\b(?!/)", re.IGNORECASE)
# Ponto que manda republicar («Republicar, no anexo ...», «que ora se republica»), e não um que só
# conta a história do diploma («alterada e republicada pela Portaria n.º ...»).
RE_ORDEM_DE_REPUBLICAR = re.compile(
    r"\brepublica(?:r|ção)\b|\bse republicam?\b|\brepublicam?-se\b|\b(?:é|são) republicad[oa]s?\b", re.IGNORECASE
)
RE_REPUBLICACAO = re.compile(r"\brepublica", re.IGNORECASE)
# Linha sem conteúdo próprio num ato alterador: «2 - […]», «b) [...]», «5 - [Revogado.]»,
# «(Revogado.)», eventualmente seguida das aspas que fecham o texto alterado. Até 2023 o portal
# escreve quase sempre as reticências sem parênteses: «1 - ...», «a) ...».
RE_LINHA_VAZIA = re.compile(
    r"^\s*(?:\d+\s*[-–.)]\s*|[a-z]{1,3}\)\s*)?"
    r"(?:[\[(]?\s*(?:…|\.{2,3})\s*[\])]?|[\[(]\s*Revogad[oa]s?\s*\.?\s*[\])])"
    r"[\s.,;:…»”\"']*$",
    re.IGNORECASE,
)

# Parte dispositiva dos actos sem artigos.
# Fórmula que a abre: «o Conselho de Ministros resolve:», «decreta o seguinte:», «manda o
# Governo ... o seguinte:», «declara-se ...:». Tem de acabar em dois pontos; a única excepção é
# a resolução de um só parágrafo («A Assembleia da República resolve, nos termos ...,
# suspender ...»; na Madeira também «resolveu, ao abrigo ...»), em que o próprio parágrafo é a
# parte dispositiva.
RE_FORMULA_DISPOSITIVA = re.compile(
    r"\b(resolve|resolvem|decreta|manda o Governo|declara-se|declara|determina-se|delibera)\b",
    re.IGNORECASE,
)
RE_RESOLVE_SEM_DOIS_PONTOS = re.compile(
    r"\bresolve\b,?\s+nos termos|\bresolveu\b,?\s+(?:nos termos|ao abrigo)\b", re.IGNORECASE
)
# Pontos no formato antigo das portarias: «1.º É criada ...», ou «1.º» sozinho numa linha.
RE_NUMERO_ORDINAL = re.compile(r"^\s*(\d+)\.?\s*º\s*(.*)$")
# Fechos destes actos que RE_ASSINATURA_OU_FIM não apanha.
RE_FECHO_EXTRA = re.compile(
    r"^(Presidência do Conselho de Ministros\b|Aprovad[ao]\s+(em|pela)\b|"
    r"Assembleia da República,\s+\d|Secretaria-Geral\b|Palácio de Belém\b)",
    re.IGNORECASE,
)
# Tipos sem parte dispositiva a separar: o texto fica todo no preâmbulo. As declarações de
# rectificação corrigem o texto de outro acto («onde se lê ... deve ler-se ...»): não criam
# obrigações novas, e separá-las contaria outra vez as do acto corrigido. Nos títulos de 2006
# aparece «Rectificação», com c, e em 2026 «Retificação»: ficam as duas grafias.
TIPOS_SEM_PARTE_DISPOSITIVA = ("Acórdão", "Aviso", "Declaração de Retificação", "Declaração de Rectificação")


class LinhaInterior(str):
    """
    Linha que fica no ponto ou no artigo em curso, mesmo que comece por um número.

    É uma linha de um texto citado entre aspas, em que o número é do diploma citado («1 - ...»,
    «2 - ...»), ou uma linha de uma tabela num acto sem artigos.
    """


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
            for celula in tr.find_all(["td", "th", "p"], recursive=False)  # p: célula sem td no portal
        ]
        texto = "; ".join(celula for celula in celulas if celula)
        if texto:
            linhas.append(texto)
    if not linhas:
        texto = re.sub(r"\s+", " ", tabela.get_text(" ", strip=True)).strip()
        if texto:
            linhas.append(texto)
    return linhas


def _elemento_do_texto(texto):
    """
    Devolve o elemento HTML a que um texto pertence, ou None se estiver fora de todos.

    É a tabela mais exterior, se o texto estiver numa tabela; senão, o parágrafo, título ou
    item de lista mais próximo. Os parágrafos de um item de lista contam como parte do item.
    As células (td, th) fora de qualquer tabela, que o portal às vezes deixa, contam como texto.
    """
    elemento = None
    for pai in texto.parents:
        if pai.name == "table":
            elemento = pai
        elif pai.name in ("p", "h1", "h2", "h3", "h4", "li", "td", "th"):
            if elemento is None or (elemento.name == "p" and pai.name == "li"):
                elemento = pai
    return elemento


def _extrair_blocos_html(texto_formatado: str, texto_simples: str) -> list[dict]:
    """
    Extrai blocos ordenados (parágrafo ou tabela) a partir de TextoFormatado ou Texto.

    Cada texto do HTML entra num só bloco, o do elemento a que pertence (_elemento_do_texto).
    Uma tabela dentro de um parágrafo parte-o: o que vem antes, a tabela e o que vem depois são
    três blocos, pela ordem do documento.
    """
    blocos = []
    if texto_formatado and texto_formatado.strip():
        soup = BeautifulSoup(texto_formatado, "html.parser")
        elemento_atual = None
        partes = []  # textos do bloco em curso

        def fechar_bloco():
            """Junta os textos do bloco em curso e acrescenta-o à lista."""
            txt = re.sub(r"\s+", " ", " ".join(partes)).strip()
            if txt:
                blocos.append({"tipo": "texto", "texto": txt})
            partes.clear()

        for texto in soup.find_all(string=True):
            # Só texto: ficam de fora os comentários e o conteúdo de <style>.
            if type(texto) not in (NavigableString, CData) or not texto.strip():
                continue
            elemento = _elemento_do_texto(texto)
            if elemento is not elemento_atual:
                fechar_bloco()
                elemento_atual = elemento
                if elemento is not None and elemento.name == "table":
                    linhas_tabela = _linhas_da_tabela(elemento)
                    if linhas_tabela:
                        blocos.append({"tipo": "tabela", "texto": "\n".join(linhas_tabela), "linhas": linhas_tabela})
            if elemento is not None and elemento.name != "table":
                partes.append(texto.strip())
        fechar_bloco()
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


def _e_frase(texto: str) -> bool:
    """Diz se um texto é uma frase, e não um título ou uma assinatura: se tem um verbo conjugado."""
    # A primeira letra passa a minúscula, para apanhar «São revogados ...» e «É aprovado ...».
    return bool(RE_VERBO_CONJUGADO.search(texto[:1].lower() + texto[1:]))


def _abre_fecho(linha: str) -> bool:
    """
    Diz se uma linha abre o fecho do acto: promulgação, assinaturas ou anexo.

    Uma frase que começa por um cargo («O Ministro das Finanças pode determinar ...») não é uma
    assinatura: continua a ser texto do artigo.
    """
    if not RE_ASSINATURA_OU_FIM.match(linha):
        return False
    comeca_por_cargo = re.match(r"(?:[OA]|Pel[oa])\s", linha, re.IGNORECASE) is not None
    return not (comeca_por_cargo and _e_frase(linha))


def _inicio_de_artigo(linha: str):
    """
    Diz se uma linha abre um artigo.

    Devolve o resultado de RE_ARTIGO (grupo 1, o artigo; grupo 2, o resto da linha), ou None se a
    linha não começar por um artigo ou se só o citar («Artigo 12.º, n.º 3 da Diretiva ...»).
    """
    m = RE_ARTIGO.match(linha)
    if m and RE_RESTO_DE_CITACAO.match(m.group(2)):
        return None
    return m


def _fecha_citacao(linha: str, aspa: str) -> bool:
    """
    Diz se uma linha fecha a citação aberta com aspa (antes de «Artigo 12.º», por exemplo).

    Fecha se tiver mais aspas de fecho do que de abertura: as citações dentro da linha têm as duas.
    As aspas direitas são iguais a abrir e a fechar: aí a linha tem de acabar numa aspa sem par.
    """
    if linha.count("»") + linha.count("”") > linha.count("«") + linha.count("“"):
        return True
    return aspa in "\"'" and linha.rstrip(" .;,:)").endswith(aspa) and linha.count(aspa) % 2 == 1


def _fica_aberta(linha: str) -> bool:
    """Diz se uma linha começa por aspas que continuam abertas no fim dela."""
    linha = linha.lstrip()
    if linha[0] in "«“":
        return linha.count("«") + linha.count("“") > linha.count("»") + linha.count("”")
    return linha[0] in ASPAS_DE_ABERTURA and linha.count(linha[0]) % 2 == 1


def _fim_da_citacao(blocos: list[dict], i: int, artigo_proprio: dict | None) -> int | None:
    """
    Devolve a posição do último bloco da citação que começa com aspas no bloco i.

    Se as aspas nunca fecharem (faltam no portal), a citação acaba antes da citação seguinte ou
    das assinaturas; se antes disso a numeração do diploma recomeçar (o artigo que altera é o
    2.º e aparecem o 3.º, o 4.º, ... até ao fim), acaba antes desse artigo.
    Uma linha que abre com aspas de outro tipo («... “...” ...») é uma citação dentro desta.
    Devolve None se o bloco i não abrir uma citação: uma linha sem «Artigo» só abre se as aspas
    ficarem abertas no fim dela e fecharem mais adiante («CAPÍTULO II, por exemplo).
    """
    linha = blocos[i]["texto"].lstrip()
    aspa = linha[0]
    comeca_por_artigo = _inicio_de_artigo(linha) is not None
    if comeca_por_artigo and _fecha_citacao(linha[1:], aspa):
        return i
    if not comeca_por_artigo and not _fica_aberta(linha):
        return None
    interiores = 0  # citações por fechar dentro desta, abertas com « ou “
    numerados = []  # artigos sem aspas a seguir: (posição, número), sem número se tiver letra
    fim = len(blocos)
    for j in range(i + 1, len(blocos)):
        texto = blocos[j]["texto"]
        if blocos[j]["tipo"] == "tabela":
            continue
        if _fecha_citacao(texto, aspa):
            a_mais = texto.count("»") + texto.count("”") - texto.count("«") - texto.count("“")
            if interiores == 0 or a_mais != 1:
                return j
            interiores -= 1  # só fechou a de dentro
            continue
        artigo = _inicio_de_artigo(texto)
        # A seguir a «Artigo 5.º», uma linha como «O Presidente da Assembleia» é o título dele.
        eh_titulo = blocos[j - 1]["tipo"] == "texto" and _inicio_de_artigo(blocos[j - 1]["texto"])
        assinaturas = _abre_fecho(texto) and not RE_TITULO_ANEXO.match(texto) and not eh_titulo
        abre = texto.lstrip()[0]
        if assinaturas or (artigo and abre in ASPAS_DE_ABERTURA) or (abre == aspa and _fica_aberta(texto)):
            fim = j
            break
        if abre in "«“" and _fica_aberta(texto):
            interiores += 1
        if artigo:
            numerados.append((j, _numero_simples(artigo.group(1))))
    if not comeca_por_artigo:
        return None

    # Aspas por fechar: procurar, do fim para o princípio, onde recomeça a numeração do diploma.
    numero_proprio = _numero_simples(artigo_proprio["artigo"]) if artigo_proprio is not None else None
    if numero_proprio is not None:
        seguinte = None
        for posicao, numero in reversed(numerados):
            if numero is None or (seguinte is not None and numero != seguinte - 1):
                break
            if numero == numero_proprio + 1:
                return posicao - 1
            seguinte = numero
    return fim - 1


def _numero_simples(rotulo: str) -> int | None:
    """Devolve o número de um rótulo como «Artigo 3.º», ou None se não tiver número ou tiver letra."""
    m = re.fullmatch(r"Artigo\s*(\d+)[\s.ºª]*", rotulo.strip(), re.IGNORECASE)
    return int(m.group(1)) if m else None


def _numero_do_artigo(rotulo: str) -> str:
    """Devolve o número de um rótulo como «Artigo 10.º» («10»), ou "" se não tiver."""
    m = re.match(r"Artigo\s+(\d+)", rotulo, re.IGNORECASE)
    return m.group(1) if m else ""


def _numero_do_anexo(rotulo: str) -> int | None:
    """Devolve o número de um rótulo como «ANEXO IV» ou «ANEXO 4» (4), ou None se for só «ANEXO»."""
    numeracao = rotulo[len("ANEXO"):].strip()
    if not numeracao:
        return None
    if numeracao.isdigit():
        return int(numeracao)
    valores = [{"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}[letra] for letra in numeracao]
    numero = 0
    for posicao, valor in enumerate(valores):
        # Uma letra antes de outra maior subtrai: IV é 5 - 1.
        numero += -valor if posicao + 1 < len(valores) and valores[posicao + 1] > valor else valor
    return numero


def _e_republicacao(anexo: dict, epigrafes: dict, pontos: dict) -> bool:
    """
    Diz se um anexo republica um diploma anterior, pelo título ou pela remissão.

    Parâmetros: o anexo; as epígrafes dos artigos do corpo do acto, por número; e a primeira linha
    dos pontos da parte dispositiva, por número.
    """
    if re.match(r"^\s*Republica", anexo["titulo"], re.IGNORECASE):
        return True
    remissao = anexo["remissao"]
    if not remissao or "do anexo" in remissao.lower():
        return False
    antes, artigo, depois = remissao.lower().partition("artigo")
    if artigo:
        return any(RE_REPUBLICACAO.search(epigrafe)
                   for n in RE_ARTIGO_REMETIDO.findall(depois) for epigrafe in epigrafes.get(n, []))
    return any(RE_ORDEM_DE_REPUBLICAR.search(ponto)
               for n in RE_PONTO_REMETIDO.findall(antes) for ponto in pontos.get(n, []))


def _marcar_republicacoes(anexos: list[dict], artigos_corpo: list[dict], linhas_dispositivas: list[str]) -> None:
    """
    Marca os anexos que republicam um diploma anterior.

    Um anexo é republicação se o título começar por «Republicação» ou se a remissão
    apontar para um artigo do corpo do ato cuja epígrafe fale em republicação
    (por exemplo, «(a que se refere o artigo 4.º)» com o artigo 4.º «Republicação»), ou para um
    ponto de uma resolução que republique («4 - Republicar, no anexo ...»).
    Os anexos que vêm a seguir são do diploma republicado, e também contam como republicação, até
    aparecer o que continua a numeração do acto (o ANEXO III, se a republicação for o ANEXO II).
    """
    # Um ato alterador cita artigos do diploma alterado, por isso o mesmo número pode
    # aparecer várias vezes no corpo: guardam-se todas as epígrafes de cada número.
    epigrafes = {}
    for art in artigos_corpo:
        numero = _numero_do_artigo(art["artigo"])
        if numero:
            epigrafes.setdefault(numero, []).append(art["epigrafe"])
    pontos = {}
    for grupo in _agrupar_pontos(linhas_dispositivas):
        pontos.setdefault(grupo["num"], []).append(grupo["linhas"][0])

    em_republicacao = False
    numero_republicado = numero_interior = None  # do anexo que republica e do último dentro dele
    for anexo in anexos:
        numero = _numero_do_anexo(anexo["rotulo"])
        if _e_republicacao(anexo, epigrafes, pontos):
            em_republicacao = True
            numero_republicado, numero_interior = numero, None
        elif em_republicacao:
            continua_o_acto = numero_republicado is not None and numero == numero_republicado + 1
            continua_o_republicado = numero_interior is not None and numero == numero_interior + 1
            em_republicacao = continua_o_republicado or not continua_o_acto
            numero_interior = numero
        anexo["republicacao"] = em_republicacao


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


def _dividir_janela(cabecalho: str, blocos_texto: list[str], max_palavras: int,
                    repetir_introducao: bool = True) -> list[str]:
    """
    Divide uma unidade longa (> max_palavras) em janelas, mantendo o cabeçalho contextual.

    Parâmetros: o cabeçalho que abre cada janela, os blocos de texto da unidade por ordem, o
    limite de palavras por janela e repetir_introducao. Com repetir_introducao, o primeiro
    bloco, se tiver até 150 palavras, repete-se no início de cada janela: é o corpo de um
    número que introduz as alíneas («1 - O pedido é instruído com:») ou a primeira linha de
    uma tabela. No preâmbulo e no fecho passa-se False, porque aí o primeiro parágrafo não
    introduz os seguintes e repeti-lo só duplicaria texto.
    Devolve a lista dos textos das janelas (uma só, se a unidade couber no limite).
    """
    if not blocos_texto:
        return []
    completo = f"{cabecalho}\n" + "\n".join(blocos_texto) if cabecalho else "\n".join(blocos_texto)
    if _contar_palavras(completo) <= max_palavras:
        return [completo]

    chunks = []
    # Só repetir o primeiro bloco se for pedido e for uma introdução curta (até 150 palavras)
    usar_intro = (repetir_introducao and len(blocos_texto) > 1
                  and _contar_palavras(blocos_texto[0]) <= 150)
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


def _inicio_da_parte_dispositiva(linhas: list[str], tipo: str) -> int | None:
    """
    Devolve a posição da linha em que começa a parte dispositiva de um acto sem artigos.

    Devolve None se não houver fórmula que a abra (RE_FORMULA_DISPOSITIVA) ou se o tipo não tiver
    parte dispositiva (TIPOS_SEM_PARTE_DISPOSITIVA).
    """
    if tipo.startswith(TIPOS_SEM_PARTE_DISPOSITIVA):
        return None
    for i, linha in enumerate(linhas):
        if RE_FORMULA_DISPOSITIVA.search(linha) and linha.rstrip().endswith(":"):
            return i + 1
        if RE_RESOLVE_SEM_DOIS_PONTOS.search(linha):
            return i
    return None


def _separar_parte_dispositiva(linhas: list[str], tipo: str,
                               tem_artigos: bool) -> tuple[list[str], list[str], list[str]]:
    """
    Separa as linhas do preâmbulo em preâmbulo, parte dispositiva e fecho.

    Parâmetros: as linhas que o segmentador pôs no preâmbulo (num acto sem artigos, o texto
    todo), o tipo do acto e se o acto tem artigos.
    Devolve (preâmbulo, parte dispositiva, fecho). A parte dispositiva começa depois da
    fórmula (RE_FORMULA_DISPOSITIVA) e acaba na assinatura ou no primeiro anexo. Devolve as
    linhas todas como preâmbulo quando não há fórmula, quando o tipo não tem parte dispositiva
    (TIPOS_SEM_PARTE_DISPOSITIVA), ou quando o acto tem artigos e entre a fórmula e o primeiro
    artigo só há títulos («CAPÍTULO I»), sem pontos numerados.
    """
    inicio = _inicio_da_parte_dispositiva(linhas, tipo)
    if inicio is None:
        return linhas, [], []
    fim = len(linhas)
    for j in range(inicio, len(linhas)):
        if _abre_fecho(linhas[j]) or RE_FECHO_EXTRA.match(linhas[j]):
            fim = j
            break
    tem_pontos = any(RE_NUMERO.match(linha) or RE_NUMERO_ORDINAL.match(linha)
                     for linha in linhas[inicio:fim])
    if tem_artigos and not tem_pontos:
        return linhas, [], []
    return linhas[:inicio], linhas[inicio:fim], linhas[fim:]


def _agrupar_pontos(linhas: list[str], com_ordinais: bool = True) -> list[dict]:
    """
    Agrupa as linhas da parte dispositiva por ponto, ou as de um artigo por número.

    Parâmetros: as linhas, por ordem, e com_ordinais. Um ponto começa numa linha «1 - …» ou, com
    com_ordinais (nas portarias antigas), «1.º …»; as linhas antes do primeiro ponto (ou todas, se
    não houver pontos) formam um grupo sem número. As LinhaInterior nunca começam um ponto.
    Dentro de um ponto «5.º», as linhas «1 - …», «2 - …» são números dele, e não pontos novos. Um
    «5.º» sozinho numa linha junta-se à linha seguinte, que é a introdução do ponto.
    Devolve a lista de grupos, cada um com o número do ponto («num», vazio se não tiver) e as
    suas linhas («linhas»).
    """
    grupos = []
    atual = {"num": "", "linhas": []}
    numero_interior = None  # último número dentro de um ponto «5.º»; None fora destes pontos
    ordinal_sozinho = False  # a linha anterior era só «5.º»
    for linha in linhas:
        numero = ordinal = None
        if not isinstance(linha, LinhaInterior):
            numero = RE_NUMERO.match(linha)
            ordinal = RE_NUMERO_ORDINAL.match(linha) if com_ordinais else None
        if numero and numero_interior is not None and int(numero.group(1)) == numero_interior + 1:
            numero_interior += 1
            atual["linhas"].append(linha)
        elif numero or ordinal:
            grupos.append(atual)
            atual = {"num": (numero or ordinal).group(1), "linhas": [linha]}
            numero_interior = None
            if ordinal:
                numero_interior = 1 if RE_NUMERO.match(ordinal.group(2)) else 0  # «4.º 1 - Texto»
        elif ordinal_sozinho:
            atual["linhas"][0] += f" {linha}"
        else:
            atual["linhas"].append(linha)
        ordinal_sozinho = ordinal is not None and not ordinal.group(2)
    grupos.append(atual)
    return [grupo for grupo in grupos if grupo["linhas"]]


def segmentar_ato(ato: dict, max_palavras: int = MAX_PALAVRAS_PASSAGEM, contagem: dict | None = None) -> list[dict]:
    """
    Segmenta um ato recolhido em lista de passagens estruturadas.

    Parâmetros: o ato, no formato do dicionário que o poc_scraper_dr.py monta a partir das
    respostas do portal (chaves texto, texto_formatado, titulo, sumario, has_direito_ue,
    tipo_diploma, ...; não é uma linha da base), o limite de palavras por passagem e,
    opcionalmente, um dicionário onde se acumula o número de números de artigo (e de
    pontos da parte dispositiva) descartados por não terem conteúdo (chave «numeros_vazios»).
    Devolve uma lista de passagens com metadados, incluindo a secção e o anexo.
    """
    blocos = _extrair_blocos_html(ato.get("texto_formatado", ""), ato.get("texto", ""))
    diploma_id = str(ato.get("id", ""))
    titulo = (ato.get("titulo") or "").strip()
    sumario = (ato.get("sumario") or "").strip()
    tipo = ato.get("tipo_diploma") or ""
    # Num acórdão, uma linha «Artigo 6.º» é uma citação: não abre um artigo.
    eh_acordao = tipo.startswith("Acórdão")
    # Numa declaração de rectificação, os artigos são sempre do diploma rectificado.
    eh_rectificacao = tipo.startswith(("Declaração de Retificação", "Declaração de Rectificação"))
    ue_meta = bool(ato.get("has_direito_ue") or ato.get("eli_transpose_text"))
    ue_texto = bool(RE_UE.search(sumario + "\n" + (ato.get("texto") or "")[:4000]))
    eh_ue = ue_meta or ue_texto
    cab_fecho = f"[{titulo} — Assinaturas/Anexo]" if titulo else "[Assinaturas/Anexo]"

    passagens = []
    seq = 0
    linhas_de_tabela = set()  # linhas de tabelas que ficam no meio do texto (no fecho ou num ponto)

    def registar(secao: str, artigo_rotulo: str, epígrafe: str, numero_rotulo: str, texto: str,
                 tem_tabela: bool = False, anexo: str = "", artigo_citado: bool = False):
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
            "artigo_citado": artigo_citado,
            "epigrafe": epígrafe,
            "numero": numero_rotulo,
            "texto": texto,
            "palavras": _contar_palavras(texto),
            "tem_tabela": tem_tabela,
            "sinal_alteracao_revogacao": bool(RE_ALT_REV.search(texto)),
            "sinal_transposicao_ue": eh_ue,
        })

    def juntar_tabela(destino: list[str], linhas_tabela: list[str]):
        """Junta uma tabela às linhas de destino e toma nota delas; parte as que são longas demais."""
        for linha in linhas_tabela:
            for parte in _partir_texto_longo("", linha, max_palavras - _contar_palavras(cab_fecho)):
                destino.append(LinhaInterior(parte))
                linhas_de_tabela.add(parte)

    def tem_tabela(passagem: str) -> bool:
        """Diz se uma passagem tem alguma linha das tabelas juntas por juntar_tabela."""
        return any(linha in linhas_de_tabela for linha in passagem.split("\n"))

    # Separar preâmbulo vs artigos vs tabelas vs fecho/anexos
    preambulo_linhas = []
    artigos = []
    fecho_linhas = []
    anexos = []
    anexo_atual = None  # anexo em curso: os artigos seguintes pertencem-lhe
    artigo_atual = None
    em_fecho_ou_anexo = False
    # Citação em curso numa alteração: a posição do último bloco e o ponto a que se volta depois
    # (o artigo que faz a alteração, ou None se o acto não tiver artigos, o fecho e o anexo).
    citacao = None
    i = 0
    while i < len(blocos):
        b = blocos[i]
        if citacao is not None and i > citacao["fim"]:
            # O que vem a seguir é outra vez do artigo que faz a alteração («2 - O disposto ...»).
            artigo_atual = citacao["artigo"]
            em_fecho_ou_anexo = citacao["em_fecho"]
            anexo_atual = citacao["anexo"]
            citacao = None
        if b["tipo"] == "tabela":
            if anexo_atual is not None:
                anexo_atual["a_espera_titulo"] = False
            linhas_tabela = b.get("linhas") or [b["texto"]]
            if em_fecho_ou_anexo:
                juntar_tabela(fecho_linhas, linhas_tabela)
            elif artigo_atual is not None:
                artigo_atual["tabelas"].append(linhas_tabela)
            elif _inicio_da_parte_dispositiva(preambulo_linhas, tipo) is not None:
                # Num acto sem artigos, a tabela fica no lugar dela: num ponto ou, depois das
                # assinaturas, no fecho.
                juntar_tabela(preambulo_linhas, linhas_tabela)
            else:
                cab_tabela = f"[{titulo} — Tabela]" if titulo else "[Tabela]"
                for chunk in _dividir_janela(cab_tabela, linhas_tabela, max_palavras):
                    registar("tabela_inicial", "", "", "", chunk, tem_tabela=True)
            i += 1
            continue

        m = None if eh_acordao else _inicio_de_artigo(b["texto"])
        if citacao is None and not eh_acordao and b["texto"].lstrip()[0] in ASPAS_DE_ABERTURA:
            if artigo_atual is None and _inicio_da_parte_dispositiva(preambulo_linhas, tipo) is None:
                m = None  # citação no preâmbulo, ou num tipo sem parte dispositiva: é só texto
            else:
                fim = _fim_da_citacao(blocos, i, artigo_atual)
                if fim is not None:
                    citacao = {"fim": fim, "artigo": artigo_atual, "em_fecho": em_fecho_ou_anexo,
                               "anexo": anexo_atual}
        if m:
            em_fecho_ou_anexo = False
            if anexo_atual is not None:
                anexo_atual["a_espera_titulo"] = False
            art_nome = re.sub(r"\s+", " ", m.group(1)).strip()
            art_nome = re.sub(r"^(Artigo)(?=\d)", r"\1 ", art_nome, flags=re.IGNORECASE)
            resto = m.group(2).strip()
            epigrafe = resto
            # Se não houver epígrafe na mesma linha, verificar se a próxima linha é epígrafe curta.
            # Um cargo sozinho («O Presidente da Assembleia Legislativa») também é epígrafe: uma
            # assinatura não vem logo a seguir ao número do artigo.
            if not epigrafe and i + 1 < len(blocos) and blocos[i + 1]["tipo"] == "texto":
                prox = blocos[i + 1]["texto"]
                if (
                    len(prox) <= 120
                    and not RE_ARTIGO.match(prox)
                    and not RE_NUMERO.match(prox)
                    and not RE_ALINEA.match(prox)
                    and not RE_TITULO_ANEXO.match(prox)
                    and not prox.endswith((".", ":"))
                ):
                    epigrafe = prox
                    i += 1
            artigo_atual = {
                "artigo": art_nome,
                "epigrafe": epigrafe,
                "linhas": [],
                "tabelas": [],
                "anexo": anexo_atual,
                # Um título só com «[...]» também é de um artigo citado, mesmo sem aspas. Um
                # «(Revogado.)» não: aparece nos artigos próprios de uma republicação.
                "citado": (citacao is not None or eh_rectificacao
                           or bool(RE_LINHA_VAZIA.match(epigrafe)) and "revogad" not in epigrafe.lower()),
                "so_titulo": citacao is not None and citacao["fim"] == i,  # a citação acaba no título
            }
            artigos.append(artigo_atual)
        else:
            # Um anexo pode vir antes de qualquer artigo: o regulamento que uma resolução aprova.
            m_anexo = RE_TITULO_ANEXO.match(b["texto"])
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

            linha = b["texto"]
            if citacao is not None and artigo_atual is citacao["artigo"]:
                linha = LinhaInterior(linha)  # texto citado que não está num artigo citado
            if artigo_atual is None:
                # Ignorar repetição literal do título ou data no topo
                if linha != titulo:
                    preambulo_linhas.append(linha)
            elif m_anexo or em_fecho_ou_anexo or _abre_fecho(linha):
                em_fecho_ou_anexo = True
                fecho_linhas.append(linha)
            else:
                artigo_atual["linhas"].append(linha)
        i += 1

    # Separar do preâmbulo a parte dispositiva dos actos sem artigos e o fecho que vem a seguir
    preambulo_linhas, linhas_dispositivas, fecho_do_preambulo = _separar_parte_dispositiva(
        preambulo_linhas, tipo, any(not art["citado"] for art in artigos))
    fecho_linhas = fecho_do_preambulo + fecho_linhas

    _marcar_republicacoes(anexos, [art for art in artigos if art["anexo"] is None], linhas_dispositivas)

    # Um artigo só com uma frase, como «Artigo único. A planta anexa é substituída ...», ficou com
    # ela na epígrafe e sem texto: a frase é o corpo do artigo. O mesmo para uma epígrafe enorme,
    # que é texto do artigo, e para uma alteração que só muda o título («Artigo 9.º / Direitos do
    # titular de dados»). Só depois de marcar as republicações, que lêem as epígrafes.
    for art in artigos:
        sem_corpo = not art["linhas"] and not art["tabelas"]
        if (sem_corpo and (_e_frase(art["epigrafe"]) or art["so_titulo"])
                or _contar_palavras(art["epigrafe"]) > MAX_PALAVRAS_EPIGRAFE):
            art["linhas"].insert(0, art["epigrafe"])
            art["epigrafe"] = ""

    # Emitir preâmbulo (em blocos <= max_palavras, sem repetir o primeiro parágrafo)
    if preambulo_linhas:
        cab_pre = f"[{titulo} — Preâmbulo]" if titulo else "[Preâmbulo]"
        for chunk in _dividir_janela(cab_pre, preambulo_linhas, max_palavras, repetir_introducao=False):
            registar("preambulo", "", "", "", chunk, tem_tabela=tem_tabela(chunk))

    # Emitir a parte dispositiva por pontos, como os números de um artigo, com o título do acto
    # como cabeçalho
    if linhas_dispositivas:
        cab_disp = f"[{titulo}]" if titulo else "[Parte dispositiva]"
        for grp in _agrupar_pontos(linhas_dispositivas):
            if _numero_vazio(grp["linhas"]):
                # Ponto que uma resolução alteradora só reproduz como «[…]» ou «[Revogado.]».
                if contagem is not None:
                    contagem["numeros_vazios"] = contagem.get("numeros_vazios", 0) + 1
                continue
            num_rot = f"n.º {grp['num']}" if grp["num"] else ""
            cab = f"{cab_disp} ({num_rot})" if num_rot else cab_disp
            for chunk in _dividir_janela(cab, grp["linhas"], max_palavras):
                registar("articulado", "", "", num_rot, chunk, tem_tabela=tem_tabela(chunk))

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

        for grp in _agrupar_pontos(art["linhas"], com_ordinais=False):
            if _numero_vazio(grp["linhas"]):
                # Número que o ato alterador não muda («2 - […]») ou que revoga: sem nada para anotar.
                if contagem is not None:
                    contagem["numeros_vazios"] = contagem.get("numeros_vazios", 0) + 1
                continue
            num_rot = f"n.º {grp['num']}" if grp["num"] else ""
            cab = f"{cab_art} ({num_rot})" if num_rot else cab_art
            for chunk in _dividir_janela(cab, grp["linhas"], max_palavras):
                registar(secao_art, art["artigo"], art["epigrafe"], num_rot, chunk, anexo=rotulo_anexo,
                         artigo_citado=art["citado"])

        secao_tabela = "republicacao" if secao_art == "republicacao" else "tabela_artigo"
        for linhas_tabela in art["tabelas"]:
            for chunk in _dividir_janela(cab_art, linhas_tabela, max_palavras):
                registar(secao_tabela, art["artigo"], art["epigrafe"], "", chunk, tem_tabela=True,
                         anexo=rotulo_anexo, artigo_citado=art["citado"])

    if fecho_linhas:
        for chunk in _dividir_janela(cab_fecho, fecho_linhas, max_palavras, repetir_introducao=False):
            registar("assinatura_ou_anexo", "", "", "", chunk, tem_tabela=tem_tabela(chunk))

    return passagens
