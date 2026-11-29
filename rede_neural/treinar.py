#!/usr/bin/env python3
# Treino do detector de produtos a partir do pacote exportado na aba IA do painel (dataset_yolo.zip).
# Usa sempre os mesmos parâmetros e a mesma divisão treino/validação, para dar para comparar os treinos
# conforme entram mais fotos. Cada treino grava resultado.json e acrescenta uma linha em historico.csv.
#
# Roda no Mac com Apple Silicon (MPS), numa placa NVIDIA (CUDA) ou, bem mais devagar, no processador.
# No final exporta a rede para ONNX e monta modelo_produtos.zip (modelo.onnx + modelo.json): é esse
# arquivo que o painel recebe na aba IA → Modelo, para a rede rodar no servidor sem PyTorch (app/detector.py).
#
# uso:
#   pip install ultralytics onnx onnxslim onnxruntime   (numa placa NVIDIA instale antes o PyTorch com CUDA: https://pytorch.org)
#   python treinar.py <dataset.zip ou pasta> <pasta_saida> [--epocas 100] [--fundo 150] [--modelo yolo11s.pt]
#                     [--imgsz 960] [--perfil completo|teste] [--enviar http://100.117.219.7:8099] [--sem-onnx]
#
#   --perfil teste   modelo pequeno, 640 px, 10 épocas: só para ver se tudo funciona (não mede qualidade)
#   --enviar URL     ao terminar, manda o modelo_produtos.zip para o painel da loja (pelo Tailscale)
#
# compatível com a forma antiga:  python treinar.py dataset saida [epocas] [max_fundo] [modelo] [imgsz]
import sys, os, re, csv, json, random, shutil, time, zipfile, argparse
from pathlib import Path

ap = argparse.ArgumentParser(add_help=True)
ap.add_argument("dataset"); ap.add_argument("saida")
ap.add_argument("pos", nargs="*", help="[epocas] [max_fundo] [modelo] [imgsz] (forma antiga)")
ap.add_argument("--epocas", type=int); ap.add_argument("--fundo", type=int)
ap.add_argument("--modelo"); ap.add_argument("--imgsz", type=int)
ap.add_argument("--perfil", choices=("completo", "teste"), default="completo")
ap.add_argument("--enviar", help="URL do painel (ex.: http://100.117.219.7:8099)")
ap.add_argument("--sem-onnx", action="store_true")
ap.add_argument("--batch", type=int, help="tamanho do lote (padrão: 16 no Mac, automático na CUDA, 8 no processador)")
a = ap.parse_args()

padrao = {"completo": (100, 150, "yolo11s.pt", 960), "teste": (10, 40, "yolo11n.pt", 640)}[a.perfil]
pos = a.pos + [None] * 4
epocas = a.epocas or (int(pos[0]) if pos[0] else padrao[0])
max_fundo = a.fundo or (int(pos[1]) if pos[1] else padrao[1])
modelo = a.modelo or pos[2] or padrao[2]
imgsz = a.imgsz or (int(pos[3]) if pos[3] else padrao[3])

out = Path(a.saida).resolve()          # absoluto: senão o Ultralytics junta com o runs_dir global dele
out.mkdir(parents=True, exist_ok=True)
ds = Path(a.dataset).resolve()
if ds.is_file() and ds.suffix.lower() == ".zip":
    # pacote do painel: descompacta ao lado da saída (uma vez por treino, para o resultado ficar reproduzível)
    dest = out / "dataset_origem"
    if dest.exists():
        shutil.rmtree(dest)
    with zipfile.ZipFile(ds) as z:
        z.extractall(dest)
    ds = dest
if not (ds / "data.yaml").is_file():
    sys.exit(f"não achei data.yaml em {ds} — passe o dataset_yolo.zip exportado no painel ou a pasta descompactada")

# dataset reduzido: todas as fotos com produto + uma amostra das fotos de fundo (sem produto)
red = out / "dataset"
if red.exists():
    shutil.rmtree(red)
random.seed(0)
stats = {}
for parte in ("train", "val"):
    (red / "images" / parte).mkdir(parents=True)
    (red / "labels" / parte).mkdir(parents=True)
    com, fundo = [], []
    for lab in sorted((ds / "labels" / parte).glob("*.txt")):
        (com if lab.read_text().strip() else fundo).append(lab.stem)
    lim = max_fundo if parte == "train" else max_fundo // 3
    fundo = random.sample(fundo, min(lim, len(fundo)))
    for stem in com + fundo:
        shutil.copy(ds / "images" / parte / f"{stem}.jpg", red / "images" / parte / f"{stem}.jpg")
        shutil.copy(ds / "labels" / parte / f"{stem}.txt", red / "labels" / parte / f"{stem}.txt")
    stats[parte] = {"com_produto": len(com), "fundo": len(fundo)}
yaml = (ds / "data.yaml").read_text(encoding="utf-8").splitlines()
yaml = [l for l in yaml if not l.startswith(("train:", "val:", "path:"))]
(red / "data.yaml").write_text("\n".join([f"path: {red.resolve().as_posix()}", "train: images/train", "val: images/val"] + yaml) + "\n", encoding="utf-8")
print("dataset:", stats, flush=True)

# produtos.csv (gerado pelo painel) liga o índice da rede ao id do produto no catálogo da aba IA
produtos = {}
if (ds / "produtos.csv").is_file():
    with open(ds / "produtos.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter=";"):
            try:
                produtos[int(row["indice"])] = {"id": int(row["id"]), "nome": row["nome"], "barras": row.get("codigo_de_barras", ""),
                                                "categoria": row.get("categoria", "")}
            except (KeyError, ValueError):
                pass

import torch
from ultralytics import YOLO
if torch.cuda.is_available():
    dev, placa = 0, torch.cuda.get_device_name(0)
elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
    dev, placa = "mps", "Apple Silicon (MPS)"
else:
    dev, placa = "cpu", "NÃO ENCONTRADA (vai usar o processador, bem mais lento)"
print(f"placa de vídeo: {placa}", flush=True)
batch = a.batch or (-1 if dev == 0 else 16 if dev == "mps" else 8)      # -1 = automático (só na CUDA)
t0 = time.time()
m = YOLO(modelo)
m.train(data=str(red / "data.yaml"), epochs=epocas, imgsz=imgsz, batch=batch, workers=4, device=dev,
        project=str(out), name="run", exist_ok=True, patience=0, plots=True, verbose=False,
        cache="ram", close_mosaic=5, seed=0)
dur = time.time() - t0
best = out / "run" / "weights" / "best.pt"
mv = YOLO(str(best)).val(data=str(red / "data.yaml"), imgsz=imgsz, batch=8, device=dev, split="val",
                          project=str(out), name="val", exist_ok=True, plots=True, verbose=False)
nomes = mv.names
por_classe = []
for i, c in enumerate(mv.box.ap_class_index):
    por_classe.append({"classe": nomes[int(c)], "ap50": round(float(mv.box.ap50[i]), 3), "ap50_95": round(float(mv.box.ap[i]), 3)})
res = {"quando": time.strftime("%Y-%m-%d %H:%M"), "modelo": modelo, "imgsz": imgsz, "epocas": epocas, "perfil": a.perfil,
       "placa": placa, "produtos": len(nomes), "minutos": round(dur / 60, 1), "dataset": stats,
       "map50": round(float(mv.box.map50), 3), "map50_95": round(float(mv.box.map), 3),
       "precisao": round(float(mv.box.mp), 3), "recall": round(float(mv.box.mr), 3), "por_classe": por_classe}
(out / "resultado.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
hist = out.parent / "historico.csv"
novo = not hist.exists()
with open(hist, "a", encoding="utf-8") as f:
    if novo:
        f.write("quando;pasta;modelo;imgsz;epocas;produtos;fotos_com_produto;fotos_fundo;mAP50;mAP50-95;precisao;recall;minutos\n")
    f.write(f"{res['quando']};{out.name};{modelo};{imgsz};{epocas};{len(nomes)};{stats['train']['com_produto'] + stats['val']['com_produto']};"
            f"{stats['train']['fundo'] + stats['val']['fundo']};{res['map50']};{res['map50_95']};{res['precisao']};{res['recall']};{res['minutos']}\n")
# previsões nas fotos de validação (para olhar)
pv = out / "previsoes"
pv.mkdir(exist_ok=True)
imgs = sorted((red / "images" / "val").glob("*.jpg"))
YOLO(str(best)).predict([str(p) for p in imgs], imgsz=imgsz, conf=0.25, device=dev, save=True,
                        project=str(out), name="previsoes", exist_ok=True, verbose=False)
print(f"\nPronto em {res['minutos']} min — mAP50 {res['map50']}, mAP50-95 {res['map50_95']}, precisão {res['precisao']}, recall {res['recall']}")
print(f"modelo: {best}\nfotos com as previsões: {pv}\nhistórico: {hist}", flush=True)

# ---------- modelo para o servidor: ONNX + metadados (app/detector.py lê isso, sem PyTorch) ----------
if a.sem_onnx:
    sys.exit(0)
pm = out / "modelo"
pm.mkdir(exist_ok=True)
# exporta no processador: dá o mesmo resultado em qualquer máquina e evita operações sem suporte na MPS
onnx_path = YOLO(str(best)).export(format="onnx", imgsz=imgsz, opset=17, simplify=True, dynamic=False, nms=False, device="cpu")
shutil.copy(onnx_path, pm / "modelo.onnx")
classes = []
for i in sorted(nomes):
    p = produtos.get(int(i), {})
    classes.append({"indice": int(i), "id": p.get("id"), "nome": p.get("nome") or str(nomes[i]), "barras": p.get("barras", "")})
meta = {"formato": 1, "treinado_em": res["quando"], "modelo_base": modelo, "imgsz": imgsz, "epocas": epocas, "perfil": a.perfil,
        "placa": placa, "minutos": res["minutos"], "dataset": stats,
        "map50": res["map50"], "map50_95": res["map50_95"], "precisao": res["precisao"], "recall": res["recall"],
        "por_classe": por_classe, "classes": classes,
        "entrada": {"largura": imgsz, "altura": imgsz, "formato": "NCHW, RGB, 0 a 1, letterbox cinza 114"},
        "saida": "yolo_v8 (1, 4+n_classes, caixas) com xywh em pixels da entrada"}
(pm / "modelo.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
zp = out / "modelo_produtos.zip"
with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
    z.write(pm / "modelo.onnx", "modelo.onnx")
    z.write(pm / "modelo.json", "modelo.json")
print(f"modelo para o servidor: {zp} ({zp.stat().st_size / 1e6:.1f} MB) — envie na aba IA → Modelo do painel", flush=True)

# conferência: a versão ONNX dá o mesmo resultado do best.pt numa foto de validação?
try:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
    import detector
    d = detector.Detector(str(pm), threads=2)
    alvo = imgs[0] if imgs else None
    if alvo:
        r_pt = YOLO(str(best)).predict(str(alvo), imgsz=imgsz, conf=0.25, device="cpu", verbose=False)[0]
        r_onnx = d.detectar_arquivo(str(alvo), conf=0.25)
        print(f"conferência ONNX x PyTorch em {alvo.name}: {len(r_onnx)} x {len(r_pt.boxes)} caixa(s)", flush=True)
except Exception as e:
    print(f"(conferência do ONNX pulada: {type(e).__name__}: {e})", flush=True)

if a.enviar:
    import urllib.request
    url = a.enviar.rstrip("/") + "/api/ia/modelo"
    req = urllib.request.Request(url, data=zp.read_bytes(), method="POST", headers={"Content-Type": "application/zip"})
    try:
        r = json.loads(urllib.request.urlopen(req, timeout=600).read())
        print(f"modelo enviado para {url}: {r.get('modelo', {}).get('produtos', '?')} produto(s) no painel", flush=True)
    except Exception as e:
        print(f"não consegui enviar para {url}: {e} — envie o arquivo pela aba IA → Modelo", flush=True)
