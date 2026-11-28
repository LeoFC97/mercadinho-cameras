#!/usr/bin/env python3
# recortes.py — janelas ("recortes") para a rede ver o produto em tamanho natural.
#
# Problema: uma foto HD (1920x1080) vira 960x540 dentro da rede, e um produto de 125 px passa a ter 60.
# Solução: cortar a foto em janelas de 960x960 com sobreposição. No treino cada janela é uma "foto";
# na previsão a rede olha janela por janela e as caixas são juntadas de volta nas coordenadas da foto inteira.
# Fotos menores que a janela (640x480) continuam inteiras, como antes.
#
# Com 50% de sobreposição todo produto de até meia janela aparece inteiro em alguma janela; por isso as janelas
# onde ele aparece só pela metade são descartadas no treino (seriam um produto sem rótulo).
#
# Usado por avaliar.py (--modo recortes). No servidor a ideia equivalente já existe no reconhecer.py (recorte por zona).
# Depende de numpy e cv2 (vêm com o ultralytics).
import random
from pathlib import Path


def janelas(W, H, lado=960, sobreposicao=0.5):
    """Janelas (x0, y0, x1, y1) em pixels que cobrem a foto. Lado da foto menor que a janela: fica inteiro."""
    def eixo(n):
        if n <= lado:
            return [(0, n)]
        passo = max(1, int(lado * (1 - sobreposicao)))
        inicios = list(range(0, n - lado, passo)) + [n - lado]
        return [(x, x + lado) for x in inicios]
    return [(x0, y0, x1, y1) for (y0, y1) in eixo(H) for (x0, x1) in eixo(W)]


def ler_caixas(lab):
    """Rótulos YOLO de um .txt: [(classe, cx, cy, w, h)] normalizados (lista vazia se não existir)."""
    out = []
    p = Path(lab) if lab else None
    if p and p.is_file():
        for l in p.read_text().splitlines():
            t = l.split()
            if len(t) >= 5:
                out.append((int(t[0]), float(t[1]), float(t[2]), float(t[3]), float(t[4])))
    return out


def caixas_na_janela(caixas, jan, W, H, min_visivel=0.6, parcial=0.1):
    """Caixas (normalizadas na foto) que caem na janela, já normalizadas na janela.
    Devolve (caixas, ambigua): ambigua = alguma caixa aparece só em parte (entre `parcial` e `min_visivel` da área)."""
    x0, y0, x1, y1 = jan
    jw, jh = x1 - x0, y1 - y0
    dentro, ambigua = [], False
    for c, cx, cy, w, h in caixas:
        bx0, by0, bx1, by1 = (cx - w / 2) * W, (cy - h / 2) * H, (cx + w / 2) * W, (cy + h / 2) * H
        ix0, iy0, ix1, iy1 = max(bx0, x0), max(by0, y0), min(bx1, x1), min(by1, y1)
        area = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
        vis = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0) / area if area > 0 else 0.0
        if vis >= min_visivel:
            dentro.append((c, ((ix0 + ix1) / 2 - x0) / jw, ((iy0 + iy1) / 2 - y0) / jh, (ix1 - ix0) / jw, (iy1 - iy0) / jh))
        elif vis > parcial:
            ambigua = True
    return dentro, ambigua


def _gravar(im, caixas, dest_img, dest_lab, nome, qualidade=92):
    import cv2
    cv2.imwrite(str(Path(dest_img) / f"{nome}.jpg"), im, [cv2.IMWRITE_JPEG_QUALITY, qualidade])
    (Path(dest_lab) / f"{nome}.txt").write_text("".join(f"{c} {x:.6f} {y:.6f} {w:.6f} {h:.6f}\n" for c, x, y, w, h in caixas))


def gerar(img, caixas, dest_img, dest_lab, lado=960, sobreposicao=0.5, max_fundo=2, rnd=None):
    """Grava as janelas de uma foto como fotos de treino (jpg + txt). Devolve (janelas_com_produto, janelas_de_fundo).
    Foto menor que a janela: gravada inteira. Janelas de fundo (sem produto): no máximo `max_fundo`, sorteadas."""
    import cv2
    im = cv2.imread(str(img))
    if im is None:
        return 0, 0
    H, W = im.shape[:2]
    stem = Path(img).stem
    jans = janelas(W, H, lado, sobreposicao)
    if len(jans) == 1:
        _gravar(im, caixas, dest_img, dest_lab, stem)
        return (1, 0) if caixas else (0, 1)
    com, fundo = [], []
    for j in jans:
        dentro, ambigua = caixas_na_janela(caixas, j, W, H)
        if dentro:
            com.append((j, dentro))
        elif not ambigua:
            fundo.append(j)
    rnd = rnd or random
    fundo = rnd.sample(fundo, min(max_fundo, len(fundo)))
    for (x0, y0, x1, y1), dentro in com:
        _gravar(im[y0:y1, x0:x1], dentro, dest_img, dest_lab, f"{stem}__{x0}_{y0}")
    for (x0, y0, x1, y1) in fundo:
        _gravar(im[y0:y1, x0:x1], [], dest_img, dest_lab, f"{stem}__{x0}_{y0}")
    return len(com), len(fundo)


def nms(caixas, iou_lim=0.6):
    """caixas: [(classe, conf, x0, y0, x1, y1)] → sem duplicatas da mesma classe (fica a de maior confiança)."""
    import numpy as np
    if not caixas:
        return []
    b = np.array([c[2:6] for c in caixas], dtype=float)
    b += (np.array([c[0] for c in caixas], dtype=float) * 1e5)[:, None]      # separa as classes
    s = np.array([c[1] for c in caixas], dtype=float)
    ordem = s.argsort()[::-1]
    manter = []
    while ordem.size:
        i = ordem[0]
        manter.append(int(i))
        if ordem.size == 1:
            break
        r = ordem[1:]
        ix0 = np.maximum(b[i, 0], b[r, 0]); iy0 = np.maximum(b[i, 1], b[r, 1])
        ix1 = np.minimum(b[i, 2], b[r, 2]); iy1 = np.minimum(b[i, 3], b[r, 3])
        inter = np.clip(ix1 - ix0, 0, None) * np.clip(iy1 - iy0, 0, None)
        area_i = (b[i, 2] - b[i, 0]) * (b[i, 3] - b[i, 1])
        area_r = (b[r, 2] - b[r, 0]) * (b[r, 3] - b[r, 1])
        iou = inter / (area_i + area_r - inter + 1e-9)
        ordem = r[iou <= iou_lim]
    return [caixas[i] for i in manter]


def prever(modelo, im_bgr, lado=960, sobreposicao=0.5, imgsz=960, conf=0.001, iou=0.7, device=None, max_det=300):
    """Prevê numa foto (array BGR, como o cv2 lê) janela por janela, com um modelo Ultralytics.
    Devolve [(classe, conf, x0, y0, x1, y1)] em pixels da foto inteira."""
    import numpy as np
    H, W = im_bgr.shape[:2]
    jans = janelas(W, H, lado, sobreposicao)
    pedacos = [np.ascontiguousarray(im_bgr[y0:y1, x0:x1]) for (x0, y0, x1, y1) in jans]
    rs = modelo.predict(pedacos, imgsz=imgsz, conf=conf, iou=iou, device=device, verbose=False, max_det=max_det)
    tudo = []
    for (x0, y0, _, _), r in zip(jans, rs):
        for c, s, (bx0, by0, bx1, by1) in zip(r.boxes.cls.tolist(), r.boxes.conf.tolist(), r.boxes.xyxy.tolist()):
            tudo.append((int(c), float(s), bx0 + x0, by0 + y0, bx1 + x0, by1 + y0))
    return nms(tudo, iou) if len(jans) > 1 else tudo


if __name__ == "__main__":
    import sys
    for W, H in ((640, 480), (1920, 1080), (1280, 720)):
        print(f"{W}x{H}: {len(janelas(W, H))} janela(s) {janelas(W, H)}")
    if len(sys.argv) > 1:
        c = ler_caixas(sys.argv[2] if len(sys.argv) > 2 else None)
        print(gerar(sys.argv[1], c, ".", ".", max_fundo=1))
