#!/usr/bin/env python3
# ver_rede.py — "como a rede pensa": gera UMA página HTML (sem servidor, abre em qualquer navegador) que mostra,
# foto a foto, o que cada etapa do detector produz:
#
#   foto ──► backbone (mapas de ativação P3 / P4 / P5, EigenCAM) ──► cabeça: pontua ~10 mil candidatas (mapa de calor)
#        ──► NMS ──► caixas finais acima do limiar (acertou / confundiu / alarme falso contra a marcação)
#   + ao clicar numa caixa: a "saída da rede" (pontuação dos produtos mais prováveis) e o Grad-CAM (que pixels pesaram)
#   + histórico: curva de treino por época e as avaliações cruzadas
#
# A rede do pássaro cabe num desenho de pesos; um YOLO tem milhões, então o que dá para ver é a imagem que sai de cada etapa.
# Roda com o .pt (PyTorch), não com o ONNX. Poucos minutos para ~36 fotos no Mac (MPS).
#
# uso (dentro de rede_neural/):
#   .venv/bin/python ver_rede.py treinos/2026-11-28_1209_real ~/Downloads/produtos_mercadinho_2026-11-04.zip
#       [--saida treinos/2026-11-28_1209_real/ver_rede.html] [--fotos 40] [--fundo 6] [--imgsz 960] [--conf-min 0.05] [--cam 3]
#   o primeiro argumento é a pasta do treino (usa run/weights/best.pt, resultado.json e run/results.csv) ou um .pt direto.
import argparse, base64, csv, json, sys, tempfile, time, zipfile
from pathlib import Path

import numpy as np
import cv2
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recortes

CAMADAS = {"P3": 16, "P4": 19, "P5": 22}      # saídas do pescoço que alimentam a cabeça (strides 8, 16, 32)
CAMADA_CAM = 16                                # Grad-CAM na escala mais fina


# ---------------------------------------------------------------- dados
def abrir_dataset(ds):
    ds = Path(ds).expanduser()
    if ds.is_file():
        dest = Path(tempfile.mkdtemp(prefix="ver_rede_"))
        with zipfile.ZipFile(ds) as z:
            z.extractall(dest)
        ds = dest
    if not (ds / "data.yaml").exists():
        sub = [p for p in ds.rglob("data.yaml")]
        if sub:
            ds = sub[0].parent
    return ds


def ler_nomes(ds):
    nomes = {}
    for ln in (ds / "data.yaml").read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if s[:1].isdigit() and ":" in s:
            k, v = s.split(":", 1)
            nomes[int(k)] = v.strip().strip("'\"")
    return [nomes[i] for i in range(len(nomes))]


def escolher_fotos(ds, n_prod, n_fundo):
    com, fundo = [], []
    for img in sorted((ds / "images" / "val").glob("*.jpg")):
        cx = recortes.ler_caixas(ds / "labels" / "val" / f"{img.stem}.txt")
        (com if cx else fundo).append((img, cx))
    def espalhar(lista, n):              # n fotos espalhadas pela lista (ordenada por data/câmera), não só as primeiras
        if n <= 0 or not lista:
            return []
        if n >= len(lista):
            return list(lista)
        return [lista[round(i * (len(lista) - 1) / (n - 1))] for i in range(n)] if n > 1 else [lista[0]]
    return espalhar(com, n_prod) + espalhar(fundo, n_fundo)


# ---------------------------------------------------------------- imagem
def letterbox(im, imgsz):
    """Como o Ultralytics prevê: maior lado = imgsz, múltiplo de 32, borda cinza. Devolve (tela, r, px, py)."""
    H, W = im.shape[:2]
    r = imgsz / max(H, W)
    nw, nh = round(W * r), round(H * r)
    pw, ph = (32 - nw % 32) % 32, (32 - nh % 32) % 32
    tela = np.full((nh + ph, nw + pw, 3), 114, np.uint8)
    px, py = pw // 2, ph // 2
    tela[py:py + nh, px:px + nw] = cv2.resize(im, (nw, nh), interpolation=cv2.INTER_LINEAR)
    return tela, r, px, py, nw, nh


def b64(buf, mime):
    return f"data:{mime};base64," + base64.b64encode(buf).decode()


def jpeg_foto(im, largura, qualidade=82):
    H, W = im.shape[:2]
    if W > largura:
        im = cv2.resize(im, (largura, round(H * largura / W)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, qualidade])
    return b64(buf.tobytes(), "image/jpeg")


def realcar(m, percentil=99.5, gama=0.6):
    """Deixa o mapa legível: corta no percentil alto (um pico não apaga o resto) e clareia os valores médios."""
    m = np.clip(m.astype(np.float32), 0, None)
    topo = np.percentile(m, percentil) if m.size else 0
    if topo > 0:
        m = np.clip(m / topo, 0, 1) ** gama
    return m


def mapa_para_png(mapa, lb, largura):
    """mapa [0,1] na grade da tela com borda → recorta a borda, deixa na proporção da foto, PNG cinza (colorido no navegador)."""
    tela_h, tela_w, _, px, py, nw, nh = lb
    m = cv2.resize(mapa.astype(np.float32), (tela_w, tela_h), interpolation=cv2.INTER_LINEAR)[py:py + nh, px:px + nw]
    m = cv2.resize(m, (largura, round(largura * nh / nw)), interpolation=cv2.INTER_LINEAR)
    m = np.clip(m, 0, 1)
    ok, buf = cv2.imencode(".png", (m * 255).astype(np.uint8))
    return b64(buf.tobytes(), "image/png")


def eigencam(feat):
    """feat [C, h, w] → mapa [h, w] em [0,1]: projeção na 1ª componente principal dos canais (EigenCAM)."""
    C, h, w = feat.shape
    A = feat.reshape(C, -1).T.astype(np.float32)
    A = A - A.mean(0, keepdims=True)
    try:
        _, _, vt = np.linalg.svd(A, full_matrices=False)
        proj = A @ vt[0]
    except np.linalg.LinAlgError:
        proj = np.abs(A).mean(1)
    if -proj.min() > proj.max():
        proj = -proj
    proj = np.maximum(proj, 0)
    if proj.max() > 0:
        proj = proj / proj.max()
    return proj.reshape(h, w)


def mapa_candidatas(conf, tela_h, tela_w):
    """Pontuação máxima de cada posição da cabeça, nas 3 escalas, trazida para a grade de stride 8."""
    h8, w8 = tela_h // 8, tela_w // 8
    partes, i = [], 0
    for s, k in ((8, 1), (16, 2), (32, 4)):
        h, w = tela_h // s, tela_w // s
        g = conf[i:i + h * w].reshape(h, w); i += h * w
        if k > 1:
            g = np.kron(g, np.ones((k, k), dtype=g.dtype))[:h8, :w8]
            if g.shape != (h8, w8):
                g = cv2.resize(g, (w8, h8), interpolation=cv2.INTER_NEAREST)
        partes.append(g)
    return np.max(np.stack(partes), 0)


def iou_vet(caixa, caixas):
    ix0 = np.maximum(caixa[0], caixas[:, 0]); iy0 = np.maximum(caixa[1], caixas[:, 1])
    ix1 = np.minimum(caixa[2], caixas[:, 2]); iy1 = np.minimum(caixa[3], caixas[:, 3])
    inter = np.clip(ix1 - ix0, 0, None) * np.clip(iy1 - iy0, 0, None)
    a = (caixa[2] - caixa[0]) * (caixa[3] - caixa[1])
    b = (caixas[:, 2] - caixas[:, 0]) * (caixas[:, 3] - caixas[:, 1])
    return inter / (a + b - inter + 1e-9)


def top_k(coluna, k=5):
    idx = np.argsort(-coluna)[:k]
    return [[int(i), round(float(coluna[i]), 4)] for i in idx]


# ---------------------------------------------------------------- a rede
def analisar_foto(net, dev, img, caixas, nomes, a):
    im = cv2.imread(str(img))
    H, W = im.shape[:2]
    tela, r, px, py, nw, nh = letterbox(im, a.imgsz)
    lb = (tela.shape[0], tela.shape[1], r, px, py, nw, nh)
    x = torch.from_numpy(np.ascontiguousarray(tela[:, :, ::-1])).permute(2, 0, 1)[None].float().div(255).to(dev)
    usar_grad = a.cam > 0
    x.requires_grad_(usar_grad)

    feats = {}
    def guardar(i):
        def h(mod, inp, out):
            if usar_grad and i == CAMADA_CAM:
                out.retain_grad()
            feats[i] = out
        return h
    hooks = [net.model[i].register_forward_hook(guardar(i)) for i in set(CAMADAS.values()) | {CAMADA_CAM}]
    t0 = time.time()
    with torch.set_grad_enabled(usar_grad):
        y = net(x)
    raw = (y[0] if isinstance(y, (list, tuple)) else y)[0]          # [4+nc, N]: xywh na tela + prob. por produto
    ms = (time.time() - t0) * 1000
    rawn = raw.detach().float().cpu().numpy()
    xywh, sc = rawn[:4], rawn[4:]
    conf = sc.max(0); melhor = sc.argmax(0)
    # caixas na foto original
    x0 = (xywh[0] - xywh[2] / 2 - px) / r; x1 = (xywh[0] + xywh[2] / 2 - px) / r
    y0 = (xywh[1] - xywh[3] / 2 - py) / r; y1 = (xywh[1] + xywh[3] / 2 - py) / r
    xyxy = np.stack([np.clip(x0, 0, W), np.clip(y0, 0, H), np.clip(x1, 0, W), np.clip(y1, 0, H)], 1)

    # candidatas acima de conf-min e NMS (por produto, IoU 0,7: como o Ultralytics)
    idx_c = np.where(conf >= a.conf_min)[0]
    idx_c = idx_c[np.argsort(-conf[idx_c])][:a.max_cand]
    cands = [(int(melhor[i]), float(conf[i]), *map(float, xyxy[i]), int(i)) for i in idx_c]
    finais = recortes.nms(cands, 0.7)
    final_set = {c[6] for c in finais}
    candidatas = [{"i": c[6], "cls": c[0], "conf": round(c[1], 4), "box": [round(v, 1) for v in c[2:6]],
                   "top": top_k(sc[:, c[6]]), "final": c[6] in final_set} for c in cands]

    # marcação (verdade) e o que a rede viu em cada caixa marcada
    verdade = []
    for c, cx, cy, w, h in caixas:
        g = np.array([(cx - w / 2) * W, (cy - h / 2) * H, (cx + w / 2) * W, (cy + h / 2) * H])
        ious = iou_vet(g, xyxy)
        m = np.where(ious >= 0.5)[0]
        viu = None
        if m.size:
            j = int(m[np.argmax(conf[m])])
            viu = {"conf": round(float(conf[j]), 4), "cls": int(melhor[j]), "iou": round(float(ious[j]), 2), "top": top_k(sc[:, j])}
        verdade.append({"cls": c, "box": [round(float(v), 1) for v in g], "viu": viu})

    # mapas: ativação (EigenCAM) por escala e calor das candidatas
    mapas = {}
    for nome, i in CAMADAS.items():
        mapas[nome] = mapa_para_png(realcar(eigencam(feats[i][0].detach().float().cpu().numpy())), lb, a.largura_mapa)
    mapas["calor"] = mapa_para_png(np.sqrt(mapa_candidatas(conf, tela.shape[0], tela.shape[1])), lb, a.largura_mapa)

    # Grad-CAM das melhores caixas finais
    cams = {}
    if usar_grad:
        act = feats[CAMADA_CAM]
        for c in sorted(finais, key=lambda c: -c[1])[:a.cam]:
            i = c[6]
            if act.grad is not None:
                act.grad.zero_()
            raw[4 + c[0], i].backward(retain_graph=True)
            g = act.grad[0]
            cam = torch.relu((g.mean((1, 2), keepdim=True) * act[0]).sum(0)).detach().float().cpu().numpy()
            cams[str(i)] = mapa_para_png(realcar(cam, 99.9, 0.7), lb, a.largura_mapa)
    for h in hooks:
        h.remove()

    return {
        "nome": img.stem, "w": W, "h": H, "ms": round(ms), "n_posicoes": int(conf.size),
        "foto": jpeg_foto(im, a.largura), "candidatas": candidatas, "verdade": verdade, "mapas": mapas, "cams": cams,
        "n_acima_001": int((conf >= 0.01).sum()),
    }


# ---------------------------------------------------------------- histórico
def historico(treino):
    h = {"curva": [], "treino": None, "avaliacoes": []}
    rc = treino / "run" / "results.csv"
    if rc.exists():
        with open(rc, newline="") as f:
            for row in csv.DictReader(f):
                row = {k.strip(): v for k, v in row.items()}
                h["curva"].append({"epoca": int(float(row["epoch"])), "map50": float(row["metrics/mAP50(B)"]),
                                   "map50_95": float(row["metrics/mAP50-95(B)"]), "cls_loss": float(row["val/cls_loss"]),
                                   "box_loss": float(row["val/box_loss"])})
    rj = treino / "resultado.json"
    if rj.exists():
        d = json.loads(rj.read_text(encoding="utf-8"))
        h["treino"] = {k: d.get(k) for k in ("quando", "modelo", "imgsz", "epocas", "placa", "minutos", "map50", "map50_95", "precisao", "recall")}
    for rs in sorted((treino.parent / "avaliacoes").glob("*/resumo.json")):
        try:
            d = json.loads(rs.read_text(encoding="utf-8"))
            u = d["juntas"]["uso"]
            h["avaliacoes"].append({"nome": d["nome"], "modo": d["modo"], "quando": d.get("quando", ""),
                                    "map50": d["media"]["map50"], "map50_95": d["media"]["map50_95"], "ap50_produto": d["media"]["ap50_produto"],
                                    "acertou": u["acertou"], "confundiu": u["confundiu"], "nao_viu": u["nao_viu"], "caixas": u["caixas"],
                                    "alarmes_fundo": u["alarme_falso_fundo"], "fotos_fundo": u["fotos_fundo"]})
        except (KeyError, ValueError):
            pass
    return h


# ---------------------------------------------------------------- página
PAGINA = r"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><title>Como a rede pensa — produtos do mercadinho</title>
<style>
:root{--bg:#14171f;--p:#1c2029;--p2:#232836;--tx:#d7dbe3;--mut:#8a93a6;--lar:#f0a830;--azul:#3d8bfd;--ok:#3ddc84;--err:#ff5c5c;--bord:#2d3342}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.4 -apple-system,Segoe UI,Helvetica,Arial,sans-serif}
header{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;padding:10px 16px;background:var(--p);border-bottom:1px solid var(--bord);position:sticky;top:0;z-index:5}
header h1{font-size:16px;margin:0 12px 0 0;color:#fff}header label{color:var(--mut);display:flex;gap:6px;align-items:center}
button,select{background:var(--p2);color:var(--tx);border:1px solid var(--bord);border-radius:6px;padding:4px 10px;font:inherit;cursor:pointer}
button:hover{border-color:var(--lar)}input[type=range]{width:140px;accent-color:var(--lar)}
.fluxo{padding:8px 16px;color:var(--mut);font-size:13px;border-bottom:1px solid var(--bord);background:#171a22}.fluxo b{color:var(--tx)}
main{display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:14px;padding:14px 16px}
.painel{background:var(--p);border:1px solid var(--bord);border-radius:10px;padding:12px}
.painel h2{font-size:13px;letter-spacing:.04em;text-transform:uppercase;color:var(--mut);margin:0 0 8px}
.painel h2 small{text-transform:none;letter-spacing:0;color:var(--mut);font-weight:normal;margin-left:6px}
#tela{width:100%;display:block;border-radius:6px;background:#000;cursor:crosshair}
.lado{display:flex;flex-direction:column;gap:14px}
.barra{display:grid;grid-template-columns:1fr 64px;gap:8px;align-items:center;margin:4px 0;font-size:12.5px}
.barra .nome{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.barra .tri{height:10px;background:var(--p2);border-radius:5px;overflow:hidden}
.barra .tri i{display:block;height:100%;background:var(--azul)}.barra.top .tri i{background:var(--lar)}
.barra .val{text-align:right;font-variant-numeric:tabular-nums;color:var(--mut)}
.num{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;text-align:center}.num div{background:var(--p2);border-radius:8px;padding:6px 2px}
.num b{display:block;font-size:20px}.num span{font-size:11px;color:var(--mut)}
.lista{max-height:220px;overflow:auto;font-size:12.5px}.lista div{padding:4px 6px;border-radius:5px;cursor:pointer;display:flex;gap:8px}
.lista div:hover,.lista div.sel{background:var(--p2)}.lista .pt{width:10px;height:10px;border-radius:2px;margin-top:4px;flex:none}
.leg{display:flex;flex-wrap:wrap;gap:10px 16px;color:var(--mut);font-size:12px;margin-top:8px}.leg i{display:inline-block;width:14px;height:0;border-top:3px solid;vertical-align:middle;margin-right:5px}
.ajuda{color:var(--mut);font-size:12.5px;margin:6px 0 0}
.hist{grid-column:1/-1;display:grid;grid-template-columns:1fr 1fr;gap:14px}
table{border-collapse:collapse;width:100%;font-size:12.5px}td,th{padding:4px 6px;border-bottom:1px solid var(--bord);text-align:right}th{color:var(--mut);font-weight:normal}td:first-child,th:first-child{text-align:left}
svg text{fill:var(--mut);font-size:11px}
.tag{display:inline-block;padding:1px 7px;border-radius:10px;font-size:11px;background:var(--p2);color:var(--mut)}
kbd{background:var(--p2);border:1px solid var(--bord);border-radius:4px;padding:0 5px;font-size:11px}
@media(max-width:1000px){main{grid-template-columns:1fr}.hist{grid-template-columns:1fr}}
</style></head><body>
<header>
 <h1>Como a rede pensa</h1>
 <button id="ant">◀</button><span id="qual"></span><button id="prox">▶</button>
 <label>limiar de confiança <input id="lim" type="range" min="0.05" max="0.9" step="0.05" value="0.25"><b id="limv">0,25</b></label>
 <label>camada sobre a foto <select id="over">
   <option value="">nenhuma</option><option value="calor">calor das candidatas (cabeça)</option>
   <option value="P3">ativação P3 (detalhe, stride 8)</option><option value="P4">ativação P4 (stride 16)</option><option value="P5">ativação P5 (contexto, stride 32)</option>
   <option value="cam">Grad-CAM da caixa escolhida</option></select></label>
 <label><input id="vcand" type="checkbox"> candidatas</label>
 <label><input id="vverd" type="checkbox" checked> marcação</label>
</header>
<div class="fluxo" id="fluxo"></div>
<main>
 <div class="painel"><h2>Foto <small id="info"></small></h2><canvas id="tela"></canvas>
  <div class="leg"><span><i style="border-color:var(--ok)"></i>acertou o produto</span><span><i style="border-color:var(--lar)"></i>viu, mas confundiu</span>
  <span><i style="border-color:var(--err)"></i>alarme falso</span><span><i style="border-color:#fff;border-top-style:dashed"></i>marcação (verdade)</span>
  <span><i style="border-color:var(--err);border-top-style:dashed"></i>marcada e não vista</span><span><i style="border-color:#9aa;border-top-width:1px"></i>candidata (antes do NMS)</span></div>
  <p class="ajuda">Clique numa caixa para ver a saída da rede nela. <kbd>←</kbd> <kbd>→</kbd> troca a foto, <kbd>C</kbd> candidatas, <kbd>M</kbd> marcação, <kbd>0</kbd>–<kbd>5</kbd> camada.</p>
 </div>
 <div class="lado">
  <div class="painel"><h2>Nesta foto <small>com o limiar atual</small></h2><div class="num" id="nums"></div></div>
  <div class="painel"><h2>Saída da rede <small id="saida-sub"></small></h2><div id="saida"></div></div>
  <div class="painel"><h2>Caixas finais <small>depois do NMS</small></h2><div class="lista" id="lista"></div></div>
 </div>
 <div class="hist">
  <div class="painel"><h2>Treino por época <small id="treino-sub"></small></h2><div id="curva"></div></div>
  <div class="painel"><h2>Avaliação cruzada <small>5 partes, todas as fotos</small></h2><div id="aval"></div></div>
 </div>
</main>
<script>
const D = __DADOS__;
const $ = s => document.querySelector(s);
const cor = c => `hsl(${(c * 47) % 360} 80% 60%)`;
const fmt = v => v.toFixed(2).replace('.', ',');
let foto = 0, lim = 0.25, over = '', vcand = false, vverd = true, sel = null;   // sel: {tipo:'final'|'verdade', i}
const imgs = {}, cache = {};
function img(src){ if(!imgs[src]){ const im = new Image(); im.src = src; im.onload = desenhar; imgs[src] = im; } return imgs[src]; }

function iou(a, b){ const ix0=Math.max(a[0],b[0]), iy0=Math.max(a[1],b[1]), ix1=Math.min(a[2],b[2]), iy1=Math.min(a[3],b[3]);
  const inter=Math.max(0,ix1-ix0)*Math.max(0,iy1-iy0); const u=(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-inter; return u>0?inter/u:0; }

function avaliar(f){            // mesma regra do avaliar.py: por confiança, IoU >= 0,5, cada marcação casa uma vez
  const finais = f.candidatas.filter(c => c.final && c.conf >= lim).sort((a,b)=>b.conf-a.conf);
  const usado = f.verdade.map(()=>false); const st = new Map();
  for(const c of finais){ let m=0, mi=-1; f.verdade.forEach((g,j)=>{ if(!usado[j]){ const v=iou(c.box,g.box); if(v>m){m=v;mi=j;} } });
    if(m>=0.5){ usado[mi]=true; st.set(c.i, c.cls===f.verdade[mi].cls ? 'ok' : 'conf'); } else st.set(c.i, 'falso'); }
  return {finais, st, usado};
}

function colorir(src){           // PNG cinza → mapa de calor com transparência
  if(cache[src]) return cache[src];
  const im = img(src); if(!im.complete || !im.naturalWidth) return null;
  const c = document.createElement('canvas'); c.width = im.naturalWidth; c.height = im.naturalHeight;
  const g = c.getContext('2d'); g.drawImage(im, 0, 0); const d = g.getImageData(0, 0, c.width, c.height), p = d.data;
  const stops = [[0,[20,10,40]],[.3,[110,20,130]],[.6,[220,60,60]],[.85,[250,160,30]],[1,[255,250,140]]];
  for(let k=0;k<p.length;k+=4){ const v=p[k]/255; let s=0; while(s<stops.length-2 && v>stops[s+1][0]) s++;
    const [a,ca]=stops[s],[b,cb]=stops[s+1], t=(v-a)/(b-a);
    p[k]=ca[0]+(cb[0]-ca[0])*t; p[k+1]=ca[1]+(cb[1]-ca[1])*t; p[k+2]=ca[2]+(cb[2]-ca[2])*t; p[k+3]=Math.min(1, v*1.4)*215; }
  g.putImageData(d, 0, 0); cache[src] = c; return c;
}

function desenhar(){
  const f = D.fotos[foto], cv = $('#tela'), ctx = cv.getContext('2d');
  const W = cv.clientWidth || 900, s = W / f.w; cv.width = W; cv.height = Math.round(f.h * s);
  const im = img(f.foto); if(im.complete && im.naturalWidth) ctx.drawImage(im, 0, 0, cv.width, cv.height); else { ctx.fillStyle='#000'; ctx.fillRect(0,0,cv.width,cv.height); }
  let src = over === 'cam' ? (sel && sel.tipo === 'final' ? f.cams[String(sel.i)] : null) : (over ? f.mapas[over] : null);
  if(src){ const c = colorir(src); if(c) ctx.drawImage(c, 0, 0, cv.width, cv.height); }
  const {finais, st, usado} = avaliar(f);
  const box = (b, cor, w, dash) => { ctx.strokeStyle = cor; ctx.lineWidth = w; ctx.setLineDash(dash || []); ctx.strokeRect(b[0]*s, b[1]*s, (b[2]-b[0])*s, (b[3]-b[1])*s); ctx.setLineDash([]); };
  if(vcand) for(const c of f.candidatas) if(!c.final && c.conf >= Math.min(lim, 0.05)) { ctx.globalAlpha = 0.35 + 0.65*Math.min(1, c.conf/0.5); box(c.box, cor(c.cls), 1); ctx.globalAlpha = 1; }
  if(vverd) f.verdade.forEach((g, j) => box(g.box, usado[j] ? '#fff' : '#ff5c5c', 2, [6, 4]));
  const corSt = {ok:'#3ddc84', conf:'#f0a830', falso:'#ff5c5c'};
  for(const c of finais){ const e = sel && sel.tipo==='final' && sel.i===c.i; box(c.box, corSt[st.get(c.i)], e ? 4 : 2.5);
    const t = `${D.nomes[c.cls].split(' ').slice(0,2).join(' ')} ${fmt(c.conf)}`; ctx.font = '12px sans-serif'; const tw = ctx.measureText(t).width + 8;
    ctx.fillStyle = corSt[st.get(c.i)]; ctx.fillRect(c.box[0]*s, Math.max(0, c.box[1]*s - 16), tw, 16); ctx.fillStyle = '#000'; ctx.fillText(t, c.box[0]*s + 4, Math.max(12, c.box[1]*s - 4)); }
  if(sel && sel.tipo==='verdade') box(f.verdade[sel.i].box, '#fff', 4, [6,4]);

  $('#qual').textContent = `${foto+1} / ${D.fotos.length}`;
  $('#info').textContent = `${f.nome} · ${f.w}×${f.h} · ${f.verdade.length} marcação(ões) · rede em ${f.ms} ms`;
  const n = {ok:0, conf:0, falso:0}; st.forEach(v => n[v]++); const nv = usado.filter(u=>!u).length;
  $('#nums').innerHTML = `<div><b style="color:var(--ok)">${n.ok}</b><span>acertou</span></div><div><b style="color:var(--lar)">${n.conf}</b><span>confundiu</span></div><div><b style="color:var(--err)">${nv}</b><span>não viu</span></div><div><b style="color:var(--err)">${n.falso}</b><span>alarmes falsos</span></div>`;
  $('#fluxo').innerHTML = `<b>foto</b> ${f.w}×${f.h} → <b>backbone</b> mapas P3/P4/P5 → <b>cabeça</b> pontua <b>${f.n_posicoes.toLocaleString('pt-BR')}</b> posições (${f.n_acima_001} passam de 0,01, ${f.candidatas.length} de ${fmt(D.conf_min)}) → <b>NMS</b> → <b>${f.candidatas.filter(c=>c.final).length}</b> caixas, <b>${finais.length}</b> acima de ${fmt(lim)}`;
  $('#lista').innerHTML = finais.map(c => `<div data-i="${c.i}" class="${sel&&sel.tipo==='final'&&sel.i===c.i?'sel':''}"><span class="pt" style="background:${corSt[st.get(c.i)]}"></span><span style="flex:1">${D.nomes[c.cls]}</span><b>${fmt(c.conf)}</b></div>`).join('') || '<div style="color:var(--mut)">nenhuma caixa acima do limiar</div>';
  document.querySelectorAll('#lista div[data-i]').forEach(el => el.onclick = () => { sel = {tipo:'final', i:+el.dataset.i}; if(f.cams[el.dataset.i]) over = 'cam', $('#over').value='cam'; desenhar(); });
  saida(f, st);
}

function barras(top, cls){ const mx = Math.max(top[0][1], 1e-6);
  return top.map(([c,v],k) => `<div class="barra ${k===0?'top':''}"><span class="nome" style="color:${c===cls?'#fff':'var(--tx)'}">${D.nomes[c]}</span><span class="tri"><i style="width:${100*v/mx}%"></i></span><span class="val">${fmt(v)}</span></div>`).join(''); }

function saida(f, st){
  const el = $('#saida'), sub = $('#saida-sub');
  if(!sel){ sub.textContent = ''; el.innerHTML = '<p class="ajuda">Clique numa caixa (ou numa marcação não vista) para ver como a rede pontuou cada produto ali. A barra laranja é a resposta; as azuis, os concorrentes. É o "neurônio de saída", só que com ' + D.nomes.length + ' produtos.</p>'; return; }
  if(sel.tipo === 'final'){ const c = f.candidatas.find(c => c.i === sel.i); const s = st.get(c.i);
    const rot = {ok:'acertou', conf:'viu produto, mas confundiu', falso:'alarme falso (nada marcado ali)'}[s] || 'abaixo do limiar';
    sub.textContent = rot; el.innerHTML = barras(c.top, c.cls) + `<p class="ajuda">${f.cams[String(c.i)] ? 'Grad-CAM disponível: escolha "Grad-CAM da caixa escolhida" para ver que pixels pesaram.' : 'Sem Grad-CAM para esta caixa (só as ' + D.cam + ' mais confiantes de cada foto).'}</p>`; return; }
  const g = f.verdade[sel.i]; sub.textContent = 'marcação: ' + D.nomes[g.cls];
  el.innerHTML = g.viu ? `<p class="ajuda">Na posição marcada, a melhor caixa da cabeça (IoU ${fmt(g.viu.iou)}) pontuou:</p>` + barras(g.viu.top, g.cls) + `<p class="ajuda">${g.viu.conf >= lim ? 'Passou do limiar.' : 'Ficou abaixo do limiar de ' + fmt(lim) + ': por isso conta como "não viu".'}</p>`
    : '<p class="ajuda">Nenhuma posição da cabeça cobriu esta marcação (IoU ≥ 0,5): a rede não propôs caixa alguma aqui.</p>';
}

$('#tela').onclick = e => { const f = D.fotos[foto], r = e.target.getBoundingClientRect(), s = f.w / r.width, x = (e.clientX - r.left)*s, y = (e.clientY - r.top)*s;
  const dentro = b => x>=b[0]&&x<=b[2]&&y>=b[1]&&y<=b[3], area = b => (b[2]-b[0])*(b[3]-b[1]);
  const fs = f.candidatas.filter(c => c.final && c.conf >= lim && dentro(c.box)).sort((a,b)=>area(a.box)-area(b.box));
  if(fs.length){ sel = {tipo:'final', i:fs[0].i}; if(f.cams[String(fs[0].i)]) { over='cam'; $('#over').value='cam'; } }
  else { const vs = f.verdade.map((g,j)=>[g,j]).filter(([g])=>dentro(g.box)).sort((a,b)=>area(a[0].box)-area(b[0].box)); sel = vs.length ? {tipo:'verdade', i:vs[0][1]} : null; }
  desenhar(); };
const ir = d => { foto = (foto + d + D.fotos.length) % D.fotos.length; sel = null; if(over==='cam'){ over=''; $('#over').value=''; } desenhar(); };
$('#ant').onclick = () => ir(-1); $('#prox').onclick = () => ir(1);
$('#lim').oninput = e => { lim = +e.target.value; $('#limv').textContent = fmt(lim); desenhar(); };
$('#over').onchange = e => { over = e.target.value; desenhar(); };
$('#vcand').onchange = e => { vcand = e.target.checked; desenhar(); }; $('#vverd').onchange = e => { vverd = e.target.checked; desenhar(); };
document.onkeydown = e => { if(e.target.tagName==='INPUT'||e.target.tagName==='SELECT') return; const k = e.key;
  if(k==='ArrowLeft') ir(-1); else if(k==='ArrowRight') ir(1); else if(k==='c'||k==='C'){ vcand=!vcand; $('#vcand').checked=vcand; desenhar(); }
  else if(k==='m'||k==='M'){ vverd=!vverd; $('#vverd').checked=vverd; desenhar(); }
  else if('012345'.includes(k)){ over = ['', 'calor', 'P3', 'P4', 'P5', 'cam'][+k]; $('#over').value = over; desenhar(); } };
window.onresize = desenhar;

function curva(){ const c = D.historico.curva, el = $('#curva'); if(!c.length){ el.innerHTML = '<p class="ajuda">sem results.csv</p>'; return; }
  const W = 520, H = 200, L = 36, B = 24, n = c.length, mxl = Math.max(...c.map(p=>p.cls_loss));
  const X = i => L + (W-L-8) * i/(n-1), Y = v => 8 + (H-B-8)*(1-v), Yl = v => 8 + (H-B-8)*(1-v/mxl);
  const linha = (f, cor) => `<polyline fill="none" stroke="${cor}" stroke-width="2" points="${c.map((p,i)=>`${X(i)},${f(p)}`).join(' ')}"/>`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%">${[0,.25,.5,.75,1].map(v=>`<line x1="${L}" x2="${W-8}" y1="${Y(v)}" y2="${Y(v)}" stroke="#2d3342"/><text x="2" y="${Y(v)+4}">${fmt(v)}</text>`).join('')}
   ${linha(p=>Y(p.map50),'#f0a830')}${linha(p=>Y(p.map50_95),'#f0a83088')}${linha(p=>Yl(p.cls_loss),'#3d8bfd')}
   <text x="${L}" y="${H-6}">época 1</text><text x="${W-60}" y="${H-6}">época ${n}</text></svg>
   <div class="leg"><span><i style="border-color:#f0a830"></i>mAP50 (validação do export)</span><span><i style="border-color:#f0a83088"></i>mAP50-95</span><span><i style="border-color:#3d8bfd"></i>perda de classificação (val, escala própria)</span></div>`;
  const t = D.historico.treino; if(t) $('#treino-sub').textContent = `${t.modelo} · ${t.imgsz} px · ${t.epocas} épocas · ${t.placa} · ${t.minutos} min · mAP50 ${fmt(t.map50)} na divisão do export`; }
function aval(){ const a = D.historico.avaliacoes, el = $('#aval'); if(!a.length){ el.innerHTML = '<p class="ajuda">nenhuma rodada do avaliar.py encontrada</p>'; return; }
  el.innerHTML = `<table><tr><th>rodada</th><th>mAP50</th><th>mAP50-95</th><th>AP50 "tem produto"</th><th>acertou</th><th>confundiu</th><th>não viu</th></tr>` +
   a.map(r => `<tr><td>${r.nome} <span class="tag">${r.modo}</span></td><td><b>${fmt(r.map50.media)}</b> ± ${fmt(r.map50.desvio)}</td><td>${fmt(r.map50_95.media)}</td><td>${fmt(r.ap50_produto.media)}</td><td>${r.acertou} (${Math.round(100*r.acertou/r.caixas)}%)</td><td>${r.confundiu} (${Math.round(100*r.confundiu/r.caixas)}%)</td><td>${r.nao_viu} (${Math.round(100*r.nao_viu/r.caixas)}%)</td></tr>`).join('') + '</table>' +
   `<p class="ajuda">Média ± desvio entre as 5 partes; acertou / confundiu / não viu com confiança ≥ 0,25 nas ${a[0].caixas} caixas marcadas. O número da curva ao lado (uma divisão só) é otimista.</p>`; }
curva(); aval(); desenhar();
</script></body></html>
"""


def main():
    ap = argparse.ArgumentParser(description="Painel 'como a rede pensa' (HTML único)")
    ap.add_argument("treino", help="pasta do treino (treinos/<data>) ou um .pt")
    ap.add_argument("dataset", help="dataset_yolo.zip ou pasta descompactada (usa as fotos de validação)")
    ap.add_argument("--saida", help="arquivo .html (padrão: <pasta do treino>/ver_rede.html)")
    ap.add_argument("--fotos", type=int, default=40, help="fotos de validação com produto (padrão 40: todas as do export atual)")
    ap.add_argument("--fundo", type=int, default=6, help="fotos sem produto (padrão 6)")
    ap.add_argument("--imgsz", type=int, default=960)
    ap.add_argument("--conf-min", type=float, default=0.05, help="candidatas guardadas a partir desta confiança")
    ap.add_argument("--max-cand", type=int, default=400, help="máximo de candidatas por foto")
    ap.add_argument("--cam", type=int, default=3, help="Grad-CAM das N caixas mais confiantes por foto (0 desliga)")
    ap.add_argument("--largura", type=int, default=960, help="largura da foto embutida")
    ap.add_argument("--largura-mapa", type=int, default=360, help="largura dos mapas embutidos")
    ap.add_argument("--device", help="mps, cuda ou cpu (padrão: automático)")
    a = ap.parse_args()

    treino = Path(a.treino).expanduser().resolve()
    if treino.is_dir():
        pesos = treino / "run" / "weights" / "best.pt"
    else:
        pesos, treino = treino, treino.parent.parent.parent
    if not pesos.exists():
        sys.exit(f"não achei o modelo: {pesos}")
    saida = Path(a.saida).expanduser().resolve() if a.saida else treino / "ver_rede.html"

    from ultralytics import YOLO
    dev = a.device or ("cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu")
    net = YOLO(str(pesos)).model.eval().to(dev)
    for p in net.parameters():
        p.requires_grad_(False)
    ds = abrir_dataset(a.dataset)
    nomes = ler_nomes(ds)
    fotos = escolher_fotos(ds, a.fotos, a.fundo)
    print(f"modelo {pesos.name} ({dev}), {len(nomes)} produtos; {len(fotos)} fotos de validação")

    t0 = time.time()
    res = []
    for k, (img, cx) in enumerate(fotos, 1):
        r = analisar_foto(net, dev, img, cx, nomes, a)
        n_fin = sum(c["final"] and c["conf"] >= 0.25 for c in r["candidatas"])
        print(f"  {k:2d}/{len(fotos)} {r['nome']}: {len(cx)} marcação(ões), {len(r['candidatas'])} candidatas, {n_fin} caixas ≥ 0,25, {r['ms']} ms, {len(r['cams'])} Grad-CAM")
        res.append(r)

    dados = {"gerado": time.strftime("%Y-%m-%d %H:%M"), "modelo": str(pesos.relative_to(treino.parent.parent) if treino.parent.parent in pesos.parents else pesos),
             "imgsz": a.imgsz, "conf_min": a.conf_min, "cam": a.cam, "nomes": nomes, "fotos": res, "historico": historico(treino)}
    js = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    saida.write_text(PAGINA.replace("__DADOS__", js), encoding="utf-8")
    print(f"pronto em {time.time() - t0:.0f} s: {saida} ({saida.stat().st_size / 1e6:.1f} MB). Abra no navegador.")


if __name__ == "__main__":
    main()
