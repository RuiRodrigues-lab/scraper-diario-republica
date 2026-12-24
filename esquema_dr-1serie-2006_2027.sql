-- ============================================================================
-- Base de dados da 1.ª série do Diário da República, Julho de 2006 a Dezembro de 2027
-- Ficheiro: esquema_dr-1serie-2006_2027.sql (SQLite 3)
--
-- Cria a base dr-1serie-2006_2027.sqlite, em três camadas:
--   1. Recolha, o que veio do portal:
--      consultas, indice, consultas_actos, actos, textos, tentativas
--   2. Segmentação, calculada por nós (o segmentador ainda não grava nestas tabelas):
--      versoes_segmentador, passagens
--   3. Anotação e modelos:
--      etiquetas, valores_etiqueta, anotadores, anotacoes, particoes,
--      amostras, amostras_passagens, modelos, modelos_etiquetas, previsoes
--
-- Convenções:
--   - Texto em UTF-8; nomes de tabelas e campos sem acentos.
--   - Datas como texto AAAA-MM-DD; datas com hora como AAAA-MM-DD HH:MM:SS, hora local,
--     com espaço e não «T» (em Python: datetime.now().isoformat(sep=" ", timespec="seconds")).
--   - Verdadeiro/falso como 0/1.
--   - Um campo vazio no portal grava-se como NULL, não como texto vazio.
--   - As restrições (CHECK) só se aplicam às nossas convenções: datas, 0/1 e valores que
--     nós definimos. Os valores do portal (tipo, vigencia, ...) não são restringidos, para
--     a recolha não parar se aparecer um valor que a prova de conceito não viu.
--
-- Chaves estrangeiras:
--   - Todas as ligações entre tabelas são chaves estrangeiras verificadas pela base.
--     Só funcionam com PRAGMA foreign_keys = ON, que vale por ligação: o scraper activa-o
--     sempre que abre a base; no DBeaver, liga-se a propriedade foreign_keys do controlador.
--   - Por omissão, a base recusa apagar uma linha que outra referencia. Só as linhas que não
--     existem sem a linha-mãe são apagadas com ela (ON DELETE CASCADE): textos,
--     consultas_actos, valores_etiqueta, amostras_passagens, modelos_etiquetas e previsoes.
--   - Cada chave estrangeira tem um índice do lado da tabela filha (ver «Índices»).
--   - Os actos, os textos e as passagens não se alteram depois de gravados (gatilhos
--     actos_imutaveis, textos_imutaveis e passagens_imutaveis). Uma versão nova do
--     segmentador grava passagens novas, e cada anotação, amostra ou previsão continua
--     ligada ao texto exacto sobre o qual foi feita, e este ao ficheiro em bruto de onde veio.
--
-- Pode correr-se mais de uma vez: só cria o que ainda não existe.
-- Em Python:
--   ligacao = sqlite3.connect("dr-1serie-2006_2027.sqlite")
--   ligacao.executescript(Path("esquema_dr-1serie-2006_2027.sql").read_text(encoding="utf-8"))
-- ============================================================================

-- Permite consultar a base no DBeaver enquanto a recolha escreve. Fica gravado na base.
-- Com a base aberta aparecem ao lado dois ficheiros auxiliares (-wal e -shm); é normal.
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;


-- ----------------------------------------------------------------------------
-- 1. Recolha (portal)
-- ----------------------------------------------------------------------------

-- Uma linha por pesquisa feita no índice do portal. Um intervalo com mais de 200 actos
-- é partido ao meio, e cada metade é uma consulta nova.
CREATE TABLE IF NOT EXISTS consultas (
    id_consulta          INTEGER PRIMARY KEY,    -- número sequencial, atribuído pela base
    data_de              TEXT    NOT NULL,       -- início do intervalo pesquisado (inclusive)
    data_ate             TEXT    NOT NULL,       -- fim do intervalo pesquisado (inclusive)
    total_servidor       INTEGER,                -- total de actos indicado pelo servidor; NULL se não indicou
    resultados_recebidos INTEGER NOT NULL,       -- resultados que chegaram de facto à página
    feita_em             TEXT    NOT NULL,       -- quando a consulta foi feita
    CHECK (date(data_de, '+0 days') IS data_de),
    CHECK (date(data_ate, '+0 days') IS data_ate),
    CHECK (data_de <= data_ate),
    CHECK (total_servidor IS NULL OR total_servidor >= 0),
    CHECK (resultados_recebidos >= 0),
    CHECK (datetime(feita_em, '+0 seconds') IS feita_em)
);

-- Uma linha por acto encontrado no índice, com os dados que a pesquisa devolveu. É a lista
-- do que há para recolher. Os campos com o mesmo nome em actos vêm da página do próprio
-- acto: são esses que contam na análise, e se divergirem vale actos. A excepção é url_detalhe,
-- que o scraper copia daqui para actos (é o endereço que ele abriu).
CREATE TABLE IF NOT EXISTS indice (
    id_acto          INTEGER PRIMARY KEY,        -- id do acto no portal: o número no fim do endereço (ex. 1201465456)
    data_publicacao  TEXT    NOT NULL,           -- data de publicação segundo a pesquisa
    tipo             TEXT,                       -- tipo de acto segundo a pesquisa (ex. Portaria)
    numero           TEXT,                       -- número do acto (ex. 231-A/2026, 472/2026/1)
    titulo           TEXT,                       -- texto da ligação na lista de resultados, ou título do servidor
    url_detalhe      TEXT    NOT NULL,           -- endereço completo da página do acto
    url_construido   INTEGER NOT NULL DEFAULT 0, -- 1 se o endereço foi construído por nós a partir dos metadados
    CHECK (date(data_publicacao, '+0 days') IS data_publicacao),
    CHECK (url_construido IN (0, 1))
);

-- Que actos cada consulta devolveu. Um acto pode ser devolvido por mais de uma consulta
-- (por exemplo, se o índice de um mês for refeito), e cada vez fica registada.
CREATE TABLE IF NOT EXISTS consultas_actos (
    id_consulta  INTEGER NOT NULL REFERENCES consultas (id_consulta) ON DELETE CASCADE,
    id_acto      INTEGER NOT NULL REFERENCES indice (id_acto) ON DELETE CASCADE,
    PRIMARY KEY (id_consulta, id_acto)
);

-- Uma linha por acto recolhido com sucesso (a página devolveu o conteúdo do acto).
-- Um acto do índice sem linha aqui ainda está por recolher: ver v_actos_por_recolher.
-- Os indicadores portal_* são os do menu lateral do portal no dia da recolha.
-- Cada linha aponta para o ficheiro em bruto de onde foi extraída, com o seu hash.
CREATE TABLE IF NOT EXISTS actos (
    id_acto              INTEGER PRIMARY KEY REFERENCES indice (id_acto),
    tipo                 TEXT    NOT NULL,       -- TipoDiploma (ex. Decreto-Lei, Portaria)
    numero               TEXT,                   -- Numero (ex. 61/2025)
    titulo               TEXT,                   -- Titulo
    sumario              TEXT,                   -- Sumario
    emissor              TEXT,                   -- Emissor (ex. Presidência do Conselho de Ministros)
    emissor_acronimo     TEXT,                   -- EmissorAcronimo (ex. PCM)
    data_publicacao      TEXT    NOT NULL,       -- DataPublicacao
    publicacao           TEXT,                   -- Publicacao: n.º do Diário, suplemento e data
                                                 -- (ex. Diário da República n.º 212/2026, Série I de 2026-11-02)
    eli                  TEXT,                   -- endereço ELI (ex. https://data.dre.pt/eli/lei/65/2026/11/05/p/dre/pt/html)
    url_detalhe          TEXT    NOT NULL,       -- endereço completo da página do acto
    url_pdf              TEXT,                   -- URL_PDF
    vigencia             TEXT,                   -- Vigencia; valores vistos: VIGENTE, NAO_VIGENTE,
                                                 -- VIGENCIA_CONDICIONADA, CADUCADO, NULL
    portal_ue            INTEGER NOT NULL,       -- HasDireitoUniaoEuropeia: o portal associa o acto a direito da UE
    portal_ue_actos      TEXT,                   -- EliTransposeText: actos da UE associados, separados por «|»
    portal_modificacoes  INTEGER NOT NULL,       -- HasModificacao: há modificações registadas, sem dizer a direcção
    portal_consolidada   INTEGER NOT NULL,       -- HasLegConsPublished: há versão consolidada publicada
    portal_rectificacao  INTEGER NOT NULL,       -- HasRectificacao: há declaração de rectificação
    palavras             INTEGER NOT NULL,       -- palavras do texto simples (calculado por nós)
    estado               TEXT    NOT NULL,       -- com_texto, ou sem_texto se o portal devolveu o acto sem texto
    recolhido_em         TEXT    NOT NULL,       -- quando a página do acto foi lida
    bruto_caminho        TEXT    NOT NULL,       -- ficheiro com as respostas do portal sem alterações, de onde
                                                 -- estes campos foram extraídos; relativo à pasta da base
                                                 -- (ex. bruto/2026/11/1201465456.json)
    bruto_hash           TEXT    NOT NULL,       -- SHA-256 dos bytes desse ficheiro, em hexadecimal minúsculo:
                                                 -- prova de que o ficheiro não mudou depois da recolha
    CHECK (date(data_publicacao, '+0 days') IS data_publicacao),
    CHECK (bruto_caminho = 'bruto/' || substr(data_publicacao, 1, 4) || '/'
                           || substr(data_publicacao, 6, 2) || '/' || id_acto || '.json'),
    CHECK (length(bruto_hash) = 64 AND bruto_hash NOT GLOB '*[^0-9a-f]*'),
    CHECK (portal_ue IN (0, 1)),
    CHECK (portal_modificacoes IN (0, 1)),
    CHECK (portal_consolidada IN (0, 1)),
    CHECK (portal_rectificacao IN (0, 1)),
    CHECK (palavras >= 0),
    CHECK (estado IN ('com_texto', 'sem_texto')),
    CHECK (datetime(recolhido_em, '+0 seconds') IS recolhido_em)
);

-- Textos longos à parte, para a tabela actos ficar leve no DBeaver.
-- É o texto publicado no Diário nesse dia, não a versão consolidada.
CREATE TABLE IF NOT EXISTS textos (
    id_acto     INTEGER PRIMARY KEY REFERENCES actos (id_acto) ON DELETE CASCADE,
    texto       TEXT,                            -- Texto: texto simples
    texto_html  TEXT                             -- TextoFormatado: o mesmo texto em HTML (o segmentador usa-o para as tabelas)
);

-- Os actos e os textos recolhidos não se alteram. As passagens são calculadas a partir
-- deles: para recolher um acto de novo é preciso apagá-lo e voltar a inseri-lo, e a base
-- só o deixa apagar enquanto não tiver passagens.
CREATE TRIGGER IF NOT EXISTS actos_imutaveis
BEFORE UPDATE ON actos
BEGIN
    SELECT RAISE(ABORT, 'Os actos recolhidos não se alteram: para recolher de novo, apaga-se e volta a inserir-se.');
END;

CREATE TRIGGER IF NOT EXISTS textos_imutaveis
BEFORE UPDATE ON textos
BEGIN
    SELECT RAISE(ABORT, 'Os textos recolhidos não se alteram: para recolher de novo, apaga-se e volta a inserir-se.');
END;

-- Uma linha por tentativa de abrir a página de um acto, com ou sem sucesso.
-- Serve para retomar a recolha, espaçar as tentativas depois de falhas e medir tempos.
--   com_texto  a página devolveu o acto com texto (há linha em actos)
--   sem_texto  a página devolveu o acto sem texto (há linha em actos, com estado sem_texto)
--   sem_dados  a página abriu, mas uma das três respostas necessárias não chegou dentro do prazo ou
--              veio sem dados, ou o conteúdo é de outro acto ou é o acto vazio (Id 0)
--   erro_http  o portal respondeu com um erro HTTP (ver codigo_http)
--   excepcao   outro erro (por exemplo, tempo esgotado ao abrir a página)
-- Só com_texto e sem_texto põem o acto em actos; os outros resultados ficam por recolher.
CREATE TABLE IF NOT EXISTS tentativas (
    id_tentativa  INTEGER PRIMARY KEY,
    id_acto       INTEGER NOT NULL REFERENCES indice (id_acto),
    inicio        TEXT    NOT NULL,              -- quando a tentativa começou
    duracao_s     REAL,                          -- segundos até à resposta ou à desistência, sem a pausa entre páginas
    resultado     TEXT    NOT NULL,
    codigo_http   INTEGER,                       -- código HTTP, quando houve erro HTTP
    erro          TEXT,                          -- tipo e mensagem do erro
    CHECK (datetime(inicio, '+0 seconds') IS inicio),
    CHECK (duracao_s IS NULL OR duracao_s >= 0),
    CHECK (resultado IN ('com_texto', 'sem_texto', 'sem_dados', 'erro_http', 'excepcao'))
);


-- ----------------------------------------------------------------------------
-- 2. Segmentação (nossa)
-- ----------------------------------------------------------------------------

-- Uma linha por versão do segmentador.py. Só uma pode estar em uso: é a que as vistas
-- v_passagens_em_uso e v_anotacoes_em_uso mostram.
CREATE TABLE IF NOT EXISTS versoes_segmentador (
    versao     TEXT    PRIMARY KEY,              -- identificador da versão (ex. 2026-12-10)
    descricao  TEXT    NOT NULL,                 -- o que mudou em relação à versão anterior
    criada_em  TEXT    NOT NULL,
    em_uso     INTEGER NOT NULL DEFAULT 0,       -- 1 na versão em uso
    CHECK (em_uso IN (0, 1)),
    CHECK (datetime(criada_em, '+0 seconds') IS criada_em)
);

-- Uma linha por passagem gerada por uma versão do segmentador. As passagens de todas as
-- versões ficam guardadas e não se alteram: uma anotação feita sobre uma passagem aponta
-- sempre para o texto exacto que foi anotado.
CREATE TABLE IF NOT EXISTS passagens (
    id_passagem         INTEGER PRIMARY KEY AUTOINCREMENT,  -- número atribuído pela base, nunca reutilizado
    versao_segmentador  TEXT    NOT NULL REFERENCES versoes_segmentador (versao),
    id_acto             INTEGER NOT NULL REFERENCES actos (id_acto),
    ordem               INTEGER NOT NULL,        -- posição da passagem no acto, a começar em 1
    seccao              TEXT    NOT NULL,        -- parte do acto de onde vem a passagem
    artigo              TEXT,                    -- rótulo do artigo (ex. Artigo 3.º); NULL fora dos artigos
    numero              TEXT,                    -- número dentro do artigo (ex. 2); NULL se o artigo não tem números
    epigrafe            TEXT,                    -- epígrafe do artigo (ex. Objecto)
    anexo               TEXT,                    -- anexo a que a passagem pertence (ex. ANEXO I — Regulamento ...); NULL fora dos anexos
    texto               TEXT    NOT NULL,        -- texto da passagem, com o cabeçalho do artigo como prefixo
    palavras            INTEGER NOT NULL,        -- palavras do campo texto
    texto_hash          TEXT    NOT NULL,        -- SHA-256 do campo texto em UTF-8, em hexadecimal minúsculo;
                                                 -- reconhece o mesmo texto noutra versão do segmentador
    tem_tabela          INTEGER NOT NULL,        -- 1 se a passagem vem de uma tabela
    sinal_alteracao     INTEGER NOT NULL,        -- regra no texto: alteração, aditamento, revogação, entrada em vigor ou republicação
    sinal_ue            INTEGER NOT NULL,        -- regra no texto: direito da UE (no segmentador actual, calculado para o acto inteiro)
    UNIQUE (versao_segmentador, id_acto, ordem),
    UNIQUE (id_passagem, versao_segmentador),    -- alvo da chave estrangeira de amostras_passagens
    CHECK (ordem >= 1),
    CHECK (seccao IN ('preambulo', 'articulado', 'tabela_inicial', 'tabela_artigo',
                      'republicacao', 'assinatura_ou_anexo')),
    CHECK (palavras >= 0),
    CHECK (length(texto_hash) = 64 AND texto_hash NOT GLOB '*[^0-9a-f]*'),
    CHECK (tem_tabela IN (0, 1)),
    CHECK (sinal_alteracao IN (0, 1)),
    CHECK (sinal_ue IN (0, 1))
);

-- As passagens são imutáveis: para mudar a segmentação grava-se uma versão nova.
CREATE TRIGGER IF NOT EXISTS passagens_imutaveis
BEFORE UPDATE ON passagens
BEGIN
    SELECT RAISE(ABORT, 'As passagens não se alteram: grava-se uma versão nova do segmentador.');
END;


-- ----------------------------------------------------------------------------
-- 3. Anotação e modelos
-- ----------------------------------------------------------------------------

-- Livro de códigos: uma linha por etiqueta e versão.
CREATE TABLE IF NOT EXISTS etiquetas (
    etiqueta   TEXT NOT NULL,                    -- nome da etiqueta (ex. obrigacao)
    versao     TEXT NOT NULL,                    -- versão do livro de códigos
    definicao  TEXT NOT NULL,                    -- definição usada pelos anotadores
    PRIMARY KEY (etiqueta, versao)
);

-- Valores que cada etiqueta aceita. As anotações e as previsões só podem usar estes valores.
CREATE TABLE IF NOT EXISTS valores_etiqueta (
    etiqueta   TEXT NOT NULL,
    versao     TEXT NOT NULL,
    valor      TEXT NOT NULL,                    -- ex. 0 ou 1
    descricao  TEXT,                             -- o que o valor quer dizer
    PRIMARY KEY (etiqueta, versao, valor),
    FOREIGN KEY (etiqueta, versao) REFERENCES etiquetas (etiqueta, versao) ON DELETE CASCADE
);

-- Quem anota: uma pessoa ou um LLM com uma configuração fixa.
CREATE TABLE IF NOT EXISTS anotadores (
    id_anotador    TEXT PRIMARY KEY,             -- identificador curto
    tipo           TEXT NOT NULL,                -- humano ou llm
    descricao      TEXT,                         -- quem é, ou para que serve
    modelo         TEXT,                         -- identificador do modelo (só llm)
    temperatura    REAL,                         -- temperatura usada (só llm)
    versao_prompt  TEXT,                         -- versão do prompt (só llm)
    CHECK (tipo IN ('humano', 'llm')),
    CHECK (tipo = 'humano' OR modelo IS NOT NULL)
);

-- Formato longo: uma linha por passagem × anotador × etiqueta.
CREATE TABLE IF NOT EXISTS anotacoes (
    id_anotacao           INTEGER PRIMARY KEY,
    id_passagem           INTEGER NOT NULL REFERENCES passagens (id_passagem),
    id_anotador           TEXT    NOT NULL REFERENCES anotadores (id_anotador),
    etiqueta              TEXT    NOT NULL,
    versao_livro_codigos  TEXT    NOT NULL,
    valor                 TEXT    NOT NULL,      -- um dos valores da etiqueta em valores_etiqueta
    confianca             REAL,                  -- entre 0 e 1, se o anotador a deu
    justificacao          TEXT,                  -- justificação dada pelo anotador
    anotado_em            TEXT    NOT NULL,
    FOREIGN KEY (etiqueta, versao_livro_codigos, valor)
        REFERENCES valores_etiqueta (etiqueta, versao, valor),
    UNIQUE (id_passagem, id_anotador, etiqueta, versao_livro_codigos),
    CHECK (confianca IS NULL OR confianca BETWEEN 0 AND 1),
    CHECK (datetime(anotado_em, '+0 seconds') IS anotado_em)
);

-- Partição por ACTO, não por passagem: as passagens do mesmo acto partilham vocabulário,
-- e misturá-las entre treino e teste inflacionaria a avaliação.
CREATE TABLE IF NOT EXISTS particoes (
    id_acto   INTEGER PRIMARY KEY REFERENCES actos (id_acto),
    particao  TEXT    NOT NULL,                  -- dev, test_gold, train_llm ou reserva
    semente   INTEGER NOT NULL,                  -- semente do sorteio que atribuiu a partição
    CHECK (particao IN ('dev', 'test_gold', 'train_llm', 'reserva'))
);

-- Um sorteio de passagens para anotar, feito sobre as passagens de uma versão do segmentador.
CREATE TABLE IF NOT EXISTS amostras (
    nome_amostra        TEXT    PRIMARY KEY,     -- nome do sorteio (ex. piloto)
    versao_segmentador  TEXT    NOT NULL REFERENCES versoes_segmentador (versao),
    semente             INTEGER NOT NULL,
    descricao           TEXT,                    -- desenho do sorteio (estratos, tamanhos)
    sorteada_em         TEXT    NOT NULL,
    UNIQUE (nome_amostra, versao_segmentador),   -- alvo da chave estrangeira de amostras_passagens
    CHECK (datetime(sorteada_em, '+0 seconds') IS sorteada_em)
);

-- Passagens sorteadas em cada amostra, com a probabilidade de inclusão de cada uma
-- (para estimar prevalências com pesos: peso = 1 / probabilidade_inclusao).
-- A versão do segmentador repete-se aqui para a base garantir, pelas duas chaves
-- estrangeiras, que a passagem é da versão sobre a qual a amostra foi sorteada.
CREATE TABLE IF NOT EXISTS amostras_passagens (
    nome_amostra            TEXT    NOT NULL,
    versao_segmentador      TEXT    NOT NULL,
    id_passagem             INTEGER NOT NULL,
    probabilidade_inclusao  REAL    NOT NULL,
    PRIMARY KEY (nome_amostra, id_passagem),
    FOREIGN KEY (nome_amostra, versao_segmentador)
        REFERENCES amostras (nome_amostra, versao_segmentador) ON DELETE CASCADE,
    FOREIGN KEY (id_passagem, versao_segmentador)
        REFERENCES passagens (id_passagem, versao_segmentador),
    CHECK (probabilidade_inclusao > 0 AND probabilidade_inclusao <= 1)
);

-- Modelos treinados: uma linha por modelo e versão.
CREATE TABLE IF NOT EXISTS modelos (
    modelo       TEXT NOT NULL,                  -- nome do modelo
    versao       TEXT NOT NULL,
    descricao    TEXT,                           -- arquitectura, dados de treino, parâmetros
    treinado_em  TEXT,
    PRIMARY KEY (modelo, versao),
    CHECK (datetime(treinado_em, '+0 seconds') IS treinado_em)
);

-- Etiquetas que cada versão de um modelo prevê, e com que versão do livro de códigos foi
-- treinada para cada uma. Um modelo pode prever várias etiquetas, mas cada etiqueta numa
-- só versão: se a definição mudar, treina-se uma versão nova do modelo.
CREATE TABLE IF NOT EXISTS modelos_etiquetas (
    modelo                TEXT NOT NULL,
    versao_modelo         TEXT NOT NULL,
    etiqueta              TEXT NOT NULL,
    versao_livro_codigos  TEXT NOT NULL,
    PRIMARY KEY (modelo, versao_modelo, etiqueta),
    UNIQUE (modelo, versao_modelo, etiqueta, versao_livro_codigos),  -- alvo da chave estrangeira de previsoes
    FOREIGN KEY (modelo, versao_modelo) REFERENCES modelos (modelo, versao) ON DELETE CASCADE,
    FOREIGN KEY (etiqueta, versao_livro_codigos) REFERENCES etiquetas (etiqueta, versao)
);

-- Previsões dos modelos: uma linha por modelo × passagem × etiqueta.
-- A versão do livro de códigos tem de ser a da etiqueta em modelos_etiquetas.
CREATE TABLE IF NOT EXISTS previsoes (
    modelo                TEXT    NOT NULL,
    versao_modelo         TEXT    NOT NULL,
    id_passagem           INTEGER NOT NULL REFERENCES passagens (id_passagem),
    etiqueta              TEXT    NOT NULL,
    versao_livro_codigos  TEXT    NOT NULL,
    previsao              TEXT    NOT NULL,      -- valor previsto: um dos valores da etiqueta em valores_etiqueta
    probabilidade         REAL,                  -- probabilidade dada pelo modelo, entre 0 e 1
    PRIMARY KEY (modelo, versao_modelo, id_passagem, etiqueta),
    FOREIGN KEY (modelo, versao_modelo, etiqueta, versao_livro_codigos)
        REFERENCES modelos_etiquetas (modelo, versao_modelo, etiqueta, versao_livro_codigos) ON DELETE CASCADE,
    FOREIGN KEY (etiqueta, versao_livro_codigos, previsao)
        REFERENCES valores_etiqueta (etiqueta, versao, valor),
    CHECK (probabilidade IS NULL OR probabilidade BETWEEN 0 AND 1)
);


-- ----------------------------------------------------------------------------
-- Índices
-- ----------------------------------------------------------------------------

-- Só uma versão do segmentador em uso de cada vez.
CREATE UNIQUE INDEX IF NOT EXISTS ux_versoes_segmentador_em_uso ON versoes_segmentador (em_uso) WHERE em_uso = 1;

-- Chaves estrangeiras, do lado da tabela filha. As que já são o início de uma chave
-- primária ou única (por exemplo, anotacoes.id_passagem) não precisam de índice próprio.
CREATE INDEX IF NOT EXISTS ix_consultas_actos_id_acto ON consultas_actos (id_acto);
CREATE INDEX IF NOT EXISTS ix_tentativas_id_acto ON tentativas (id_acto);
CREATE INDEX IF NOT EXISTS ix_passagens_correspondencia ON passagens (id_acto, seccao, texto_hash);
CREATE INDEX IF NOT EXISTS ix_anotacoes_id_anotador ON anotacoes (id_anotador);
CREATE INDEX IF NOT EXISTS ix_anotacoes_valor ON anotacoes (etiqueta, versao_livro_codigos, valor);
CREATE INDEX IF NOT EXISTS ix_amostras_versao_segmentador ON amostras (versao_segmentador);
CREATE INDEX IF NOT EXISTS ix_amostras_passagens_amostra ON amostras_passagens (nome_amostra, versao_segmentador);
CREATE INDEX IF NOT EXISTS ix_amostras_passagens_passagem ON amostras_passagens (id_passagem, versao_segmentador);
CREATE INDEX IF NOT EXISTS ix_modelos_etiquetas_etiqueta ON modelos_etiquetas (etiqueta, versao_livro_codigos);
CREATE INDEX IF NOT EXISTS ix_previsoes_modelo_etiqueta ON previsoes (modelo, versao_modelo, etiqueta, versao_livro_codigos);
CREATE INDEX IF NOT EXISTS ix_previsoes_id_passagem ON previsoes (id_passagem);
CREATE INDEX IF NOT EXISTS ix_previsoes_valor ON previsoes (etiqueta, versao_livro_codigos, previsao);

-- Pesquisas mais frequentes: por data, e por tipo e número de acto.
CREATE INDEX IF NOT EXISTS ix_indice_data_publicacao ON indice (data_publicacao);
CREATE INDEX IF NOT EXISTS ix_actos_data_publicacao ON actos (data_publicacao);
CREATE INDEX IF NOT EXISTS ix_actos_tipo_numero ON actos (tipo, numero);


-- ----------------------------------------------------------------------------
-- Vistas
-- ----------------------------------------------------------------------------

-- Actos do índice que ainda não estão em actos, com as tentativas falhadas.
-- É a lista de trabalho do scraper: uma falha nunca fica gravada como recolha.
CREATE VIEW IF NOT EXISTS v_actos_por_recolher AS
SELECT
    i.id_acto,
    i.data_publicacao,
    i.tipo,
    i.url_detalhe,
    COUNT(t.id_tentativa) AS tentativas_falhadas,
    MAX(t.inicio)         AS ultima_tentativa
FROM indice AS i
LEFT JOIN actos AS a ON a.id_acto = i.id_acto
LEFT JOIN tentativas AS t ON t.id_acto = i.id_acto
WHERE a.id_acto IS NULL
GROUP BY i.id_acto;

-- Passagens da versão do segmentador em uso.
CREATE VIEW IF NOT EXISTS v_passagens_em_uso AS
SELECT p.*
FROM passagens AS p
JOIN versoes_segmentador AS v ON v.versao = p.versao_segmentador
WHERE v.em_uso = 1;

-- Anotações aplicáveis à versão em uso. Uma anotação feita sobre uma passagem de qualquer
-- versão vale para a passagem da versão em uso com o mesmo texto, no mesmo acto e na mesma
-- secção, e só se a correspondência for única dos dois lados. A secção conta porque um
-- acto alterador costuma citar no articulado o mesmo texto que republica em anexo: sem
-- ela, uma anotação do articulado passaria também para a republicação.
CREATE VIEW IF NOT EXISTS v_anotacoes_em_uso AS
SELECT
    em_uso.id_passagem AS id_passagem_em_uso,
    anotacoes.*
FROM anotacoes
JOIN passagens AS anotada ON anotada.id_passagem = anotacoes.id_passagem
JOIN v_passagens_em_uso AS em_uso
  ON em_uso.id_acto = anotada.id_acto
 AND em_uso.seccao = anotada.seccao
 AND em_uso.texto_hash = anotada.texto_hash
WHERE NOT EXISTS (                               -- o texto anotado é único na sua versão
        SELECT 1 FROM passagens AS outra
        WHERE outra.id_acto = anotada.id_acto
          AND outra.seccao = anotada.seccao
          AND outra.texto_hash = anotada.texto_hash
          AND outra.versao_segmentador = anotada.versao_segmentador
          AND outra.id_passagem <> anotada.id_passagem)
  AND NOT EXISTS (                               -- e é único na versão em uso
        SELECT 1 FROM passagens AS outra
        WHERE outra.id_acto = em_uso.id_acto
          AND outra.seccao = em_uso.seccao
          AND outra.texto_hash = em_uso.texto_hash
          AND outra.versao_segmentador = em_uso.versao_segmentador
          AND outra.id_passagem <> em_uso.id_passagem);

-- Anotações que não passam para a versão em uso, porque o texto mudou ou porque a
-- correspondência é ambígua: as passagens respectivas têm de ser anotadas outra vez.
CREATE VIEW IF NOT EXISTS v_anotacoes_por_rever AS
SELECT anotacoes.*
FROM anotacoes
WHERE anotacoes.id_anotacao NOT IN (SELECT id_anotacao FROM v_anotacoes_em_uso);
