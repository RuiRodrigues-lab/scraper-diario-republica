"""
Prova de conceito do scraper da 1.ª série do Diário da República.

O portal é uma aplicação de página única: o conteúdo só aparece depois de o JavaScript
correr. Por isso, a recolha usa o Playwright com o Microsoft Edge em modo headless e lê
o JSON que a própria página pública carrega.

Fases:
1. Índice: pesquisa avançada da 1.ª série por intervalo de datas. A página mostra no
   máximo 200 resultados; se o servidor indicar mais do que o limite, o intervalo é
   partido ao meio até cada consulta caber numa página. Só se aceitam ligações cujo id
   vem nos resultados do servidor; os resultados sem ligação na página recebem um
   endereço construído a partir dos metadados. O índice fica em indice_<mês>.json.
   Cada passo da pesquisa (formulário, resultados, mudança do número de resultados por
   página) é separado pela pausa entre páginas.
2. Recolha: um JSON por acto em raw_<mês>/, com uma pausa entre páginas de 20 s por
   omissão (PAUSA_ENTRE_PAGINAS_S). Os actos já guardados não voltam a ser pedidos
   (recolha retomável).
3. Segmentação e relatório: passagens em JSONL, CSV por acto, amostra para o
   medir_llm.py e poc_resumo.md. Esta fase não faz pedidos ao portal.

Uso (com o ambiente virtual desta pasta):
    python poc_scraper_dr.py                  # índice, recolha, segmentação e relatório
    python poc_scraper_dr.py --so-indice      # só o índice, sem abrir os actos
    python poc_scraper_dr.py --so-segmentar   # só segmentação e relatório, a partir dos ficheiros guardados
"""

import argparse
import csv
import json
import random
import re
import statistics
import time
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from segmentador import MAX_PALAVRAS_PASSAGEM, RE_UE, segmentar_ato

URL_BASE = "https://diariodarepublica.pt"
USER_AGENT = "ESCE-IPS-Academic-Research-PoC/1.0 (130322017@estudantes.ips.pt)"
PASTA = Path(__file__).parent

MES_COMPLETO = ("2026-11", "2026-11-01", "2026-11-30")
MES_AMOSTRA = ("2006-07", "2006-07-01", "2006-07-31")
RESULTADOS_POR_PAGINA = 200
TAMANHO_AMOSTRA_LLM = 20
SEMENTE = 42
PALAVRAS_LIGACAO = {"do", "da", "de", "dos", "das"}

# Pausa entre páginas e passos de pesquisa no portal. Com uma página por segundo o portal
# bloqueou a recolha, por isso o ritmo passou a uma página a cada 20 s.
PAUSA_ENTRE_PAGINAS_S = 20.0

# Valores do separador «Recolha» da folha «Estimativa de scraping do Diário da República.xlsx».
REFERENCIA_FOLHA_EXCEL = (
    "A folha Excel estimava 20,4–37,9 h com pedidos HTML a 2 s e 40,8–75,8 h com Selenium a 4 s, "
    "para 31 500–63 000 actos mais 5 250 páginas de índice."
)


# ---------------------------------------------------------------------------
# Fase 1: índice
# ---------------------------------------------------------------------------

def pesquisar_intervalo(page, data_de: str, data_ate: str, pausa: float) -> tuple:
    """
    Faz uma pesquisa avançada na 1.ª série entre duas datas, com 200 resultados por página.

    Parâmetros:
        page: página do Playwright.
        data_de, data_ate: datas no formato AAAA-MM-DD (inclusivas).
        pausa: segundos de espera entre o formulário, a pesquisa e a mudança de página.

    Retorno:
        Tuplo (total indicado pelo servidor, resultados do servidor por id, ligações da página).
    """
    respostas = []

    def guardar_resposta(resposta):
        if "DataActionGetPesquisas" in resposta.url:
            try:
                respostas.append(json.loads(resposta.text()))
            except Exception:
                pass

    page.on("response", guardar_resposta)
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
    page.wait_for_url("**/dr/pesquisa*", timeout=30000)
    page.wait_for_timeout(2000)

    # Pôr o maior número de resultados por página que o selector oferecer (até 200). O portal
    # só mostra as opções que fazem sentido para o número de resultados, e pode nem mostrar o
    # selector; nesse caso valem as respostas da pesquisa inicial.
    opcoes = [texto.strip() for texto in page.locator("#Dropdown2 option").all_inner_texts()]
    tamanhos = [int(texto) for texto in opcoes if texto.isdigit() and int(texto) <= RESULTADOS_POR_PAGINA]
    if tamanhos and max(tamanhos) > min(tamanhos):
        primeira_nova = len(respostas)
        time.sleep(pausa)
        page.locator("#Dropdown2").select_option(label=str(max(tamanhos)))
        page.wait_for_timeout(2500)
        if len(respostas) > primeira_nova:
            respostas = respostas[primeira_nova:]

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

    ligacoes = page.eval_on_selector_all(
        "a[href*='/dr/detalhe/']",
        "els => els.map(e => ({text: (e.innerText||'').trim(), href: e.getAttribute('href')}))",
    )
    page.remove_listener("response", guardar_resposta)
    return total, resultados, ligacoes


def filtrar_ligacoes(ligacoes: list, resultados: dict) -> tuple:
    """
    Fica só com as ligações para actos que vêm nos resultados do servidor.

    Parâmetros:
        ligacoes: ligações /dr/detalhe/ encontradas na página.
        resultados: resultados do servidor, indexados pelo id do acto.

    Retorno:
        Tuplo (actos aceites, ligações rejeitadas, resultados sem ligação na página com os
        seus metadados, para diagnóstico).
    """
    aceites, rejeitadas, vistos = [], [], set()
    for ligacao in ligacoes:
        href = ligacao.get("href") or ""
        db_id = href.rstrip("/").split("-")[-1]
        if db_id in vistos:
            continue
        if db_id not in resultados:
            if href and href not in rejeitadas:
                rejeitadas.append(href)
            continue
        vistos.add(db_id)
        fonte = resultados[db_id]
        aceites.append({
            "db_id": db_id,
            "href": href,
            "titulo_lista": ligacao.get("text", ""),
            "tipo_meta": fonte.get("tipo", ""),
            "data_meta": fonte.get("dataPublicacao", ""),
            "emissor_meta": fonte.get("emissor", ""),
        })
    # Alguns actos (por exemplo, com versão consolidada) aparecem nos resultados sem ligação
    # para a página de detalhe. O portal resolve o detalhe pelo id final do endereço, por isso
    # constrói-se o endereço a partir dos metadados.
    sem_ligacao = []
    for db_id in sorted(set(resultados) - vistos):
        fonte = resultados[db_id]
        aceites.append({
            "db_id": db_id,
            "href": construir_href(fonte, db_id),
            "titulo_lista": fonte.get("title", ""),
            "tipo_meta": fonte.get("tipo", ""),
            "data_meta": fonte.get("dataPublicacao", ""),
            "emissor_meta": fonte.get("emissor", ""),
            "href_construido": True,
        })
        sem_ligacao.append({"db_id": db_id, **resumir_fonte(fonte)})
    return aceites, rejeitadas, sem_ligacao


def criar_slug(texto: str) -> str:
    """Converte um texto em segmento de endereço: sem acentos, minúsculas, sem «do», «da», etc."""
    sem_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii").lower()
    partes = [parte for parte in re.split(r"[^a-z0-9]+", sem_acentos) if parte and parte not in PALAVRAS_LIGACAO]
    return "-".join(partes)


def construir_href(fonte: dict, db_id: str) -> str:
    """Constrói o endereço de detalhe de um acto (por exemplo, /dr/detalhe/decreto-lei/133-2006-537244)."""
    numero = criar_slug(fonte.get("numero", ""))
    return f"/dr/detalhe/{criar_slug(fonte.get('tipo', '')) or 'diploma'}/{numero + '-' if numero else ''}{db_id}"


def resumir_fonte(fonte: dict) -> dict:
    """Fica com os campos simples de um resultado do servidor, com os textos cortados a 200 caracteres."""
    return {
        chave: (valor[:200] if isinstance(valor, str) else valor)
        for chave, valor in fonte.items()
        if not isinstance(valor, (dict, list))
    }


def indexar_intervalo(page, data_de: str, data_ate: str, limite: int, pausa: float, consultas: list) -> tuple:
    """
    Indexa um intervalo de datas, partindo-o ao meio enquanto o servidor indicar mais
    resultados do que o limite.

    Parâmetros:
        page: página do Playwright.
        data_de, data_ate: datas AAAA-MM-DD (inclusivas).
        limite: número máximo de resultados aceite numa só consulta.
        pausa: segundos de espera entre consultas.
        consultas: lista onde se regista cada consulta feita (modificada no lugar).

    Retorno:
        Tuplo (actos aceites, ligações rejeitadas, ids sem ligação na página).
    """
    total, resultados, ligacoes = pesquisar_intervalo(page, data_de, data_ate, pausa)
    consultas.append({
        "data_de": data_de,
        "data_ate": data_ate,
        "total_servidor": total,
        "resultados_recebidos": len(resultados),
    })
    print(f"  consulta {data_de} a {data_ate}: {total} no servidor, {len(resultados)} recebidos", flush=True)
    time.sleep(pausa)

    # Partir o intervalo se passar do limite ou se não chegaram todos os resultados.
    inicio, fim = date.fromisoformat(data_de), date.fromisoformat(data_ate)
    incompleto = total is not None and (total > limite or total > len(resultados))
    if incompleto and inicio < fim:
        meio = inicio + (fim - inicio) // 2
        aceites_a, rejeitadas_a, sem_a = indexar_intervalo(page, data_de, meio.isoformat(), limite, pausa, consultas)
        aceites_b, rejeitadas_b, sem_b = indexar_intervalo(
            page, (meio + timedelta(days=1)).isoformat(), data_ate, limite, pausa, consultas
        )
        ids_a = {acto["db_id"] for acto in aceites_a}
        aceites = aceites_a + [acto for acto in aceites_b if acto["db_id"] not in ids_a]
        rejeitadas = rejeitadas_a + [href for href in rejeitadas_b if href not in rejeitadas_a]
        ids_sem_a = {resultado["db_id"] for resultado in sem_a}
        return aceites, rejeitadas, sem_a + [r for r in sem_b if r["db_id"] not in ids_sem_a]

    if total is not None and total > len(resultados):
        print(f"  AVISO: {data_de} a {data_ate} tem {total} actos e só chegaram {len(resultados)}", flush=True)
    return filtrar_ligacoes(ligacoes, resultados)


def construir_indice(page, etiqueta: str, data_de: str, data_ate: str, limite: int, pausa: float) -> dict:
    """
    Constrói e grava o índice de um período (indice_<etiqueta>.json).

    Parâmetros:
        page: página do Playwright.
        etiqueta: nome do período (por exemplo, "2026-11").
        data_de, data_ate: datas AAAA-MM-DD (inclusivas).
        limite: número máximo de resultados aceite numa só consulta.
        pausa: segundos de espera entre consultas.

    Retorno:
        Dicionário com o índice.
    """
    print(f"Índice {etiqueta}:", flush=True)
    inicio = time.perf_counter()
    consultas = []
    aceites, rejeitadas, sem_ligacao = indexar_intervalo(page, data_de, data_ate, limite, pausa, consultas)
    indice = {
        "etiqueta": etiqueta,
        "data_de": data_de,
        "data_ate": data_ate,
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "limite_por_consulta": limite,
        "total_servidor": consultas[0]["total_servidor"],
        "tempo_indice_s": round(time.perf_counter() - inicio, 2),
        "consultas": consultas,
        "ligacoes_rejeitadas": rejeitadas,
        "resultados_sem_ligacao": sem_ligacao,
        "atos": aceites,
    }
    (PASTA / f"indice_{etiqueta}.json").write_text(json.dumps(indice, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"  {len(aceites)} actos aceites de {indice['total_servidor']} no servidor; "
        f"{len(rejeitadas)} ligações rejeitadas; {len(sem_ligacao)} resultados sem ligação",
        flush=True,
    )
    return indice


def carregar_indice(etiqueta: str):
    """Lê indice_<etiqueta>.json, ou devolve None se ainda não existir."""
    caminho = PASTA / f"indice_{etiqueta}.json"
    return json.loads(caminho.read_text(encoding="utf-8")) if caminho.exists() else None


# ---------------------------------------------------------------------------
# Fase 2: recolha
# ---------------------------------------------------------------------------

def recolher_detalhe(page, href: str) -> dict:
    """Abre a página pública de detalhe e captura os dados estruturados carregados pela página."""
    inicio = time.perf_counter()
    capturas = {}

    def guardar_resposta(resposta):
        for chave in (
            "DataActionGetAllConteudoDetalheData",
            "ActionGetSchemaOrgGeneralInfo",
            "DataActionGetAllLeftMenuData",
        ):
            if chave in resposta.url:
                try:
                    capturas[chave] = json.loads(resposta.text()).get("data", {})
                except Exception:
                    pass

    page.on("response", guardar_resposta)
    page.goto(f"{URL_BASE}{href}", wait_until="domcontentloaded", timeout=45000)

    # Esperar pelo conteúdo do acto (máximo 15 s).
    prazo = time.perf_counter() + 15.0
    while "DataActionGetAllConteudoDetalheData" not in capturas and time.perf_counter() < prazo:
        page.wait_for_timeout(150)

    # Pequena margem para os metadados laterais e schema.org.
    page.wait_for_timeout(350)
    page.remove_listener("response", guardar_resposta)

    conteudo = capturas.get("DataActionGetAllConteudoDetalheData", {}).get("DetalheConteudo", {})
    schema = capturas.get("ActionGetSchemaOrgGeneralInfo", {})
    menu = capturas.get("DataActionGetAllLeftMenuData", {})

    return {
        "id": conteudo.get("Id") or href.rstrip("/").split("-")[-1],
        "href": href,
        "titulo": (conteudo.get("Titulo") or "").strip(),
        "tipo_diploma": conteudo.get("TipoDiploma", ""),
        "numero": conteudo.get("Numero", ""),
        "serie": conteudo.get("Serie", ""),
        "data_publicacao": conteudo.get("DataPublicacao", ""),
        "publicacao": conteudo.get("Publicacao", ""),
        "emissor": conteudo.get("Emissor", "") or schema.get("Emissor", ""),
        "emissor_acronimo": conteudo.get("EmissorAcronimo", ""),
        "sumario": conteudo.get("Sumario", ""),
        "eli": conteudo.get("ELI", ""),
        "url_pdf": conteudo.get("URL_PDF", ""),
        "vigencia": conteudo.get("Vigencia", ""),
        "has_direito_ue": bool(menu.get("HasDireitoUniaoEuropeia")),
        "has_modificacao": bool(menu.get("HasModificacao")),
        "has_rectificacao": bool(menu.get("HasRectificacao")),
        "has_leg_cons": bool(menu.get("HasLegConsPublished")),
        "eli_transpose_text": schema.get("EliTransposeText", ""),
        "eli_diploma_modificado": schema.get("EliDiplomaModificado", ""),
        "texto": conteudo.get("Texto", ""),
        "texto_formatado": conteudo.get("TextoFormatado", ""),
        "tempo_recolha_s": round(time.perf_counter() - inicio, 3),
    }


def recolher_lote(page, lista_atos: list, pasta_raw: Path, pausa: float, etiqueta: str) -> None:
    """
    Recolhe os actos da lista que ainda não estão guardados, um JSON por acto.

    Parâmetros:
        page: página do Playwright.
        lista_atos: actos do índice a recolher.
        pasta_raw: pasta onde ficam os JSON em bruto.
        pausa: segundos de espera entre páginas.
        etiqueta: nome do período, gravado em cada acto.
    """
    pasta_raw.mkdir(parents=True, exist_ok=True)
    em_falta = [acto for acto in lista_atos if not (pasta_raw / f"{acto['db_id']}.json").exists()]
    print(f"[{etiqueta}] {len(lista_atos) - len(em_falta)} já guardados; {len(em_falta)} por recolher", flush=True)
    for posicao, item in enumerate(em_falta, 1):
        try:
            acto = recolher_detalhe(page, item["href"])
            acto["coorte"] = etiqueta
            (pasta_raw / f"{item['db_id']}.json").write_text(
                json.dumps(acto, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as excepcao:
            print(f"[{etiqueta}] ERRO em {item['href']}: {type(excepcao).__name__}: {excepcao}", flush=True)
        if posicao % 25 == 0 or posicao == len(em_falta):
            print(f"[{etiqueta}] {posicao}/{len(em_falta)} processados", flush=True)
        time.sleep(pausa)


def guardados_primeiro(lista_atos: list, pasta_raw: Path) -> list:
    """Ordena a lista pondo primeiro os actos já guardados, para não repetir pedidos numa amostra."""
    return sorted(lista_atos, key=lambda acto: not (pasta_raw / f"{acto['db_id']}.json").exists())


# ---------------------------------------------------------------------------
# Fase 3: segmentação e relatório (sem pedidos ao portal)
# ---------------------------------------------------------------------------

def carregar_atos(indice, pasta_raw: Path, maximo=None) -> list:
    """
    Junta o índice com os JSON guardados e marca o estado de cada acto.

    Parâmetros:
        indice: índice do período, ou None para usar só os ficheiros guardados.
        pasta_raw: pasta dos JSON em bruto.
        maximo: número máximo de actos do índice a considerar (None para todos).

    Retorno:
        Lista de actos com o campo "estado": recolhido, sem texto ou em falta.
    """
    if indice is None:
        itens = [{"db_id": caminho.stem, "href": ""} for caminho in sorted(pasta_raw.glob("*.json"))]
    else:
        itens = indice["atos"][:maximo] if maximo else indice["atos"]

    atos = []
    for item in itens:
        caminho = pasta_raw / f"{item['db_id']}.json"
        if caminho.exists():
            acto = json.loads(caminho.read_text(encoding="utf-8"))
            acto["estado"] = "recolhido" if (acto.get("texto") or "").strip() else "sem texto"
        else:
            acto = {
                "id": item["db_id"],
                "href": item.get("href", ""),
                "tipo_diploma": item.get("tipo_meta", ""),
                "data_publicacao": item.get("data_meta", ""),
                "emissor": item.get("emissor_meta", ""),
                "estado": "em falta",
            }
        atos.append(acto)
    return atos


def escolher_amostra_llm(passagens: list) -> list:
    """
    Escolhe passagens do articulado ao acaso, no máximo uma por diploma.

    Serve para medir tempos com o medir_llm.py em texto real; não é uma amostra
    estratificada para avaliar qualidade.
    """
    por_diploma = {}
    for passagem in passagens:
        if passagem["secao"] == "articulado":
            por_diploma.setdefault(passagem["diploma_id"], []).append(passagem)
    gerador = random.Random(SEMENTE)
    diplomas = gerador.sample(sorted(por_diploma), min(TAMANHO_AMOSTRA_LLM, len(por_diploma)))
    return [gerador.choice(por_diploma[diploma]) for diploma in diplomas]


def gravar_saidas(atos_mes: list, passagens: list) -> None:
    """Grava o JSONL de passagens, a amostra para o medir_llm.py e o CSV por acto."""
    with (PASTA / f"passagens_{MES_COMPLETO[0].replace('-', '_')}.jsonl").open("w", encoding="utf-8") as ficheiro:
        for passagem in passagens:
            ficheiro.write(json.dumps(passagem, ensure_ascii=False) + "\n")

    amostra = {
        "origem": f"Diário da República, 1.ª série, {MES_COMPLETO[0]} (prova de conceito)",
        "aviso": (
            f"{TAMANHO_AMOSTRA_LLM} passagens do articulado escolhidas ao acaso (semente {SEMENTE}), "
            "no máximo uma por diploma. Servem para medir tempos, não para avaliar qualidade."
        ),
        "passagens": [{"id": p["passagem_id"], "texto": p["texto"]} for p in escolher_amostra_llm(passagens)],
    }
    (PASTA / "passagens_reais_amostra_llm.json").write_text(
        json.dumps(amostra, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    with (PASTA / f"atos_{MES_COMPLETO[0].replace('-', '_')}.csv").open("w", encoding="utf-8-sig", newline="") as ficheiro:
        escritor = csv.writer(ficheiro)
        escritor.writerow([
            "id", "estado", "data_publicacao", "tipo_diploma", "numero", "emissor",
            "has_direito_ue", "has_modificacao", "chars_texto", "tempo_s", "eli", "href",
        ])
        for acto in atos_mes:
            escritor.writerow([
                acto.get("id", ""), acto["estado"], acto.get("data_publicacao", ""),
                acto.get("tipo_diploma", ""), acto.get("numero", ""), acto.get("emissor", ""),
                acto.get("has_direito_ue", ""), acto.get("has_modificacao", ""),
                len(acto.get("texto") or ""), acto.get("tempo_recolha_s", ""),
                acto.get("eli", ""), acto.get("href", ""),
            ])


def formatar_numero(valor, casas=1) -> str:
    """Formata um número com vírgula decimal e espaço nos milhares."""
    texto = f"{valor:,.{casas}f}" if isinstance(valor, float) else f"{valor:,}"
    return texto.replace(",", " ").replace(".", ",")


def percentil_90(valores: list) -> float:
    """Devolve o percentil 90 de uma lista (o próprio valor se só houver um)."""
    return statistics.quantiles(valores, n=10, method="inclusive")[-1] if len(valores) > 1 else float(valores[0])


def descrever_indice(indice, nome_mes: str) -> list:
    """Devolve as linhas do relatório que descrevem o índice de um período."""
    if indice is None:
        return [f"- **{nome_mes}:** índice não disponível (correr o script sem `--so-segmentar`)."]
    consultas = indice["consultas"]
    particao = (
        f"partido em {len(consultas) - 1} sub-consultas para não passar de {indice['limite_por_consulta']} resultados"
        if len(consultas) > 1 else "uma consulta"
    )
    return [
        f"- **{nome_mes}:** {indice['total_servidor']} actos no índice do servidor ({particao}; "
        f"{formatar_numero(float(indice['tempo_indice_s']))} s). Ligações aceites: {len(indice['atos'])}; "
        f"rejeitadas por não serem resultados da pesquisa: {len(indice['ligacoes_rejeitadas'])}; "
        f"resultados sem ligação na página, com endereço construído a partir dos metadados: "
        f"{len(indice['resultados_sem_ligacao'])}. "
        f"Índice gerado em {indice['gerado_em']}.",
    ]


def gerar_relatorio(indice_mes, indice_amostra, atos_mes: list, atos_amostra: list, passagens: list, pausa: float,
                    contagem: dict) -> None:
    """
    Escreve o poc_resumo.md a partir dos índices, dos actos guardados e das passagens.

    O dicionário contagem traz os números de artigo descartados pelo segmentador por
    não terem conteúdo («numeros_vazios»).
    """
    recolhidos = [acto for acto in atos_mes if acto["estado"] == "recolhido"]
    estados = Counter(acto["estado"] for acto in atos_mes)
    tempos = [acto["tempo_recolha_s"] for acto in recolhidos if acto.get("tempo_recolha_s")]
    tempo_medio = statistics.mean(tempos) if tempos else 0.0
    segundos_por_acto = tempo_medio + pausa

    linhas = [
        "# Prova de conceito — scraper da 1.ª série do Diário da República",
        "",
        f"Relatório gerado em {datetime.now():%Y-%m-%d %H:%M} a partir dos ficheiros guardados "
        "(índices, `raw_2026_11/` e `raw_2006_07/`), com a versão actual do `segmentador.py`.",
        "",
        "## 1. Arquitectura do portal",
        "",
        "- O portal `diariodarepublica.pt` é uma aplicação OutSystems de página única: um pedido HTTP simples "
        "devolve só um esqueleto HTML, sem o conteúdo dos diplomas.",
        "- A recolha usa o Playwright com o Microsoft Edge em modo headless e lê o JSON que a página pública carrega "
        "(`DetalheConteudo`, metadados ELI e sinais do menu lateral): texto, HTML formatado, ligação ao PDF e "
        "metadados estruturados, sem depender de selectores CSS.",
        "",
        "## 2. Índice e recolha",
        "",
    ]
    linhas += descrever_indice(indice_mes, f"{MES_COMPLETO[1]} a {MES_COMPLETO[2]}")
    linhas += descrever_indice(indice_amostra, f"{MES_AMOSTRA[1]} a {MES_AMOSTRA[2]}")
    linhas += [
        f"- **Actos de {MES_COMPLETO[0]}:** {estados['recolhido']} recolhidos com texto, "
        f"{estados['sem texto']} sem texto e {estados['em falta']} em falta.",
        f"- **Amostra de {MES_AMOSTRA[0]}:** {len(atos_amostra)} actos, "
        f"{sum(1 for acto in atos_amostra if acto['estado'] != 'recolhido')} sem texto.",
    ]
    if tempos:
        linhas += [
            f"- **Tempo por acto** ({len(tempos)} actos de {MES_COMPLETO[0]}, sem a pausa): média "
            f"{formatar_numero(tempo_medio, 2)} s, mediana {formatar_numero(statistics.median(tempos), 2)} s, "
            f"máximo {formatar_numero(max(tempos), 2)} s.",
            f"- **Projecção com pausa de {formatar_numero(pausa)} s** ({formatar_numero(segundos_por_acto, 2)} s por acto): "
            f"{formatar_numero(42000 * segundos_por_acto / 3600)} h para 42 000 actos e "
            f"{formatar_numero(63000 * segundos_por_acto / 3600)} h para 63 000 actos, ou "
            f"{formatar_numero(42000 * segundos_por_acto / 86400)} a "
            f"{formatar_numero(63000 * segundos_por_acto / 86400)} dias de recolha contínua, sem contar o índice. "
            f"{REFERENCIA_FOLHA_EXCEL}",
            "- **Ritmo:** os actos desta prova de conceito foram recolhidos com 1 s de pausa. Com uma página por "
            "segundo o portal bloqueou a recolha, por isso a pausa por omissão passou para "
            f"{formatar_numero(PAUSA_ENTRE_PAGINAS_S, 0)} s (uma página a cada "
            f"{formatar_numero(PAUSA_ENTRE_PAGINAS_S, 0)} s).",
        ]

    linhas += [
        "",
        f"## 3. Tipos de acto recolhidos ({MES_COMPLETO[0]})",
        "",
        "| Tipo de diploma | N |",
        "|---|---|",
    ]
    for tipo, quantidade in Counter(acto.get("tipo_diploma") or "(sem tipo)" for acto in recolhidos).most_common():
        linhas.append(f"| {tipo} | {quantidade} |")
    passagens_por_acto = list(Counter(passagem["diploma_id"] for passagem in passagens).values()) or [0]
    republicadas = [passagem for passagem in passagens if passagem["secao"] == "republicacao"]
    em_anexo = [passagem for passagem in passagens if passagem["secao"] == "articulado" and passagem.get("anexo")]
    ue_metadados = sum(1 for acto in recolhidos if acto.get("has_direito_ue") or acto.get("eli_transpose_text"))
    ue_texto = sum(
        1 for acto in recolhidos if RE_UE.search((acto.get("sumario") or "") + "\n" + (acto.get("texto") or "")[:4000])
    )
    linhas += [
        "",
        f"- Actos com sinal de direito da UE nos metadados (`HasDireitoUniaoEuropeia` / `EliTransposeText`): "
        f"{ue_metadados} de {len(recolhidos)}; com menção a directiva ou regulamento da UE no sumário ou no início do "
        f"texto: {ue_texto} de {len(recolhidos)}.",
        f"- Actos com modificações associadas (`HasModificacao`): "
        f"{sum(1 for acto in recolhidos if acto.get('has_modificacao'))} de {len(recolhidos)}.",
        "",
        f"## 4. Segmentação em passagens ({MES_COMPLETO[0]})",
        "",
        f"- {formatar_numero(len(passagens))} passagens, {formatar_numero(len(passagens) / max(1, len(recolhidos)))} "
        f"por acto recolhido em média (mediana {formatar_numero(statistics.median(passagens_por_acto), 0)}). "
        f"Limite por passagem: {MAX_PALAVRAS_PASSAGEM} palavras.",
        f"- {formatar_numero(contagem.get('numeros_vazios', 0))} números de artigo descartados por só terem "
        "«[…]» ou «[Revogado.]» (números que um acto alterador não muda ou revoga).",
        f"- {formatar_numero(len(republicadas))} passagens de anexos de republicação, em "
        f"{len({p['diploma_id'] for p in republicadas})} actos, na secção `republicacao`: são texto de diplomas "
        "anteriores e não contam como fluxo novo.",
        f"- {formatar_numero(len(em_anexo))} passagens do articulado vêm de anexos que aprovam regulamentos, estatutos "
        f"ou orgânicas novos, em {len({p['diploma_id'] for p in em_anexo})} actos (campo `anexo`).",
        "",
        f"| Secção | Passagens | Média (palavras) | Mediana | Percentil 90 | Máximo | Acima de {MAX_PALAVRAS_PASSAGEM} |",
        "|---|---|---|---|---|---|---|",
    ]
    por_secao = {}
    for passagem in passagens:
        por_secao.setdefault(passagem["secao"], []).append(passagem["palavras"])
    for secao, palavras in sorted(por_secao.items(), key=lambda item: -len(item[1])):
        linhas.append(
            f"| `{secao}` | {formatar_numero(len(palavras))} | {formatar_numero(statistics.mean(palavras), 0)} | "
            f"{formatar_numero(statistics.median(palavras), 0)} | {formatar_numero(percentil_90(palavras), 0)} | "
            f"{formatar_numero(max(palavras))} | {sum(1 for valor in palavras if valor > MAX_PALAVRAS_PASSAGEM)} |"
        )

    linhas += [
        "",
        f"## 5. Amostra histórica ({MES_AMOSTRA[0]})",
        "",
        "| Diploma | Tipo | Texto (caracteres) | Tem HTML formatado | Tem PDF |",
        "|---|---|---|---|---|",
    ]
    for acto in atos_amostra:
        linhas.append(
            f"| {acto.get('titulo') or acto.get('id')} | {acto.get('tipo_diploma', '')} | "
            f"{formatar_numero(len(acto.get('texto') or ''))} | "
            f"{'sim' if (acto.get('texto_formatado') or '').strip() else 'não'} | "
            f"{'sim' if acto.get('url_pdf') else 'não'} |"
        )

    (PASTA / "poc_resumo.md").write_text("\n".join(linhas) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Orquestração
# ---------------------------------------------------------------------------

def correr_no_portal(argumentos) -> None:
    """Constrói os índices e, salvo com --so-indice, recolhe os actos em falta."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        page = browser.new_context(user_agent=USER_AGENT).new_page()

        indice_mes = construir_indice(page, *MES_COMPLETO, argumentos.limite_resultados, argumentos.pausa)
        indice_amostra = construir_indice(page, *MES_AMOSTRA, argumentos.limite_resultados, argumentos.pausa)

        if not argumentos.so_indice:
            pasta_mes = PASTA / f"raw_{MES_COMPLETO[0].replace('-', '_')}"
            pasta_amostra = PASTA / f"raw_{MES_AMOSTRA[0].replace('-', '_')}"
            lista_mes = indice_mes["atos"][: argumentos.max_2026] if argumentos.max_2026 else indice_mes["atos"]
            lista_amostra = guardados_primeiro(indice_amostra["atos"], pasta_amostra)[: argumentos.amostra_2006]
            recolher_lote(page, lista_mes, pasta_mes, argumentos.pausa, MES_COMPLETO[0])
            recolher_lote(page, lista_amostra, pasta_amostra, argumentos.pausa, MES_AMOSTRA[0])

        browser.close()


def segmentar_e_relatar(argumentos) -> None:
    """Segmenta os actos guardados e escreve as saídas e o relatório, sem pedidos ao portal."""
    indice_mes = carregar_indice(MES_COMPLETO[0])
    indice_amostra = carregar_indice(MES_AMOSTRA[0])
    atos_mes = carregar_atos(indice_mes, PASTA / f"raw_{MES_COMPLETO[0].replace('-', '_')}", argumentos.max_2026)
    atos_amostra = carregar_atos(None, PASTA / f"raw_{MES_AMOSTRA[0].replace('-', '_')}")

    passagens = []
    contagem = {}
    for acto in atos_mes:
        if acto["estado"] == "recolhido":
            passagens.extend(segmentar_ato(acto, contagem=contagem))

    gravar_saidas(atos_mes, passagens)
    gerar_relatorio(indice_mes, indice_amostra, atos_mes, atos_amostra, passagens, argumentos.pausa, contagem)
    print(f"{len(passagens)} passagens de {len(atos_mes)} actos. Relatório em poc_resumo.md", flush=True)


def main():
    """Lê os argumentos e corre as fases pedidas."""
    analisador = argparse.ArgumentParser(description="Prova de conceito do scraper da 1.ª série do DR.")
    analisador.add_argument("--max-2026", type=int, default=None, help="máximo de actos de Novembro de 2026 (omisso: todos)")
    analisador.add_argument("--amostra-2006", type=int, default=10, help="actos da amostra de Julho de 2006")
    analisador.add_argument(
        "--pausa", type=float, default=PAUSA_ENTRE_PAGINAS_S,
        help="segundos de pausa entre páginas do portal (omisso: 20; com 1 s o portal bloqueou a recolha)",
    )
    analisador.add_argument(
        "--limite-resultados", type=int, default=RESULTADOS_POR_PAGINA,
        help="resultados máximos por consulta; acima disto o intervalo é partido",
    )
    grupo = analisador.add_mutually_exclusive_group()
    grupo.add_argument("--so-indice", action="store_true", help="só constrói os índices")
    grupo.add_argument("--so-segmentar", action="store_true", help="só segmenta e relata, sem pedidos ao portal")
    argumentos = analisador.parse_args()

    if not argumentos.so_segmentar:
        correr_no_portal(argumentos)
    if not argumentos.so_indice:
        segmentar_e_relatar(argumentos)


if __name__ == "__main__":
    main()
