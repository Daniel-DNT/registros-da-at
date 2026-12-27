"""Espaço em disco e escolha das pastas de dados e de backup."""
import json
import os
import shutil
import string

import backup
import banco

NOME_DO_ARQUIVO = "configuracao_local.json"  # guarda as pastas escolhidas na tela


class PastaIndisponivel(Exception):
    """A pasta escolhida sumiu (disco desligado, por exemplo)."""


class JaTemDados(Exception):
    """A pasta escolhida já tem um banco deste sistema: pedir confirmação."""


def ler_ajustes(arquivo):
    if not os.path.exists(arquivo):
        return {}
    try:
        with open(arquivo, encoding="utf-8-sig") as conteudo:
            return json.load(conteudo)
    except (OSError, ValueError) as erro:
        raise PastaIndisponivel("Não consegui ler %s (%s). Corrija ou apague esse arquivo."
                                % (arquivo, erro))


def gravar_ajuste(arquivo, chave, valor):
    ajustes = ler_ajustes(arquivo)
    ajustes[chave] = valor
    with open(arquivo + ".parcial", "w", encoding="utf-8") as conteudo:
        json.dump(ajustes, conteudo, ensure_ascii=False, indent=2)
    backup.gravar_no_disco(arquivo + ".parcial")
    os.replace(arquivo + ".parcial", arquivo)


# ---------------------------------------------------------------- espaço

def uso_do_disco(pasta):
    """Situação do disco onde está a pasta. None se não der para ler."""
    try:
        total, usado, livre = shutil.disk_usage(pasta)
    except OSError:
        return None
    percentual = round(100 * usado / (usado + livre)) if usado + livre else 100
    return {"total": total, "livre": livre, "percentual": percentual}


def quase_cheio(uso, cfg):
    return uso is not None and (
        uso["percentual"] >= cfg["AVISO_DISCO_PERCENTUAL"]
        or uso["livre"] < cfg["AVISO_DISCO_GB_LIVRES"] * 1024 ** 3)


def tamanho_da_pasta(pasta):
    total = 0
    for raiz, _pastas, nomes in os.walk(pasta):
        for nome in nomes:
            try:
                total += os.path.getsize(os.path.join(raiz, nome))
            except OSError:
                pass
    return total


def tamanho_legivel(quantidade):
    valor = float(quantidade)
    for unidade in ("bytes", "KB", "MB", "GB"):
        if valor < 1024:
            break
        valor /= 1024
    else:
        unidade = "TB"
    numero = "%d" % valor if unidade == "bytes" else "%.1f" % valor
    return "%s %s" % (numero.replace(".", ","), unidade)


# ---------------------------------------------------------------- pastas

def unidades():
    """Discos do computador (C:\\, D:\\ ... no Windows)."""
    if os.name == "nt":
        return [letra + ":\\" for letra in string.ascii_uppercase if os.path.isdir(letra + ":\\")]
    return ["/"]


def subpastas(caminho):
    nomes = []
    with os.scandir(caminho) as itens:
        for item in itens:
            try:
                if item.is_dir() and not item.name.startswith((".", "$")):
                    nomes.append(item.name)
            except OSError:
                pass
    return sorted(nomes, key=str.lower)


def _dentro(caminho, pasta):
    """`caminho` é a própria `pasta` ou está dentro dela?"""
    caminho = os.path.normcase(os.path.realpath(caminho))
    pasta = os.path.normcase(os.path.realpath(pasta))
    return caminho == pasta or caminho.startswith(pasta.rstrip(os.sep) + os.sep)


def _caminho_completo(caminho, nome_se_for_raiz):
    if not caminho or not os.path.isabs(caminho):
        raise ValueError("Informe o caminho completo da pasta, por exemplo D:\\registros")
    caminho = os.path.normpath(caminho)
    if os.path.dirname(caminho) == caminho:  # escolheu o disco inteiro: cria uma pasta nele
        caminho = os.path.join(caminho, nome_se_for_raiz)
    return caminho


def _testar_gravacao(caminho):
    try:
        os.makedirs(caminho, exist_ok=True)
        teste = os.path.join(caminho, ".teste-de-gravacao")
        with open(teste, "w") as arquivo:
            arquivo.write("ok")
        os.remove(teste)
    except OSError as erro:
        raise ValueError("Não foi possível gravar nessa pasta: %s" % erro)


def mudar_pasta_dados(cfg, nova, usar_existente=""):
    """Copia os dados para a nova pasta e passa a usá-la. A antiga não é apagada."""
    atual = cfg["PASTA_DADOS"]
    if nova.startswith("\\\\"):
        raise ValueError("Use um disco deste computador. Banco de dados em pasta de "
                         "rede pode se corromper.")
    nova = _caminho_completo(nova, "registros-da-at-dados")
    if _dentro(nova, atual) or _dentro(atual, nova):
        raise ValueError("Escolha uma pasta diferente, fora da pasta de dados atual.")
    if _dentro(nova, cfg["PASTA_BACKUP"]) or _dentro(cfg["PASTA_BACKUP"], nova):
        raise ValueError("Os dados e o backup precisam ficar em pastas separadas.")
    _testar_gravacao(nova)

    banco_novo = os.path.join(nova, banco.NOME_DO_BANCO)
    if os.path.exists(banco_novo):
        if not banco.eh_do_sistema(banco_novo):
            raise ValueError("Essa pasta tem um sistema.db que não é deste sistema.")
        if usar_existente != nova:
            raise JaTemDados(nova)
    else:
        backup.copiar_arquivos(os.path.join(atual, "arquivos"), os.path.join(nova, "arquivos"))
        if os.path.exists(os.path.join(atual, "chave.txt")):
            shutil.copyfile(os.path.join(atual, "chave.txt"), os.path.join(nova, "chave.txt"))
        # o banco vai por último: se algo falhar antes, a pasta não parece completa
        backup.copiar_banco(os.path.join(atual, banco.NOME_DO_BANCO), banco_novo)

    banco.preparar(nova)
    gravar_ajuste(cfg["ARQUIVO_DE_AJUSTES"], "pasta_dados", nova)
    cfg["PASTA_DADOS"] = nova
    return nova


def mudar_pasta_backup(cfg, nova):
    """Passa a gravar o backup na nova pasta e já faz um. Devolve (pasta, status)."""
    nova = _caminho_completo(nova, "backup-registros-da-at")
    if _dentro(nova, cfg["PASTA_DADOS"]) or _dentro(cfg["PASTA_DADOS"], nova):
        raise ValueError("Os dados e o backup precisam ficar em pastas separadas.")
    _testar_gravacao(nova)
    gravar_ajuste(cfg["ARQUIVO_DE_AJUSTES"], "pasta_backup", nova)
    cfg["PASTA_BACKUP"] = nova
    return nova, backup.executar(cfg)
