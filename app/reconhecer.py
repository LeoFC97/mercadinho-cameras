#!/usr/bin/env python3
# reconhecer.py — a rede neural nas gravações: lê os trechos com movimento e anota QUAL produto apareceu,
# quando e em que câmera ("avistamentos"), para cruzar com as vendas do market4u (produto visto sem venda).
#
#   dados/ia/modelo/                        a rede (modelo.onnx + modelo.json), enviada pela aba IA → Modelo
#   dados/ia/avistamentos/AAAA-MM-DD.json   avistamentos do dia: {id, cam, inicio, fim, n, conf, classe, nome, barras, zona, caixa, img}
#   dados/ia/avistamentos/img/              recorte do melhor quadro de cada avistamento (prova para o painel)
#   dados/ia/avistamentos/estado.json       até onde cada câmera já foi analisada
#
# Como funciona:
#   1. A cada ciclo pega os trechos novos de cada câmera (índice do gravador); trecho parado (m < IA_MIN_M) é pulado.
#   2. Decodifica IA_FPS quadros por segundo. Se a câmera tem zonas de prateleira (aba Prateleiras), a rede olha o
#      recorte de cada zona, com folga — o produto fica maior na imagem; senão olha o quadro inteiro.
#   3. Detecções do mesmo produto na mesma câmera com menos de IA_JUNTA_S segundos entre si viram um avistamento só,
#      guardando o quadro em que a rede teve mais certeza.
#
# Roda como processo próprio (o supervisor sobe), em prioridade baixa. Sem modelo ou sem numpy/onnxruntime, espera.
# Ajustes no gravador.env: IA_RECONHECER (1/0), IA_FPS (1), IA_CONF (0.5), IA_JUNTA_S (20), IA_THREADS (2),
#   IA_MIN_M (0.5, movimento mínimo do trecho), IA_LARGURA (1920, largura máxima para decodificar), IA_DESDE_H (3).
# Nada aqui apaga gravação; os dados ficam em dados/ia/ (protegidos da limpeza).
import os, sys, re, json, time, secrets, threading
from datetime import datetime, date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
REC = os.environ.get("REC_DIR") or os.path.join(HERE, "ui", "rec")
DADOS = os.environ.get("DADOS_DIR") or os.path.join(HERE, "dados")
MODELO = os.path.join(DADOS, "ia", "modelo")
AVD = os.path.join(DADOS, "ia", "avistamentos")
IMG = os.path.join(AVD, "img")
ESTADO = os.path.join(AVD, "estado.json")
LOGD = os.path.join(HERE, "logs")
ID_RE = re.compile(r"^[\w-]{1,64}$")

ATIVO = os.environ.get("IA_RECONHECER", "1") != "0"
FPS = float(os.environ.get("IA_FPS", "1"))
CONF = float(os.environ.get("IA_CONF", "0.5"))
JUNTA_S = float(os.environ.get("IA_JUNTA_S", "20"))
THREADS = int(float(os.environ.get("IA_THREADS", "2")))
MIN_M = float(os.environ.get("IA_MIN_M", "0.5"))
LARGURA = int(float(os.environ.get("IA_LARGURA", "1920")))
DESDE_H = float(os.environ.get("IA_DESDE_H", "3"))
FOLGA = 0.06            # folga em volta da zona (fração do quadro)
REGIAO_MIN = 0.3        # recorte nunca menor que isso (fração do quadro): a rede não gosta de recorte minúsculo

sys.path.insert(0, HERE)
import detector

_lock = threading.Lock()


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)
    try:
        os.makedirs(LOGD, exist_ok=True)
        with open(os.path.join(LOGD, "reconhecer.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _ler_json(p, padrao):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return padrao


def _gravar_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, p)


def avistamentos_dia(dia):
    return _ler_json(os.path.join(AVD, dia + ".json"), [])


def _regiao(z):
    """Retângulo (x0, y0, x1, y1, de 0 a 1) que envolve a zona, com folga e tamanho mínimo."""
    xs = [p[0] for p in z["pontos"]]; ys = [p[1] for p in z["pontos"]]
    x0, x1 = max(0.0, min(xs) - FOLGA), min(1.0, max(xs) + FOLGA)
    y0, y1 = max(0.0, min(ys) - FOLGA), min(1.0, max(ys) + FOLGA)
    for a, b, lim in ((x0, x1, "x"), (y0, y1, "y")):
        pass
    if x1 - x0 < REGIAO_MIN:
        c = (x0 + x1) / 2; x0, x1 = max(0.0, c - REGIAO_MIN / 2), min(1.0, c + REGIAO_MIN / 2)
    if y1 - y0 < REGIAO_MIN:
        c = (y0 + y1) / 2; y0, y1 = max(0.0, c - REGIAO_MIN / 2), min(1.0, c + REGIAO_MIN / 2)
    return x0, y0, x1, y1


class Reconhecedor:
    def __init__(self):
        self.det = None
        self.estado = _ler_json(ESTADO, {})
        self.abertos = {}            # (cam, índice da classe) -> avistamento em construção
        self.zonas, self._zonas_mt = {}, -1
        self._idx = {}
        self._avisou = None
        self.mapa, self._cat_mt = {}, -1       # índice da rede -> produto do catálogo (id, barras)

    def _catalogo(self):
        """Liga cada classe da rede ao produto do catálogo de hoje (dados/ia/classes.json): pelo id guardado no
        treino ou, se ele não existir mais (ou o treino não tinha produtos.csv), pelo nome."""
        p = os.path.join(DADOS, "ia", "classes.json")
        try:
            mt = os.path.getmtime(p)
        except OSError:
            mt = 0
        if mt == self._cat_mt and self.mapa:
            return
        self._cat_mt = mt
        cls = _ler_json(p, []) if mt else []
        por_id = {c["id"]: c for c in cls}
        por_nome = {c["nome"].strip().lower(): c for c in cls}
        self.mapa = {}
        for i, c in self.det.classes.items():
            cat = por_id.get(c.get("id")) or por_nome.get((c.get("nome") or "").strip().lower())
            self.mapa[i] = {"id": cat["id"] if cat else None, "barras": (cat or {}).get("barras") or c.get("barras", "")}

    # ---- modelo ----
    def _modelo(self):
        onnx = os.path.join(MODELO, "modelo.onnx")
        if not os.path.isfile(onnx) or not os.path.isfile(os.path.join(MODELO, "modelo.json")):
            if self.det is not None or self._avisou != "sem":
                log("sem modelo em uso: envie o modelo_produtos.zip na aba IA → Modelo do painel")
                self._avisou = "sem"
            self.det = None
            return None
        if self.det is None or self.det.mudou():
            try:
                self.det = detector.Detector(MODELO, threads=THREADS)
                self.mapa, self._cat_mt = {}, -1
                i = self.det.info
                log(f"modelo carregado: treinado em {i.get('treinado_em')}, {len(self.det.classes)} produto(s), "
                    f"entrada {self.det.W}x{self.det.H}, mAP50 {i.get('map50')}")
                self._avisou = None
            except Exception as e:
                if self._avisou != "erro":
                    log(f"não consegui carregar o modelo: {type(e).__name__}: {e}")
                    self._avisou = "erro"
                self.det = None
                time.sleep(20)
        return self.det

    # ---- zonas de prateleira (aba Prateleiras): a rede olha o recorte de cada uma ----
    def _recarregar_zonas(self):
        try:
            import prateleiras
            cfg = prateleiras.CFG
            mt = os.path.getmtime(cfg)
        except Exception:
            mt = 0
        if mt == self._zonas_mt:
            return
        self._zonas_mt = mt
        novas = {}
        if mt:
            try:
                import prateleiras
                for z in prateleiras.config().get("zonas", []):
                    try:
                        novas.setdefault(z["cam"], []).append((z.get("nome") or z.get("id"), _regiao(z)))
                    except Exception:
                        pass
            except Exception as e:
                log(f"zonas de prateleira indisponíveis: {e}")
        self.zonas = novas
        log(f"zonas: {sum(len(v) for v in novas.values())} em {len(novas)} câmera(s)" if novas else "sem zonas de prateleira: a rede olha o quadro inteiro")

    # ---- gravações ----
    def _cams(self):
        try:
            return sorted(n for n in os.listdir(REC) if ID_RE.match(n) and os.path.isdir(os.path.join(REC, n)))
        except OSError:
            return []

    def _indice(self, cam, dia):
        p = os.path.join(REC, cam, dia + ".json")
        try:
            mt = os.path.getmtime(p)
        except OSError:
            return {}
        c = self._idx.get(p)
        if not c or c[0] != mt:
            c = (mt, _ler_json(p, {}))
            self._idx[p] = c
        return c[1]

    def _segmentos_novos(self, cam):
        desde = float(self.estado.get(cam, time.time() - DESDE_H * 3600))
        segs = []
        hoje = date.today()
        for d in (hoje - timedelta(days=1), hoje):
            for f, v in self._indice(cam, d.strftime("%Y-%m-%d")).items():
                if v["t"] > desde + 0.5:
                    p = os.path.join(REC, cam, f)
                    if os.path.isfile(p):
                        segs.append((v["t"], v.get("d", 12), p, v.get("m", 99)))
        return sorted(segs)[:20]

    def ciclo(self):
        det = self._modelo()
        if det is None:
            return 0
        self._recarregar_zonas()
        self._catalogo()
        feitos = 0
        for cam in self._cams():
            for t0, dur, path, m in self._segmentos_novos(cam):
                self._fechar_antigos(cam, t0)
                if m >= MIN_M:
                    try:
                        self._trecho(det, cam, t0, path)
                    except Exception as e:
                        log(f"{cam} {os.path.basename(path)}: {type(e).__name__}: {e}")
                self.estado[cam] = t0
                feitos += 1
        if feitos:
            _gravar_json(ESTADO, self.estado)
        else:
            self._fechar_antigos(None, None)
        return feitos

    def _trecho(self, det, cam, t0, path):
        regioes = self.zonas.get(cam) or [(None, (0.0, 0.0, 1.0, 1.0))]
        for t, q in detector.quadros_video(path, fps=FPS, largura_max=LARGURA):
            tt = t0 + t
            for nome_zona, (x0, y0, x1, y1) in regioes:
                if nome_zona is None:
                    sub = q
                else:
                    sub, x0, y0, x1, y1 = detector.recorte(q, x0, y0, x1 - x0, y1 - y0)
                if sub.shape[0] < 16 or sub.shape[1] < 16:
                    continue
                for d in det.detectar(sub, conf=CONF):
                    caixa = {"x": round(x0 + d["x"] * (x1 - x0), 4), "y": round(y0 + d["y"] * (y1 - y0), 4),
                             "w": round(d["w"] * (x1 - x0), 4), "h": round(d["h"] * (y1 - y0), 4)}
                    self._registrar(cam, tt, d, caixa, nome_zona, q)

    # ---- avistamentos ----
    def _registrar(self, cam, t, d, caixa, zona, quadro):
        k = (cam, d["indice"])
        a = self.abertos.get(k)
        if a and t - a["fim"] <= JUNTA_S:
            a["fim"], a["n"] = t, a["n"] + 1
            if d["conf"] > a["conf"]:
                a.update(conf=d["conf"], caixa=caixa, zona=zona or a["zona"], _quadro=(t, quadro))
            a["_wall"] = time.time()
            return
        if a:
            self._fechar(k)
        cat = self.mapa.get(d["indice"]) or {}
        self.abertos[k] = {"cam": cam, "inicio": t, "fim": t, "n": 1, "conf": d["conf"], "classe": cat.get("id", d.get("id")),
                           "indice": d["indice"], "nome": d["nome"], "barras": cat.get("barras") or d.get("barras", ""), "zona": zona,
                           "caixa": caixa, "img": None, "_quadro": (t, quadro), "_wall": time.time()}

    def _fechar_antigos(self, cam, t_gravacao):
        """Fecha avistamentos sem continuação: pela hora da gravação (quando chega trecho novo) ou, parado o fluxo,
        por tempo real (1 min sem nada)."""
        for k in list(self.abertos):
            a = self.abertos[k]
            if cam is not None and k[0] == cam and t_gravacao is not None and t_gravacao - a["fim"] > JUNTA_S:
                self._fechar(k)
            elif cam is None and time.time() - a["_wall"] > 60:
                self._fechar(k)

    def _fechar(self, k):
        a = self.abertos.pop(k)
        t, q = a.pop("_quadro")
        a.pop("_wall", None)
        dia = datetime.fromtimestamp(a["inicio"]).strftime("%Y-%m-%d")
        a["id"] = datetime.fromtimestamp(a["inicio"]).strftime("%H%M%S") + "-" + secrets.token_hex(2)
        a["inicio"], a["fim"] = round(a["inicio"], 1), round(a["fim"], 1)
        a["conf"] = round(a["conf"], 3)
        try:
            c = a["caixa"]
            sub = detector.recorte(q, c["x"], c["y"], c["w"], c["h"], folga=0.12)[0]
            if sub.shape[1] > 480:
                sub = detector.redimensionar(sub, 480, max(2, int(round(sub.shape[0] * 480 / sub.shape[1]))))
            nome = f"{dia}_{a['id']}.jpg"
            if detector.salvar_jpeg(sub, os.path.join(IMG, nome)):
                a["img"] = nome
        except Exception as e:
            log(f"recorte do avistamento falhou: {e}")
        with _lock:
            lst = avistamentos_dia(dia)
            lst.append(a)
            _gravar_json(os.path.join(AVD, dia + ".json"), lst)
        log(f"{a['cam']} {datetime.fromtimestamp(a['inicio']):%H:%M:%S}: {a['nome']} {a['conf']:.0%} "
            f"({a['n']} quadro(s), {a['fim'] - a['inicio']:.0f} s{', zona ' + a['zona'] if a['zona'] else ''})")


def main():
    os.makedirs(IMG, exist_ok=True)
    if not ATIVO:
        log("reconhecimento desligado (IA_RECONHECER=0 no gravador.env)")
        while True:
            time.sleep(3600)
    ok, msg = detector.disponivel()
    while not ok:
        log(msg + " — instale pela aba IA → Modelo do painel; conferindo de novo em 1 min")
        time.sleep(60)
        ok, msg = detector.disponivel()
    log(f"reconhecedor de produtos: {FPS} quadro(s)/s, confiança mínima {CONF:.0%}, {THREADS} thread(s) · {msg}")
    r = Reconhecedor()
    while True:
        try:
            n = r.ciclo()
        except Exception as e:
            log(f"erro no ciclo: {type(e).__name__}: {e}")
            n = 0
        if "--uma-vez" in sys.argv:
            r._fechar_antigos(None, None)
            for k in list(r.abertos):
                r._fechar(k)
            return
        time.sleep(2 if n else 8)


if __name__ == "__main__":
    main()
