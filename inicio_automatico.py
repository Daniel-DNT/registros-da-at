"""Faz o sistema ligar sozinho junto com o Windows (e desfaz).

É chamado pelos arquivos ativar-inicio-automatico.bat e
desativar-inicio-automatico.bat:

    python inicio_automatico.py ativar
    python inicio_automatico.py desativar

Cria uma tarefa no Agendador de Tarefas do Windows e libera a porta no
Firewall. Precisa de permissão de administrador (o Windows pergunta).
"""
import csv
import http.client
import os
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from xml.sax.saxutils import escape

import config
from rede import enderecos_na_rede, porta_ocupada

NOME_DA_TAREFA = "Registros da AT"
NOME_DA_REGRA = "Registros-da-AT"  # sem espaços: o netsh se atrapalha com aspas

# ExecutionTimeLimit PT0S = nunca desligar por tempo (o padrão do Windows é 3 dias)
MODELO_DA_TAREFA = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Liga o sistema Registros da AT junto com o computador.</Description>
  </RegistrationInfo>
  <Triggers>
{gatilhos}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{usuario}</UserId>
      <LogonType>{tipo}</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{comando}</Command>
      <Arguments>{argumentos}</Arguments>
      <WorkingDirectory>{pasta}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def montar_tarefa(usuario, sem_login, pasta):
    """Descrição da tarefa do Windows.

    sem_login=True: liga junto com o computador, sem ninguém entrar no Windows.
    sem_login=False: liga quando alguém entra no Windows.
    """
    gatilhos = "    <LogonTrigger />"
    if sem_login:
        gatilhos = "    <BootTrigger>\n      <Delay>PT15S</Delay>\n    </BootTrigger>\n" + gatilhos
    return MODELO_DA_TAREFA.format(
        gatilhos=gatilhos,
        usuario=escape(usuario),
        # S4U: o Windows roda a tarefa na conta sem precisar guardar a senha
        tipo="S4U" if sem_login else "InteractiveToken",
        comando=escape(os.path.join(pasta, "venv", "Scripts", "pythonw.exe")),
        argumentos=escape('"%s" --segundo-plano' % os.path.join(pasta, "iniciar.py")),
        pasta=escape(pasta))


# ---------------------------------------------------------------- Windows

def rodar(*comando):
    """Roda um comando do Windows. Devolve (deu_certo, o que ele respondeu)."""
    try:
        resultado = subprocess.run(comando, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as erro:
        return False, str(erro)
    codificacao = "oem" if os.name == "nt" else "utf-8"
    return resultado.returncode == 0, resultado.stdout.decode(codificacao, "replace").strip()


def usuario_atual():
    """Identificador (SID) da conta de quem está usando o computador."""
    deu_certo, saida = rodar("whoami", "/user", "/fo", "csv", "/nh")
    if deu_certo and saida:
        identificador = next(csv.reader([saida.splitlines()[-1]]))[-1]
        if identificador.startswith("S-1-"):
            return identificador
    return "%s\\%s" % (os.environ.get("USERDOMAIN", "."), os.environ.get("USERNAME", ""))


def registrar(xml):
    descritor, caminho = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(descritor, "w", encoding="utf-16") as arquivo:
            arquivo.write(xml)
        return rodar("schtasks", "/create", "/tn", NOME_DA_TAREFA, "/xml", caminho, "/f")
    finally:
        os.remove(caminho)


def apagar_regra_do_firewall():
    rodar("netsh", "advfirewall", "firewall", "delete", "rule", "name=" + NOME_DA_REGRA)


def liberar_firewall(porta):
    apagar_regra_do_firewall()  # não repetir a regra
    regra = ("netsh", "advfirewall", "firewall", "add", "rule", "name=" + NOME_DA_REGRA,
             "dir=in", "action=allow", "protocol=TCP", "localport=%d" % porta)
    # rede marcada como "pública" no Windows: só aparelhos da mesma rede local
    privada, _ = rodar(*regra, "profile=private,domain")
    publica, _ = rodar(*regra, "profile=public", "remoteip=localsubnet")
    return privada and publica


def porta_liberada(porta, segundos=10):
    """Espera o servidor que estava ligado terminar de fechar."""
    limite = time.monotonic() + segundos
    while porta_ocupada(porta):
        if time.monotonic() > limite:
            return False
        time.sleep(1)
    return True


def desligar_servidor(porta):
    """Desliga o servidor que o Windows ligou sozinho. True se a porta ficou livre."""
    rodar("schtasks", "/end", "/tn", NOME_DA_TAREFA)
    if porta_liberada(porta, 5):
        return True
    # o Windows às vezes não encerra o programa junto com a tarefa
    try:
        with open(os.path.join(config.PASTA_DO_SISTEMA, "servidor.pid")) as arquivo:
            numero = int(arquivo.read())
    except (OSError, ValueError):
        return False
    rodar("taskkill", "/f", "/im", "pythonw.exe", "/fi", "PID eq %d" % numero)
    return porta_liberada(porta)


def servidor_respondendo(porta, segundos=90):
    """Espera o sistema atender neste computador (um PC antigo demora)."""
    abrir = urllib.request.build_opener(urllib.request.ProxyHandler({})).open  # sem proxy
    limite = time.monotonic() + segundos
    while True:
        try:
            with abrir("http://127.0.0.1:%d/" % porta, timeout=10) as resposta:
                if "Registros da AT" in resposta.read().decode("utf-8", "replace"):
                    return True
        except (OSError, http.client.HTTPException):
            pass
        if time.monotonic() > limite:
            return False
        print(".", end="", flush=True)
        time.sleep(2)


# ---------------------------------------------------------------- ativar e desativar

def ativar(usuario):
    porta = config.PORTA
    if not os.path.exists(os.path.join(config.PASTA_DO_SISTEMA, "venv", "Scripts", "pythonw.exe")):
        print("Rode primeiro o arquivo instalar.bat.")
        return False

    if not desligar_servidor(porta):  # se já estava ativado, liga de novo
        print("O sistema está aberto em outra janela (a do iniciar.bat).")
        input("Feche aquela janela e aperte Enter aqui. ")
        if not porta_liberada(porta):
            print("A porta %d continua em uso. Reinicie o computador e rode este "
                  "arquivo de novo." % porta)
            return False

    if not liberar_firewall(porta):
        print("Aviso: não consegui liberar o Firewall. Se o celular não abrir o sistema,")
        print("veja o item 9 do LEIAME.txt.")

    # 1º tenta ligar sem ninguém entrar no Windows; se a conta não deixar, ao entrar
    for sem_login in (True, False):
        print("Criando a tarefa no Windows e testando", end="", flush=True)
        deu_certo, mensagem = registrar(
            montar_tarefa(usuario, sem_login, config.PASTA_DO_SISTEMA))
        if deu_certo:
            deu_certo, mensagem = rodar("schtasks", "/run", "/tn", NOME_DA_TAREFA)
        if deu_certo and servidor_respondendo(porta):
            print()
            avisar_que_deu_certo(porta, sem_login)
            return True
        print()
        if not deu_certo:
            print(mensagem)
        desligar_servidor(porta)
        rodar("schtasks", "/delete", "/tn", NOME_DA_TAREFA, "/f")

    print("NÃO FOI POSSÍVEL ativar o início automático.")
    print("Olhe o arquivo registro.log, na pasta do sistema. O iniciar.bat continua")
    print("funcionando como antes.")
    return False


def avisar_que_deu_certo(porta, sem_login):
    print("=" * 66)
    if sem_login:
        print("PRONTO! O sistema agora liga sozinho junto com o computador,")
        print("sem precisar entrar no Windows. Ele já está ligado.")
    else:
        print("PRONTO, com uma ressalva: o sistema liga sozinho só quando alguém")
        print("ENTRA no Windows (esta conta não permite ligar antes disso).")
        print("Se o computador vai direto para a área de trabalho, está resolvido.")
        print("Se ele para na tela de usuário, coloque uma senha na conta do")
        print("Windows e rode este arquivo de novo.")
    print()
    print("Neste computador:   http://localhost:%d" % porta)
    for ip in enderecos_na_rede():
        print("Na rede (celular):  http://%s:%d" % (ip, porta))
    print()
    print("Teste: reinicie o computador e, sem abrir nada, entre pelo celular.")
    print("=" * 66)


def desativar():
    livre = desligar_servidor(config.PORTA)
    existe, _ = rodar("schtasks", "/query", "/tn", NOME_DA_TAREFA)
    if existe:
        deu_certo, mensagem = rodar("schtasks", "/delete", "/tn", NOME_DA_TAREFA, "/f")
        if not deu_certo:
            print("Não consegui desativar: %s" % mensagem)
            return False
    apagar_regra_do_firewall()
    print("Pronto. O sistema não liga mais sozinho. Para usar, abra o iniciar.bat.")
    if not livre:
        print("Ele ainda está ligado agora: reinicie o computador para desligar.")
    return True


# ---------------------------------------------------------------- administrador

def eh_administrador():
    import ctypes
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def pedir_administrador(acao, usuario):
    """Abre este programa de novo, em outra janela, como administrador."""
    import ctypes
    argumentos = subprocess.list2cmdline([os.path.abspath(__file__), acao, usuario])
    return ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, argumentos, config.PASTA_DO_SISTEMA, 1) > 32


def principal(argumentos):
    if os.name != "nt":
        print("Isto é para Windows. No Linux, veja o item 6 do LEIAME.txt.")
        return 1
    if not argumentos or argumentos[0] not in ("ativar", "desativar"):
        print("Uso: python inicio_automatico.py ativar | desativar")
        return 1
    acao = argumentos[0]
    # anota a conta ANTES de pedir administrador, que pode ser outra conta
    usuario = argumentos[1] if len(argumentos) > 1 else usuario_atual()
    if not eh_administrador():
        janela_nova = len(argumentos) > 1  # já pediu uma vez: não pedir em círculo
        if not janela_nova and pedir_administrador(acao, usuario):
            return 0  # o trabalho continua na janela nova
        print("Sem a permissão de administrador não dá para continuar.")
        print("Abra o arquivo de novo e responda Sim.")
        if janela_nova:
            input("\nAperte Enter para fechar. ")
        return 1
    try:
        ativar(usuario) if acao == "ativar" else desativar()
    except Exception:
        traceback.print_exc()
        print("\nAlgo deu errado. Copie o texto acima e peça ajuda.")
    input("\nAperte Enter para fechar. ")
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
