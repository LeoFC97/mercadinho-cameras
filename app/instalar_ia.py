#!/usr/bin/env python3
# instalar_ia.py — instala as bibliotecas da rede neural (numpy + onnxruntime) no Python que roda o sistema.
#
# No Windows o Python é o embutido (python-embed), que vem sem pip: este script liga o "import site" no
# python3xx._pth e traz o pip com o get-pip.py oficial. No Linux usa o pip do python3 (ou instala o python3-pip).
# Roda a pedido do painel (aba IA → Modelo → "Instalar IA no servidor"), pelo supervisor, que depois reinicia
# o painel e o reconhecedor. Log em logs/instalar_ia.log; enquanto roda existe logs/instalar_ia.rodando.
import os, sys, glob, subprocess, urllib.request, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LOGD = os.path.join(HERE, "logs")
PY = sys.executable
PACOTES = ["numpy", "onnxruntime"]
IS_WIN = os.name == "nt"
NOWIN = {"creationflags": 0x08000000} if IS_WIN else {}
RODANDO = os.path.join(LOGD, "instalar_ia.rodando")


def log(msg):
    import time
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    try:
        os.makedirs(LOGD, exist_ok=True)
        with open(os.path.join(LOGD, "instalar_ia.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _run(args, timeout=1200):
    try:
        p = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, **NOWIN)
    except subprocess.TimeoutExpired:
        log("  (tempo esgotado)")
        return 1, ""
    saida = (p.stdout or "") + (p.stderr or "")
    for l in saida.strip().splitlines()[-12:]:
        log("  " + l.rstrip())
    return p.returncode, saida


def preparar_embutido():
    """Python embutido do Windows: o python3xx._pth precisa de 'import site' para enxergar os pacotes do pip."""
    for pth in glob.glob(os.path.join(os.path.dirname(PY), "python*._pth")):
        linhas = open(pth, encoding="utf-8").read().splitlines()
        if any(l.strip() == "import site" for l in linhas):
            continue
        novas = ["import site" if l.strip() == "#import site" else l for l in linhas]
        if not any(l.strip() == "import site" for l in novas):
            novas.append("import site")
        open(pth, "w", encoding="utf-8").write("\n".join(novas) + "\n")
        log(f"ligado o 'import site' em {os.path.basename(pth)}")


def tem_pip():
    return _run([PY, "-m", "pip", "--version"], timeout=120)[0] == 0


def instalar_pip():
    log("trazendo o pip (get-pip.py)")
    gp = os.path.join(tempfile.gettempdir(), "get-pip.py")
    try:
        urllib.request.urlretrieve("https://bootstrap.pypa.io/get-pip.py", gp)
    except Exception as e:
        log(f"não consegui baixar o get-pip.py: {e}")
        return False
    if _run([PY, gp, "--no-warn-script-location"], timeout=900)[0] == 0 and tem_pip():
        return True
    log("get-pip falhou; tentando o ensurepip")
    _run([PY, "-m", "ensurepip", "--upgrade"], timeout=600)
    if tem_pip():
        return True
    if not IS_WIN and hasattr(os, "geteuid") and os.geteuid() == 0:
        log("tentando apt-get install python3-pip")
        _run(["apt-get", "install", "-y", "-qq", "python3-pip"], timeout=900)
    return tem_pip()


def instalar_pacotes():
    base = [PY, "-m", "pip", "install", "--no-warn-script-location", "--upgrade"] + PACOTES
    rc, saida = _run(base)
    if rc != 0 and "externally-managed" in saida:
        log("python do sistema protegido: instalando com --break-system-packages")
        rc, saida = _run(base + ["--break-system-packages"])
    return rc == 0


def conferir():
    rc, saida = _run([PY, "-c", "import numpy, onnxruntime; print('numpy', numpy.__version__, '· onnxruntime', onnxruntime.__version__)"], timeout=120)
    return rc == 0


def main():
    os.makedirs(LOGD, exist_ok=True)
    open(RODANDO, "w").write("1")
    ok = False
    try:
        log("===== instalação da IA (numpy + onnxruntime): início =====")
        log(f"python: {PY}")
        if conferir():
            log("já estava tudo instalado")
            ok = True
        else:
            if IS_WIN:
                preparar_embutido()
            if not tem_pip() and not instalar_pip():
                log("ERRO: não consegui instalar o pip; sem internet no servidor?")
            elif instalar_pacotes() and conferir():
                ok = True
            else:
                log("ERRO: a instalação dos pacotes falhou (veja as linhas acima)")
        log("===== instalação da IA: fim — " + ("tudo certo" if ok else "FALHOU") + " =====")
    finally:
        try:
            os.remove(RODANDO)
        except OSError:
            pass
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
