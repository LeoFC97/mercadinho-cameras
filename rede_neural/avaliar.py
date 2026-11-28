#!/usr/bin/env python3
# avaliar.py — validação cruzada estratificada do detector de produtos: mede de verdade e compara experimentos.
#
# Por quê: o export do painel divide treino/validação ao acaso, por foto. Com 45 produtos e poucas caixas, 18 produtos
# ficaram sem nenhuma caixa na validação e a métrica vira sorteio. Aqui:
#   1. juntamos todas as fotos do export (train + val) e dividimos em K partes, estratificadas por produto (cada
#      produto cai na validação) e por GRUPO: fotos da mesma câmera no mesmo intervalo de 5 min ficam juntas,
#      porque são quase iguais e separá-las infla a métrica;
#   2. treinamos K vezes com os mesmos parâmetros (cada parte é validação uma vez);
#   3. medimos com um avaliador próprio, sempre na FOTO INTEIRA, para comparar modos de treino diferentes
#      (foto inteira x recortes) nas mesmas fotos e nas mesmas caixas: mAP50, mAP50-95, AP "tem produto" (sem
#      distinguir qual) e, no limiar de uso (conf 0,25), quanto a rede acertou, confundiu o produto ou não viu;
#   4. gravamos média ± desvio entre as partes, a tabela por produto (com o número de exemplos) e um resumo.md.
#
# uso:
#   python avaliar.py <dataset.zip ou pasta> <pasta_saida> [--nome foto_inteira] [--modo inteira|recortes]
#                     [--partes 5] [--epocas 40] [--modelo yolo11s.pt] [--imgsz 960] [--fundo 150]
#                     [--lado 960] [--sobreposicao 0.5] [--semente 0] [--batch N] [--so-partes 0,1]
#                     [--partes-de outra_avaliacao/partes.json] [--perfil completo|teste]
#   Mesmo dataset + mesma semente = mesmas partes: dois experimentos ficam comparáveis caixa a caixa.
#   A métrica de cada parte usa o last.pt (fim do treino, sem escolher época pela validação).
import sys, os, re, csv, json, random, shutil, time, zipfile, argparse, statistics
from pathlib import Path
from collections import defaultdict, Counter

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
import recortes

RE_STEM = re.compile(r"^(\d{8})-(\d{6})-cam_(\w+?)-")
CONF_USO, IOU_USO = 0.25, 0.5
IOUS = [0.5 + 0.05 * i for i in range(10)]


# ---------------------------------------------------------------- dados e divisão
def grupo_de(stem, janela_s=300):
    """Fotos da mesma câmera no mesmo intervalo de 5 min são quase iguais: ficam na mesma parte."""
    m = RE_STEM.match(stem)
    if not m:
        return stem
    d, h, cam = m.groups()
    seg = int(h[:2]) * 3600 + int(h[2:4]) * 60 + int(h[4:])
    return f"{cam}:{d}:{seg // janela_s}"


def carregar(ds):
    """Todas as fotos do export (train + val): {stem: (caminho, [(classe, cx, cy, w, h)])} e {indice: nome}."""
    fotos = {}
    for parte in ("train", "val"):
        for img in sorted((ds / "images" / parte).glob("*.jpg")):
            fotos[img.stem] = (img, recortes.ler_caixas(ds / "labels" / parte / f"{img.stem}.txt"))
    nomes = {}
    for ln in (ds / "data.yaml").read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if s[:1].isdigit() and ":" in s:
            k, v = s.split(":", 1)
            nomes[int(k)] = v.strip().strip("'\"")
    return fotos, nomes


def dividir(fotos, k, semente):
    """K partes estratificadas por produto, sem separar fotos do mesmo grupo. Determinística para o mesmo dataset."""
    rnd = random.Random(semente)
    grupos = defaultdict(list)
    for stem in sorted(fotos):
        grupos[grupo_de(stem)].append(stem)
    total = Counter(c for _, cx in fotos.values() for c, *_ in cx)
    classes = {g: Counter(c for s in ss for c, *_ in fotos[s][1]) for g, ss in grupos.items()}
    com = sorted((g for g in grupos if classes[g]),
                 key=lambda g: (min(total[c] for c in classes[g]), -sum(classes[g].values()), g))   # raro primeiro
    fundo = sorted((g for g in grupos if not classes[g]), key=lambda g: (-len(grupos[g]), rnd.random()))
    cont = [Counter() for _ in range(k)]
    nimg = [0] * k
    partes = [[] for _ in range(k)]
    for g in com:
        cls = classes[g]
        i = min(range(k), key=lambda i: (sum(cont[i][c] / total[c] for c in cls) / len(cls), nimg[i]))
        partes[i] += grupos[g]; nimg[i] += len(grupos[g]); cont[i].update(cls)
    for g in fundo:
        i = min(range(k), key=lambda i: nimg[i])
        partes[i] += grupos[g]; nimg[i] += len(grupos[g])
    return [sorted(p) for p in partes], {g: ss for g, ss in grupos.items()}


def montar(fotos, treino, val, dest, modo, a, nomes, rnd):
    """Pasta YOLO de uma parte. Treino: fotos com produto + até --fundo de fundo (em recortes, janelas).
    Validação interna do Ultralytics: a própria parte (só serve para acompanhar; a métrica oficial é a nossa)."""
    if dest.exists():
        shutil.rmtree(dest)
    for p in ("images/train", "labels/train", "images/val", "labels/val"):
        (dest / p).mkdir(parents=True)
    st = {}
    for parte, stems in (("train", treino), ("val", val)):
        com = [s for s in stems if fotos[s][1]]
        fundo = [s for s in stems if not fotos[s][1]]
        if parte == "train":
            fundo = rnd.sample(fundo, min(a.fundo, len(fundo)))
        n = Counter()
        for s in com + fundo:
            img, cx = fotos[s]
            if modo == "recortes":
                c, f = recortes.gerar(img, cx, dest / "images" / parte, dest / "labels" / parte,
                                      lado=a.lado, sobreposicao=a.sobreposicao, max_fundo=(2 if not cx else 1), rnd=rnd)
                n["com"] += c; n["fundo"] += f
            else:
                shutil.copy(img, dest / "images" / parte / f"{s}.jpg")
                (dest / "labels" / parte / f"{s}.txt").write_text(
                    "".join(f"{c} {x:.6f} {y:.6f} {w:.6f} {h:.6f}\n" for c, x, y, w, h in cx))
        st[parte] = {"fotos_com_produto": len(com), "fotos_fundo": len(fundo)}
        if modo == "recortes":
            st[parte].update({"janelas_com_produto": n["com"], "janelas_fundo": n["fundo"]})
    (dest / "data.yaml").write_text(
        f"path: {dest.resolve().as_posix()}\ntrain: images/train\nval: images/val\nnames:\n"
        + "".join(f"  {i}: {json.dumps(nomes[i], ensure_ascii=False)}\n" for i in sorted(nomes)), encoding="utf-8")
    return st


# ---------------------------------------------------------------- avaliador
def _iou(a, b):
    ix0, iy0, ix1, iy1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0.0


def prever_parte(modelo, fotos, val, modo, a, dev):
    """Previsões nas fotos de validação INTEIRAS (conf >= 0.001, como o Ultralytics mede).
    preds: [(foto, classe, conf, x0, y0, x1, y1)]; gts: {foto: [(classe, x0, y0, x1, y1)]}; tempos em s por foto."""
    import cv2
    preds, gts, tempos = [], {}, []
    for s in val:
        img, cx = fotos[s]
        im = cv2.imread(str(img))
        H, W = im.shape[:2]
        gts[s] = [(c, (x - w / 2) * W, (y - h / 2) * H, (x + w / 2) * W, (y + h / 2) * H) for c, x, y, w, h in cx]
        t = time.time()
        if modo == "recortes":
            ps = recortes.prever(modelo, im, lado=a.lado, sobreposicao=a.sobreposicao, imgsz=a.imgsz, device=dev)
        else:
            r = modelo.predict(im, imgsz=a.imgsz, conf=0.001, iou=0.7, device=dev, verbose=False, max_det=300)[0]
            ps = [(int(c), float(sc), *b) for c, sc, b in zip(r.boxes.cls.tolist(), r.boxes.conf.tolist(), r.boxes.xyxy.tolist())]
        tempos.append(time.time() - t)
        preds += [(s, *p) for p in ps]
    return preds, gts, tempos


def ap_classe(preds, gts, c, thr):
    """AP de uma classe num limiar de IoU (COCO, 101 pontos: o mesmo cálculo do Ultralytics). None se não há caixa dela."""
    import numpy as np
    P = sorted((p for p in preds if p[1] == c), key=lambda p: -p[2])
    G = {img: [g for g in gs if g[0] == c] for img, gs in gts.items()}
    npos = sum(len(g) for g in G.values())
    if npos == 0:
        return None
    usado = {img: [False] * len(g) for img, g in G.items()}
    tp = np.zeros(len(P)); fp = np.zeros(len(P))
    for i, (img, _, _, *b) in enumerate(P):
        melhor, mi = 0.0, -1
        for j, g in enumerate(G.get(img, [])):
            if usado[img][j]:
                continue
            v = _iou(b, g[1:])
            if v > melhor:
                melhor, mi = v, j
        if melhor >= thr:
            tp[i] = 1; usado[img][mi] = True
        else:
            fp[i] = 1
    ctp, cfp = np.cumsum(tp), np.cumsum(fp)
    rec = ctp / npos
    prec = ctp / np.maximum(ctp + cfp, 1e-9)
    mrec = np.concatenate(([0.0], rec, [1.0]))
    mpre = np.concatenate(([1.0], prec, [0.0]))
    mpre = np.flip(np.maximum.accumulate(np.flip(mpre)))
    x = np.linspace(0, 1, 101)
    trap = getattr(np, "trapezoid", None) or np.trapz
    return float(trap(np.interp(x, mrec, mpre), x))


def metricas(preds, gts, classes):
    """mAP50 / mAP50-95 (média das classes que têm caixa), AP por classe e AP50 'tem produto' (classes juntas)."""
    por = {}
    for c in classes:
        aps = [ap_classe(preds, gts, c, t) for t in IOUS]
        if aps[0] is not None:
            por[c] = {"ap50": aps[0], "ap50_95": sum(aps) / len(aps)}
    agn_p = [(p[0], 0, *p[2:]) for p in preds]
    agn_g = {img: [(0, *g[1:]) for g in gs] for img, gs in gts.items()}
    agn = ap_classe(agn_p, agn_g, 0, 0.5)
    m50 = statistics.mean(v["ap50"] for v in por.values()) if por else 0.0
    m95 = statistics.mean(v["ap50_95"] for v in por.values()) if por else 0.0
    return {"map50": m50, "map50_95": m95, "ap50_produto": agn or 0.0, "por_classe": por}


def analise_uso(preds, gts, conf=CONF_USO, thr=IOU_USO):
    """No limiar de uso: cada caixa verdadeira foi acertada (produto certo), confundida (viu produto, errou qual)
    ou não vista; previsão sem caixa verdadeira é alarme falso. Também precisão/recall por classe nesse limiar."""
    por_img = defaultdict(list)
    for p in preds:
        if p[2] >= conf:
            por_img[p[0]].append(p)
    r = Counter({k: 0 for k in ("acertou", "confundiu", "nao_viu", "alarme_falso", "alarme_falso_fundo", "fotos_fundo_com_alarme")})
    por_classe = defaultdict(Counter); pares = Counter()
    for img, gs in gts.items():
        usado = [False] * len(gs)
        for p in sorted(por_img.get(img, []), key=lambda p: -p[2]):
            melhor, mi = 0.0, -1
            for j, g in enumerate(gs):
                if not usado[j]:
                    v = _iou(p[3:7], g[1:5])
                    if v > melhor:
                        melhor, mi = v, j
            if melhor >= thr:
                usado[mi] = True
                g = gs[mi]
                if p[1] == g[0]:
                    r["acertou"] += 1; por_classe[g[0]]["acertou"] += 1
                else:
                    r["confundiu"] += 1; por_classe[g[0]]["confundiu"] += 1; pares[(g[0], p[1])] += 1
            else:
                r["alarme_falso"] += 1
                if not gs:
                    r["alarme_falso_fundo"] += 1
        if not gs and por_img.get(img):
            r["fotos_fundo_com_alarme"] += 1
        for j, g in enumerate(gs):
            if not usado[j]:
                r["nao_viu"] += 1; por_classe[g[0]]["nao_viu"] += 1
    r["caixas"] = sum(len(g) for g in gts.values())
    r["fotos_fundo"] = sum(1 for g in gts.values() if not g)
    n_prev = sum(len(v) for v in por_img.values())
    r["precisao"] = r["acertou"] / n_prev if n_prev else 0.0
    r["recall"] = r["acertou"] / r["caixas"] if r["caixas"] else 0.0
    return r, por_classe, pares


# ---------------------------------------------------------------- resumo
def _ms(v):
    return f"{statistics.mean(v):.3f} ± {statistics.pstdev(v):.3f}" if len(v) > 1 else f"{v[0]:.3f}"


def resumir(out, a, nomes, fotos, partes, resultados, preds_tudo, gts_tudo, dur, placa):
    """Média ± desvio entre as partes, análise com todas as caixas juntas e tabela por produto. Grava json, md e histórico."""
    classes = sorted(nomes)
    total = Counter(c for _, cx in fotos.values() for c, *_ in cx)
    pool = metricas(preds_tudo, gts_tudo, classes)
    uso, uso_cls, pares = analise_uso(preds_tudo, gts_tudo)
    aprend = [c for c in pool["por_classe"] if total[c] >= 5]
    pool["map50_5mais"] = statistics.mean(pool["por_classe"][c]["ap50"] for c in aprend) if aprend else 0.0
    pool["map50_95_5mais"] = statistics.mean(pool["por_classe"][c]["ap50_95"] for c in aprend) if aprend else 0.0
    res = {"nome": a.nome, "modo": a.modo, "quando": time.strftime("%Y-%m-%d %H:%M"), "modelo": a.modelo, "imgsz": a.imgsz,
           "epocas": a.epocas, "partes": a.partes, "semente": a.semente, "fundo": a.fundo, "placa": placa,
           "lado": a.lado if a.modo == "recortes" else None, "sobreposicao": a.sobreposicao if a.modo == "recortes" else None,
           "fotos": len(fotos), "caixas": sum(total.values()), "produtos": len(classes), "minutos": round(dur / 60, 1),
           "por_parte": resultados,
           "media": {k: {"media": statistics.mean(r[k] for r in resultados), "desvio": statistics.pstdev(r[k] for r in resultados)}
                     for k in ("map50", "map50_95", "ap50_produto", "precisao_uso", "recall_uso")},
           "juntas": {"map50": pool["map50"], "map50_95": pool["map50_95"], "ap50_produto": pool["ap50_produto"],
                      "map50_5mais": pool["map50_5mais"], "map50_95_5mais": pool["map50_95_5mais"], "produtos_5mais": len(aprend),
                      "uso": dict(uso)},
           "por_produto": [{"indice": c, "nome": nomes[c], "caixas": total[c],
                            "ap50": pool["por_classe"].get(c, {}).get("ap50"), "ap50_95": pool["por_classe"].get(c, {}).get("ap50_95"),
                            **{k: uso_cls[c][k] for k in ("acertou", "confundiu", "nao_viu")}} for c in classes],
           "confusoes": [{"verdadeiro": nomes[g], "previsto": nomes[p], "vezes": n} for (g, p), n in pares.most_common(15)],
           "ms_por_foto": statistics.mean(r["ms_por_foto"] for r in resultados)}
    (out / "resumo.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    def f(v, n=3):
        return "-" if v is None else f"{v:.{n}f}"
    md = [f"# Avaliação cruzada: {a.nome}", "",
          f"- modo **{a.modo}**" + (f" (janelas de {a.lado} px, sobreposição {a.sobreposicao})" if a.modo == "recortes" else " (foto inteira)"),
          f"- {a.modelo}, {a.imgsz} px, {a.epocas} épocas, {a.partes} partes (semente {a.semente}), até {a.fundo} fotos de fundo por treino",
          f"- {len(fotos)} fotos, {sum(total.values())} caixas, {len(classes)} produtos; {placa}; {res['minutos']} min no total",
          f"- métrica na foto inteira, com o last.pt de cada parte; {res['ms_por_foto']:.0f} ms por foto na previsão", "",
          "## Média ± desvio entre as partes", "", "| métrica | valor |", "|---|---|",
          f"| mAP50 | {_ms([r['map50'] for r in resultados])} |",
          f"| mAP50-95 | {_ms([r['map50_95'] for r in resultados])} |",
          f"| AP50 \"tem produto\" (sem distinguir qual) | {_ms([r['ap50_produto'] for r in resultados])} |",
          f"| precisão com conf ≥ {CONF_USO} | {_ms([r['precisao_uso'] for r in resultados])} |",
          f"| recall com conf ≥ {CONF_USO} | {_ms([r['recall_uso'] for r in resultados])} |", "",
          f"## Todas as {uso['caixas']} caixas juntas (previsões das {len(resultados)} partes)", "",
          f"- mAP50 {f(pool['map50'])}, mAP50-95 {f(pool['map50_95'])}; só produtos com 5 caixas ou mais ({len(aprend)}): "
          f"mAP50 {f(pool['map50_5mais'])}, mAP50-95 {f(pool['map50_95_5mais'])}",
          f"- com conf ≥ {CONF_USO}: acertou **{uso['acertou']}** ({100 * uso['acertou'] / max(uso['caixas'], 1):.0f}%), "
          f"confundiu o produto **{uso['confundiu']}** ({100 * uso['confundiu'] / max(uso['caixas'], 1):.0f}%), "
          f"não viu **{uso['nao_viu']}** ({100 * uso['nao_viu'] / max(uso['caixas'], 1):.0f}%)",
          f"- alarmes falsos: {uso['alarme_falso']} no total, {uso['alarme_falso_fundo']} em fotos sem produto "
          f"({uso['fotos_fundo_com_alarme']} de {uso['fotos_fundo']} fotos de fundo com algum alarme)", "",
          "## Por produto", "", "| idx | produto | caixas | AP50 | AP50-95 | acertou | confundiu | não viu |", "|---|---|---|---|---|---|---|---|"]
    for p in res["por_produto"]:
        md.append(f"| {p['indice']} | {p['nome']} | {p['caixas']} | {f(p['ap50'])} | {f(p['ap50_95'])} | {p['acertou']} | {p['confundiu']} | {p['nao_viu']} |")
    if res["confusoes"]:
        md += ["", "## Confusões mais comuns", "", "| verdadeiro | previsto | vezes |", "|---|---|---|"]
        md += [f"| {c['verdadeiro']} | {c['previsto']} | {c['vezes']} |" for c in res["confusoes"]]
    md += ["", "## Partes", "", "| parte | fotos val | caixas val | mAP50 | mAP50-95 | AP50 produto | min treino |", "|---|---|---|---|---|---|---|"]
    md += [f"| {r['parte']} | {r['fotos_val']} | {r['caixas_val']} | {f(r['map50'])} | {f(r['map50_95'])} | {f(r['ap50_produto'])} | {r['minutos']} |"
           for r in resultados]
    (out / "resumo.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    hist = out.parent / "historico.csv"
    novo = not hist.exists()
    with open(hist, "a", encoding="utf-8") as fh:
        if novo:
            fh.write("quando;pasta;nome;modo;modelo;imgsz;epocas;partes;caixas;mAP50;desvio;mAP50-95;desvio;AP50_produto;"
                     "acertou%;confundiu%;nao_viu%;alarmes_fundo;ms_por_foto;minutos\n")
        m = res["media"]
        fh.write(f"{res['quando']};{out.name};{a.nome};{a.modo};{a.modelo};{a.imgsz};{a.epocas};{a.partes};{res['caixas']};"
                 f"{m['map50']['media']:.3f};{m['map50']['desvio']:.3f};{m['map50_95']['media']:.3f};{m['map50_95']['desvio']:.3f};"
                 f"{m['ap50_produto']['media']:.3f};{100 * uso['acertou'] / max(uso['caixas'], 1):.0f};"
                 f"{100 * uso['confundiu'] / max(uso['caixas'], 1):.0f};{100 * uso['nao_viu'] / max(uso['caixas'], 1):.0f};"
                 f"{uso['alarme_falso_fundo']};{res['ms_por_foto']:.0f};{res['minutos']}\n")
    return res


# ---------------------------------------------------------------- principal
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset"); ap.add_argument("saida")
    ap.add_argument("--nome"); ap.add_argument("--modo", choices=("inteira", "recortes"), default="inteira")
    ap.add_argument("--partes", type=int, default=5); ap.add_argument("--epocas", type=int)
    ap.add_argument("--modelo"); ap.add_argument("--imgsz", type=int); ap.add_argument("--fundo", type=int)
    ap.add_argument("--lado", type=int, default=960); ap.add_argument("--sobreposicao", type=float, default=0.5)
    ap.add_argument("--semente", type=int, default=0); ap.add_argument("--batch", type=int)
    ap.add_argument("--so-partes", help="ex.: 0,1 — treina só essas partes (teste)")
    ap.add_argument("--partes-de", help="partes.json de outra avaliação, para usar exatamente a mesma divisão")
    ap.add_argument("--perfil", choices=("completo", "teste"), default="completo")
    a = ap.parse_args()
    padrao = {"completo": (40, "yolo11s.pt", 960, 150), "teste": (2, "yolo11n.pt", 640, 30)}[a.perfil]
    a.epocas = a.epocas or padrao[0]; a.modelo = a.modelo or padrao[1]
    a.imgsz = a.imgsz or padrao[2]; a.fundo = a.fundo or padrao[3]
    a.nome = a.nome or ("foto_inteira" if a.modo == "inteira" else f"recortes_{a.lado}")
    if a.modo == "recortes" and a.imgsz != a.lado:
        print(f"aviso: imgsz {a.imgsz} diferente do lado da janela {a.lado}; o normal é serem iguais", flush=True)

    out = Path(a.saida).resolve()
    out.mkdir(parents=True, exist_ok=True)
    ds = Path(a.dataset).resolve()
    if ds.is_file() and ds.suffix.lower() == ".zip":
        dest = out / "dataset_origem"
        if dest.exists():
            shutil.rmtree(dest)
        with zipfile.ZipFile(ds) as z:
            z.extractall(dest)
        ds = dest
    if not (ds / "data.yaml").is_file():
        sys.exit(f"não achei data.yaml em {ds}")
    fotos, nomes = carregar(ds)

    if a.partes_de:
        partes = json.loads(Path(a.partes_de).read_text(encoding="utf-8"))["partes"]
        faltam = [s for p in partes for s in p if s not in fotos]
        if faltam:
            sys.exit(f"{len(faltam)} foto(s) de {a.partes_de} não estão neste dataset (ex.: {faltam[0]})")
        a.partes = len(partes)
        grupos = {}
    else:
        partes, grupos = dividir(fotos, a.partes, a.semente)
    total = Counter(c for _, cx in fotos.values() for c, *_ in cx)
    (out / "partes.json").write_text(json.dumps({"semente": a.semente, "grupo": "câmera + janela de 5 min", "partes": partes,
                                                 "grupos": grupos}, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"{len(fotos)} fotos, {sum(total.values())} caixas, {len(nomes)} produtos, {len(grupos) or '?'} grupos → {a.partes} partes:", flush=True)
    for i, p in enumerate(partes):
        cx = Counter(c for s in p for c, *_ in fotos[s][1])
        print(f"  parte {i}: {len(p)} fotos, {sum(cx.values())} caixas, {len(cx)} produtos", flush=True)
    sem = [nomes[c] for c in nomes if sum(1 for p in partes if any(c == k for s in p for k, *_ in fotos[s][1])) == 0]
    if sem:
        print(f"  produtos sem nenhuma caixa no dataset: {sem}", flush=True)

    import torch
    from ultralytics import YOLO
    if torch.cuda.is_available():
        dev, placa = 0, torch.cuda.get_device_name(0)
    elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        dev, placa = "mps", "Apple Silicon (MPS)"
    else:
        dev, placa = "cpu", "processador"
    batch = a.batch or (-1 if dev == 0 else 16 if dev == "mps" else 8)
    quais = [int(x) for x in a.so_partes.split(",")] if a.so_partes else list(range(a.partes))

    t_ini = time.time()
    resultados, preds_tudo, gts_tudo = [], [], {}
    for k in quais:
        pdir = out / f"parte_{k}"
        rnd = random.Random(a.semente * 100 + k)
        val = partes[k]
        treino = [s for i, p in enumerate(partes) if i != k for s in p]
        st = montar(fotos, treino, val, pdir / "dataset", a.modo, a, nomes, rnd)
        print(f"\n=== parte {k}: treino {st['train']} | validação {st['val']}", flush=True)
        t0 = time.time()
        YOLO(a.modelo).train(data=str(pdir / "dataset" / "data.yaml"), epochs=a.epocas, imgsz=a.imgsz, batch=batch, workers=4,
                             device=dev, project=str(pdir), name="run", exist_ok=True, patience=0, plots=False, verbose=False,
                             cache="ram", close_mosaic=5, seed=a.semente)
        minutos = round((time.time() - t0) / 60, 1)
        pesos = pdir / "run" / "weights" / "last.pt"
        modelo = YOLO(str(pesos))
        preds, gts, tempos = prever_parte(modelo, fotos, val, a.modo, a, dev)
        met = metricas(preds, gts, sorted(nomes))
        uso, _, _ = analise_uso(preds, gts)
        r = {"parte": k, "fotos_val": len(val), "caixas_val": uso["caixas"], "minutos": minutos,
             "map50": met["map50"], "map50_95": met["map50_95"], "ap50_produto": met["ap50_produto"],
             "precisao_uso": uso["precisao"], "recall_uso": uso["recall"], "acertou": uso["acertou"], "confundiu": uso["confundiu"],
             "nao_viu": uso["nao_viu"], "alarme_falso_fundo": uso["alarme_falso_fundo"], "ms_por_foto": 1000 * statistics.mean(tempos),
             "dataset": st}
        resultados.append(r)
        (pdir / "resultado.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        (pdir / "previsoes.json").write_text(json.dumps({"preds": preds, "gts": gts}), encoding="utf-8")
        preds_tudo += preds; gts_tudo.update(gts)
        print(f"parte {k}: mAP50 {met['map50']:.3f}, mAP50-95 {met['map50_95']:.3f}, AP50 produto {met['ap50_produto']:.3f}, "
              f"acertou {uso['acertou']}/{uso['caixas']}, confundiu {uso['confundiu']}, não viu {uso['nao_viu']}, "
              f"{minutos} min, {r['ms_por_foto']:.0f} ms/foto", flush=True)
        shutil.rmtree(pdir / "dataset", ignore_errors=True)      # as fotos estão no dataset de origem; só pesa

    res = resumir(out, a, nomes, fotos, partes, resultados, preds_tudo, gts_tudo, time.time() - t_ini, placa)
    m = res["media"]
    print(f"\n{a.nome}: mAP50 {m['map50']['media']:.3f} ± {m['map50']['desvio']:.3f}, mAP50-95 {m['map50_95']['media']:.3f} ± "
          f"{m['map50_95']['desvio']:.3f}, AP50 produto {m['ap50_produto']['media']:.3f}; "
          f"acertou {res['juntas']['uso']['acertou']}, confundiu {res['juntas']['uso']['confundiu']}, não viu {res['juntas']['uso']['nao_viu']} "
          f"de {res['caixas']} caixas — {res['minutos']} min\nresumo: {out / 'resumo.md'}", flush=True)


if __name__ == "__main__":
    main()
