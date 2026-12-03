#!/usr/bin/env python3
# sessao_web.py — a sessão de fotos no navegador: o Mac na rede da loja, a câmera ao vivo na tela, a lista de produtos ao lado.
#
# Mesma ideia do sessao_fotos.py (que continua valendo para a linha de comando), só que tudo numa página local:
#   - escolhe a câmera (lista de app/cameras_conhecidas.json, ou digita o IP, ou a webcam do Mac para testar);
#   - clica no produto na lista, que mostra quantas caixas cada um já tem no export e na sessão;
#   - desenha a caixa em volta do produto com o mouse; a caixa fica fixa onde foi desenhada (R redesenha; --rastreador vit segue o produto);
#   - ESPAÇO tira uma foto: o quadro inteiro salvo com a caixa já rotulada; as miniaturas mostram o que foi salvo e dá para apagar o
#     que saiu ruim. Quem quiser quadros automáticos a cada meio segundo usa o botão Gravar contínuo.
# Sai no mesmo formato do sessao_fotos.py, em rede_neural/sessoes/ (fora de dados/). Para treinar, a ponte é a mesma:
#   .venv/bin/python sessao_fotos.py --juntar dados/dataset_yolo.zip dados/dataset_com_sessoes
#
# uso (dentro de rede_neural/):
#   .venv/bin/python sessao_web.py                         # abre http://localhost:8787 e você escolhe a câmera na página
#   .venv/bin/python sessao_web.py --camera 192.168.18.229 # já conecta nessa câmera (senha em app/senha_teste.txt; aceita também uma URL rtsp:// completa)
#   .venv/bin/python sessao_web.py --webcam 0              # webcam do Mac, para testar em casa
#   .venv/bin/python sessao_web.py --video trecho.mp4      # um vídeo, para testar sem câmera
# Opções: --porta 8787, --produtos (export zip/pasta), --saida (padrão rede_neural/sessoes), --cada 0.5, --rastreador fixo|vit|mil,
#         --sub 0 (1 = stream leve), --senha-arquivo, --sem-abrir (não abre o navegador sozinho).
#
# Só biblioteca padrão + OpenCV: o servidor é o http.server do Python e o vídeo vai como MJPEG (um <img> na página).
import argparse, csv, json, os, re, socket, subprocess, sys, threading, time, webbrowser, zipfile
from concurrent.futures import ThreadPoolExecutor
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")   # Wi-Fi da loja: TCP evita imagem rasgada
import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sessao_fotos import APP, AQUI, EXTRA_PADRAO, MODELO_VIT, Sessao, adicionar_extra, ler_extras, ler_produtos, novo_rastreador, url_camera  # noqa: E402

LARGURA_TELA = 1280      # o vídeo vai para o navegador no máximo com esta largura (a foto salva é a original)
LARGURA_MINI = 240
COR_OK, COR_PERDEU = (80, 220, 100), (60, 60, 240)
RE_STEM = re.compile(r"^[\w-]+$")


# ---------------------------------------------------------------- contagens
def _somar_rotulos(texto, cont):
    for ln in texto.splitlines():
        t = ln.split()
        if t and t[0].isdigit():
            cont[int(t[0])] = cont.get(int(t[0]), 0) + 1


def contar_export(origem):
    """Caixas por produto no export (zip ou pasta), treino + validação."""
    origem = Path(origem).expanduser(); cont = {}
    if origem.is_file() and origem.suffix == ".zip":
        with zipfile.ZipFile(origem) as z:
            for n in z.namelist():
                if "/labels/" in f"/{n}" and n.endswith(".txt"):
                    _somar_rotulos(z.read(n).decode("utf-8", "ignore"), cont)
    elif origem.is_dir():
        for p in (origem / "labels").rglob("*.txt"):
            _somar_rotulos(p.read_text(encoding="utf-8", errors="ignore"), cont)
    return cont


def contar_sessao(raiz):
    cont = {}
    for p in (Path(raiz) / "labels" / "train").glob("*.txt"):
        _somar_rotulos(p.read_text(encoding="utf-8", errors="ignore"), cont)
    return cont


VIVAS = {"ips": [], "quando": 0.0, "rodando": False}     # câmeras que responderam agora na porta RTSP (varredura rápida)


def rede_local():
    """Faixa /24 do IP que o Mac usa para sair (sem mandar nada: só consulta a rota)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8", 80)); ip = s.getsockname()[0]; s.close()
    except OSError:
        return None
    return ip.rsplit(".", 1)[0]


def varrer_rapido(espera=1.2):
    """Testa a porta 554 em toda a faixa /24 em uns 5 s: as câmeras da loja trocam de IP com frequência (DHCP)."""
    if VIVAS["rodando"]:
        return VIVAS["ips"]
    VIVAS["rodando"] = True
    try:
        base = rede_local()
        if not base:
            return VIVAS["ips"]
        def tenta(i):
            s = socket.socket(); s.settimeout(espera)
            try:
                s.connect((f"{base}.{i}", 554)); return f"{base}.{i}"
            except OSError:
                return None
            finally:
                s.close()
        with ThreadPoolExecutor(64) as ex:
            VIVAS["ips"] = [ip for ip in ex.map(tenta, range(1, 255)) if ip]
        VIVAS["quando"] = time.time()
        return VIVAS["ips"]
    finally:
        VIVAS["rodando"] = False


def listar_cameras():
    """IPs prováveis das câmeras: as que respondem agora na porta RTSP primeiro, depois a última varredura
    (app/cameras_conhecidas.json e app/scan/cameras.json). A varredura rápida é refeita em segundo plano a cada minuto."""
    if time.time() - VIVAS["quando"] > 60 and not VIVAS["rodando"]:
        threading.Thread(target=varrer_rapido, daemon=True).start()
    ips = list(VIVAS["ips"])
    for fn in (APP / "cameras_conhecidas.json", APP / "scan" / "cameras.json"):
        try:
            for ip in json.loads(fn.read_text(encoding="utf-8")).get("provaveis_cameras", []):
                if ip not in ips:
                    ips.append(ip)
        except (OSError, ValueError):
            pass
    return ips


# ---------------------------------------------------------------- fonte de vídeo
class Fonte(threading.Thread):
    """Lê a câmera (ou webcam/vídeo) numa thread, guarda só o último quadro e reconecta sozinha se a imagem parar."""
    def __init__(self, endereco, ao_vivo, nome, descricao):
        super().__init__(daemon=True)
        self.endereco, self.ao_vivo, self.nome, self.descricao = endereco, ao_vivo, nome, descricao
        self.cap = None; self.quadro = None; self.n = 0; self.ultimo_t = 0.0; self.fim = False; self.erro = None
        self.trava = threading.Lock()
        self._abrir()
        self.start()

    def _abrir(self):
        if isinstance(self.endereco, str):
            cap = cv2.VideoCapture(self.endereco, cv2.CAP_FFMPEG,
                                   [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 8000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000])
        else:
            cap = cv2.VideoCapture(self.endereco)
        if not cap.isOpened():
            raise RuntimeError(f"não consegui abrir {self.descricao} (fora da rede da loja? senha? IP?)")
        self.cap = cap
        self.fps = cap.get(cv2.CAP_PROP_FPS) or 15
        self.w, self.h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    def run(self):
        falhas = 0
        while not self.fim:
            ok, q = self.cap.read()
            if not ok:
                if not self.ao_vivo:                                   # arquivo: volta ao começo
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0); continue
                falhas += 1; time.sleep(0.05)
                if falhas >= 40:                                       # uns 2 s sem quadro: reabre
                    self.erro = "sem imagem da câmera; reconectando..."
                    try:
                        self.cap.release(); self._abrir(); falhas = 0; self.erro = None
                    except RuntimeError:
                        self.erro = f"{self.descricao} parou de responder; tentando de novo..."; time.sleep(3)
                continue
            falhas = 0
            with self.trava:
                self.quadro = q; self.n += 1; self.ultimo_t = time.time()
            if not self.ao_vivo:
                time.sleep(1 / self.fps)

    def pegar(self, espera=0.5):
        fim = time.time() + espera
        while time.time() < fim and not self.fim:
            with self.trava:
                if self.quadro is not None:
                    q, self.quadro = self.quadro, None
                    return q
            time.sleep(0.004)
        return None

    @property
    def conectado(self):
        return time.time() - self.ultimo_t < 3

    def fechar(self):
        self.fim = True
        self.join(timeout=8)
        if self.cap is not None:
            self.cap.release()


# ---------------------------------------------------------------- motor da sessão
class Motor(threading.Thread):
    """Um laço só mexe no rastreador e salva: pega o último quadro, segue o produto, grava, e publica o JPEG para a página."""
    def __init__(self, a, prods, sessao, vendas=None):
        super().__init__(daemon=True)
        self.a, self.prods, self.sessao = a, prods, sessao
        self.nomes = {i: n for i, n, _, _ in prods}
        self.vendas = vendas or {}
        self.export = contar_export(a.produtos)
        self.contagem = contar_sessao(sessao.raiz)
        self.trava = threading.Lock()
        self.fonte = None; self.conectando = False; self.erro = None; self.erro_t = 0.0; self.aviso = None; self.procurando = False
        self.produto = a.produto if a.produto in self.nomes else min(self.nomes)
        self.gravando = False; self.cada = a.cada; self.tipo = a.rastreador
        self.caixa = None; self.caixa_nova = None; self.limpar = False; self.salvar_pedido = False
        self.rastreador = None; self.perdeu = False; self.score = 0.0
        self.jpeg = None; self.jpeg_n = 0; self.w = self.h = 0; self.fps = 0.0
        self.ultimos = deque(maxlen=30); self.minis = {}
        self._carregar_ultimos()
        self.vazio = cv2.imencode(".jpg", np.full((360, 640, 3), 24, np.uint8))[1].tobytes()
        self.parar = False
        threading.Thread(target=self._preparar_rastreador, daemon=True).start()

    # --- preparação
    def _preparar_rastreador(self):
        if self.tipo != "vit" or MODELO_VIT.exists():   # "fixo" (padrão) não precisa de modelo nenhum
            return
        try:
            novo_rastreador("vit")
        except Exception as e:                                          # sem internet na loja, por exemplo
            self.tipo = "mil"
            self.aviso = f"sem o modelo do rastreador VitTrack ({e.__class__.__name__}); usando o MIL, mais fraco"

    def _carregar_ultimos(self):
        log = self.sessao.log
        if not log.exists():
            return
        linhas = log.read_text(encoding="utf-8").splitlines()[1:]
        for ln in reversed(linhas):
            c = ln.split(";")
            if len(c) < 8:
                continue
            stem = c[3]
            lab = self.sessao.raiz / "labels" / "train" / f"{stem}.txt"
            if not (self.sessao.raiz / "images" / "train" / f"{stem}.jpg").exists() or not lab.exists():
                continue
            t = lab.read_text().split()
            indice = int(t[0]) if t and t[0].isdigit() else -1
            self.ultimos.append({"stem": stem, "indice": indice, "nome": c[2], "quando": c[0][11:16], "camera": c[1]})
            if len(self.ultimos) >= self.ultimos.maxlen:
                break
        self.ultimos.reverse()

    # --- fonte
    def trocar_fonte(self, tipo, valor):
        def abrir():
            self.conectando, self.erro = True, None
            try:
                if tipo == "camera":
                    ip = str(valor).strip()
                    if ip.startswith("rtsp://"):                    # URL completa digitada (outro modelo de câmera, ou um teste)
                        host = urlparse(ip).hostname or "rtsp"
                        nome = host.split(".")[-1] if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", host) else re.sub(r"\W+", "", host)[:12]
                        nova = Fonte(ip, True, nome or "rtsp", f"a câmera {host}")
                    else:
                        if not re.match(r"^\d{1,3}(\.\d{1,3}){3}$", ip):
                            raise RuntimeError(f"IP inválido: {ip!r}")
                        try:
                            url = url_camera(ip, self.a.senha_arquivo, self.a.sub)
                        except SystemExit as e:
                            raise RuntimeError(str(e))
                        nova = Fonte(url, True, ip.split(".")[-1], f"a câmera {ip}")
                elif tipo == "webcam":
                    nova = Fonte(int(valor or 0), True, "mac", f"a webcam {valor or 0}")
                else:
                    p = Path(str(valor)).expanduser()
                    if not p.is_file():
                        raise RuntimeError(f"vídeo não encontrado: {p}")
                    nova = Fonte(str(p), False, re.sub(r"\W+", "", p.stem)[:12] or "video", f"o vídeo {p.name}")
            except (RuntimeError, ValueError) as e:
                self.erro, self.erro_t = str(e), time.time(); self.conectando = False
                return
            with self.trava:
                antiga, self.fonte = self.fonte, nova
                self.sessao.camera = nova.nome
                self.caixa = None; self.caixa_nova = None; self.rastreador = None; self.perdeu = False; self.gravando = False
                self.limpar = True
            self.conectando = False
            if antiga:
                antiga.fechar()
        threading.Thread(target=abrir, daemon=True).start()

    def procurar_cameras(self):
        if self.procurando:
            return
        def rodar():
            self.procurando = True
            try:
                varrer_rapido()                  # em 5 s a lista já mostra quem responde; a varredura completa segue atrás
                subprocess.run([sys.executable, str(APP / "scan_cameras.py")], cwd=str(APP), timeout=240,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as e:
                self.erro, self.erro_t = f"varredura falhou: {e}", time.time()
            self.procurando = False
        threading.Thread(target=rodar, daemon=True).start()

    # --- comandos da página
    def definir_caixa(self, caixa):
        with self.trava:
            if caixa is None:
                self.limpar = True
            else:
                self.caixa_nova = caixa

    def definir_rastreador(self, tipo):
        """Alterna entre caixa fixa e caixa que segue o produto; a caixa atual é mantida e, se for seguir, o rastreador parte dela."""
        if tipo not in ("fixo", "vit", "mil"):
            return
        with self.trava:
            self.tipo = tipo
            if self.caixa is not None:
                self.caixa_nova = self.caixa          # reinicia (ou dispensa) o rastreador a partir da caixa atual

    def novo_produto(self, nome):
        """Cadastra um produto que o export não tem (vai para produtos_extra.csv) e já o seleciona."""
        with self.trava:
            p = adicionar_extra(self.a.extras, self.prods, nome)
            if p not in self.prods:
                self.prods.append(p); self.nomes[p[0]] = p[1]; self.sessao.escrever_lista(self.prods)
            self.produto = p[0]; self.gravando = False
            return p[0]

    def definir_produto(self, indice):
        if indice in self.nomes:
            with self.trava:
                self.produto = indice; self.gravando = False     # troca de produto sempre pausa: nada salvo com rótulo errado

    def apagar(self, stem):
        if not RE_STEM.match(stem):
            return False
        img = self.sessao.raiz / "images" / "train" / f"{stem}.jpg"
        lab = self.sessao.raiz / "labels" / "train" / f"{stem}.txt"
        if not img.exists():
            return False
        t = lab.read_text().split() if lab.exists() else []
        if t and t[0].isdigit():
            i = int(t[0]); self.contagem[i] = max(0, self.contagem.get(i, 0) - 1)
        img.unlink(); lab.unlink(missing_ok=True)
        log = self.sessao.log
        if log.exists():
            linhas = [ln for ln in log.read_text(encoding="utf-8").splitlines() if ln.split(";")[3:4] != [stem]]
            log.write_text("\n".join(linhas) + "\n", encoding="utf-8")
        with self.trava:
            self.ultimos = deque([u for u in self.ultimos if u["stem"] != stem], maxlen=self.ultimos.maxlen)
            self.minis.pop(stem, None)
            self.sessao.ultimo = None
        return True

    # --- miniaturas
    def _mini(self, quadro, caixa):
        H, W = quadro.shape[:2]
        e = LARGURA_MINI / W
        m = cv2.resize(quadro, (LARGURA_MINI, max(1, int(H * e))), interpolation=cv2.INTER_AREA)
        if caixa:
            x, y, w, h = caixa
            cv2.rectangle(m, (int(x * e), int(y * e)), (int((x + w) * e), int((y + h) * e)), COR_OK, 2)
        return cv2.imencode(".jpg", m, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()

    def mini(self, stem):
        if stem in self.minis:
            return self.minis[stem]
        if not RE_STEM.match(stem):
            return None
        img = self.sessao.raiz / "images" / "train" / f"{stem}.jpg"
        q = cv2.imread(str(img)) if img.exists() else None
        if q is None:
            return None
        caixa = None
        lab = self.sessao.raiz / "labels" / "train" / f"{stem}.txt"
        if lab.exists():
            t = lab.read_text().split()
            if len(t) >= 5:
                H, W = q.shape[:2]
                cx, cy, bw, bh = (float(v) for v in t[1:5])
                caixa = (int((cx - bw / 2) * W), int((cy - bh / 2) * H), int(bw * W), int(bh * H))
        m = self._mini(q, caixa)
        self._guardar_mini(stem, m)
        return m

    def _guardar_mini(self, stem, m):
        if len(self.minis) > 300:
            for k in list(self.minis)[:100]:
                self.minis.pop(k, None)
        self.minis[stem] = m

    # --- gravação
    def _salvar(self, quadro, caixa):
        prod = self.produto
        stem = self.sessao.salvar(quadro, prod, caixa, self.nomes[prod])
        if not stem:
            return False
        self.contagem[prod] = self.contagem.get(prod, 0) + 1
        self._guardar_mini(stem, self._mini(quadro, caixa))
        with self.trava:
            self.ultimos.append({"stem": stem, "indice": prod, "nome": self.nomes[prod], "quando": time.strftime("%H:%M"),
                                 "camera": self.sessao.camera})
        return True

    # --- laço principal
    def run(self):
        ultimo_salvo, t_fps, n_fps = 0.0, time.time(), 0
        while not self.parar:
            fonte = self.fonte
            if fonte is None:
                self._publicar(self.vazio); time.sleep(0.5); continue
            q = fonte.pegar(0.5)
            if q is None:
                continue
            with self.trava:
                nova, self.caixa_nova = self.caixa_nova, None
                limpar, self.limpar = self.limpar, False
                pedido, self.salvar_pedido = self.salvar_pedido, False
            if limpar:
                self.rastreador, self.caixa, self.perdeu, self.score = None, None, False, 0.0
            if nova and self.tipo == "fixo":          # padrão: a caixa fica exatamente onde foi desenhada
                self.rastreador, self.caixa, self.perdeu, self.score = None, tuple(int(v) for v in nova), False, 1.0
            elif nova:
                try:
                    r = novo_rastreador(self.tipo)
                except Exception as e:
                    self.tipo = "mil"; self.aviso = f"rastreador VitTrack indisponível ({e.__class__.__name__}); usando o MIL"
                    r = novo_rastreador("mil")
                r.init(q, tuple(int(v) for v in nova))
                self.rastreador, self.caixa, self.perdeu, self.score = r, tuple(int(v) for v in nova), False, 1.0
            elif self.rastreador is not None:
                ok, b = self.rastreador.update(q)
                score = self.rastreador.getTrackingScore() if self.tipo == "vit" else (1.0 if ok else 0.0)
                self.score = float(score)
                if ok and score >= self.a.score_min and b[2] > 4 and b[3] > 4:
                    self.caixa, self.perdeu = tuple(int(v) for v in b), False
                else:
                    self.perdeu = True
            caixa = self.caixa
            agora = time.time()
            if caixa and not self.perdeu:
                if self.gravando and agora - ultimo_salvo >= self.cada and not self.sessao.parecido_com_ultimo(q, caixa):
                    if self._salvar(q, caixa):
                        ultimo_salvo = agora
                elif pedido:
                    self._salvar(q, caixa)
            elif pedido and caixa:
                self._salvar(q, caixa)
            # quadro para a página (menor, com a caixa desenhada; a foto salva é a original, sem desenho)
            H, W = q.shape[:2]
            self.w, self.h = W, H
            e = min(1.0, LARGURA_TELA / W)
            tela = cv2.resize(q, (int(W * e), int(H * e)), interpolation=cv2.INTER_AREA) if e < 1 else q.copy()
            if caixa:
                x, y, w, h = caixa
                cv2.rectangle(tela, (int(x * e), int(y * e)), (int((x + w) * e), int((y + h) * e)),
                              COR_PERDEU if self.perdeu else COR_OK, 3)
            self._publicar(cv2.imencode(".jpg", tela, [cv2.IMWRITE_JPEG_QUALITY, 72])[1].tobytes())
            n_fps += 1
            if agora - t_fps >= 1:
                self.fps, n_fps, t_fps = n_fps / (agora - t_fps), 0, agora

    def _publicar(self, jpeg):
        self.jpeg = jpeg; self.jpeg_n += 1

    def estado(self):
        f = self.fonte
        with self.trava:
            ultimos = list(self.ultimos)[::-1]
        return {
            "fonte": f.descricao if f else None, "camera": f.nome if f else None,
            "conectado": bool(f and f.conectado), "conectando": self.conectando,
            "erro": (self.erro if time.time() - self.erro_t < 20 else None) or (f.erro if f else None),   # erro de conexão some em 20 s
            "aviso": self.aviso, "procurando": self.procurando,
            "w": self.w, "h": self.h, "fps": round(self.fps, 1),
            "produto": self.produto, "nome": self.nomes.get(self.produto, ""), "gravando": self.gravando, "cada": self.cada,
            "caixa": self.caixa, "perdeu": self.perdeu, "score": round(self.score, 2), "rastreador": self.tipo,
            "n_sessao": sum(self.contagem.values()), "contagem": self.contagem,
            "ultimos": ultimos, "saida": str(self.sessao.raiz),
        }


# ---------------------------------------------------------------- servidor
PAGINA = r"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><title>Sessão de fotos — IA dos produtos</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{--bg:#14171f;--p:#1c2029;--p2:#232836;--tx:#d7dbe3;--mut:#8a93a6;--lar:#f0a830;--azul:#3d8bfd;--ok:#3ddc84;--err:#ff5c5c;--bord:#2d3342}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.4 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
header{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;padding:8px 14px;background:var(--p);border-bottom:1px solid var(--bord)}
header h1{font-size:15px;margin:0 8px 0 0;color:#fff;white-space:nowrap}
button,select,input[type=text]{background:var(--p2);color:var(--tx);border:1px solid var(--bord);border-radius:6px;padding:5px 10px;font:inherit}
button{cursor:pointer}button:hover{border-color:var(--lar)}button:disabled{opacity:.45;cursor:default}
button.prim{background:var(--azul);border-color:var(--azul);color:#fff;font-weight:600}
button.grav{background:var(--err);border-color:var(--err);color:#fff;font-weight:600}
input[type=text]{width:150px}
.pill{padding:3px 10px;border-radius:999px;background:var(--p2);color:var(--mut);font-size:12.5px;border:1px solid var(--bord)}
.pill.ok{color:var(--ok);border-color:#2a5c3f}.pill.err{color:var(--err);border-color:#6a2d2d}.pill.esp{color:var(--lar)}
main{flex:1;display:grid;grid-template-columns:1fr 340px;grid-template-rows:1fr auto;gap:10px;padding:10px 14px;min-height:0}
.video{grid-row:1;position:relative;background:#000;border-radius:10px;overflow:hidden;display:flex;align-items:center;justify-content:center;border:3px solid transparent;min-height:0}
.video.perdeu{border-color:var(--err)}.video.gravando{border-color:var(--ok)}.video.flash{border-color:#fff;background:#fff}
.video .quadro{position:relative;max-width:100%;max-height:100%}
.video img{display:block;max-width:100%;max-height:calc(100vh - 230px);user-select:none;-webkit-user-drag:none}
.video canvas{position:absolute;inset:0;cursor:crosshair}
.video .aviso{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;text-align:center;color:var(--mut);font-size:16px;padding:20px;background:rgba(20,23,31,.85)}
.video .dica{position:absolute;left:12px;top:10px;background:rgba(0,0,0,.6);color:#fff;padding:4px 10px;border-radius:6px;font-size:13px;pointer-events:none}
.barra{grid-row:2;grid-column:1;background:var(--p);border:1px solid var(--bord);border-radius:10px;padding:10px 14px;display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center}
.barra .prod{font-size:16px;font-weight:600;color:#fff;min-width:200px;flex:1}
.barra .prod small{display:block;color:var(--mut);font-weight:400;font-size:12.5px}
.estado{padding:5px 12px;border-radius:6px;font-weight:600;font-size:13px}
.estado.sem{background:#3a3417;color:var(--lar)}.estado.pausa{background:var(--p2);color:var(--mut)}
.estado.grav{background:#1f4a32;color:var(--ok);animation:pisca 1.2s infinite}.estado.perdeu{background:#5a2323;color:#fff}
@keyframes pisca{50%{opacity:.55}}
.score{width:90px;height:6px;background:var(--p2);border-radius:3px;overflow:hidden}.score i{display:block;height:100%;background:var(--ok)}
aside{grid-row:1/3;grid-column:2;background:var(--p);border:1px solid var(--bord);border-radius:10px;display:flex;flex-direction:column;min-height:0}
aside .topo{padding:10px 12px 6px;border-bottom:1px solid var(--bord)}aside h2{font-size:12px;letter-spacing:.05em;text-transform:uppercase;color:var(--mut);margin:0 0 8px}
aside .topo input{width:100%;margin-bottom:6px}aside .topo .novo{display:flex;gap:4px;margin-bottom:6px}aside .topo .novo input{flex:1;margin:0;font-size:12px}aside .topo .novo button{padding:3px 8px;font-size:12px;white-space:nowrap}.cont .v{color:var(--mut);font-size:10px}aside .topo .ord{display:flex;gap:6px;font-size:12px;color:var(--mut);align-items:center}
.lista{flex:1;overflow:auto;padding:4px}
.item{display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:7px;cursor:pointer;border:1px solid transparent}
.item:hover{background:var(--p2)}.item.sel{background:#1e3a5f;border-color:var(--azul)}
.item .idx{color:var(--mut);font-size:11.5px;width:22px;text-align:right}.item .nome{flex:1;font-size:13px;line-height:1.25}
.item .cont{font-size:11.5px;color:var(--mut);text-align:right;white-space:nowrap}.item .cont b{color:var(--tx)}.item .cont .s{color:var(--ok)}
.item.pouco .nome{color:#ffd48a}
footer{background:var(--p);border-top:1px solid var(--bord);padding:8px 14px;min-height:112px}
footer .cab{display:flex;gap:14px;align-items:center;color:var(--mut);font-size:12.5px;margin-bottom:6px}footer .cab b{color:var(--tx)}
.minis{display:flex;gap:8px;overflow-x:auto;padding-bottom:4px}
.mini{position:relative;flex:0 0 auto;width:120px}.mini img{width:120px;display:block;border-radius:6px;border:1px solid var(--bord)}
.mini .leg{font-size:10.5px;color:var(--mut);line-height:1.2;margin-top:2px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.mini .x{position:absolute;top:2px;right:2px;background:rgba(0,0,0,.7);color:#fff;border:0;border-radius:4px;padding:0 6px;font-size:12px;line-height:18px;cursor:pointer}
.mini .x:hover{background:var(--err)}
kbd{background:var(--p2);border:1px solid var(--bord);border-radius:4px;padding:0 5px;font-size:11.5px;color:var(--tx)}
</style></head><body>
<header>
  <h1>📸 Sessão de fotos</h1>
  <select id="cams"></select>
  <input type="text" id="ip" placeholder="ou digite o IP (ou rtsp://…)">
  <button class="prim" id="conectar">Conectar</button>
  <button id="webcam" title="webcam do Mac, para testar">Webcam</button>
  <button id="procurar" title="varre a rede atrás das câmeras (uns 2 min)">Procurar câmeras</button>
  <span class="pill" id="st">sem câmera</span>
  <span class="pill esp" id="avi" style="display:none"></span>
</header>
<main>
  <div class="video" id="video">
    <div class="quadro"><img id="img" src="/video" alt=""><canvas id="tela"></canvas></div>
    <div class="dica" id="dica">Desenhe a caixa em volta do produto com o mouse</div>
    <div class="aviso" id="semfonte">Escolha a câmera acima e clique em <b>&nbsp;Conectar</b></div>
  </div>
  <div class="barra">
    <div class="prod"><span id="pnome">—</span><small id="pcont"></small></div>
    <span class="estado sem" id="estado">desenhe a caixa</span>
    <span title="confiança do rastreador" class="score" id="scorebox"><i id="score" style="width:0"></i></span>
    <button class="grav" id="salvar" disabled>📷 Foto <kbd>espaço</kbd></button>
    <button id="limpar">Redesenhar <kbd>R</kbd></button>
    <button id="modo" title="fixa: a caixa fica onde foi desenhada · segue: um rastreador acompanha o produto">Caixa: fixa</button>
    <span style="flex:1"></span>
    <button id="gravar" disabled title="salva quadros sozinho, sem apertar nada" style="opacity:.75">● Gravar contínuo</button>
    <label style="color:var(--mut)">a cada <select id="cada"><option value="0.25">¼ s</option><option value="0.5" selected>½ s</option><option value="1">1 s</option><option value="2">2 s</option></select></label>
  </div>
  <aside>
    <div class="topo"><h2>Produtos</h2><input type="text" id="busca" placeholder="buscar produto…">
      <div class="novo"><input type="text" id="novo" placeholder="cadastrar produto novo: nome como no market4u…"><button id="addnovo" title="cadastra e já seleciona">+ cadastrar</button></div>
      <div class="ord">ordem: <button id="ord" style="padding:2px 8px">menos fotos primeiro</button><span id="nprod"></span></div></div>
    <div class="lista" id="lista"></div>
  </aside>
</main>
<footer>
  <div class="cab"><span>Salvos nesta pasta: <b id="nsess">0</b></span><span id="saida"></span><span style="margin-left:auto">clique no ✕ para apagar um quadro que saiu ruim</span></div>
  <div class="minis" id="minis"></div>
</footer>
<script>
const $ = s => document.querySelector(s);
let est = null, produtos = [], ordem = 'menos', chaveUlt = '', chaveCont = '', ini = null, atual = null;
const api = (url, corpo) => fetch(url, corpo ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(corpo)} : {}).then(r => r.json());
const norm = s => (s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();

async function carregarCameras() {
  const r = await api('/api/cameras'); const sel = $('#cams'); const atual = sel.value;
  sel.innerHTML = r.cameras.map(ip => `<option value="${ip}">Câmera .${ip.split('.').pop()}  (${ip})</option>`).join('') || '<option value="">nenhuma câmera conhecida</option>';
  if (atual) sel.value = atual;
}
$('#conectar').onclick = () => { const ip = $('#ip').value.trim() || $('#cams').value; if (ip) api('/api/fonte', {tipo: 'camera', valor: ip}); };
$('#ip').onkeydown = e => { if (e.key === 'Enter') $('#conectar').click(); };
$('#webcam').onclick = () => api('/api/fonte', {tipo: 'webcam', valor: 0});
$('#procurar').onclick = () => api('/api/procurar', {});
$('#gravar').onclick = () => est && api('/api/gravar', {gravando: !est.gravando});
$('#salvar').onclick = async () => { await api('/api/salvar', {}); const v = $('#video'); v.classList.add('flash'); setTimeout(() => v.classList.remove('flash'), 250); };
$('#limpar').onclick = () => api('/api/caixa', {});
$('#cada').onchange = e => api('/api/cada', {cada: parseFloat(e.target.value)});
$('#busca').oninput = desenharProdutos;
$('#modo').onclick = () => est && api('/api/rastreador', {tipo: est.rastreador === 'fixo' ? 'vit' : 'fixo'});
$('#addnovo').onclick = async () => {
  const nome = $('#novo').value.trim(); if (!nome) return;
  const r = await api('/api/produto_novo', {nome});
  if (r && r.ok) { $('#novo').value = ''; $('#busca').value = ''; await carregarProdutos(); }
  else alert(r && r.erro || 'não deu para cadastrar');
};
$('#novo').onkeydown = e => { if (e.key === 'Enter') $('#addnovo').click(); };
$('#ord').onclick = () => { ordem = ordem === 'menos' ? 'nome' : 'menos'; $('#ord').textContent = ordem === 'menos' ? 'menos fotos primeiro' : 'por nome'; desenharProdutos(); };
document.addEventListener('keydown', e => {
  if (e.target.matches('input,select,textarea')) return;
  if (e.code === 'Space' || e.key === 's' || e.key === 'S') { e.preventDefault(); $('#salvar').click(); }
  else if (e.key === 'r' || e.key === 'R') $('#limpar').click();
});

async function carregarProdutos() { produtos = await api('/api/produtos'); desenharProdutos(); }
function desenharProdutos() {
  if (!est) return;
  const q = norm($('#busca').value); const cont = est.contagem || {};
  let lista = produtos.filter(p => !q || norm(p.nome).includes(q));
  lista.sort((a, b) => ordem === 'menos' ? a.export - b.export || (b.vendas || 0) - (a.vendas || 0) || a.nome.localeCompare(b.nome) : a.nome.localeCompare(b.nome));   // só pelo export (e vendas): a lista não pula enquanto você grava
  $('#lista').innerHTML = lista.map(p => {
    const s = cont[p.indice] || 0, tot = p.export + s;
    return `<div class="item ${p.indice === est.produto ? 'sel' : ''} ${tot < 10 ? 'pouco' : ''}" data-i="${p.indice}">
      <span class="idx">${p.indice}</span><span class="nome">${p.nome}</span>
      <span class="cont"><b>${p.export}</b> export${s ? `<br><span class="s">+${s}</span> sessão` : ''}${p.vendas ? `<br><span class="v">${p.vendas} vendidos</span>` : ''}</span></div>`;
  }).join('');
  $('#nprod').textContent = `${lista.length} de ${produtos.length}`;
  document.querySelectorAll('.item').forEach(el => el.onclick = () => api('/api/produto', {indice: parseInt(el.dataset.i)}));
}

function desenharUltimos() {
  const u = est.ultimos || []; const chave = u.map(x => x.stem).join(',');
  if (chave === chaveUlt) return; chaveUlt = chave;
  $('#minis').innerHTML = u.map(x => `<div class="mini"><img src="/sessao/mini/${x.stem}.jpg" title="${x.nome}"><button class="x" data-s="${x.stem}" title="apagar este quadro">✕</button>
    <div class="leg" title="${x.nome}">${x.quando} cam ${x.camera} · ${x.nome}</div></div>`).join('') || '<span style="color:var(--mut)">nada salvo ainda</span>';
  document.querySelectorAll('.mini .x').forEach(b => b.onclick = () => api('/api/apagar', {stem: b.dataset.s}));
}

function pintar() {
  const cv = $('#tela'), ctx = cv.getContext('2d'); ctx.clearRect(0, 0, cv.width, cv.height);
  if (ini && atual) { ctx.strokeStyle = '#ffc800'; ctx.lineWidth = 2; ctx.setLineDash([6, 4]); ctx.strokeRect(ini.x, ini.y, atual.x - ini.x, atual.y - ini.y); }
}
const pos = e => { const r = $('#tela').getBoundingClientRect(); return {x: Math.max(0, Math.min(r.width, e.clientX - r.left)), y: Math.max(0, Math.min(r.height, e.clientY - r.top))}; };
const tela = $('#tela');
tela.onmousedown = e => { if (!est || !est.conectado) return; ini = pos(e); atual = ini; e.preventDefault(); };
tela.onmousemove = e => { if (ini) { atual = pos(e); pintar(); } };
tela.onmouseup = e => {
  if (!ini) return; const a = ini, b = pos(e); ini = atual = null; pintar();
  if (Math.abs(b.x - a.x) < 6 || Math.abs(b.y - a.y) < 6) return;
  const fx = est.w / tela.width, fy = est.h / tela.height;
  api('/api/caixa', {x: Math.round(Math.min(a.x, b.x) * fx), y: Math.round(Math.min(a.y, b.y) * fy), w: Math.round(Math.abs(b.x - a.x) * fx), h: Math.round(Math.abs(b.y - a.y) * fy)});
};
tela.onmouseleave = () => { if (ini) { ini = atual = null; pintar(); } };
new ResizeObserver(() => { const r = $('#img').getBoundingClientRect(); tela.width = r.width; tela.height = r.height; pintar(); }).observe($('#img'));

async function atualizar() {
  try { est = await api('/api/estado'); } catch (e) { $('#st').textContent = 'servidor parou'; $('#st').className = 'pill err'; setTimeout(atualizar, 1500); return; }
  const st = $('#st');
  if (est.conectando) { st.textContent = 'conectando…'; st.className = 'pill esp'; }
  else if (est.erro) { st.textContent = est.erro; st.className = 'pill err'; }
  else if (est.conectado) { st.textContent = `${est.fonte} · ${est.w}×${est.h} · ${est.fps} fps`; st.className = 'pill ok'; }
  else if (est.fonte) { st.textContent = `${est.fonte}: sem imagem`; st.className = 'pill err'; }
  else { st.textContent = 'sem câmera'; st.className = 'pill'; }
  $('#avi').style.display = est.aviso ? '' : 'none'; $('#avi').textContent = est.aviso || '';
  $('#procurar').disabled = est.procurando; $('#procurar').textContent = est.procurando ? 'procurando…' : 'Procurar câmeras';
  $('#semfonte').style.display = est.conectado ? 'none' : '';
  $('#dica').style.display = est.conectado && !est.caixa ? '' : 'none';
  $('#video').className = 'video' + (est.caixa && est.perdeu ? ' perdeu' : est.gravando && est.caixa ? ' gravando' : '');
  $('#pnome').textContent = `${est.produto}: ${est.nome}`;
  const s = (est.contagem || {})[est.produto] || 0, p = produtos.find(p => p.indice === est.produto);
  $('#pcont').textContent = `${p ? p.export : '?'} caixas no export · ${s} salvas na sessão`;
  const e = $('#estado');
  if (!est.caixa) { e.textContent = 'desenhe a caixa'; e.className = 'estado sem'; }
  else if (est.perdeu) { e.textContent = 'PERDI O PRODUTO: mostre de novo ou redesenhe'; e.className = 'estado perdeu'; }
  else if (est.gravando) { e.textContent = `GRAVANDO SOZINHO a cada ${est.cada} s`; e.className = 'estado grav'; }
  else { e.textContent = 'pronto: espaço tira a foto'; e.className = 'estado pausa'; }
  $('#score').style.width = `${Math.round((est.score || 0) * 100)}%`; $('#scorebox').style.display = est.rastreador === 'fixo' ? 'none' : '';
  $('#modo').textContent = est.rastreador === 'fixo' ? 'Caixa: fixa' : 'Caixa: segue o produto';
  $('#gravar').disabled = !est.caixa; $('#salvar').disabled = !est.caixa;
  $('#gravar').textContent = est.gravando ? '❚❚ Parar o contínuo' : '● Gravar contínuo';
  $('#gravar').style.opacity = est.gravando ? '1' : '.75';
  $('#nsess').textContent = est.n_sessao; $('#saida').textContent = est.saida;
  const chave = JSON.stringify(est.contagem) + est.produto;
  if (chave !== chaveCont) { chaveCont = chave; desenharProdutos(); }
  desenharUltimos();
  setTimeout(atualizar, 300);
}
carregarCameras(); carregarProdutos().then(atualizar);
setInterval(carregarCameras, 15000);
</script></body></html>
"""


class Servidor(BaseHTTPRequestHandler):
    motor = None

    def log_message(self, *_):
        pass

    def _json(self, obj, codigo=200):
        corpo = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(corpo)))
        self.end_headers(); self.wfile.write(corpo)

    def _bytes(self, dados, tipo):
        self.send_response(200)
        self.send_header("Content-Type", tipo); self.send_header("Content-Length", str(len(dados))); self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(dados)

    def _corpo(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        m = self.motor; rota = urlparse(self.path).path
        if rota == "/":
            self._bytes(PAGINA.encode("utf-8"), "text/html; charset=utf-8")
        elif rota == "/video":
            self._video()
        elif rota == "/api/estado":
            self._json(m.estado())
        elif rota == "/api/produtos":
            with m.trava:
                self._json([{"indice": i, "nome": n, "export": m.export.get(i, 0), "vendas": m.vendas.get(i, 0)} for i, n, _, _ in sorted(m.prods)])
        elif rota == "/api/cameras":
            self._json({"cameras": listar_cameras()})
        elif rota.startswith("/sessao/mini/") or rota.startswith("/sessao/img/"):
            stem = unquote(rota.rsplit("/", 1)[1]).removesuffix(".jpg")
            if rota.startswith("/sessao/mini/"):
                dados = m.mini(stem)
            else:
                p = m.sessao.raiz / "images" / "train" / f"{stem}.jpg"
                dados = p.read_bytes() if RE_STEM.match(stem) and p.exists() else None
            if dados is None:
                self.send_error(404)
            else:
                self._bytes(dados, "image/jpeg")
        else:
            self.send_error(404)

    def do_POST(self):
        m = self.motor; rota = urlparse(self.path).path
        try:
            d = self._corpo()
        except ValueError:
            self._json({"erro": "JSON inválido"}, 400); return
        if rota == "/api/fonte":
            m.trocar_fonte(d.get("tipo", "camera"), d.get("valor", ""))
        elif rota == "/api/produto":
            m.definir_produto(int(d.get("indice", -1)))
        elif rota == "/api/caixa":
            if all(k in d for k in ("x", "y", "w", "h")):
                m.definir_caixa(tuple(int(d[k]) for k in ("x", "y", "w", "h")))
            else:
                m.definir_caixa(None)
        elif rota == "/api/gravar":
            with m.trava:
                m.gravando = bool(d.get("gravando")) and m.caixa is not None
        elif rota == "/api/salvar":
            with m.trava:
                m.salvar_pedido = True
        elif rota == "/api/rastreador":
            m.definir_rastreador(d.get("tipo", "fixo"))
        elif rota == "/api/produto_novo":
            try:
                self._json({"ok": True, "indice": m.novo_produto(d.get("nome", ""))}); return
            except ValueError as e:
                self._json({"ok": False, "erro": str(e)}); return
        elif rota == "/api/cada":
            m.cada = max(0.1, float(d.get("cada", 0.5)))
        elif rota == "/api/apagar":
            self._json({"ok": m.apagar(str(d.get("stem", "")))}); return
        elif rota == "/api/procurar":
            m.procurar_cameras()
        else:
            self.send_error(404); return
        self._json({"ok": True})

    def _video(self):
        m = self.motor
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=quadro"); self.send_header("Cache-Control", "no-store")
        self.end_headers()
        visto = -1
        try:
            while not m.parar:
                jpeg, n = m.jpeg, m.jpeg_n
                if n == visto or jpeg is None:
                    time.sleep(0.015); continue
                visto = n
                self.wfile.write(b"--quadro\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


# ---------------------------------------------------------------- principal
def main():
    ap = argparse.ArgumentParser(description="Sessão de fotos para a IA dos produtos, no navegador")
    f = ap.add_mutually_exclusive_group()
    f.add_argument("--camera", help="IP da câmera para já conectar (ex.: 192.168.18.229)")
    f.add_argument("--webcam", type=int, help="índice da webcam (0 = a do Mac)")
    f.add_argument("--video", help="arquivo de vídeo (teste sem câmera; fica em laço)")
    ap.add_argument("--porta", type=int, default=8787)
    ap.add_argument("--senha-arquivo", help="arquivo com a senha das câmeras (padrão: app/senha_teste.txt)")
    ap.add_argument("--sub", type=int, default=0, help="0 = stream principal 1080p, 1 = leve")
    ap.add_argument("--produtos", default=str(AQUI / "dados" / "dataset_yolo.zip"), help="export (zip/pasta) ou produtos.csv")
    ap.add_argument("--saida", default=str(AQUI / "sessoes"), help="pasta da captura (padrão rede_neural/sessoes, fora de dados/)")
    ap.add_argument("--extras", default=str(EXTRA_PADRAO), help="produtos cadastrados no Mac, fora do export (produtos_extra.csv)")
    ap.add_argument("--produto", type=int, help="índice do produto para começar")
    ap.add_argument("--cada", type=float, default=0.5, help="segundos entre quadros salvos")
    ap.add_argument("--rastreador", choices=("fixo", "vit", "mil"), default="fixo",
                    help="fixo (padrão): a caixa fica onde foi desenhada; vit/mil: um rastreador segue o produto")
    ap.add_argument("--score-min", type=float, default=0.3, help="confiança mínima do rastreador vit")
    ap.add_argument("--sem-abrir", action="store_true", help="não abre o navegador sozinho")
    a = ap.parse_args()

    threading.Thread(target=varrer_rapido, daemon=True).start()
    extras, vendas = ler_extras(a.extras)
    prods = ler_produtos(a.produtos) + extras
    sessao = Sessao(a.saida, prods, "x")
    motor = Motor(a, prods, sessao, vendas)
    motor.start()
    if a.camera:
        motor.trocar_fonte("camera", a.camera)
    elif a.webcam is not None:
        motor.trocar_fonte("webcam", a.webcam)
    elif a.video:
        motor.trocar_fonte("video", a.video)

    Servidor.motor = motor
    ThreadingHTTPServer.daemon_threads = True
    srv = ThreadingHTTPServer(("127.0.0.1", a.porta), Servidor)
    url = f"http://localhost:{a.porta}/"
    print(f"Sessão de fotos: {url}   (produtos de {a.produtos}; salvando em {sessao.raiz}; Ctrl+C encerra)", flush=True)
    if not a.sem_abrir:
        threading.Timer(0.7, webbrowser.open, (url,)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    motor.parar = True
    if motor.fonte:
        motor.fonte.fechar()
    print(f"\nsessão encerrada: {sum(motor.contagem.values())} quadros na pasta {sessao.raiz}. "
          f"Para treinar: sessao_fotos.py --juntar {a.produtos} dados/dataset_com_sessoes")


if __name__ == "__main__":
    main()
