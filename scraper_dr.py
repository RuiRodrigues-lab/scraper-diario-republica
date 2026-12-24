"""
Recolha da 1.ª série do Diário da República, de Julho de 2006 a Dezembro de 2027.

O programa pesquisa no portal diariodarepublica.pt os actos publicados na 1.ª série, abre a
página de cada um e grava-os na base SQLite dr-1serie-2006_2027.sqlite (esquema em
esquema_dr-1serie-2006_2027.sql). As respostas do portal ficam também guardadas sem alterações em
bruto/AAAA/MM/<id_acto>.json, na pasta da base: para extrair outro campo mais tarde não é
preciso voltar ao portal.

O portal é uma aplicação de página única: o conteúdo só aparece depois de o JavaScript correr.
Por isso o programa usa o Playwright com o Microsoft Edge em modo headless e lê o JSON que a
própria página carrega.

Fases (o primeiro argumento escolhe a fase):
  indice   Pesquisa avançada da 1.ª série, um mês de cada vez. A página mostra no máximo 200
           resultados: se o servidor indicar mais, o intervalo é partido ao meio. Grava as
           tabelas consultas, indice e consultas_actos, um mês de cada vez, numa só transacção.
           Um mês só é gravado se o número de actos encontrados for o total que o servidor
           indica; senão falha, e volta a ser pesquisado na execução seguinte. Depois de um
           mês falhado, espera 1 e depois 5 minutos e reabre o browser; ao fim de 3 meses
           falhados seguidos, o índice pára.
           Os meses já pesquisados e os que ainda não acabaram ficam de fora.
           O primeiro e o último mês (--de e --ate) são obrigatórios: não há período por
           omissão, para nenhum mês ser indexado sem ter sido pedido.
           Se a base não existir, é criada a partir do esquema. As outras fases precisam de
           uma base que já exista: com um nome errado, param com erro.
  recolha  Abre cada acto do índice que ainda não está na tabela actos (vista
           v_actos_por_recolher) e grava o ficheiro em bruto e as linhas de actos, textos e
           tentativas. A ordem é aleatória, mas fixa: depende só do id do acto e da semente,
           por isso uma recolha interrompida a meio tem actos de todos os anos. Pode ser
           retomada: o que já foi gravado não volta a ser pedido.
  piloto   Igual à recolha, mas só com alguns actos de cada ano.
  estado   Mostra o ponto da situação, sem fazer pedidos ao portal.

Ritmo: uma pausa de 20 s entre páginas e entre os passos de cada pesquisa. É uma precaução
decidida pelo Rui; na prova de conceito o portal não bloqueou a recolha.

Falhas: cada tentativa de abrir um acto fica na tabela tentativas. Depois de uma falha, a
espera antes do acto seguinte cresce (1, 5, 15 e 60 minutos) e o browser é reaberto; a execução
pára ao fim de 10 falhas seguidas. Um acto que falhou 3 vezes fica de lado e aparece no estado.
Se o Edge não abrir quando é reaberto, o programa espera (1, 5, 15 e 60 minutos) e tenta outra
vez; só pára com erro à 5.ª tentativa. Se morrer só a página, e não o Edge, o programa fecha-o: o
acto em curso falha e a recolha continua com um browser novo.
Só pode haver uma execução de cada vez a fazer pedidos ao portal (índice, piloto ou recolha) para
a mesma base: a segunda pára logo com erro.
No fim do índice, do piloto e da recolha corre-se ANALYZE, para o SQLite escolher bem como fazer
as consultas.

Uso (com o ambiente virtual desta pasta):
    python scraper_dr.py indice --de 2020-01 --ate 2026-12
    python scraper_dr.py piloto --por-ano 3
    python scraper_dr.py recolha
    python scraper_dr.py recolha --maximo 500
    python scraper_dr.py estado
"""

import argparse
import base64
import calendar
import hashlib
import json
import msvcrt
import os
import re
import sqlite3
import time
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

URL_BASE = "https://diariodarepublica.pt"
USER_AGENT = "ESCE-IPS-Academic-Research/1.0 (130322017@estudantes.ips.pt)"
PASTA = Path(__file__).parent
BASE_POR_OMISSAO = PASTA / "dr-1serie-2006_2027.sqlite"
ESQUEMA = PASTA / "esquema_dr-1serie-2006_2027.sql"
TABELAS_NECESSARIAS = ("consultas", "indice", "consultas_actos", "actos", "textos", "tentativas")

# Índice
RESULTADOS_POR_PAGINA = 200
PRAZO_PESQUISA_S = 30.0  # espera máxima pela resposta do servidor em cada passo da pesquisa
MAX_MESES_FALHADOS_SEGUIDOS = 3
PALAVRAS_LIGACAO = {"do", "da", "de", "dos", "das", "a"}  # o portal tira-as do tipo no endereço

# Recolha
PAUSA_ENTRE_PAGINAS_S = 20.0  # precaução decidida pelo Rui, não uma resposta a um bloqueio do portal
PRAZO_RESPOSTAS_S = 15.0
RESPOSTAS_NECESSARIAS = (
    "DataActionGetAllConteudoDetalheData",  # texto, HTML formatado, ligação ao PDF e metadados do acto
    "ActionGetSchemaOrgGeneralInfo",        # metadados ELI, entre eles os actos da UE associados
    "DataActionGetAllLeftMenuData",         # indicadores do menu lateral (UE, modificações, ...)
)
# Memória da sessão CDP de reserva (ver abrir_sessao_cdp): bytes guardados por resposta e no total
MEMORIA_CDP_POR_RESPOSTA = 100 * 1024 * 1024
MEMORIA_CDP_TOTAL = 300 * 1024 * 1024
SEMENTE_ORDEM = 42
MAX_TENTATIVAS_POR_ACTO = 3
ESPERAS_APOS_FALHA_MIN = (1, 5, 15, 60)
MAX_FALHAS_SEGUIDAS = 10
REINICIAR_BROWSER_A_CADA = 500
MAX_ABERTURAS_BROWSER = 5  # tentativas de reabrir o browser a meio de uma execução
RESULTADOS_COM_ACTO = ("com_texto", "sem_texto")


# ---------------------------------------------------------------------------
# Base de dados
# ---------------------------------------------------------------------------

def agora_texto() -> str:
    """Devolve a data e a hora actuais no formato da base (AAAA-MM-DD HH:MM:SS, hora local)."""
    return datetime.now().isoformat(sep=" ", timespec="seconds")


def abrir_base(caminho: Path) -> sqlite3.Connection:
    """
    Abre a base de dados e activa as chaves estrangeiras.

    Se o ficheiro não existir, cria a base a partir do esquema_dr-1serie-2006_2027.sql.

    Parâmetros:
        caminho: ficheiro da base SQLite.

    Retorno:
        Ligação à base, com PRAGMA foreign_keys = ON.
    """
    nova = not caminho.exists()
    ligacao = sqlite3.connect(caminho, timeout=30)
    if nova:
        ligacao.executescript(ESQUEMA.read_text(encoding="utf-8"))
        print(f"Base nova criada a partir do esquema: {caminho}", flush=True)
    ligacao.execute("PRAGMA foreign_keys = ON")
    existentes = {linha[0] for linha in ligacao.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    em_falta = [tabela for tabela in TABELAS_NECESSARIAS if tabela not in existentes]
    if em_falta:
        ligacao.close()
        raise SystemExit(f"A base {caminho} não tem as tabelas {', '.join(em_falta)}: não é a base do esquema.")
    return ligacao


def reservar_execucao(base: Path):
    """
    Reserva a base para esta execução, para não haver duas a fazer pedidos ao portal ao mesmo tempo.

    Duas recolhas ao mesmo tempo abrem os mesmos actos: a segunda reescrevia ficheiros em bruto já
    gravados, e o SHA-256 da base deixava de lhes corresponder. O ficheiro <base>.em_uso fica
    trancado pelo Windows enquanto o programa corre; se o programa morrer, o Windows solta-o.

    Parâmetros:
        base: ficheiro da base SQLite.

    Retorno:
        O ficheiro trancado, para entregar a libertar_execucao.

    Termina o programa se outra execução já tiver a base reservada.
    """
    ficheiro = base.with_name(base.name + ".em_uso").open("a")
    try:
        msvcrt.locking(ficheiro.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        ficheiro.close()
        raise SystemExit(f"Já há outra execução a usar a base {base}: só pode haver uma de cada vez.")
    return ficheiro


def libertar_execucao(ficheiro) -> None:
    """
    Solta a reserva da base e apaga o ficheiro .em_uso.

    Parâmetros:
        ficheiro: ficheiro devolvido por reservar_execucao.
    """
    ficheiro.close()
    try:
        os.remove(ficheiro.name)
    except OSError:
        pass  # outra execução está a tentar abri-lo: o ficheiro vazio não faz mal


def actualizar_estatisticas(ligacao: sqlite3.Connection) -> None:
    """
    Corre ANALYZE, para o SQLite escolher bem como fazer as consultas depois de muitas inserções.

    Se a base estiver bloqueada por outro programa, avisa e segue: os dados já estão gravados.

    Parâmetros:
        ligacao: ligação à base.
    """
    try:
        ligacao.execute("ANALYZE")
        ligacao.commit()
    except sqlite3.OperationalError as excepcao:
        print(f"O ANALYZE não correu ({excepcao}); os dados estão gravados.", flush=True)


def texto_ou_nulo(valor):
    """
    Converte um campo curto do portal para gravar na base.

    Parâmetros:
        valor: valor do portal (texto, número ou None).

    Retorno:
        O texto sem espaços nas pontas, ou None se estiver vazio.
    """
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def validar_data(valor) -> str:
    """
    Confirma que um valor é uma data no formato AAAA-MM-DD.

    Parâmetros:
        valor: data vinda do portal.

    Retorno:
        A própria data, como texto.

    Levanta ValueError se o valor não for uma data válida nesse formato.
    """
    texto = texto_ou_nulo(valor) or ""
    try:
        valida = date.fromisoformat(texto).isoformat() == texto
    except ValueError:
        valida = False
    if not valida:
        raise ValueError(f"data de publicação inválida: {valor!r}")
    return texto


# ---------------------------------------------------------------------------
# Fase do índice
# ---------------------------------------------------------------------------

def mes_valido(texto: str) -> str:
    """
    Valida um mês escrito como AAAA-MM (usado pelos argumentos --de e --ate).

    Parâmetros:
        texto: mês escrito pelo utilizador.

    Retorno:
        O próprio texto, se for válido.
    """
    try:
        datetime.strptime(texto, "%Y-%m")
    except ValueError:
        raise argparse.ArgumentTypeError(f"mês inválido: {texto!r} (formato AAAA-MM)")
    return texto


def meses_do_periodo(de: str, ate: str) -> list:
    """
    Lista os meses entre dois meses, inclusive.

    Parâmetros:
        de, ate: meses no formato AAAA-MM.

    Retorno:
        Lista de tuplos (primeiro dia, último dia), com as datas no formato AAAA-MM-DD.
    """
    ano, mes = int(de[:4]), int(de[5:7])
    fim = (int(ate[:4]), int(ate[5:7]))
    meses = []
    while (ano, mes) <= fim:
        ultimo_dia = calendar.monthrange(ano, mes)[1]
        meses.append((f"{ano}-{mes:02d}-01", f"{ano}-{mes:02d}-{ultimo_dia:02d}"))
        if mes == 12:
            ano, mes = ano + 1, 1
        else:
            mes += 1
    return meses


def mes_ja_pesquisado(ligacao: sqlite3.Connection, data_de: str, data_ate: str) -> bool:
    """
    Diz se um mês já foi pesquisado.

    Cada mês é gravado numa só transacção, com a consulta do mês inteiro: se essa consulta
    existe, o mês ficou gravado por completo.

    Parâmetros:
        ligacao: ligação à base.
        data_de, data_ate: primeiro e último dia do mês (AAAA-MM-DD).

    Retorno:
        True se o mês já está na tabela consultas.
    """
    linha = ligacao.execute(
        "SELECT 1 FROM consultas WHERE data_de = ? AND data_ate = ? LIMIT 1", (data_de, data_ate)
    ).fetchone()
    return linha is not None


def meses_por_pesquisar(ligacao: sqlite3.Connection, de: str, ate: str, hoje: date) -> list:
    """
    Escolhe os meses do período que ainda falta pesquisar.

    Ficam de fora os meses já pesquisados e os que ainda não acabaram (o índice de um mês
    incompleto ficaria incompleto e o mês não voltaria a ser pesquisado).

    Parâmetros:
        ligacao: ligação à base.
        de, ate: meses no formato AAAA-MM.
        hoje: data de hoje.

    Retorno:
        Lista de tuplos (primeiro dia, último dia).
    """
    pendentes = []
    for data_de, data_ate in meses_do_periodo(de, ate):
        if date.fromisoformat(data_ate) >= hoje:
            print(f"{data_de[:7]}: o mês ainda não acabou; fica para depois.", flush=True)
        elif not mes_ja_pesquisado(ligacao, data_de, data_ate):
            pendentes.append((data_de, data_ate))
    return pendentes


def ler_resultados(respostas: list) -> tuple:
    """
    Lê o total e os resultados das respostas DataActionGetPesquisas do servidor.

    Parâmetros:
        respostas: respostas JSON da pesquisa (o campo data.Resultado é JSON em texto).

    Retorno:
        Tuplo (total indicado pelo servidor ou None, resultados do servidor por id).
    """
    total = None
    resultados = {}
    for resposta in respostas:
        resultado_texto = resposta.get("data", {}).get("Resultado", "")
        if not resultado_texto:
            continue
        resultado = json.loads(resultado_texto)
        total = resultado.get("hits", {}).get("total", {}).get("value", total)
        for hit in resultado.get("hits", {}).get("hits", []):
            fonte = hit.get("_source", {})
            if fonte.get("id"):
                resultados[str(fonte.get("dbId") or fonte.get("id").split("_")[0])] = fonte
    return total, resultados


def esperar_resultados(page, respostas: list, inicio: int) -> bool:
    """
    Espera que chegue do servidor uma resposta da pesquisa com o total de resultados.

    Parâmetros:
        page: página do Playwright.
        respostas: respostas da pesquisa recebidas até agora (a lista cresce enquanto se espera).
        inicio: posição na lista a partir da qual as respostas contam como novas.

    Retorno:
        True se a resposta chegou no prazo de PRAZO_PESQUISA_S segundos; False se não chegou.
    """
    prazo = time.perf_counter() + PRAZO_PESQUISA_S
    while time.perf_counter() < prazo:
        total, _ = ler_resultados(respostas[inicio:])
        if total is not None:
            return True
        page.wait_for_timeout(150)
    return False


def pesquisar_intervalo(page, data_de: str, data_ate: str, pausa: float) -> tuple:
    """
    Faz uma pesquisa avançada na 1.ª série entre duas datas.

    Espera pelas respostas do servidor (no máximo PRAZO_PESQUISA_S segundos em cada passo), e
    não um tempo fixo. Se a primeira página não trouxer todos os resultados e eles couberem
    numa página de 200, muda o número de resultados por página.

    Parâmetros:
        page: página do Playwright.
        data_de, data_ate: datas no formato AAAA-MM-DD (inclusivas).
        pausa: segundos de espera entre o formulário, a pesquisa e a mudança de página.

    Retorno:
        Tuplo (total indicado pelo servidor, resultados do servidor por id,
        ligações /dr/detalhe/ encontradas na página).

    Levanta ValueError se o servidor não responder à pesquisa no prazo.
    """
    respostas = []

    def guardar_resposta(resposta):
        """Guarda o JSON das respostas da pesquisa (chamada pelo Playwright a cada resposta)."""
        if "DataActionGetPesquisas" in resposta.url:
            try:
                respostas.append(json.loads(resposta.text()))
            except Exception:
                pass

    page.on("response", guardar_resposta)
    try:
        page.goto(f"{URL_BASE}/dr/pesquisa-avancada", wait_until="networkidle", timeout=45000)
        time.sleep(pausa)
        page.locator("#CheckboxAtos9").check()
        page.wait_for_timeout(800)
        campos_data = page.locator("input[placeholder='AAAA-MM-DD']:visible")
        campos_data.nth(0).fill(data_de)
        campos_data.nth(0).press("Enter")
        campos_data.nth(1).fill(data_ate)
        campos_data.nth(1).press("Enter")
        page.wait_for_timeout(300)
        page.locator("#Pesquisar").click()
        if not esperar_resultados(page, respostas, 0):
            raise ValueError(f"a pesquisa de {data_de} a {data_ate} não teve resposta do servidor "
                             f"em {PRAZO_PESQUISA_S:.0f} s")
        page.wait_for_timeout(2000)  # margem para a página mostrar os resultados e o selector
        total, resultados = ler_resultados(respostas)

        # Se a primeira página não trouxe todos os resultados e eles cabem numa página de 200,
        # pôr o maior número de resultados por página que o selector oferecer. O portal só mostra
        # as opções que fazem sentido para o número de resultados, e pode nem mostrar o selector.
        # Com mais de 200 resultados não vale a pena: o intervalo vai ser partido ao meio.
        # Se a página nova não chegar no prazo, ficam os resultados da primeira, e o intervalo
        # também é partido ao meio.
        if len(resultados) < total <= RESULTADOS_POR_PAGINA:
            opcoes = [texto.strip() for texto in page.locator("#Dropdown2 option").all_inner_texts()]
            tamanhos = [int(texto) for texto in opcoes if texto.isdigit() and int(texto) <= RESULTADOS_POR_PAGINA]
            if tamanhos and max(tamanhos) > min(tamanhos):
                primeira_nova = len(respostas)
                time.sleep(pausa)
                page.locator("#Dropdown2").select_option(label=str(max(tamanhos)))
                if esperar_resultados(page, respostas, primeira_nova):
                    page.wait_for_timeout(2500)  # margem para a página mostrar as ligações
                    total, resultados = ler_resultados(respostas[primeira_nova:])

        ligacoes = page.eval_on_selector_all(
            "a[href*='/dr/detalhe/']",
            "els => els.map(e => ({text: (e.innerText||'').trim(), href: e.getAttribute('href')}))",
        )
    finally:
        page.remove_listener("response", guardar_resposta)
    return total, resultados, ligacoes


def pesquisar_com_particao(page, data_de: str, data_ate: str, limite: int, pausa: float, consultas: list) -> None:
    """
    Pesquisa um intervalo de datas e parte-o ao meio enquanto o servidor indicar mais
    resultados do que o limite, ou mais do que os que chegaram à página.

    Parâmetros:
        page: página do Playwright.
        data_de, data_ate: datas AAAA-MM-DD (inclusivas).
        limite: número máximo de resultados aceite numa só consulta.
        pausa: segundos de espera entre consultas.
        consultas: lista onde se junta cada consulta feita, com os seus resultados
            (modificada no lugar).
    """
    feita_em = agora_texto()
    total, resultados, ligacoes = pesquisar_intervalo(page, data_de, data_ate, pausa)
    consultas.append({
        "data_de": data_de,
        "data_ate": data_ate,
        "total_servidor": total,
        "resultados": resultados,
        "ligacoes": ligacoes,
        "feita_em": feita_em,
    })
    print(f"  consulta {data_de} a {data_ate}: {total} no servidor, {len(resultados)} recebidos", flush=True)
    time.sleep(pausa)

    inicio, fim = date.fromisoformat(data_de), date.fromisoformat(data_ate)
    incompleto = total is not None and (total > limite or total > len(resultados))
    if incompleto and inicio < fim:
        meio = inicio + (fim - inicio) // 2
        pesquisar_com_particao(page, data_de, meio.isoformat(), limite, pausa, consultas)
        pesquisar_com_particao(page, (meio + timedelta(days=1)).isoformat(), data_ate, limite, pausa, consultas)
    elif total is not None and total > len(resultados):
        print(f"  AVISO: {data_de} tem {total} actos e só chegaram {len(resultados)}", flush=True)


def id_do_endereco(href: str) -> str:
    """Devolve o id do acto, que é o número no fim do endereço de detalhe (ex. .../231-a-2026-1201465456)."""
    return href.rstrip("/").split("-")[-1]


def criar_slug(texto: str, tirar_palavras_ligacao: bool = True) -> str:
    """
    Converte um texto em segmento de endereço: sem acentos, em minúsculas, com hífenes.

    Parâmetros:
        texto: texto a converter (ex. «Decreto Legislativo Regional»).
        tirar_palavras_ligacao: se True, tira também as palavras de PALAVRAS_LIGACAO
            («do», «da», «a», ...). Serve para o tipo; no número tem de ser False, porque
            a letra de «1-A/2020» fica no endereço.

    Retorno:
        O segmento (ex. «decreto-legislativo-regional»).
    """
    sem_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii").lower()
    partes = [parte for parte in re.split(r"[^a-z0-9]+", sem_acentos) if parte]
    if tirar_palavras_ligacao:
        partes = [parte for parte in partes if parte not in PALAVRAS_LIGACAO]
    return "-".join(partes)


def construir_href(fonte: dict, id_texto: str) -> str:
    """
    Constrói o endereço de detalhe de um acto a partir dos metadados do servidor.

    O portal não abre o acto só pelo id no fim do endereço: com o resto do endereço errado,
    manda para /dr/error. Por isso o endereço segue a regra das ligações do próprio portal,
    confirmada nas 11 003 ligações do índice de 2020-01 a 2026-11 (10/12/2026):
      - tipo sem acentos e sem «do», «da», «de», «dos», «das» e «a»;
      - do número só fica «N/AAAA»: o portal tira o que vem depois do ano (/A, /M, /1).
    Exemplos: Decreto Regulamentar Regional 1/2020/M → decreto-regulamentar-regional/1-2020-<id>;
    Portaria 76/2024/1 → portaria/76-2024-<id>; Decreto-Lei 1-A/2020 → decreto-lei/1-a-2020-<id>.

    Parâmetros:
        fonte: resultado do servidor para o acto.
        id_texto: id do acto.

    Retorno:
        Endereço relativo da página de detalhe.
    """
    numero_e_ano = "/".join((fonte.get("numero") or "").split("/")[:2])
    numero = criar_slug(numero_e_ano, tirar_palavras_ligacao=False)
    tipo = criar_slug(fonte.get("tipo") or "") or "diploma"
    return f"/dr/detalhe/{tipo}/{numero + '-' if numero else ''}{id_texto}"


def e_ligacao_de_resultado(ligacao: dict) -> bool:
    """
    Diz se uma ligação da página é a de um resultado, e não uma citação dentro de outro resultado.

    O texto de um resultado traz o Diário («Lei n.º 65/2026 - Diário da República n.º 214/2026,
    Série I de 2026-11-05»); o de uma citação traz só o acto («Lei n.º 65/2026»).

    Parâmetros:
        ligacao: ligação da página, com text e href.

    Retorno:
        True se for a ligação de um resultado.
    """
    return "Diário da República n.º" in (ligacao.get("text") or "")


def compilar_indice(consultas: list) -> tuple:
    """
    Junta os resultados das consultas de um mês nas linhas da tabela indice.

    Só se aceitam ligações da página cujo id vem nos resultados do servidor. Se um acto tiver
    várias, vale a do próprio resultado; uma citação só serve para o endereço, e o título vem do
    servidor. Os resultados sem ligação na página recebem um endereço construído a partir dos
    metadados.

    Parâmetros:
        consultas: consultas feitas para o mês, com resultados e ligações.

    Retorno:
        Tuplo (linhas para a tabela indice, número de ligações da página ignoradas).
    """
    fontes = {}
    for consulta in consultas:
        for id_texto, fonte in consulta["resultados"].items():
            if id_texto not in fontes:
                fontes[id_texto] = fonte

    ligacoes_aceites = {}
    ignoradas = set()
    for consulta in consultas:
        for ligacao in consulta["ligacoes"]:
            href = ligacao.get("href") or ""
            id_texto = id_do_endereco(href)
            if id_texto in fontes:
                aceite = ligacoes_aceites.get(id_texto)
                if aceite is None or (e_ligacao_de_resultado(ligacao) and not e_ligacao_de_resultado(aceite)):
                    ligacoes_aceites[id_texto] = ligacao
            elif href:
                ignoradas.add(href)

    linhas = []
    for id_texto, fonte in fontes.items():
        ligacao = ligacoes_aceites.get(id_texto)
        if ligacao is not None:
            href, titulo, construido = ligacao["href"], ligacao.get("text"), 0
            if not e_ligacao_de_resultado(ligacao):
                titulo = fonte.get("title") or titulo
        else:
            href, titulo, construido = construir_href(fonte, id_texto), fonte.get("title"), 1
        linhas.append({
            "id_acto": int(id_texto),
            "data_publicacao": validar_data(fonte.get("dataPublicacao")),
            "tipo": texto_ou_nulo(fonte.get("tipo")),
            "numero": texto_ou_nulo(fonte.get("numero")),
            "titulo": texto_ou_nulo(titulo),
            "url_detalhe": href if href.startswith("http") else URL_BASE + href,
            "url_construido": construido,
        })
    return linhas, len(ignoradas)


def gravar_mes(ligacao: sqlite3.Connection, consultas: list, linhas_indice: list) -> None:
    """
    Grava as consultas e o índice de um mês numa só transacção.

    Um acto que já esteja no índice mantém a linha que tem; a consulta nova fica ligada a
    ele em consultas_actos.

    Parâmetros:
        ligacao: ligação à base.
        consultas: consultas feitas para o mês.
        linhas_indice: linhas para a tabela indice (de compilar_indice).
    """
    with ligacao:
        for linha in linhas_indice:
            ligacao.execute(
                """INSERT INTO indice (id_acto, data_publicacao, tipo, numero, titulo, url_detalhe, url_construido)
                   VALUES (:id_acto, :data_publicacao, :tipo, :numero, :titulo, :url_detalhe, :url_construido)
                   ON CONFLICT (id_acto) DO NOTHING""",
                linha,
            )
        for consulta in consultas:
            cursor = ligacao.execute(
                """INSERT INTO consultas (data_de, data_ate, total_servidor, resultados_recebidos, feita_em)
                   VALUES (?, ?, ?, ?, ?)""",
                (consulta["data_de"], consulta["data_ate"], consulta["total_servidor"],
                 len(consulta["resultados"]), consulta["feita_em"]),
            )
            for id_texto in consulta["resultados"]:
                ligacao.execute(
                    "INSERT INTO consultas_actos (id_consulta, id_acto) VALUES (?, ?)",
                    (cursor.lastrowid, int(id_texto)),
                )


def indexar_mes(page, ligacao: sqlite3.Connection, data_de: str, data_ate: str, limite: int, pausa: float) -> int:
    """
    Pesquisa um mês no portal e grava o seu índice.

    Parâmetros:
        page: página do Playwright.
        ligacao: ligação à base.
        data_de, data_ate: primeiro e último dia do mês.
        limite: número máximo de resultados aceite numa só consulta.
        pausa: segundos de espera entre consultas.

    Retorno:
        Número de actos gravados no índice do mês.

    Levanta ValueError se uma pesquisa não tiver resposta do servidor, se um resultado tiver
    uma data inválida, ou se o número de actos encontrados não for o total que o servidor
    indica para o mês. Nesse caso nada do mês é gravado, e o mês volta a ser pesquisado na
    execução seguinte.
    """
    print(f"Índice {data_de[:7]}:", flush=True)
    consultas = []
    pesquisar_com_particao(page, data_de, data_ate, limite, pausa, consultas)
    linhas, ignoradas = compilar_indice(consultas)
    total_mes = consultas[0]["total_servidor"]
    if len(linhas) != total_mes:
        raise ValueError(f"o servidor indica {total_mes} actos no mês e as pesquisas devolveram "
                         f"{len(linhas)}: o mês não é gravado")
    gravar_mes(ligacao, consultas, linhas)
    construidos = sum(linha["url_construido"] for linha in linhas)
    print(
        f"  {len(linhas)} actos no índice, {construidos} com endereço construído. "
        f"Ligações da página ignoradas por não serem resultados da pesquisa: {ignoradas}.",
        flush=True,
    )
    return len(linhas)


# ---------------------------------------------------------------------------
# Fase da recolha
# ---------------------------------------------------------------------------

def chave_aleatoria(item: dict) -> str:
    """
    Devolve a chave que ordena os actos de forma aleatória, mas sempre igual.

    A chave é o SHA-256 da semente com o id do acto: a ordem não depende do dia nem de
    quantos actos faltam recolher.

    Parâmetros:
        item: acto por recolher, com o campo id_acto.

    Retorno:
        Texto que serve de chave de ordenação.
    """
    return hashlib.sha256(f"{SEMENTE_ORDEM}-{item['id_acto']}".encode("utf-8")).hexdigest()


def listar_por_recolher(ligacao: sqlite3.Connection) -> list:
    """
    Lista os actos do índice que ainda faltam recolher, pela ordem aleatória fixa.

    Ficam de fora os actos que já falharam MAX_TENTATIVAS_POR_ACTO vezes.

    Parâmetros:
        ligacao: ligação à base.

    Retorno:
        Lista de dicionários com id_acto, data_publicacao, tipo e url_detalhe.
    """
    linhas = ligacao.execute(
        """SELECT id_acto, data_publicacao, tipo, url_detalhe
           FROM v_actos_por_recolher
           WHERE tentativas_falhadas < ?""",
        (MAX_TENTATIVAS_POR_ACTO,),
    ).fetchall()
    lista = [
        {"id_acto": id_acto, "data_publicacao": data_publicacao, "tipo": tipo, "url_detalhe": url_detalhe}
        for id_acto, data_publicacao, tipo, url_detalhe in linhas
    ]
    lista.sort(key=chave_aleatoria)
    return lista


def inteiro_positivo(texto: str) -> int:
    """
    Valida um número de actos ou de resultados (argumentos --maximo, --por-ano e --limite-resultados).

    Parâmetros:
        texto: número escrito pelo utilizador.

    Retorno:
        O número, se for um inteiro igual ou superior a 1.

    Levanta argparse.ArgumentTypeError se não for: 0 ou um número negativo não são um limite.
    """
    try:
        numero = int(texto)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{texto!r} não é um número inteiro")
    if numero < 1:
        raise argparse.ArgumentTypeError(f"tem de ser 1 ou mais, e não {numero}")
    return numero


def pausa_valida(texto: str) -> float:
    """
    Valida a pausa entre páginas (argumento --pausa).

    Parâmetros:
        texto: segundos escritos pelo utilizador.

    Retorno:
        Os segundos, se forem um número igual ou superior a 0.

    Levanta argparse.ArgumentTypeError se não forem: uma pausa negativa parava a recolha com um
    erro logo a seguir ao primeiro acto.
    """
    try:
        pausa = float(texto)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{texto!r} não é um número")
    if not 0 <= pausa < float("inf"):  # apanha também «nan»
        raise argparse.ArgumentTypeError(f"tem de ser 0 ou mais segundos, e não {texto}")
    return pausa


def escolher_piloto(lista: list, por_ano: int) -> list:
    """
    Escolhe os primeiros actos de cada ano, pela ordem da lista.

    Parâmetros:
        lista: actos por recolher, já pela ordem aleatória fixa.
        por_ano: número de actos de cada ano.

    Retorno:
        Lista com até por_ano actos de cada ano.
    """
    escolhidos = []
    contagem = Counter()
    for item in lista:
        ano = item["data_publicacao"][:4]
        if contagem[ano] < por_ano:
            escolhidos.append(item)
            contagem[ano] += 1
    print("Piloto: " + ", ".join(f"{ano}: {quantidade}" for ano, quantidade in sorted(contagem.items())), flush=True)
    return escolhidos


def abrir_browser(playwright) -> tuple:
    """
    Abre o Microsoft Edge em modo headless, com o identificador do projecto.

    Se o processo da página morrer e o Edge continuar vivo, algumas chamadas ao Playwright (as da
    sessão CDP) ficavam à espera para sempre. Por isso, quando a página morre, fecha-se o browser:
    a chamada em curso falha logo e a execução continua com um browser novo.

    Parâmetros:
        playwright: objecto devolvido por sync_playwright().

    Retorno:
        Tuplo (browser, página).

    Levanta as excepções do Playwright. Se o Edge arrancar mas a página não abrir, fecha-o antes,
    para não ficar um Edge esquecido aberto.
    """
    browser = playwright.chromium.launch(channel="msedge", headless=True)
    try:
        page = browser.new_context(user_agent=USER_AGENT).new_page()
    except Exception:
        fechar_browser(browser)
        raise

    def fechar_ao_morrer(_pagina):
        """Fecha o browser quando a página morre (chamada pelo Playwright)."""
        print("A página do browser morreu: o browser é fechado.", flush=True)
        fechar_browser(browser)

    page.on("crash", fechar_ao_morrer)
    return browser, page


def fechar_browser(browser) -> None:
    """
    Fecha o browser, sem parar o programa se ele já tiver morrido ou já estiver fechado.

    Parâmetros:
        browser: browser devolvido por abrir_browser.
    """
    try:
        browser.close()
    except Exception:
        pass  # um browser que já morreu não precisa de ser fechado


def reabrir_browser(playwright) -> tuple:
    """
    Abre um browser novo a meio de uma execução e insiste se ele não arrancar.

    Entre tentativas espera o mesmo que depois de uma falha (calcular_espera_s): um arranque
    falhado do Edge, por exemplo durante uma actualização, não acaba com a execução.

    Parâmetros:
        playwright: objecto devolvido por sync_playwright().

    Retorno:
        Tuplo (browser, página).

    Levanta a excepção da última tentativa se o browser não abrir em MAX_ABERTURAS_BROWSER vezes.
    """
    for abertura in range(1, MAX_ABERTURAS_BROWSER + 1):
        try:
            return abrir_browser(playwright)
        except Exception as excepcao:
            print(f"O browser não abriu (tentativa {abertura} de {MAX_ABERTURAS_BROWSER}): "
                  f"{type(excepcao).__name__}: {excepcao}", flush=True)
            if abertura == MAX_ABERTURAS_BROWSER:
                raise
        espera = calcular_espera_s(abertura)
        print(f"Espera de {espera / 60:.0f} min antes de tentar abrir o browser outra vez.", flush=True)
        time.sleep(espera)


def tem_respostas_necessarias(respostas: list) -> bool:
    """Diz se já chegaram as três respostas de que a recolha precisa."""
    for chave in RESPOSTAS_NECESSARIAS:
        if not any(chave in resposta["url"] for resposta in respostas):
            return False
    return True


def e_resposta_necessaria(url: str) -> bool:
    """Diz se o endereço é o de uma das três respostas de que a recolha precisa."""
    return "/screenservices/" in url and any(chave in url for chave in RESPOSTAS_NECESSARIAS)


def abrir_sessao_cdp(page):
    """
    Abre na página uma sessão CDP nossa, com mais memória para os corpos das respostas.

    O browser guarda o corpo de cada resposta para cada sessão que observa a rede, até ao limite
    dessa sessão, e descarta-o se o passar. A sessão do Playwright usa os limites por omissão: com
    eles, o browser descartou o conteúdo da RCM 136/2024 (10 486 585 bytes, por HTTP/3) antes de
    o Playwright o ler (11/12/2026). Esta sessão guarda até MEMORIA_CDP_POR_RESPOSTA bytes por
    resposta e serve de reserva em ler_corpos_em_falta.

    Parâmetros:
        page: página do Playwright.

    Retorno:
        A sessão CDP, já a observar a rede.
    """
    sessao = page.context.new_cdp_session(page)
    sessao.send("Network.enable", {"maxResourceBufferSize": MEMORIA_CDP_POR_RESPOSTA,
                                   "maxTotalBufferSize": MEMORIA_CDP_TOTAL})
    return sessao


def ler_corpos_em_falta(sessao, respostas: list, ids_cdp: dict) -> None:
    """
    Lê pela sessão CDP de reserva o corpo das respostas necessárias que o Playwright não conseguiu ler.

    O corpo lido é o mesmo que a página recebeu: não há um segundo pedido ao portal. Se também a
    sessão de reserva o tiver perdido, o corpo fica None e a tentativa fica sem_dados, como antes.

    Parâmetros:
        sessao: sessão de abrir_sessao_cdp.
        respostas: respostas capturadas; aqui é preenchido o corpo das que faltam.
        ids_cdp: endereço -> ids CDP das respostas necessárias, pela ordem em que chegaram.
    """
    vistas = Counter()
    for resposta in respostas:
        url = resposta["url"]
        posicao = vistas[url]
        vistas[url] += 1
        ids = ids_cdp.get(url, [])
        if resposta["corpo"] is not None or not e_resposta_necessaria(url) or posicao >= len(ids):
            continue
        try:
            lido = sessao.send("Network.getResponseBody", {"requestId": ids[posicao]})
            corpo = base64.b64decode(lido["body"]).decode("utf-8") if lido.get("base64Encoded") else lido["body"]
        except Exception:
            continue  # também a sessão de reserva o perdeu: a tentativa fica sem_dados
        resposta["corpo"] = corpo
        print(f"Corpo de {url.split('/')[-1]} lido pela sessão CDP de reserva ({len(corpo)} caracteres).", flush=True)


def capturar_acto(page, url_detalhe: str) -> dict:
    """
    Abre a página de um acto e guarda as respostas JSON que a página carrega.

    Espera até chegarem as três respostas necessárias, no máximo PRAZO_RESPOSTAS_S segundos.
    Os corpos são lidos pelo Playwright; o de uma resposta necessária que o Playwright não consiga
    ler (como o de um acto muito grande) é lido depois pela sessão CDP de reserva, que vê a mesma
    resposta (abrir_sessao_cdp e ler_corpos_em_falta).

    Parâmetros:
        page: página do Playwright.
        url_detalhe: endereço completo da página do acto.

    Retorno:
        Dicionário com estado_http_pagina (código HTTP da página, ou None), respostas
        (lista de dicionários com url, estado_http e corpo, este exactamente como chegou)
        e duracao_s (segundos até à última resposta esperada, sem a pausa entre páginas).

    Levanta as excepções do Playwright (por exemplo, tempo esgotado ao abrir a página).
    """
    respostas = []
    ids_cdp = {}

    def guardar_resposta(resposta):
        """Guarda url, código HTTP e corpo das respostas de dados (chamada pelo Playwright a cada resposta)."""
        if "/screenservices/" not in resposta.url:
            return
        try:
            corpo = resposta.text()
        except Exception:
            corpo = None
        respostas.append({"url": resposta.url, "estado_http": resposta.status, "corpo": corpo})

    def guardar_id_cdp(evento):
        """Guarda o id CDP de cada resposta necessária (chamada pela sessão de reserva a cada resposta)."""
        url = evento["response"]["url"]
        if e_resposta_necessaria(url):
            ids_cdp.setdefault(url, []).append(evento["requestId"])

    inicio = time.perf_counter()
    sessao = abrir_sessao_cdp(page)
    sessao.on("Network.responseReceived", guardar_id_cdp)
    page.on("response", guardar_resposta)
    try:
        resposta_pagina = page.goto(url_detalhe, wait_until="domcontentloaded", timeout=45000)
        prazo = time.perf_counter() + PRAZO_RESPOSTAS_S
        while not tem_respostas_necessarias(respostas) and time.perf_counter() < prazo:
            page.wait_for_timeout(150)
        ler_corpos_em_falta(sessao, respostas, ids_cdp)
        duracao = time.perf_counter() - inicio
        page.wait_for_timeout(500)  # margem para as outras respostas da página
    finally:
        page.remove_listener("response", guardar_resposta)
        try:
            sessao.detach()
        except Exception:
            pass  # o browser morreu: a sessão já acabou
    return {
        "estado_http_pagina": resposta_pagina.status if resposta_pagina is not None else None,
        "respostas": respostas,
        "duracao_s": round(duracao, 3),
    }


def escolher_resposta(respostas: list, chave: str):
    """
    Escolhe a resposta de uma acção do portal: a primeira com HTTP 200, ou a primeira que houver.

    Parâmetros:
        respostas: respostas capturadas na página.
        chave: nome da acção (ex. DataActionGetAllConteudoDetalheData).

    Retorno:
        A resposta escolhida, ou None se a acção não respondeu.
    """
    candidatas = [resposta for resposta in respostas if chave in resposta["url"]]
    for resposta in candidatas:
        if resposta["estado_http"] == 200:
            return resposta
    return candidatas[0] if candidatas else None


def classificar_captura(captura: dict, id_acto: int) -> dict:
    """
    Decide o resultado de uma tentativa a partir das respostas capturadas.

    Resultados: com_texto, sem_texto, sem_dados (o portal devolveu o acto vazio, falta uma
    resposta necessária, não é JSON ou não traz dados, ou é de outro acto) e erro_http (a página ou
    uma resposta necessária deu erro HTTP).

    Parâmetros:
        captura: resultado de capturar_acto.
        id_acto: id do acto pedido.

    Retorno:
        Dicionário com resultado, codigo_http, erro e dados (o campo data de cada resposta
        necessária, só quando o resultado é com_texto ou sem_texto).
    """
    estado_pagina = captura["estado_http_pagina"]
    if estado_pagina is not None and estado_pagina >= 400:
        return {"resultado": "erro_http", "codigo_http": estado_pagina, "erro": "página do acto", "dados": None}

    dados = {}
    em_falta = []
    for chave in RESPOSTAS_NECESSARIAS:
        resposta = escolher_resposta(captura["respostas"], chave)
        if resposta is None:
            em_falta.append(chave)
            continue
        if resposta["estado_http"] >= 400:
            return {"resultado": "erro_http", "codigo_http": resposta["estado_http"], "erro": chave, "dados": None}
        try:
            recebidos = json.loads(resposta["corpo"]).get("data")
        except (TypeError, ValueError, AttributeError):
            recebidos = None
        if isinstance(recebidos, dict) and recebidos:
            dados[chave] = recebidos
        else:
            em_falta.append(chave)  # um menu vazio, por exemplo, daria os indicadores todos a 0

    # O portal às vezes devolve o acto vazio (Id 0, data 1900-01-01) e manda a página para /dr/error,
    # que já não pede o menu lateral; foi o caso do Acórdão do STJ 1/2021 (id 164955309) a 11/12/2026.
    conteudo = (dados.get("DataActionGetAllConteudoDetalheData") or {}).get("DetalheConteudo") or {}
    if str(conteudo.get("Id")) == "0":
        return {"resultado": "sem_dados", "codigo_http": None,
                "erro": "o portal devolveu o acto vazio (Id 0)", "dados": None}
    if em_falta:
        return {"resultado": "sem_dados", "codigo_http": None,
                "erro": "sem resposta válida de " + ", ".join(em_falta), "dados": None}

    if str(conteudo.get("Id") or "") != str(id_acto):
        return {"resultado": "sem_dados", "codigo_http": None,
                "erro": f"a página devolveu o acto {conteudo.get('Id')!r} em vez de {id_acto}", "dados": None}
    resultado = "com_texto" if (conteudo.get("Texto") or "").strip() else "sem_texto"
    return {"resultado": resultado, "codigo_http": None, "erro": None, "dados": dados}


def extrair_linha_acto(item: dict, dados: dict, recolhido_em: str, resultado: str) -> tuple:
    """
    Extrai das respostas do portal os campos da tabela actos e da tabela textos.

    Parâmetros:
        item: acto por recolher (id_acto, tipo do índice, url_detalhe).
        dados: campo data de cada resposta necessária (de classificar_captura).
        recolhido_em: quando a página foi lida (AAAA-MM-DD HH:MM:SS).
        resultado: com_texto ou sem_texto.

    Retorno:
        Tuplo (linha da tabela actos sem os campos bruto_*, texto simples, texto em HTML).

    Levanta ValueError se o acto não tiver tipo, nem na página nem no índice, ou se a data
    de publicação for inválida.
    """
    conteudo = dados["DataActionGetAllConteudoDetalheData"].get("DetalheConteudo") or {}
    schema = dados["ActionGetSchemaOrgGeneralInfo"]
    menu = dados["DataActionGetAllLeftMenuData"]
    tipo = texto_ou_nulo(conteudo.get("TipoDiploma")) or texto_ou_nulo(item.get("tipo"))
    if tipo is None:
        raise ValueError("o acto não tem tipo, nem na página nem no índice")
    texto = conteudo.get("Texto") or None
    texto_html = conteudo.get("TextoFormatado") or None
    linha = {
        "id_acto": item["id_acto"],
        "tipo": tipo,
        "numero": texto_ou_nulo(conteudo.get("Numero")),
        "titulo": texto_ou_nulo(conteudo.get("Titulo")),
        "sumario": texto_ou_nulo(conteudo.get("Sumario")),
        "emissor": texto_ou_nulo(conteudo.get("Emissor")),
        "emissor_acronimo": texto_ou_nulo(conteudo.get("EmissorAcronimo")),
        "data_publicacao": validar_data(conteudo.get("DataPublicacao")),
        "publicacao": texto_ou_nulo(conteudo.get("Publicacao")),
        "eli": texto_ou_nulo(conteudo.get("ELI")),
        "url_detalhe": item["url_detalhe"],
        "url_pdf": texto_ou_nulo(conteudo.get("URL_PDF")),
        "vigencia": texto_ou_nulo(conteudo.get("Vigencia")),
        "portal_ue": int(bool(menu.get("HasDireitoUniaoEuropeia"))),
        "portal_ue_actos": texto_ou_nulo(schema.get("EliTransposeText")),
        "portal_modificacoes": int(bool(menu.get("HasModificacao"))),
        "portal_consolidada": int(bool(menu.get("HasLegConsPublished"))),
        "portal_rectificacao": int(bool(menu.get("HasRectificacao"))),
        "palavras": len((texto or "").split()),
        "estado": resultado,
        "recolhido_em": recolhido_em,
    }
    return linha, texto, texto_html


def gravar_bruto(pasta_base: Path, linha: dict, recolhido_em: str, respostas: list) -> tuple:
    """
    Grava as respostas do portal sem alterações em bruto/AAAA/MM/<id_acto>.json.

    O ficheiro é escrito primeiro com outro nome, forçado para o disco (fsync) e só depois
    renomeado, para nunca ficar um ficheiro a meio com o nome definitivo, nem com uma falha de luz.

    Parâmetros:
        pasta_base: pasta da base de dados (os caminhos em bruto são relativos a ela).
        linha: linha da tabela actos (usa id_acto, data_publicacao e url_detalhe).
        recolhido_em: quando a página foi lida.
        respostas: respostas capturadas na página.

    Retorno:
        Tuplo (caminho relativo à pasta da base, SHA-256 dos bytes do ficheiro).
    """
    data_publicacao = linha["data_publicacao"]
    caminho_relativo = f"bruto/{data_publicacao[:4]}/{data_publicacao[5:7]}/{linha['id_acto']}.json"
    caminho = pasta_base / caminho_relativo
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conteudo = json.dumps(
        {
            "id_acto": linha["id_acto"],
            "url_detalhe": linha["url_detalhe"],
            "recolhido_em": recolhido_em,
            "respostas": respostas,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    temporario = caminho.with_name(caminho.name + ".tmp")
    with temporario.open("wb") as ficheiro:
        ficheiro.write(conteudo)
        ficheiro.flush()
        os.fsync(ficheiro.fileno())
    os.replace(temporario, caminho)
    return caminho_relativo, hashlib.sha256(conteudo).hexdigest()


def registar_tentativa(ligacao: sqlite3.Connection, tentativa: dict) -> None:
    """
    Grava uma tentativa na tabela tentativas, numa transacção própria.

    Parâmetros:
        ligacao: ligação à base.
        tentativa: dicionário com id_acto, inicio, duracao_s, resultado, codigo_http e erro.
    """
    with ligacao:
        ligacao.execute(
            """INSERT INTO tentativas (id_acto, inicio, duracao_s, resultado, codigo_http, erro)
               VALUES (:id_acto, :inicio, :duracao_s, :resultado, :codigo_http, :erro)""",
            tentativa,
        )


def registar_falha(ligacao: sqlite3.Connection, tentativa: dict) -> None:
    """
    Regista uma tentativa falhada, sem parar a execução se a base não a deixar gravar.

    Se outro programa tiver a base bloqueada (por exemplo, uma alteração por gravar no DBeaver), a
    tentativa fica só no ecrã: a recolha espera, como depois de qualquer falha, e continua.

    Parâmetros:
        ligacao: ligação à base.
        tentativa: tentativa falhada, como em registar_tentativa.
    """
    try:
        registar_tentativa(ligacao, tentativa)
    except sqlite3.Error as excepcao:
        print(f"A tentativa do acto {tentativa['id_acto']} não ficou na base "
              f"({type(excepcao).__name__}: {excepcao}). O erro era: {tentativa['erro']}", flush=True)


def gravar_acto(ligacao: sqlite3.Connection, linha: dict, texto, texto_html, tentativa: dict) -> None:
    """
    Grava um acto recolhido: a linha de actos, a de textos e a tentativa, numa só transacção.

    Parâmetros:
        ligacao: ligação à base.
        linha: linha completa da tabela actos.
        texto, texto_html: texto simples e texto em HTML (ou None).
        tentativa: tentativa que recolheu o acto.
    """
    with ligacao:
        ligacao.execute(
            """INSERT INTO actos (id_acto, tipo, numero, titulo, sumario, emissor, emissor_acronimo,
                   data_publicacao, publicacao, eli, url_detalhe, url_pdf, vigencia, portal_ue,
                   portal_ue_actos, portal_modificacoes, portal_consolidada, portal_rectificacao,
                   palavras, estado, recolhido_em, bruto_caminho, bruto_hash)
               VALUES (:id_acto, :tipo, :numero, :titulo, :sumario, :emissor, :emissor_acronimo,
                   :data_publicacao, :publicacao, :eli, :url_detalhe, :url_pdf, :vigencia, :portal_ue,
                   :portal_ue_actos, :portal_modificacoes, :portal_consolidada, :portal_rectificacao,
                   :palavras, :estado, :recolhido_em, :bruto_caminho, :bruto_hash)""",
            linha,
        )
        ligacao.execute(
            "INSERT INTO textos (id_acto, texto, texto_html) VALUES (?, ?, ?)",
            (linha["id_acto"], texto, texto_html),
        )
        ligacao.execute(
            """INSERT INTO tentativas (id_acto, inicio, duracao_s, resultado, codigo_http, erro)
               VALUES (:id_acto, :inicio, :duracao_s, :resultado, :codigo_http, :erro)""",
            tentativa,
        )


def processar_acto(ligacao: sqlite3.Connection, page, item: dict, pasta_base: Path) -> str:
    """
    Abre um acto, grava o ficheiro em bruto e as linhas da base, e regista a tentativa.

    Parâmetros:
        ligacao: ligação à base.
        page: página do Playwright.
        item: acto por recolher.
        pasta_base: pasta da base de dados.

    Retorno:
        Resultado da tentativa: com_texto, sem_texto, sem_dados, erro_http ou excepcao.
    """
    inicio = agora_texto()
    relogio = time.perf_counter()
    tentativa = {"id_acto": item["id_acto"], "inicio": inicio, "duracao_s": None,
                 "resultado": "excepcao", "codigo_http": None, "erro": None}
    try:
        captura = capturar_acto(page, item["url_detalhe"])
    except Exception as excepcao:
        tentativa["duracao_s"] = round(time.perf_counter() - relogio, 3)
        tentativa["erro"] = f"{type(excepcao).__name__}: {excepcao}"[:1000]
        registar_falha(ligacao, tentativa)
        return "excepcao"

    classificacao = classificar_captura(captura, item["id_acto"])
    tentativa["duracao_s"] = captura["duracao_s"]
    tentativa["resultado"] = classificacao["resultado"]
    tentativa["codigo_http"] = classificacao["codigo_http"]
    tentativa["erro"] = classificacao["erro"]
    if classificacao["resultado"] not in RESULTADOS_COM_ACTO:
        registar_falha(ligacao, tentativa)
        return classificacao["resultado"]

    try:
        linha, texto, texto_html = extrair_linha_acto(item, classificacao["dados"], inicio, classificacao["resultado"])
        linha["bruto_caminho"], linha["bruto_hash"] = gravar_bruto(pasta_base, linha, inicio, captura["respostas"])
        gravar_acto(ligacao, linha, texto, texto_html, tentativa)
    except (ValueError, OSError, sqlite3.Error) as excepcao:
        tentativa["resultado"] = "excepcao"
        tentativa["erro"] = f"{type(excepcao).__name__}: {excepcao}"[:1000]
        registar_falha(ligacao, tentativa)
        return "excepcao"
    return classificacao["resultado"]


def calcular_espera_s(falhas_seguidas: int) -> float:
    """
    Devolve a espera depois de uma falha, que cresce com o número de falhas seguidas.

    Parâmetros:
        falhas_seguidas: número de falhas seguidas, a contar com a última (1 ou mais).

    Retorno:
        Segundos de espera (1, 5, 15 e depois 60 minutos).
    """
    posicao = min(falhas_seguidas, len(ESPERAS_APOS_FALHA_MIN)) - 1
    return ESPERAS_APOS_FALHA_MIN[posicao] * 60.0


def recolher_lista(ligacao: sqlite3.Connection, lista: list, pasta_base: Path, pausa: float, playwright) -> Counter:
    """
    Recolhe os actos de uma lista, um de cada vez, com pausas e esperas crescentes depois de falhas.

    Depois de cada falha, fecha o browser e abre um novo antes do acto seguinte, como o índice:
    se o browser morrer a meio, só falha o acto em curso, e não todos os seguintes.
    Pára ao fim de MAX_FALHAS_SEGUIDAS falhas seguidas, ou quando o utilizador carrega em Ctrl+C;
    o que já foi gravado fica gravado.

    Parâmetros:
        ligacao: ligação à base.
        lista: actos por recolher.
        pasta_base: pasta da base de dados.
        pausa: segundos de pausa entre páginas.
        playwright: objecto devolvido por sync_playwright().

    Retorno:
        Contagem dos resultados das tentativas desta execução.
    """
    contagem = Counter()
    falhas_seguidas = 0
    browser, page = abrir_browser(playwright)
    try:
        for posicao, item in enumerate(lista, 1):
            if posicao > 1 and (posicao - 1) % REINICIAR_BROWSER_A_CADA == 0:
                fechar_browser(browser)
                browser, page = reabrir_browser(playwright)

            resultado = processar_acto(ligacao, page, item, pasta_base)
            contagem[resultado] += 1
            if posicao % 25 == 0 or posicao == len(lista):
                print(f"{posicao}/{len(lista)} actos processados: " + ", ".join(
                    f"{nome} {quantidade}" for nome, quantidade in sorted(contagem.items())), flush=True)

            if resultado in RESULTADOS_COM_ACTO:
                falhas_seguidas = 0
            else:
                falhas_seguidas += 1
                print(f"Falha ({resultado}) no acto {item['id_acto']}: {item['url_detalhe']}", flush=True)
                if falhas_seguidas >= MAX_FALHAS_SEGUIDAS:
                    print(f"{falhas_seguidas} falhas seguidas: a recolha pára aqui. "
                          "Ver a tabela tentativas antes de voltar a correr.", flush=True)
                    break
                if posicao == len(lista):
                    break  # era o último acto: não há nada que justifique esperar e reabrir o browser
                espera = calcular_espera_s(falhas_seguidas)
                print(f"Espera de {espera / 60:.0f} min e browser reaberto antes do acto seguinte.", flush=True)
                fechar_browser(browser)
                time.sleep(espera)
                browser, page = reabrir_browser(playwright)

            if posicao < len(lista):
                time.sleep(pausa)
    except KeyboardInterrupt:
        print("Recolha interrompida pelo utilizador; o que já foi gravado fica gravado.", flush=True)
    finally:
        fechar_browser(browser)
    return contagem


# ---------------------------------------------------------------------------
# Estado
# ---------------------------------------------------------------------------

def mostrar_estado(ligacao: sqlite3.Connection) -> None:
    """
    Mostra o ponto da situação do índice e da recolha, sem fazer pedidos ao portal.

    Parâmetros:
        ligacao: ligação à base.
    """
    meses, primeiro, ultimo = ligacao.execute(
        """SELECT count(*), min(data_de), max(data_ate) FROM consultas
           WHERE substr(data_de, 9, 2) = '01' AND data_ate = date(data_de, '+1 month', '-1 day')"""
    ).fetchone()
    no_indice = ligacao.execute("SELECT count(*) FROM indice").fetchone()[0]
    print("\nEstado da base")
    print(f"  Índice: {meses} meses pesquisados"
          + (f" ({primeiro[:7]} a {ultimo[:7]})" if meses else "") + f"; {no_indice} actos no índice.")
    for data_de, total, recebidos in ligacao.execute(
        """SELECT data_de, total_servidor, resultados_recebidos FROM consultas
           WHERE data_de = data_ate AND total_servidor > resultados_recebidos"""
    ):
        print(f"  AVISO: em {data_de} o servidor indicou {total} actos e só chegaram {recebidos}.")

    estados = dict(ligacao.execute("SELECT estado, count(*) FROM actos GROUP BY estado").fetchall())
    por_recolher, de_lado = ligacao.execute(
        "SELECT count(*), coalesce(sum(tentativas_falhadas >= ?), 0) FROM v_actos_por_recolher",
        (MAX_TENTATIVAS_POR_ACTO,),
    ).fetchone()
    print(f"  Recolha: {estados.get('com_texto', 0)} actos com texto, {estados.get('sem_texto', 0)} sem texto, "
          f"{por_recolher} por recolher ({de_lado} postos de lado depois de "
          f"{MAX_TENTATIVAS_POR_ACTO} tentativas falhadas).")
    tentativas = ligacao.execute("SELECT resultado, count(*) FROM tentativas GROUP BY resultado ORDER BY 2 DESC").fetchall()
    if tentativas:
        print("  Tentativas: " + ", ".join(f"{resultado} {quantidade}" for resultado, quantidade in tentativas) + ".")
    for ano, total, recolhidos in ligacao.execute(
        """SELECT substr(i.data_publicacao, 1, 4), count(*), count(a.id_acto)
           FROM indice AS i LEFT JOIN actos AS a ON a.id_acto = i.id_acto
           GROUP BY 1 ORDER BY 1"""
    ):
        print(f"    {ano}: {recolhidos} de {total} recolhidos")


# ---------------------------------------------------------------------------
# Orquestração
# ---------------------------------------------------------------------------

def correr_indice(argumentos) -> None:
    """Pesquisa no portal os meses do período que faltam e grava o índice."""
    ligacao = abrir_base(argumentos.base)
    pendentes = meses_por_pesquisar(ligacao, argumentos.de, argumentos.ate, date.today())
    print(f"{len(pendentes)} meses por pesquisar entre {argumentos.de} e {argumentos.ate}.", flush=True)
    if pendentes:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser, page = abrir_browser(playwright)
            meses_falhados = 0
            try:
                for data_de, data_ate in pendentes:
                    try:
                        indexar_mes(page, ligacao, data_de, data_ate, argumentos.limite_resultados, argumentos.pausa)
                        meses_falhados = 0
                    except Exception as excepcao:
                        meses_falhados += 1
                        print(f"  ERRO no mês {data_de[:7]} (nada foi gravado): "
                              f"{type(excepcao).__name__}: {excepcao}", flush=True)
                        if meses_falhados >= MAX_MESES_FALHADOS_SEGUIDOS:
                            print(f"{meses_falhados} meses falhados seguidos: o índice pára aqui.", flush=True)
                            break
                        if (data_de, data_ate) == pendentes[-1]:
                            break  # era o último mês: não há nada que justifique esperar
                        # Como na recolha: dar tempo ao portal e recomeçar com um browser novo.
                        espera = calcular_espera_s(meses_falhados)
                        print(f"  Espera de {espera / 60:.0f} min e browser reaberto antes do mês seguinte.",
                              flush=True)
                        fechar_browser(browser)
                        time.sleep(espera)
                        browser, page = reabrir_browser(playwright)
            except KeyboardInterrupt:
                print("Índice interrompido pelo utilizador; os meses completos ficam gravados.", flush=True)
            finally:
                fechar_browser(browser)
    actualizar_estatisticas(ligacao)
    mostrar_estado(ligacao)
    ligacao.close()


def correr_recolha(argumentos) -> None:
    """Recolhe os actos por recolher (todos, ou só alguns de cada ano no piloto)."""
    ligacao = abrir_base(argumentos.base)
    lista = listar_por_recolher(ligacao)
    if argumentos.fase == "piloto":
        lista = escolher_piloto(lista, argumentos.por_ano)
    if argumentos.maximo is not None:
        lista = lista[: argumentos.maximo]
    horas = len(lista) * (argumentos.pausa + 1.1) / 3600
    print(f"{len(lista)} actos a abrir nesta execução (cerca de {horas:.1f} h com a pausa de "
          f"{argumentos.pausa:.0f} s).", flush=True)
    if lista:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            recolher_lista(ligacao, lista, Path(argumentos.base).parent, argumentos.pausa, playwright)
    actualizar_estatisticas(ligacao)
    mostrar_estado(ligacao)
    ligacao.close()


def main():
    """Lê os argumentos e corre a fase pedida."""
    analisador = argparse.ArgumentParser(
        description="Recolha da 1.ª série do Diário da República para a base dr-1serie-2006_2027.sqlite."
    )
    analisador.add_argument("fase", choices=["indice", "recolha", "piloto", "estado"], help="fase a correr")
    analisador.add_argument("--base", type=Path, default=BASE_POR_OMISSAO,
                            help="ficheiro da base (omisso: dr-1serie-2006_2027.sqlite nesta pasta)")
    analisador.add_argument("--pausa", type=pausa_valida, default=PAUSA_ENTRE_PAGINAS_S,
                            help="segundos de pausa entre páginas do portal (omisso: 20, por precaução)")
    analisador.add_argument("--de", type=mes_valido, default=None,
                            help="índice (obrigatório): primeiro mês, AAAA-MM")
    analisador.add_argument("--ate", type=mes_valido, default=None,
                            help="índice (obrigatório): último mês, AAAA-MM")
    analisador.add_argument("--limite-resultados", type=inteiro_positivo, default=RESULTADOS_POR_PAGINA,
                            help="índice: resultados máximos por consulta; acima disto o intervalo é partido")
    analisador.add_argument("--maximo", type=inteiro_positivo, default=None,
                            help="recolha: máximo de actos a abrir nesta execução, 1 ou mais (omisso: sem limite)")
    analisador.add_argument("--por-ano", type=inteiro_positivo, default=3, help="piloto: actos de cada ano")
    argumentos = analisador.parse_args()
    if argumentos.fase == "indice" and (argumentos.de is None or argumentos.ate is None):
        # Antes de abrir a base: sem período, o índice não corre.
        analisador.error("o índice precisa de --de e --ate (por exemplo --de 2016-01 --ate 2019-12)")
    if argumentos.fase != "indice" and not argumentos.base.exists():
        # Só o índice cria a base: nas outras fases, um nome errado criava uma base vazia.
        analisador.error(f"a base {argumentos.base} não existe (só a fase indice cria uma base nova)")

    if argumentos.fase == "estado":
        ligacao = abrir_base(argumentos.base)
        mostrar_estado(ligacao)
        ligacao.close()
        return

    reserva = reservar_execucao(argumentos.base)
    try:
        if argumentos.fase == "indice":
            correr_indice(argumentos)
        else:
            correr_recolha(argumentos)
    finally:
        libertar_execucao(reserva)


if __name__ == "__main__":
    main()
