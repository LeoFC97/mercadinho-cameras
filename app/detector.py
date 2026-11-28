#!/usr/bin/env python3
# detector.py — a rede neural dos produtos rodando no servidor, sem PyTorch: só numpy + onnxruntime
# (leves, instaláveis no Python embutido com instalar_ia.py) e o ffmpeg para ler fotos e vídeos.
#
#   dados/ia/modelo/modelo.onnx   a rede, exportada por rede_neural/treinar.py (YOLO/Ultralytics → ONNX)
#   dados/ia/modelo/modelo.json   o que ela sabe: produtos (índice → id no catálogo), tamanho de entrada, mAP…
#
# Quem usa: ia.py (sugerir as caixas na rotulagem) e reconhecer.py (produtos nas gravações).
# Teste direto:
#   python detector.py dados/ia/modelo foto.jpg [outra.jpg | trecho.mp4 ...] [--conf 0.4] [--fps 1]
import os, sys, json, time, shutil, subprocess

IS_WIN = os.name == "nt"
HERE = os.path.dirname(os.path.abspath(__file__))
CINZA = 114                       # cor da borda do letterbox (a mesma do treino)


def ffmpeg():
    f = os.environ.get("FFMPEG")
    if f and (os.path.isfile(f) or shutil.which(f)):
        return f
    local = os.path.join(HERE, "bin", "ffmpeg.exe" if IS_WIN else "ffmpeg")
    if os.path.isfile(local):
        return local
    return "/opt/homebrew/bin/ffmpeg" if os.path.isfile("/opt/homebrew/bin/ffmpeg") else "ffmpeg"


def ffprobe():
    f = os.environ.get("FFPROBE")
    if f and (os.path.isfile(f) or shutil.which(f)):
        return f
    local = os.path.join(HERE, "bin", "ffprobe.exe" if IS_WIN else "ffprobe")
    if os.path.isfile(local):
        return local
    return "/opt/homebrew/bin/ffprobe" if os.path.isfile("/opt/homebrew/bin/ffprobe") else "ffprobe"


def _kw():
    return {"creationflags": 0x08000000} if IS_WIN else {}


def disponivel():
    """(True, 'numpy 2.3 · onnxruntime 1.22') ou (False, 'o que falta')."""
    faltam, vers = [], []
    for mod in ("numpy", "onnxruntime"):
        try:
            m = __import__(mod)
            vers.append(f"{mod} {getattr(m, '__version__', '?')}")
        except Exception:
            faltam.append(mod)
    if faltam:
        return False, "falta instalar: " + ", ".join(faltam)
    return True, " · ".join(vers)


# ---------- ler fotos e vídeos pelo ffmpeg (sem OpenCV/Pillow) ----------
def tamanho(path):
    """(largura, altura) do primeiro fluxo de vídeo (serve para .jpg e .mp4)."""
    p = subprocess.run([ffprobe(), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", path], stdin=subprocess.DEVNULL, capture_output=True, timeout=30, **_kw())
    try:
        w, h = p.stdout.decode().strip().split("\n")[0].split(",")[:2]
        return int(w), int(h)
    except Exception:
        raise ValueError(f"não consegui ler o tamanho de {os.path.basename(path)}")


def _escala(w, h, largura_max):
    if not largura_max or w <= largura_max:
        return w, h
    nw = int(largura_max) // 2 * 2
    return nw, max(2, int(round(h * nw / w / 2)) * 2)


def ler_imagem(path, largura_max=None):
    """Foto → array (altura, largura, 3) RGB uint8."""
    import numpy as np
    w, h = tamanho(path)
    nw, nh = _escala(w, h, largura_max)
    p = subprocess.run([ffmpeg(), "-nostdin", "-v", "error", "-i", path, "-frames:v", "1", "-vf", f"scale={nw}:{nh}",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=60, **_kw())
    if len(p.stdout) < nw * nh * 3:
        raise ValueError(f"não consegui decodificar {os.path.basename(path)}: {p.stderr.decode('utf-8', 'replace').strip()[-200:]}")
    return np.frombuffer(p.stdout[:nw * nh * 3], dtype=np.uint8).reshape(nh, nw, 3)


def quadros_video(path, fps=1.0, largura_max=1920, inicio=None, duracao=None, timeout=120):
    """Gera (segundos desde o início do arquivo, quadro RGB) a `fps` quadros por segundo."""
    import numpy as np
    w, h = tamanho(path)
    nw, nh = _escala(w, h, largura_max)
    args = [ffmpeg(), "-nostdin", "-v", "error", "-threads", "1"]
    if inicio:
        args += ["-ss", f"{inicio:.3f}"]
    args += ["-i", path]
    if duracao:
        args += ["-t", f"{duracao:.3f}"]
    args += ["-an", "-vf", f"fps={fps},scale={nw}:{nh}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    n = nw * nh * 3
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **_kw())
    k, t0 = 0, time.time()
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            yield (inicio or 0) + k / fps, np.frombuffer(buf, dtype=np.uint8).reshape(nh, nw, 3)
            k += 1
            if time.time() - t0 > timeout:
                break
    finally:
        try:
            p.kill()
        except Exception:
            pass
        p.wait()


def salvar_jpeg(rgb, path, qualidade=3):
    """Array RGB → arquivo .jpg (pelo ffmpeg)."""
    h, w = rgb.shape[:2]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    p = subprocess.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                        "-i", "pipe:0", "-frames:v", "1", "-q:v", str(qualidade), path],
                       input=rgb.tobytes(), capture_output=True, timeout=60, **_kw())
    return p.returncode == 0 and os.path.isfile(path)


# ---------- a rede ----------
def redimensionar(rgb, nw, nh):
    """Bilinear (centros de pixel alinhados, como o cv2.resize usado no treino), em numpy puro."""
    import numpy as np
    h, w = rgb.shape[:2]
    if (w, h) == (nw, nh):
        return rgb
    xs = np.clip((np.arange(nw) + 0.5) * (w / nw) - 0.5, 0, w - 1)
    ys = np.clip((np.arange(nh) + 0.5) * (h / nh) - 0.5, 0, h - 1)
    x0 = np.floor(xs).astype(np.int32); x1 = np.minimum(x0 + 1, w - 1); fx = (xs - x0).astype(np.float32)
    y0 = np.floor(ys).astype(np.int32); y1 = np.minimum(y0 + 1, h - 1); fy = (ys - y0).astype(np.float32)
    img = rgb.astype(np.float32)
    topo = img[y0][:, x0] * (1 - fx)[None, :, None] + img[y0][:, x1] * fx[None, :, None]
    base = img[y1][:, x0] * (1 - fx)[None, :, None] + img[y1][:, x1] * fx[None, :, None]
    out = topo * (1 - fy)[:, None, None] + base * fy[:, None, None]
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def _nms(xyxy, sc, iou_th):
    import numpy as np
    ordem = sc.argsort()[::-1]
    area = (xyxy[:, 2] - xyxy[:, 0]) * (xyxy[:, 3] - xyxy[:, 1])
    fica = []
    while ordem.size:
        i = ordem[0]
        fica.append(i)
        if ordem.size == 1:
            break
        r = ordem[1:]
        ix0 = np.maximum(xyxy[i, 0], xyxy[r, 0]); iy0 = np.maximum(xyxy[i, 1], xyxy[r, 1])
        ix1 = np.minimum(xyxy[i, 2], xyxy[r, 2]); iy1 = np.minimum(xyxy[i, 3], xyxy[r, 3])
        inter = np.clip(ix1 - ix0, 0, None) * np.clip(iy1 - iy0, 0, None)
        iou = inter / (area[i] + area[r] - inter + 1e-9)
        ordem = r[iou <= iou_th]
    return fica


class Detector:
    """Carrega dados/ia/modelo (modelo.onnx + modelo.json) e reconhece produtos em arrays RGB."""

    def __init__(self, pasta, threads=2):
        import onnxruntime as ort
        self.pasta = pasta
        self.onnx = os.path.join(pasta, "modelo.onnx")
        self.meta_path = os.path.join(pasta, "modelo.json")
        self.info = json.load(open(self.meta_path, encoding="utf-8"))
        self.classes = {int(c["indice"]): c for c in self.info.get("classes", [])}
        self.mtime = (os.path.getmtime(self.onnx), os.path.getmtime(self.meta_path))
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, int(threads))
        so.inter_op_num_threads = 1
        so.log_severity_level = 3
        self.sess = ort.InferenceSession(self.onnx, so, providers=["CPUExecutionProvider"])
        ent = self.sess.get_inputs()[0]
        self.entrada = ent.name
        forma = [d if isinstance(d, int) else None for d in ent.shape]        # (1, 3, H, W)
        imgsz = int(self.info.get("imgsz") or 640)
        self.H = forma[2] or imgsz
        self.W = forma[3] or imgsz
        self.nc = len(self.classes)

    def mudou(self):
        """O modelo na pasta foi trocado desde que carregamos?"""
        try:
            return (os.path.getmtime(self.onnx), os.path.getmtime(self.meta_path)) != self.mtime
        except OSError:
            return True

    def _preparar(self, rgb):
        import numpy as np
        h, w = rgb.shape[:2]
        r = min(self.H / h, self.W / w)
        nw, nh = max(1, int(round(w * r))), max(1, int(round(h * r)))
        dw, dh = (self.W - nw) / 2, (self.H - nh) / 2
        esq, topo = int(round(dw - 0.1)), int(round(dh - 0.1))
        tela = np.full((self.H, self.W, 3), CINZA, dtype=np.uint8)
        tela[topo:topo + nh, esq:esq + nw] = redimensionar(rgb, nw, nh)
        x = tela.astype(np.float32).transpose(2, 0, 1)[None] / 255.0
        return np.ascontiguousarray(x), r, esq, topo

    def detectar(self, rgb, conf=0.25, iou=0.5, max_det=100):
        """Caixas no array RGB (altura, largura, 3): [{indice, nome, id, barras, conf, x, y, w, h}] com x,y,w,h de 0 a 1."""
        import numpy as np
        h, w = rgb.shape[:2]
        x, r, esq, topo = self._preparar(rgb)
        out = self.sess.run(None, {self.entrada: x})[0]
        if out.ndim != 3:
            raise ValueError(f"saída inesperada da rede: {out.shape}")
        if out.shape[2] == 6 and out.shape[1] != 4 + self.nc:
            # exportado com NMS embutido: x1 y1 x2 y2 conf classe
            pred = out[0]
            xyxy, sc, cl = pred[:, :4], pred[:, 4], pred[:, 5].astype(int)
            m = sc >= conf
            xyxy, sc, cl = xyxy[m], sc[m], cl[m]
        else:
            pred = out[0].T if out.shape[1] == 4 + self.nc else out[0]     # (N, 4+nc)
            scores = pred[:, 4:4 + self.nc]
            cl = scores.argmax(1)
            sc = scores[np.arange(len(cl)), cl]
            m = sc >= conf
            pred, sc, cl = pred[m], sc[m], cl[m]
            cx, cy, bw, bh = pred[:, 0], pred[:, 1], pred[:, 2], pred[:, 3]
            xyxy = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], 1)
            if len(xyxy):
                desl = cl.astype(np.float32)[:, None] * max(self.W, self.H)      # NMS por classe
                fica = _nms(xyxy + desl, sc, iou)[:max_det]
                xyxy, sc, cl = xyxy[fica], sc[fica], cl[fica]
        res = []
        for (x0, y0, x1, y1), s, c in zip(xyxy, sc, cl):
            # float() do Python: numpy.float32 não vira JSON
            x0 = float(min(max((x0 - esq) / r, 0), w)); x1 = float(min(max((x1 - esq) / r, 0), w))
            y0 = float(min(max((y0 - topo) / r, 0), h)); y1 = float(min(max((y1 - topo) / r, 0), h))
            if x1 - x0 < 1 or y1 - y0 < 1:
                continue
            info = self.classes.get(int(c), {})
            res.append({"indice": int(c), "nome": info.get("nome", str(c)), "id": info.get("id"), "barras": info.get("barras", ""),
                        "conf": round(float(s), 3),
                        "x": round(x0 / w, 5), "y": round(y0 / h, 5), "w": round((x1 - x0) / w, 5), "h": round((y1 - y0) / h, 5)})
        res.sort(key=lambda d: -d["conf"])
        return res

    def detectar_arquivo(self, path, conf=0.25, largura_max=None):
        return self.detectar(ler_imagem(path, largura_max), conf=conf)


def recorte(rgb, x, y, w, h, folga=0.0):
    """Pedaço do quadro (coordenadas de 0 a 1, com folga proporcional). Devolve (array, x0, y0, x1, y1) em 0..1."""
    H, W = rgb.shape[:2]
    x0, y0 = max(0.0, x - folga), max(0.0, y - folga)
    x1, y1 = min(1.0, x + w + folga), min(1.0, y + h + folga)
    px0, py0 = int(x0 * W), int(y0 * H)
    px1, py1 = max(px0 + 2, int(round(x1 * W))), max(py0 + 2, int(round(y1 * H)))
    return rgb[py0:py1, px0:px1], px0 / W, py0 / H, px1 / W, py1 / H


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opts = {a.split("=")[0]: a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--") and "=" in a}
    if len(args) < 2:
        sys.exit(__doc__ or "uso: python detector.py <pasta do modelo> arquivo.jpg|.mp4 ... [--conf=0.4] [--fps=1]")
    ok, msg = disponivel()
    if not ok:
        sys.exit(msg + " (rode instalar_ia.py)")
    d = Detector(args[0])
    conf = float(opts.get("--conf", 0.4))
    print(f"modelo: {d.info.get('treinado_em')} · {len(d.classes)} produto(s) · entrada {d.W}x{d.H} · {msg}")
    for f in args[1:]:
        if f.lower().endswith((".mp4", ".mkv", ".ts", ".mov")):
            for t, q in quadros_video(f, fps=float(opts.get("--fps", 1))):
                t0 = time.time()
                r = d.detectar(q, conf=conf)
                print(f"{os.path.basename(f)} @ {t:6.1f}s ({(time.time() - t0) * 1000:.0f} ms): " +
                      (", ".join(f"{x['nome']} {x['conf']:.0%}" for x in r) or "nada"))
        else:
            t0 = time.time()
            r = d.detectar_arquivo(f, conf=conf)
            print(f"{os.path.basename(f)} ({(time.time() - t0) * 1000:.0f} ms): " + (", ".join(f"{x['nome']} {x['conf']:.0%} em ({x['x']:.2f},{x['y']:.2f},{x['w']:.2f},{x['h']:.2f})" for x in r) or "nada"))
