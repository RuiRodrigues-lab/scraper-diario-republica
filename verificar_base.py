"""
Verificação da base dr-1serie-2006_2027.sqlite e dos ficheiros em bruto, sem pedidos ao portal.

Serve para ver se houve estragos depois de uma interrupção que o scraper não controla (uma falha
de luz, o PC a desligar-se, o programa morto a meio) e antes de voltar a correr a recolha. Foi
escrito a 11/12/2026, depois de uma falha de luz a meio de uma execução.

A base abre-se SÓ EM LEITURA (mode=ro): o programa não grava nada na base nem no -wal e não faz
o checkpoint que junta o -wal ao ficheiro principal. Se houver um -wal (depois de uma queda, por
exemplo), o SQLite pode reescrever o -shm, que é só um índice do -wal e não tem dados. Com a base
fechada, sem -wal, abre-se também com immutable=1, para não deixar ficheiros ao lado da base.

O que verifica:
  1. a integridade do ficheiro SQLite (PRAGMA integrity_check) e as chaves estrangeiras
     (PRAGMA foreign_key_check);
  2. se cada acto tem a sua linha em textos e pelo menos uma tentativa, e se não há textos sem acto;
  3. para cada acto, se o ficheiro em bruto existe, se tem o SHA-256 gravado em actos.bruto_hash,
     se é JSON válido e se é do mesmo acto;
  4. se há ficheiros em bruto sem acto na base, ou outros ficheiros (por exemplo .tmp deixados a
     meio de uma escrita).
Mostra também as tentativas desde um momento escolhido (--desde) e o que falta recolher.

Deve correr com a recolha parada: durante a recolha, o ficheiro em bruto de um acto é gravado
uns instantes antes da sua linha na base, e apareceria como ficheiro sem acto.

Uso (com o ambiente virtual desta pasta):
    python verificar_base.py
    python verificar_base.py --desde "2026-12-11 19:41:57"
    python verificar_base.py --base outra_base.sqlite

Termina com o código 0 se não encontrar problemas e com o código 1 se encontrar algum.
"""

import argparse
import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from scraper_dr import BASE_POR_OMISSAO, MAX_TENTATIVAS_POR_ACTO


def momento_valido(texto: str) -> str:
    """
    Confirma que o texto é uma data com hora no formato da base.

    Parâmetros:
        texto: data com hora, AAAA-MM-DD HH:MM:SS.

    Retorno:
        O mesmo texto, se for válido.

    Levanta argparse.ArgumentTypeError se o formato estiver errado. O strptime aceita também
    «9:00:00» e «2026-12-9», mas a base compara as datas como texto: sem os zeros, contava mal.
    """
    formato = "%Y-%m-%d %H:%M:%S"
    try:
        certo = datetime.strptime(texto, formato).strftime(formato) == texto
    except ValueError:
        certo = False
    if not certo:
        raise argparse.ArgumentTypeError(f"«{texto}» não está no formato AAAA-MM-DD HH:MM:SS")
    return texto


def abrir_so_leitura(caminho: Path) -> sqlite3.Connection:
    """
    Abre a base só em leitura, através de um URI file:...?mode=ro.

    Parâmetros:
        caminho: ficheiro da base SQLite.

    Retorno:
        Ligação à base, só de leitura.

    Termina o programa se o ficheiro não existir (o mode=ro não cria uma base nova).
    """
    if not caminho.exists():
        raise SystemExit(f"A base {caminho} não existe.")
    uri = caminho.resolve().as_uri() + "?mode=ro"
    if not caminho.with_name(caminho.name + "-wal").exists():
        # Base fechada: os dados estão todos no ficheiro principal. Só com mode=ro, o SQLite
        # criava ao lado da base um -wal vazio e um -shm, que lá ficavam; com immutable=1 não
        # cria nada. Com um -wal presente (base aberta, ou depois de uma queda), não se usa
        # immutable=1, porque o SQLite ignoraria o que está no -wal.
        uri += "&immutable=1"
    return sqlite3.connect(uri, uri=True)


def verificar_sqlite(ligacao: sqlite3.Connection) -> list:
    """
    Verifica a integridade do ficheiro SQLite e as chaves estrangeiras.

    Parâmetros:
        ligacao: ligação à base.

    Retorno:
        Lista de problemas encontrados (vazia se não houver nenhum).
    """
    problemas = []
    print("1. Ficheiro SQLite")
    integridade = [linha[0] for linha in ligacao.execute("PRAGMA integrity_check").fetchall()]
    print(f"   integrity_check: {', '.join(integridade[:10])}")
    if integridade != ["ok"]:
        problemas.append(f"integrity_check: {'; '.join(integridade[:10])}")
    chaves = ligacao.execute("PRAGMA foreign_key_check").fetchall()
    print(f"   foreign_key_check: {len(chaves)} problemas")
    if chaves:
        problemas.append(f"foreign_key_check: {len(chaves)} linhas, por exemplo {chaves[:5]}")
    return problemas


def verificar_tabelas(ligacao: sqlite3.Connection) -> list:
    """
    Verifica se cada acto tem texto e tentativa, e se não há textos sem acto.

    Parâmetros:
        ligacao: ligação à base.

    Retorno:
        Lista de problemas encontrados (vazia se não houver nenhum).
    """
    problemas = []
    print("2. Tabelas da recolha")
    contagens = {
        "actos sem linha em textos":
            "SELECT count(*) FROM actos WHERE id_acto NOT IN (SELECT id_acto FROM textos)",
        "textos sem acto":
            "SELECT count(*) FROM textos WHERE id_acto NOT IN (SELECT id_acto FROM actos)",
        "actos sem tentativa":
            "SELECT count(*) FROM actos WHERE id_acto NOT IN (SELECT id_acto FROM tentativas)",
    }
    for descricao, consulta in contagens.items():
        quantidade = ligacao.execute(consulta).fetchone()[0]
        print(f"   {descricao}: {quantidade}")
        if quantidade:
            problemas.append(f"{descricao}: {quantidade}")
    return problemas


def verificar_bruto(ligacao: sqlite3.Connection, pasta_base: Path) -> list:
    """
    Confere cada ficheiro em bruto com a base e procura ficheiros sem acto ou deixados a meio.

    Parâmetros:
        ligacao: ligação à base.
        pasta_base: pasta da base (os caminhos de actos.bruto_caminho são relativos a ela).

    Retorno:
        Lista de problemas encontrados (vazia se não houver nenhum).
    """
    print("3. Ficheiros em bruto")
    actos = ligacao.execute("SELECT id_acto, bruto_caminho, bruto_hash FROM actos").fetchall()
    erros = {"ficheiro em falta": [], "SHA-256 diferente": [], "JSON inválido": [], "de outro acto": []}
    for id_acto, caminho_relativo, hash_gravado in actos:
        caminho = pasta_base / caminho_relativo
        if not caminho.exists():
            erros["ficheiro em falta"].append(caminho_relativo)
            continue
        conteudo = caminho.read_bytes()
        if hashlib.sha256(conteudo).hexdigest() != hash_gravado:
            erros["SHA-256 diferente"].append(caminho_relativo)
        try:
            dados = json.loads(conteudo.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            erros["JSON inválido"].append(caminho_relativo)
            continue
        if dados.get("id_acto") != id_acto:
            erros["de outro acto"].append(caminho_relativo)
    print(f"   actos conferidos: {len(actos)}")

    gravados = {caminho for _, caminho, _ in actos}
    pasta_bruto = pasta_base / "bruto"
    ficheiros = []
    if pasta_bruto.exists():
        ficheiros = sorted(f.relative_to(pasta_base).as_posix() for f in pasta_bruto.rglob("*") if f.is_file())
    erros["ficheiro sem acto na base"] = [f for f in ficheiros if f.endswith(".json") and f not in gravados]
    erros["outro ficheiro (.tmp ou outro)"] = [f for f in ficheiros if not f.endswith(".json")]
    print(f"   ficheiros na pasta bruto: {len(ficheiros)}")

    problemas = []
    for descricao, lista in erros.items():
        print(f"   {descricao}: {len(lista)}")
        for caminho in lista[:10]:
            print(f"      {caminho}")
        if lista:
            problemas.append(f"{descricao}: {len(lista)}")
    return problemas


def mostrar_recolha(ligacao: sqlite3.Connection, desde) -> None:
    """
    Mostra as tentativas desde um momento escolhido e o que falta recolher.

    Parâmetros:
        ligacao: ligação à base.
        desde: data com hora (AAAA-MM-DD HH:MM:SS) a partir da qual se contam as tentativas,
            ou None para mostrar só as últimas tentativas.
    """
    print("4. Recolha")
    if desde:
        por_resultado = ligacao.execute(
            "SELECT resultado, count(*) FROM tentativas WHERE inicio >= ? GROUP BY resultado ORDER BY 2 DESC",
            (desde,),
        ).fetchall()
        resumo = ", ".join(f"{resultado} {quantidade}" for resultado, quantidade in por_resultado) or "nenhuma"
        print(f"   tentativas desde {desde}: {resumo}")
    print("   últimas tentativas:")
    for id_acto, inicio, resultado in ligacao.execute(
        "SELECT id_acto, inicio, resultado FROM tentativas ORDER BY inicio DESC, rowid DESC LIMIT 3"
    ):
        print(f"      {inicio}  {resultado:<10}  acto {id_acto}")
    actos = ligacao.execute("SELECT count(*) FROM actos").fetchone()[0]
    por_recolher, de_lado = ligacao.execute(
        "SELECT count(*), coalesce(sum(tentativas_falhadas >= ?), 0) FROM v_actos_por_recolher",
        (MAX_TENTATIVAS_POR_ACTO,),
    ).fetchone()
    print(f"   actos na base: {actos}; por recolher: {por_recolher} ({de_lado} postos de lado)")


def main():
    """Lê os argumentos, corre as verificações e termina com o código 1 se houver problemas."""
    analisador = argparse.ArgumentParser(
        description="Verifica a base e os ficheiros em bruto, só em leitura e sem pedidos ao portal."
    )
    analisador.add_argument("--base", type=Path, default=BASE_POR_OMISSAO,
                            help="ficheiro da base (omisso: dr-1serie-2006_2027.sqlite nesta pasta)")
    analisador.add_argument("--desde", type=momento_valido, default=None,
                            help="mostrar as tentativas a partir deste momento, AAAA-MM-DD HH:MM:SS")
    argumentos = analisador.parse_args()

    ligacao = abrir_so_leitura(argumentos.base)
    try:
        problemas = verificar_sqlite(ligacao)
        problemas += verificar_tabelas(ligacao)
        problemas += verificar_bruto(ligacao, argumentos.base.resolve().parent)
        mostrar_recolha(ligacao, argumentos.desde)
    except sqlite3.DatabaseError as erro:
        # Um ficheiro muito danificado pode nem deixar correr as verificações.
        raise SystemExit(f"\nA base está danificada e não deixou acabar a verificação: {erro}")
    finally:
        ligacao.close()

    if problemas:
        print(f"\n{len(problemas)} problemas encontrados:")
        for problema in problemas:
            print(f"  - {problema}")
        raise SystemExit(1)
    print("\nNenhum problema encontrado.")


if __name__ == "__main__":
    main()
