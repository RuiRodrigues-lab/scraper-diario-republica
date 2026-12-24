<div align="center">

# 📜 Scraper do Diário da República

**Recolha dos actos da 1.ª série do Diário da República, de Julho de 2006 a Dezembro de 2027,<br/>
para uma base SQLite pronta para análise e classificação de texto.**

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Playwright 1.65.3](https://img.shields.io/badge/Playwright-1.65.3-2EAD33)
![Microsoft Edge](https://img.shields.io/badge/browser-Microsoft%20Edge-0078D7)
![SQLite](https://img.shields.io/badge/SQLite-modo%20WAL-003B57?logo=sqlite&logoColor=white)
![Estado](https://img.shields.io/badge/estado-recolha%20em%20curso-blue)
[![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-yellow)](LICENSE)

</div>

---

## Sobre o projecto

Projecto da cadeira de **Programação para Ciência de Dados** (MCDE, ESCE, Universidade Politécnica de Setúbal).

O objectivo é reunir numa só base de dados todos os actos publicados na 1.ª série do Diário da República entre 1 de Julho de 2006 e 31 de Dezembro de 2027 (leis, decretos-lei, portarias, resoluções e outros), com o texto integral e os metadados do portal. A base serve depois para:

- 📊 **análise**: visualizações e séries temporais em Python, com pandas;
- 🔎 **consulta** directa no DBeaver;
- 🏷️ **classificação de texto**: LLMs de fronteira anotam passagens dos actos e um classificador clássico aprende com essas anotações (destilação).

## Como funciona

```mermaid
flowchart LR
    portal["🌐 diariodarepublica.pt"]
    indice["① índice<br/>pesquisa avançada,<br/>mês a mês"]
    recolha["② recolha<br/>Playwright + Edge,<br/>uma página a cada 15 a 20 s"]
    bruto["🗂️ bruto/AAAA/MM/id_acto.json<br/>respostas do portal<br/>sem alterações"]
    base[("🗄️ dr-1serie-2006_2027.sqlite")]
    seg["③ segmentação<br/>em passagens"]
    modelos["④ anotação com LLMs<br/>e classificador clássico"]

    portal -->|"resultados da pesquisa"| indice
    portal -->|"página de cada acto"| recolha
    indice -->|"lista de actos"| recolha
    recolha --> bruto
    recolha --> base
    base -.-> seg -.-> modelos

    classDef futuro stroke-dasharray: 5 5
    class seg,modelos futuro
```

O portal [diariodarepublica.pt](https://diariodarepublica.pt) é uma aplicação OutSystems de página única: um pedido HTTP simples devolve só um esqueleto HTML, e o conteúdo só aparece depois de o JavaScript correr. Por isso, o scraper abre as páginas com o **Playwright** e o **Microsoft Edge** em modo headless e lê o JSON que a própria página carrega:

| Resposta do portal | O que traz |
|---|---|
| `DataActionGetPesquisas` | resultados da pesquisa avançada (para o índice) |
| `DataActionGetAllConteudoDetalheData` | texto, HTML formatado, ligação ao PDF e metadados do acto |
| `ActionGetSchemaOrgGeneralInfo` | metadados ELI, entre eles os actos da UE associados |
| `DataActionGetAllLeftMenuData` | indicadores do menu lateral: direito da UE, modificações, versão consolidada, rectificação |

> [!NOTE]
> O texto guardado é o que foi publicado no Diário nesse dia, e não a versão consolidada. Uma alteração posterior aparece como um acto novo, no ano em que foi publicada.

## Estado do projecto

Ponto da situação a 24 de Dezembro de 2026:

- [x] Esquema da base: 18 tabelas, 16 índices, 4 vistas e 3 gatilhos
- [x] Scraper escrito e testado sem pedidos ao portal, com respostas simuladas a partir da prova de conceito
- [x] Índice de Janeiro de 2020 a Novembro de 2026: 83 meses e 11 967 actos
- [x] Piloto com 3 actos de cada ano: 21 actos, todos com texto
- [x] Recolha de Janeiro de 2020 a Novembro de 2026: 11 967 actos, todos com texto
- [x] Verificação da base e dos ficheiros em bruto com o `verificar_base.py`: nenhum problema
- [x] Índice de 2016 a 2019, o primeiro grupo do alargamento a Julho de 2006: 48 meses e 6 738 actos
- [x] Piloto de 2016 a 2019: 12 actos, todos com texto; campos e endereços construídos verificados, sem problemas
- [x] Recolha de 2016 a 2019: 6 738 actos, todos com texto
- [x] Índice de 2012 a 2015, o segundo grupo: 48 meses e 6 726 actos, um deles juntado à mão (ver abaixo)
- [x] Piloto de 2012 a 2015: 12 actos, todos com texto; campos e endereços construídos verificados, sem problemas
- [x] Recolha de 2012 a 2015: 6 726 actos, todos com texto
- [x] Índice de 2008 a 2011, o terceiro grupo: 48 meses e 9 956 actos
- [x] Piloto de 2008 a 2011: 12 actos, todos com texto; campos e endereços construídos verificados, sem problemas
- [ ] Recolha de 2008 a 2011: 9 060 de 9 956 actos, todos com texto (em curso)
- [x] Índice de Julho de 2006 a 2007, o quarto e último grupo: 18 meses e 5 003 actos
- [x] Piloto de 2006 a 2011, com 3 actos de cada ano: 18 actos, todos com texto; campos e endereços construídos verificados, sem problemas
- [ ] Recolha de Julho de 2006 a 2007: 3 897 de 5 003 actos, todos com texto (em curso)
- [ ] Índice e recolha de Dezembro de 2026, depois do alargamento a Julho de 2006
- [ ] Segmentação a partir da base
- [ ] Anotação com LLMs e classificador clássico

De 2012 a Novembro de 2026, todos os actos do índice estão recolhidos. Os últimos 5 entraram a 24 de Dezembro de 2026:

- o Acórdão do Supremo Tribunal de Justiça 1/2021 e os Decretos do Presidente da República 17/2021, 19/2021 e 20/2021, que o portal devolvia vazios (Id 0) e que entretanto passaram a abrir;
- o Decreto-Lei 167-E/2013, que a pesquisa do portal não devolveu. Foi encontrado ao comparar os actos recolhidos com o sitemap do portal e juntado à mão ao índice.

| Ano | Actos no índice | Recolhidos |
|---|---:|---:|
| 2006 (desde Julho) | 1 509 | 1 186 |
| 2007 | 3 494 | 2 711 |
| 2008 | 3 103 | 2 814 |
| 2009 | 2 819 | 2 565 |
| 2010 | 2 606 | 2 378 |
| 2011 | 1 428 | 1 303 |
| 2012 | 1 928 | 1 928 |
| 2013 | 1 607 | 1 607 |
| 2014 | 1 370 | 1 370 |
| 2015 | 1 821 | 1 821 |
| 2016 | 1 467 | 1 467 |
| 2017 | 1 832 | 1 832 |
| 2018 | 1 663 | 1 663 |
| 2019 | 1 776 | 1 776 |
| 2020 | 1 485 | 1 485 |
| 2021 | 1 968 | 1 968 |
| 2022 | 1 388 | 1 388 |
| 2023 | 1 741 | 1 741 |
| 2024 | 1 550 | 1 550 |
| 2025 | 1 690 | 1 690 |
| 2026 (até Novembro) | 2 145 | 2 145 |
| **Total** | **40 390** | **38 388** |

## Estrutura do repositório

| Ficheiro | O que é |
|---|---|
| [`scraper_dr.py`](scraper_dr.py) | O scraper: índice, piloto, recolha e estado |
| [`verificar_base.py`](verificar_base.py) | Verifica a base e os ficheiros em bruto, só em leitura e sem pedidos ao portal. Corre-se depois de uma interrupção, como uma falha de luz, antes de voltar a recolher |
| [`esquema_dr-1serie-2006_2027.sql`](esquema_dr-1serie-2006_2027.sql) | Esquema da base; cada campo está comentado no próprio ficheiro |
| [`esquema_dr-1serie-2006_2027.mmd`](esquema_dr-1serie-2006_2027.mmd) · [`.png`](esquema_dr-1serie-2006_2027.png) | Diagrama entidade-relação, em Mermaid e em imagem |
| [`segmentador.py`](segmentador.py) | Parte o texto de cada acto em passagens: preâmbulo, articulado, tabelas e anexos. Diz também se cada artigo é do próprio diploma ou citado de outro que ele altera. Ainda não corre sobre a base: só foi usado na prova de conceito |
| [`poc_scraper_dr.py`](poc_scraper_dr.py) | Scraper da prova de conceito, guardado só como referência |
| [`inspecionar_portal.py`](inspecionar_portal.py) | Exploração inicial da estrutura do portal |
| [`requirements.txt`](requirements.txt) | Dependências |
| [`LICENSE`](LICENSE) | Licença MIT |

## Instalação

Requisitos: **Windows** com o Microsoft Edge e **Python 3.12**.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\activate
```

O Playwright usa o Edge já instalado no Windows (`channel="msedge"`), por isso não é preciso correr `playwright install`.

## Utilização

```powershell
# ① Índice: pesquisa avançada da 1.ª série, um mês de cada vez (--de e --ate são obrigatórios)
python scraper_dr.py indice --de 2020-01 --ate 2026-12

# Piloto: 3 actos de cada ano, para verificar os dados antes da recolha longa
python scraper_dr.py piloto --por-ano 3

# ② Recolha: actos do índice que ainda não estão na base, no máximo 650 por execução (cerca de 4 h)
python scraper_dr.py recolha --maximo 650

# Ponto da situação, sem pedidos ao portal
python scraper_dr.py estado

# Verificação da base e do bruto, só em leitura, depois de uma interrupção (por exemplo, uma falha de luz)
python verificar_base.py
python verificar_base.py --desde "2026-12-11 19:41:57"
```

Se a base não existir, a fase `indice` cria-a a partir do esquema. As outras fases param com erro, para um nome errado não criar uma base vazia.

| Opção | Fase | Por omissão | Para que serve |
|---|---|---|---|
| `--base` | todas | `dr-1serie-2006_2027.sqlite` na pasta do script | ficheiro da base |
| `--pausa` | todas | `20` | segundos de pausa entre páginas do portal |
| `--de`, `--ate` | indice | obrigatórios | primeiro e último mês, no formato AAAA-MM; sem eles, o índice não corre |
| `--limite-resultados` | indice | `200` | acima disto, o intervalo pesquisado é partido ao meio |
| `--maximo` | recolha, piloto | sem limite | número máximo de actos a abrir nesta execução (1 ou mais) |
| `--por-ano` | piloto | `3` | actos de cada ano |

<details>
<summary><b>Pormenores da recolha</b></summary>

- **Retomável.** Com Ctrl+C, a recolha pára, fecha o browser e mantém o que já gravou. Ao correr de novo, continua onde ficou: o que já está na base não volta a ser pedido.
- **Interrupções.** Cada acto é gravado numa só transacção, e o ficheiro em bruto é escrito com outro nome, forçado para o disco e só depois renomeado. Depois de uma interrupção que o scraper não controla, como uma falha de luz ou o PC a desligar-se, corre-se `verificar_base.py` antes de voltar a recolher. Com a recolha parada, abre a base só em leitura e verifica a integridade do ficheiro SQLite, as chaves estrangeiras, se cada acto tem texto e tentativa, e se cada ficheiro em bruto existe, tem o SHA-256 gravado na base e é JSON válido. A hora de `--desde` escreve-se com os zeros todos (`2026-12-09 09:00:00`). Procura também ficheiros em bruto sem acto na base e ficheiros `.tmp` deixados a meio. Termina com o código 1 se encontrar algum problema. Foi escrito a partir da verificação feita depois de uma falha de luz a 11 de Dezembro de 2026, a meio de uma execução, que não encontrou estragos. Voltou a ser usado a 20 de Dezembro, depois de o PC reiniciar sozinho a meio de uma execução: também sem estragos.
- **Uma execução de cada vez.** O índice, o piloto e a recolha reservam a base com um ficheiro `.em_uso` ao lado dela. Uma segunda execução sobre a mesma base acaba logo, com o código 1. Se o programa morrer, o Windows solta a reserva sozinho. O `estado` pode correr ao mesmo tempo.
- **Ordem aleatória, mas fixa.** A ordem depende só do id do acto e de uma semente (SHA-256), por isso uma recolha interrompida tem actos de todos os anos.
- **Meses por acabar ficam de fora.** Dezembro de 2026 só entra no índice a partir de 1 de Janeiro de 2027.
- **Falhas.** Cada tentativa fica registada na tabela `tentativas`. Depois de uma falha, a espera antes do acto seguinte cresce (1, 5, 15 e 60 minutos) e o browser é reaberto; a recolha pára ao fim de 10 falhas seguidas. Se o Edge não abrir quando é reaberto, o scraper espera (1, 5, 15 e 60 minutos) e tenta outra vez; só pára com erro à 5.ª tentativa. Se morrer só a página, e não o browser, falha apenas o acto em curso. Se outro programa tiver a base bloqueada (por exemplo, uma alteração por gravar no DBeaver), o acto falha ao fim de 30 s, a tentativa pode ficar só no ecrã e a recolha continua. Um acto com 3 tentativas falhadas fica de lado e aparece no `estado`.
- **Browser reiniciado** a cada 500 actos e depois de cada falha.
- **Respostas grandes.** No portal, o browser chegou a descartar o corpo de uma resposta antes de o Playwright o ler: foi o conteúdo da Resolução do Conselho de Ministros 136/2024, com 10 486 585 bytes. O browser só guarda os corpos até um limite de memória, que vale para cada sessão que observa a rede, e o Playwright usa os limites por omissão. Para não perder actos grandes, cada página tem também uma sessão CDP de reserva, com 100 MiB por resposta, que lê o corpo que o Playwright não conseguiu ler. É o mesmo corpo que a página recebeu: não há um segundo pedido ao portal. O maior corpo lido até agora pela sessão de reserva tem 48 508 717 caracteres.
- **Actos que o portal não abre.** O portal pode devolver um acto vazio (Id 0) e mandar a página para `/dr/error`. Aconteceu com 4 actos de 2021: o Acórdão do Supremo Tribunal de Justiça 1/2021 e os Decretos do Presidente da República 17/2021, 19/2021 e 20/2021. A tentativa fica `sem_dados`, com o erro «o portal devolveu o acto vazio (Id 0)», e à 3.ª o acto fica de lado. Pode ser passageiro: a 24 de Dezembro de 2026 os 4 já abriam e foram recolhidos. Uma resposta necessária que chegue sem dados também conta como `sem_dados`, e o acto não é gravado.
- **Endereços construídos.** Quando a página de resultados não traz a ligação de um acto (3 260 casos no índice: 964 de 2020 a 2026, 618 de 2016 a 2019, 780 de 2012 a 2015, 631 de 2008 a 2011 e 267 de Julho de 2006 a 2007), o scraper constrói o endereço com a regra das ligações do próprio portal, confirmada nas 37 129 ligações que vieram da página (11 003 de 2020 a 2026, 6 120 de 2016 a 2019, 5 945 de 2012 a 2015, 9 325 de 2008 a 2011 e 4 736 de Julho de 2006 a 2007): o tipo sem acentos e sem «do», «da», «de», «dos», «das» e «a», e do número só «N/AAAA». Com o resto do endereço errado, o portal manda para `/dr/error`, mesmo com o id certo.
- **Estatísticas.** No fim do índice, do piloto e da recolha corre-se `ANALYZE`, para o SQLite escolher bem como fazer as consultas. Se a base estiver bloqueada, o scraper avisa e segue.
- **Tempo.** Com a pausa de 20 s, cada acto leva cerca de 21,5 s: 650 actos levam cerca de 3 h 53 min. Com a pausa de 15 s, cada acto leva cerca de 16,4 s: 6 726 actos de 2016 a 2019 levaram 30 h 36 min, em três noites seguidas, de 15 a 18 de Dezembro de 2026 (2 900, 2 000 e 1 826 actos), e 6 713 actos de 2012 a 2015 levaram 30 h 33 min, em duas execuções, de 18 a 20 de Dezembro (3 000 e 3 713 actos), e 9 036 actos de 2008 a 2011 levaram, até agora, 41 h 12 min, em três execuções, de 20 a 23 de Dezembro (3 899 actos, numa execução interrompida por um reinício do PC e retomada, 2 600 e 2 537). De Julho de 2006 a 2007, 3 891 actos levaram, até agora, 17 h 41 min, em duas execuções, a 23 e 24 de Dezembro (3 233 e 658). A recolha corre sobretudo por noites, com `--maximo` a limitar cada execução.

</details>

## A base de dados

![Diagrama entidade-relação da base](esquema_dr-1serie-2006_2027.png)

A base tem três camadas:

| Camada | Tabelas |
|---|---|
| **1. Recolha**: o que veio do portal | `consultas`, `indice`, `consultas_actos`, `actos`, `textos`, `tentativas` |
| **2. Segmentação**: calculada por nós (o segmentador ainda não grava nestas tabelas) | `versoes_segmentador`, `passagens` |
| **3. Anotação e modelos** | `etiquetas`, `valores_etiqueta`, `anotadores`, `anotacoes`, `particoes`, `amostras`, `amostras_passagens`, `modelos`, `modelos_etiquetas`, `previsoes` |

E quatro vistas: `v_actos_por_recolher` (a lista de trabalho do scraper), `v_passagens_em_uso`, `v_anotacoes_em_uso` e `v_anotacoes_por_rever`.

**Garantias**

- 🧾 **Rastreabilidade.** Cada acto aponta para o ficheiro em bruto de onde veio (`bruto/AAAA/MM/<id_acto>.json`), com o SHA-256 dos seus bytes. Para extrair outro campo mais tarde, não é preciso voltar ao portal.
- 🔒 **Imutabilidade.** Os actos, os textos e as passagens não se alteram depois de gravados (gatilhos `actos_imutaveis`, `textos_imutaveis` e `passagens_imutaveis`). Uma versão nova do segmentador grava passagens novas, e cada anotação continua ligada ao texto exacto sobre o qual foi feita.
- 🔗 **Integridade.** Todas as ligações entre tabelas são chaves estrangeiras verificadas pela base. Só funcionam com `PRAGMA foreign_keys = ON`, que vale por ligação: o scraper activa-o sempre que abre a base.
- 👀 **Consulta durante a recolha.** A base está em modo WAL, por isso pode estar aberta no DBeaver enquanto o scraper escreve.

**Convenções**: datas como `AAAA-MM-DD`; datas com hora como `AAAA-MM-DD HH:MM:SS`, em hora local; verdadeiro/falso como `0`/`1`; um campo vazio no portal grava-se como `NULL`.

Exemplo de consulta, no DBeaver ou com `pandas.read_sql`:

```sql
-- Actos recolhidos por ano e por tipo
SELECT substr(data_publicacao, 1, 4) AS ano, tipo, count(*) AS actos
FROM actos
GROUP BY ano, tipo
ORDER BY ano, actos DESC;
```

> [!IMPORTANT]
> A base e a pasta `bruto/` não estão no repositório, porque são grandes: com os 38 388 actos recolhidos até 24 de Dezembro de 2026, a base tem 1 987 MiB e `bruto/` 2 630 MiB. Com os anos de 2006 a 2011, a estimativa é de cerca de 5,0 GB no total, somando a base e `bruto/`: faltam 896 actos de 2008 a 2011, a cerca de 82 KB por acto, e 1 106 de Julho de 2006 a 2007, a cerca de 80 KB por acto, como os já recolhidos desses anos, todos já no índice. Recriam-se correndo o scraper. Para copiar a base, copiam-se sempre os três ficheiros juntos (`.sqlite`, `-wal` e `-shm`), com a base fechada. No destino não pode ficar um `-wal` de uma cópia anterior: o SQLite juntava-o à base nova e estragava-a.

## Boa conduta com o portal

- ⏱️ Uma página a cada **20 s**, e 20 s também entre os passos de cada pesquisa: é o valor por omissão de `--pausa`. De 15 a 24 de Dezembro de 2026, a recolha de 2006 a 2019 correu com `--pausa 15`, uma página a cada **15 s**. É uma precaução: o portal não bloqueou a recolha, nem na prova de conceito nem nos 38 388 actos recolhidos até agora.
- 🌙 A recolha corre sobretudo de noite, com `--maximo` a limitar cada execução. Durante a semana, a regra é cerca de 4 h por noite; algumas execuções, escolhidas uma a uma, foram mais longas, até cerca de 15 h. A de sábado, 19 de Dezembro, correu de dia e de noite, cerca de 17 h seguidas, e a de domingo, 20 de Dezembro, cerca de 18 h, com uma paragem de 23 min por causa de um reinício do PC. Na semana do Natal, de 21 a 25 de Dezembro, a recolha corre das 18h às 6h, cerca de 12 h por noite; a de 23 de Dezembro começou mais cedo, às 16h07, e acabou às 6h49, e a 24 houve mais uma de dia, das 9h16 às 12h15.
- 🪪 O scraper identifica-se com um User-Agent de investigação académica, com contacto.
- 💾 As respostas ficam guardadas em bruto, para não ser preciso pedir o mesmo acto duas vezes.
- Projecto académico, sem ligação à Imprensa Nacional-Casa da Moeda (INCM), que publica o Diário da República.

## Licença

O código deste repositório está sob a [licença MIT](LICENSE). Os textos dos actos recolhidos vêm do Diário da República e não estão abrangidos por esta licença.

---

<div align="center">

**Rui Rodrigues** · Programação para Ciência de Dados · MCDE · ESCE, Universidade Politécnica de Setúbal

</div>
