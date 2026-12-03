#!/usr/bin/env python3
# sessao_fotos.py — sessão de fotos para a IA dos produtos, direto nas câmeras da loja (ou na webcam, para testar).
#
# Você mostra o produto à câmera, desenha a caixa UMA vez com o mouse e um rastreador segue o produto enquanto você
# gira, aproxima e troca de mão. A cada meio segundo (--cada) um quadro é salvo já rotulado, no mesmo formato do pacote
# exportado pelo painel (images/ + labels/ YOLO + data.yaml), com os mesmos índices de produto do export. Em um minuto
# por produto e por câmera saem dezenas de exemplos com ângulos diferentes.
#
# uso (dentro de rede_neural/, com o Mac na rede da loja):
#   .venv/bin/python sessao_fotos.py --camera 192.168.18.229          # senha em app/senha_teste.txt (ou --senha-arquivo)
#   .venv/bin/python sessao_fotos.py --webcam 0                        # webcam do Mac, só para testar o fluxo
#   .venv/bin/python sessao_fotos.py --video trecho.mp4                # um vídeo gravado
#   .venv/bin/python sessao_fotos.py --juntar dados/dataset_yolo.zip dados/dataset_com_sessoes   # export + sessões num dataset só
#
# A mesma sessão numa página do navegador, com a lista de produtos, contagens e miniaturas: sessao_web.py (mesma saída, mesmo --juntar).
#
# Separação: gerar fotos é trabalho deste script (e dos futuros, como colagem). O notebook e o treinar.py só recebem um dataset
# pronto em dados/; nunca leem sessoes/. O --juntar é a ponte: produz um dataset novo em dados/.
#
#   --produtos dados/dataset_yolo.zip  de onde vem a lista de produtos (zip ou pasta do export, ou um produtos.csv)
#   --saida sessoes                    onde as fotos e os rótulos ficam (vira um dataset YOLO; fora de dados/, que é só do treino)
#   --cada 0.5                         segundos entre quadros salvos   --rastreador vit|mil (vit baixa um modelo de 1,3 MB uma vez)
#
# na janela:  arraste o mouse = desenhar a caixa em volta do produto   ESPAÇO = gravar / pausar   R = redesenhar a caixa
#             P = trocar de produto (digite o número no terminal)       S = salvar este quadro agora   Q = sair
#
# As fotos de uma sessão são parecidas entre si: o nome do arquivo (data-hora-cam_XXX) faz o avaliar.py mantê-las juntas
# na mesma parte, e a medida de verdade continua sendo as fotos das vendas. Variar câmera, distância, mão e horário.
import argparse, csv, json, os, random, re, shutil, sys, tempfile, threading, time, zipfile
from pathlib import Path
from urllib.parse import quote

import cv2
import numpy as np

AQUI = Path(__file__).resolve().parent
APP = AQUI.parent / "app"
MODELO_VIT = AQUI / "modelos" / "object_tracking_vittrack_2023sep.onnx"
URL_VIT = "https://github.com/opencv/opencv_zoo/raw/main/models/object_tracking_vittrack/object_tracking_vittrack_2023sep.onnx"
COR_OK, COR_PERDEU, COR_TEXTO = (80, 220, 100), (60, 60, 240), (255, 255, 255)


# ---------------------------------------------------------------- produtos
def ler_produtos(origem):
    """[(indice, nome, id, barras)] a partir do export (zip/pasta) ou de um produtos.csv."""
    origem = Path(origem).expanduser()
    if origem.is_file() and origem.suffix == ".zip":
        dest = Path(tempfile.mkdtemp(prefix="sessao_"))
        with zipfile.ZipFile(origem) as z:
            for n in z.namelist():
                if n.endswith(("produtos.csv", "data.yaml")):
                    z.extract(n, dest)
        csvs = list(dest.rglob("produtos.csv")); yamls = list(dest.rglob("data.yaml"))
        origem = csvs[0] if csvs else yamls[0]
    if origem.is_dir():
        origem = origem / "produtos.csv" if (origem / "produtos.csv").exists() else origem / "data.yaml"
    prods = []
    if origem.name == "produtos.csv":
        with open(origem, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f, delimiter=";"):
                prods.append((int(r["indice"]), r["nome"], r.get("id", ""), r.get("codigo_de_barras", "")))
    else:
        for ln in origem.read_text(encoding="utf-8").splitlines():
            s = ln.strip()
            if s[:1].isdigit() and ":" in s:
                k, v = s.split(":", 1)
                prods.append((int(k), v.strip().strip("'\""), "", ""))
    prods.sort()
    if not prods:
        sys.exit(f"não achei a lista de produtos em {origem}")
    return prods


EXTRA_PADRAO = AQUI / "produtos_extra.csv"


def ler_extras(arquivo=EXTRA_PADRAO):
    """Produtos cadastrados aqui no Mac, fora do export (produtos_extra.csv, índices seguem os do export):
    ([(indice, nome, id, barras)], {indice: unidades vendidas em 3 meses})."""
    arquivo = Path(arquivo).expanduser(); prods, vendas = [], {}
    if arquivo.exists():
        with open(arquivo, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f, delimiter=";"):
                i = int(r["indice"]); prods.append((i, r["nome"], r.get("id", ""), r.get("codigo_de_barras", "")))
                if (r.get("vendas_3_meses") or "").strip().isdigit():
                    vendas[i] = int(r["vendas_3_meses"])
    return prods, vendas


def adicionar_extra(arquivo, prods, nome, barras="", categoria=""):
    """Acrescenta um produto novo ao produtos_extra.csv com o próximo índice livre. Se o nome já existe, devolve o que há."""
    nome = " ".join(str(nome).split())
    if not nome:
        raise ValueError("nome vazio")
    for p in prods:
        if p[1].casefold() == nome.casefold():
            return p
    arquivo = Path(arquivo).expanduser()
    i = max([p[0] for p in prods], default=-1) + 1
    existe = arquivo.exists() and arquivo.stat().st_size > 0
    with open(arquivo, "a", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        if not existe:
            w.writerow(["indice", "id", "nome", "codigo_de_barras", "categoria", "vendas_3_meses"])
        w.writerow([i, "", nome, barras, categoria, ""])
    return (i, nome, "", barras)


def escolher_produto(prods, atual=None):
    print("\nProdutos:")
    for i, nome, _, _ in prods:
        print(f"  {i:3d}  {nome}")
    while True:
        s = input(f"Número do produto{f' [{atual}]' if atual is not None else ''}: ").strip()
        if not s and atual is not None:
            return atual
        if s.isdigit() and any(i == int(s) for i, *_ in prods):
            return int(s)
        print("não entendi; digite um dos números acima")


# ---------------------------------------------------------------- fonte de vídeo
def url_camera(ip, senha_arquivo=None, sub=0):
    arq = Path(senha_arquivo) if senha_arquivo else next((p for p in (APP / "senha_teste.txt", APP / "senha.txt") if p.exists()), None)
    if not arq or not arq.exists():
        sys.exit("não achei a senha das câmeras: crie app/senha_teste.txt (uma linha) ou passe --senha-arquivo")
    pw = arq.read_text().strip()
    return f"rtsp://admin:{quote(pw, safe='')}@{ip}:554/cam/realmonitor?channel=1&subtype={sub}"


class Leitor:
    """Lê a fonte numa thread e guarda só o último quadro (sem atraso acumulado no RTSP)."""
    def __init__(self, fonte, ao_vivo):
        self.cap = cv2.VideoCapture(fonte, cv2.CAP_FFMPEG) if isinstance(fonte, str) else cv2.VideoCapture(fonte)
        if not self.cap.isOpened():
            sys.exit("não consegui abrir o vídeo/câmera (fora da rede da loja? senha? ip?)")
        self.ao_vivo = ao_vivo; self.quadro = None; self.fim = False; self.n = 0; self.lidos = 0
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 15
        self.trava = threading.Lock()
        if ao_vivo:
            threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self.fim:
            ok, q = self.cap.read()
            if not ok:
                time.sleep(0.05); continue
            with self.trava:
                self.quadro = q; self.n += 1

    def ler(self):
        if self.ao_vivo:
            for _ in range(200):
                with self.trava:
                    if self.quadro is not None:
                        q = self.quadro; self.quadro = None; self.lidos += 1
                        return q
                time.sleep(0.01)
            return None
        ok, q = self.cap.read()
        if not ok:
            self.fim = True
        else:
            self.lidos += 1
        return q if ok else None


# ---------------------------------------------------------------- rastreador
def novo_rastreador(tipo):
    if tipo == "vit":
        if not MODELO_VIT.exists():
            MODELO_VIT.parent.mkdir(exist_ok=True)
            print(f"baixando o modelo do rastreador (1,3 MB) de {URL_VIT} ...", flush=True)
            import urllib.request
            urllib.request.urlretrieve(URL_VIT, MODELO_VIT)
        p = cv2.TrackerVit_Params(); p.net = str(MODELO_VIT)
        return cv2.TrackerVit_create(p)
    return cv2.TrackerMIL_create()


# ---------------------------------------------------------------- saída
class Sessao:
    def __init__(self, saida, prods, camera):
        self.raiz = Path(saida).expanduser(); self.camera = camera
        for p in ("images/train", "labels/train"):
            (self.raiz / p).mkdir(parents=True, exist_ok=True)
        self.escrever_lista(prods)
        self.log = self.raiz / "sessoes.csv"
        if not self.log.exists():
            self.log.write_text("quando;camera;produto;arquivo;x;y;w;h\n", encoding="utf-8")
        self.n = 0; self.ultimo = None

    def escrever_lista(self, prods):
        """data.yaml e produtos.csv da sessão com todos os produtos (export + extras); chamado de novo quando um é cadastrado."""
        nomes = "\n".join(f"  {i}: {json.dumps(nome, ensure_ascii=False)}" for i, nome, _, _ in sorted(prods))
        (self.raiz / "data.yaml").write_text(f"path: {self.raiz.resolve().as_posix()}\ntrain: images/train\nval: images/train\nnames:\n{nomes}\n", encoding="utf-8")
        with open(self.raiz / "produtos.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";"); w.writerow(["indice", "id", "nome", "codigo_de_barras"])
            for i, nome, pid, barras in sorted(prods):
                w.writerow([i, pid, nome, barras])

    def salvar(self, quadro, classe, caixa, nome_produto):
        H, W = quadro.shape[:2]
        x, y, w, h = caixa
        x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return None
        stem = f"{time.strftime('%Y%m%d-%H%M%S')}-cam_{self.camera}-{random.randrange(16**4):04x}"
        cv2.imwrite(str(self.raiz / "images/train" / f"{stem}.jpg"), quadro, [cv2.IMWRITE_JPEG_QUALITY, 92])
        cx, cy, bw, bh = (x0 + x1) / 2 / W, (y0 + y1) / 2 / H, (x1 - x0) / W, (y1 - y0) / H
        (self.raiz / "labels/train" / f"{stem}.txt").write_text(f"{classe} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}\n")
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')};{self.camera};{nome_produto};{stem};{x0};{y0};{x1 - x0};{y1 - y0}\n")
        self.n += 1; self.ultimo = (quadro[y0:y1, x0:x1].copy(), (x0, y0, x1, y1))
        return stem

    def parecido_com_ultimo(self, quadro, caixa, iou_lim=0.9, dif_lim=6.0):
        """Evita salvar duas vezes a mesma cena: caixa quase igual e recorte quase igual ao último salvo."""
        if not self.ultimo:
            return False
        rec, (ax0, ay0, ax1, ay1) = self.ultimo
        x, y, w, h = caixa; bx0, by0, bx1, by1 = x, y, x + w, y + h
        ix = max(0, min(ax1, bx1) - max(ax0, bx0)); iy = max(0, min(ay1, by1) - max(ay0, by0))
        inter = ix * iy; uni = (ax1 - ax0) * (ay1 - ay0) + w * h - inter
        if uni <= 0 or inter / uni < iou_lim:
            return False
        novo = quadro[max(0, by0):by1, max(0, bx0):bx1]
        if novo.size == 0 or rec.size == 0:
            return False
        novo = cv2.resize(novo, (rec.shape[1], rec.shape[0]))
        return float(np.abs(novo.astype(np.int16) - rec.astype(np.int16)).mean()) < dif_lim


def separar_validacao(sessoes, fracao=0.25, intervalo=60):
    """Escolhe quadros da sessão para a validação, por produto: blocos de tempo (quadros a menos de `intervalo` s um do outro
    são quase iguais e ficam juntos); os últimos blocos vão para a validação até somar `fracao` dos quadros do produto. Um
    produto com um bloco só cede o fim desse bloco (vale menos: são quadros parecidos com os do treino). Devolve {stem}."""
    log = Path(sessoes) / "sessoes.csv"
    if not log.exists() or fracao <= 0:
        return set()
    por = {}
    with open(log, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            por.setdefault(r["produto"], []).append((time.mktime(time.strptime(r["quando"], "%Y-%m-%d %H:%M:%S")), r["arquivo"]))
    val = set()
    for produto, rs in por.items():
        rs.sort(); blocos = [[rs[0]]]
        for t, stem in rs[1:]:
            if t - blocos[-1][-1][0] < intervalo:
                blocos[-1].append((t, stem))
            else:
                blocos.append([(t, stem)])
        alvo = max(1, round(len(rs) * fracao))
        if len(blocos) == 1:
            escolhidos = [stem for _, stem in rs[-alvo:]]
        else:
            escolhidos = []
            for b in reversed(blocos):
                if len(escolhidos) >= alvo or len(escolhidos) + len(b) > len(rs) - 1:
                    break
                escolhidos += [stem for _, stem in b]
            if not escolhidos:
                escolhidos = [stem for _, stem in blocos[-1]]
        val.update(escolhidos)
        print(f"  {produto[:45]:45s} {len(rs):3d} quadros em {len(blocos)} bloco(s): {len(escolhidos)} para a validação")
    return val


def juntar(export, sessoes, destino, val_sessao=0.0):
    """Export do painel + sessões → um dataset só. As sessões entram no treino e, com val_sessao > 0, uma parte delas (por
    blocos de tempo) vai para images/val_sessao, somada à validação; data_sessao.yaml mede só nessa parte (a câmera da sessão)."""
    export = Path(export).expanduser(); destino = Path(destino).expanduser(); sessoes = Path(sessoes).expanduser()
    if export.is_file():
        tmp = Path(tempfile.mkdtemp(prefix="export_"))
        with zipfile.ZipFile(export) as z:
            z.extractall(tmp)
        export = next(p for p in tmp.rglob("data.yaml")).parent
    if destino.exists():
        shutil.rmtree(destino)
    shutil.copytree(export, destino)
    val = separar_validacao(sessoes, val_sessao)
    for p in ("images/val_sessao", "labels/val_sessao"):
        (destino / p).mkdir(parents=True, exist_ok=True)
    n = nv = 0
    for img in (sessoes / "images/train").glob("*.jpg"):
        lab = sessoes / "labels/train" / f"{img.stem}.txt"
        if lab.exists():
            parte = "val_sessao" if img.stem in val else "train"
            shutil.copy(img, destino / "images" / parte / img.name); shutil.copy(lab, destino / "labels" / parte / lab.name)
            if parte == "train":
                n += 1
            else:
                nv += 1
    y = destino / "data.yaml"
    txt = re.sub(r"^path:.*$", f"path: {destino.resolve().as_posix()}", y.read_text(encoding="utf-8"), flags=re.M)
    if nv:
        txt = re.sub(r"^val:.*$", "val: [images/val, images/val_sessao]", txt, flags=re.M)
    extras = 0
    if (sessoes / "produtos.csv").exists():      # produtos cadastrados no Mac (produtos_extra.csv) que o export não conhece
        import yaml
        nomes = {int(k): str(v) for k, v in (yaml.safe_load(txt).get("names") or {}).items()}
        with open(sessoes / "produtos.csv", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f, delimiter=";"):
                i = int(r["indice"])
                if i in nomes and nomes[i] != r["nome"]:
                    print(f"  aviso: índice {i} é {nomes[i]!r} no export e {r['nome']!r} na sessão; fica o do export")
                elif i not in nomes:
                    nomes[i] = r["nome"]; extras += 1
        if extras:
            bloco = "names:\n" + "\n".join(f"  {i}: {json.dumps(nomes[i], ensure_ascii=False)}" for i in sorted(nomes)) + "\n"
            txt = re.sub(r"^names:\n(?:[ \t]+.*\n?)*", bloco, txt, flags=re.M)
            shutil.copy(sessoes / "produtos.csv", destino / "produtos.csv")
    y.write_text(txt, encoding="utf-8")
    if nv:
        (destino / "data_sessao.yaml").write_text(re.sub(r"^val:.*$", "val: images/val_sessao", txt, flags=re.M), encoding="utf-8")
    print(f"{n} fotos de sessão somadas ao treino e {nv} à validação em {destino} ({extras} produto(s) só da sessão; "
          f"data_sessao.yaml mede só a parte da sessão)")


# ---------------------------------------------------------------- janela
class Janela:
    def __init__(self, nome, largura_max=1280):
        self.nome = nome; self.largura_max = largura_max; self.escala = 1.0
        self.inicio = None; self.atual = None; self.caixa_nova = None
        cv2.namedWindow(nome, cv2.WINDOW_AUTOSIZE)
        cv2.setMouseCallback(nome, self._mouse)

    def _mouse(self, ev, x, y, flags, _):
        x, y = int(x / self.escala), int(y / self.escala)
        if ev == cv2.EVENT_LBUTTONDOWN:
            self.inicio, self.atual = (x, y), (x, y)
        elif ev == cv2.EVENT_MOUSEMOVE and self.inicio:
            self.atual = (x, y)
        elif ev == cv2.EVENT_LBUTTONUP and self.inicio:
            (x0, y0), (x1, y1) = self.inicio, (x, y)
            self.inicio = self.atual = None
            if abs(x1 - x0) > 6 and abs(y1 - y0) > 6:
                self.caixa_nova = (min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))

    def mostrar(self, quadro, caixa, perdeu, texto, rodape):
        H, W = quadro.shape[:2]
        self.escala = min(1.0, self.largura_max / W)
        tela = quadro.copy()
        if caixa:
            x, y, w, h = map(int, caixa)
            cv2.rectangle(tela, (x, y), (x + w, y + h), COR_PERDEU if perdeu else COR_OK, 3)
        if self.inicio and self.atual:
            cv2.rectangle(tela, self.inicio, self.atual, (255, 200, 0), 2)
        if self.escala < 1:
            tela = cv2.resize(tela, (int(W * self.escala), int(H * self.escala)))
        th = tela.shape[0]
        for i, t in enumerate(texto):
            cv2.putText(tela, t, (12, 30 + 28 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 0), 4)
            cv2.putText(tela, t, (12, 30 + 28 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.75, COR_TEXTO, 2)
        cv2.putText(tela, rodape, (12, th - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3)
        cv2.putText(tela, rodape, (12, th - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1)
        cv2.imshow(self.nome, tela)
        return cv2.waitKey(1) & 0xFF


# ---------------------------------------------------------------- principal
def main():
    ap = argparse.ArgumentParser(description="Sessão de fotos para a IA dos produtos")
    f = ap.add_mutually_exclusive_group()
    f.add_argument("--camera", help="IP da câmera na rede da loja (ex.: 192.168.18.229)")
    f.add_argument("--webcam", type=int, help="índice da webcam (0 = a do Mac)")
    f.add_argument("--video", help="arquivo de vídeo")
    ap.add_argument("--juntar", nargs=2, metavar=("EXPORT", "DESTINO"), help="junta o export do painel com as sessões num dataset só")
    ap.add_argument("--val-sessao", type=float, default=0.0, help="fração dos quadros de cada produto da sessão para a validação (padrão 0: sessão é só treino)")
    ap.add_argument("--senha-arquivo", help="arquivo com a senha das câmeras (padrão: app/senha_teste.txt)")
    ap.add_argument("--sub", type=int, default=0, help="0 = stream principal 1080p, 1 = leve")
    ap.add_argument("--produtos", default=str(AQUI / "dados" / "dataset_yolo.zip"), help="export (zip/pasta) ou produtos.csv")
    ap.add_argument("--saida", default=str(AQUI / "sessoes"), help="pasta da captura (padrão rede_neural/sessoes, fora de dados/)")
    ap.add_argument("--extras", default=str(EXTRA_PADRAO), help="produtos cadastrados no Mac, fora do export (produtos_extra.csv)")
    ap.add_argument("--produto", type=int, help="índice do produto para começar")
    ap.add_argument("--cada", type=float, default=0.5, help="segundos entre quadros salvos")
    ap.add_argument("--rastreador", choices=("vit", "mil"), default="vit")
    ap.add_argument("--score-min", type=float, default=0.3, help="confiança mínima do rastreador vit para considerar que achou")
    ap.add_argument("--caixa", help="x,y,w,h inicial em pixels (com --sem-janela)")
    ap.add_argument("--sem-janela", action="store_true", help="roda sem janela, gravando desde o início (teste / vídeo)")
    ap.add_argument("--max", type=int, default=0, help="para depois de N quadros salvos (0 = sem limite)")
    a = ap.parse_args()

    if a.juntar:
        juntar(a.juntar[0], a.saida, a.juntar[1], a.val_sessao); return
    prods = ler_produtos(a.produtos) + ler_extras(a.extras)[0]
    nomes = {i: n for i, n, _, _ in prods}
    if a.camera:
        fonte, cam, ao_vivo = url_camera(a.camera, a.senha_arquivo, a.sub), a.camera.split(".")[-1], True
    elif a.video:
        fonte, cam, ao_vivo = a.video, re.sub(r"\W+", "", Path(a.video).stem)[:12] or "video", False
    else:
        fonte, cam, ao_vivo = (a.webcam or 0), "mac", True
    produto = a.produto if a.produto in nomes else (escolher_produto(prods) if not a.sem_janela else sys.exit("--sem-janela precisa de --produto"))
    sessao = Sessao(a.saida, prods, cam)
    leitor = Leitor(fonte, ao_vivo)
    janela = None if a.sem_janela else Janela("Sessão de fotos — IA dos produtos")

    rastreador, caixa, perdeu, gravando = None, None, False, a.sem_janela
    if a.caixa:
        caixa = tuple(int(v) for v in a.caixa.split(","))
    n_produto, ultimo_salvo, t_ini = 0, 0.0, time.time()
    print(f"produto: {produto} {nomes[produto]} | fonte: {'câmera ' + cam if a.camera else fonte} | saída: {sessao.raiz}")
    if janela:
        print("desenhe a caixa em volta do produto com o mouse; ESPAÇO grava/pausa; R redesenha; P troca o produto; S salva agora; Q sai")

    while True:
        quadro = leitor.ler()
        if quadro is None:
            if leitor.fim:
                break
            continue
        if caixa and rastreador is None:
            rastreador = novo_rastreador(a.rastreador); rastreador.init(quadro, tuple(int(v) for v in caixa)); perdeu = False
        elif rastreador is not None:
            ok, nova = rastreador.update(quadro)
            score = rastreador.getTrackingScore() if a.rastreador == "vit" else (1.0 if ok else 0.0)
            if ok and score >= a.score_min and nova[2] > 4 and nova[3] > 4:
                caixa, perdeu = tuple(int(v) for v in nova), False
            else:
                perdeu = True
        agora = time.time() if ao_vivo else leitor.lidos / leitor.fps       # em arquivo, conta o tempo do vídeo
        if gravando and caixa and not perdeu and agora - ultimo_salvo >= a.cada and not sessao.parecido_com_ultimo(quadro, caixa):
            if sessao.salvar(quadro, produto, caixa, nomes[produto]):
                ultimo_salvo = agora; n_produto += 1
                if a.sem_janela:
                    print(f"  salvo {sessao.n}: {nomes[produto]} caixa {caixa}", flush=True)
        if a.max and sessao.n >= a.max:
            break
        if janela is None:
            continue
        estado = "GRAVANDO" if gravando else "pausado (ESPAÇO grava)"
        if not caixa:
            estado = "desenhe a caixa em volta do produto"
        elif perdeu:
            estado = "PERDI O PRODUTO: mostre de novo ou aperte R"
        texto = [f"{produto}: {nomes[produto]}", f"{estado}  |  salvos: {n_produto} deste produto, {sessao.n} na sessao"]
        k = janela.mostrar(quadro, caixa, perdeu, texto, "ESPACO gravar/pausar   R redesenhar   P produto   S salvar agora   Q sair")
        if janela.caixa_nova:
            caixa, rastreador, janela.caixa_nova = janela.caixa_nova, None, None
        if k in (ord("q"), ord("Q"), 27):
            break
        elif k == ord(" "):
            gravando = not gravando
        elif k in (ord("r"), ord("R")):
            caixa, rastreador, perdeu = None, None, False
        elif k in (ord("s"), ord("S")) and caixa:
            if sessao.salvar(quadro, produto, caixa, nomes[produto]):
                n_produto += 1
        elif k in (ord("p"), ord("P")):
            produto = escolher_produto(prods, produto); n_produto = 0; gravando = False
    leitor.fim = True
    print(f"\nsessão encerrada: {sessao.n} quadros salvos em {sessao.raiz} ({(time.time() - t_ini) / 60:.1f} min). "
          f"Para treinar: sessao_fotos.py --juntar {a.produtos} dados/dataset_com_sessoes")
    if janela:
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
