# Rede neural dos produtos — ponto de partida para continuar no Claude Code

Contexto para quem (pessoa ou Claude) for continuar a IA das câmeras do mercadinho a partir daqui.
Abra este repositório no Claude Code (de preferência no PC com a RTX) e peça: *"leia rede_neural/README.md e vamos continuar"*.

## Objetivo

Reconhecer **qual produto** a pessoa pega nas imagens das 5 câmeras da loja (market4u, Condomínio Mondrian Life),
para cruzar com as vendas do market4u e achar **retiradas sem venda** (furtos) revendo as gravações do passado.
A IA é só para identificar produtos — não é reconhecimento de pessoas.

## O que já existe (tudo neste repositório)

| Parte | Onde | Situação |
|---|---|---|
| Servidor 24h | notebook **Juliana** (Windows), `C:\MercadinhoCameras` | grava as 5 câmeras, painel em `http://100.117.219.7:8099` (Tailscale) |
| Câmeras | Intelbras iM3 C, só Wi‑Fi, 1920×1080 H.264 ~12–15 q/s | nomes fixos por MAC (`dados/cameras_mac.json`), hoje `cam_133…cam_139` |
| Gravações | `app/ui/rec/<cam>/AAAAMMDD_HHMMSS.mp4` (trechos de 12 s) + índice `AAAA-MM-DD.json` `{arquivo: {t, d, m}}` | por padrão grava o stream leve; `REC_STREAM=main` em `gravador.env` grava em HD |
| **Catálogo e fotos para a IA** | `app/ia.py` + aba **IA** do painel (`app/ui/ia.js`) | fotos ao vivo em HD ou tiradas das gravações (inclusive nos horários das vendas), marcação de caixas por produto, status pendente/rotulada/fundo |
| Dados da IA | `C:\MercadinhoCameras\dados\ia\` (fora do Git, **nunca apagado pela limpeza**) | `classes.json`, `imagens/`, `rotulos/<id>.json` (caixas x,y,w,h de 0 a 1), `lixeira/` |
| Exportação | aba IA → **Exportar pacote** (ou `GET /api/ia/exportar.zip` após `POST /api/ia/exportar`) | `dataset_yolo.zip`: formato YOLO/Ultralytics, `data.yaml`, `produtos.csv`, divisão fixa ~80/20 por hash do id da imagem |
| Script de treino | `rede_neural/treinar.py` (+ `TREINO.md`) | roda na RTX (CUDA), no Mac (MPS) ou no processador; parâmetros fixos para comparar treinos; grava `resultado.json`, uma linha em `historico.csv` e o **`modelo_produtos.zip`** (ONNX + metadados) que vai para o servidor |
| **A rede no servidor** | `app/detector.py` | roda o modelo ONNX só com **numpy + onnxruntime + ffmpeg** (sem PyTorch, cabe no Python embutido): letterbox, decodificação e NMS em numpy; conferido contra o Ultralytics (mesmas caixas, mesma classe, confiança ±0,08) |
| Instalação no servidor | `app/instalar_ia.py` (pedido `instalar_ia` ao supervisor) | traz o pip para o Python embutido e instala numpy + onnxruntime; botão na aba IA → **Modelo** |
| Modelo em uso | aba IA → **Modelo** (`app/ui/ia.js`) + `ia.py` (`receber_modelo`, `modelo_info`) | recebe o `modelo_produtos.zip` (`POST /api/ia/modelo`), mostra mAP, produtos e quais ainda existem no catálogo; `dados/ia/modelo/` |
| Pré-rotulagem | tela Rotular → **✨ Sugerir caixas** (`POST /api/ia/imagens/<id>/sugerir`) | a rede desenha as caixas na foto pendente; a pessoa confere, ajusta e salva (nada é salvo sozinho) |
| Reconhecimento nas gravações | `app/reconhecer.py` (o supervisor sobe, prioridade baixa) | lê os trechos com movimento, olha o **recorte de cada zona de prateleira** (ou o quadro inteiro), junta detecções em **avistamentos** (`dados/ia/avistamentos/<dia>.json` + recorte do melhor quadro); a aba Modelo cruza com as vendas (**✗ sem venda**) e os eventos de prateleira ganham `produtos_vistos` |
| Zonas de prateleira | `app/prateleiras.py` + aba Prateleiras | heurística sem IA: detecta mexida numa zona e qual item (retângulo) mudou, compara antes × depois |
| Vendas | `app/market4u.py` | o market4u pôs captcha no login; hoje as vendas entram **importando a planilha** exportada do market4u |

### Números do dataset (exportação de 04/11/2026)

- 536 imagens (423 treino / 113 validação), **45 produtos com marcação**, 261 caixas, 188 fotos com produto e 348 de fundo.
- A maioria dos produtos tem só **1–10 marcações** — pouco. Os com mais: Schweppes Citrus 1,5 L (19), Coca Sem Açúcar 1,5 L (15),
  Ketchup Predilecta (14), Monster Ultra (13), H2OH Limoneto (12), Paçoquita (12).
- Ainda **não houve nenhum treino de verdade** (o primeiro, preliminar, foi interrompido para rodar no PC com a RTX).

## Como a rede chega à loja (fluxo completo, já implementado)

```
aba IA → Exportar ──► dataset_yolo.zip ──► rede_neural/treinar.py (RTX ou Mac) ──► modelo_produtos.zip
                                                                                        │
aba IA → Modelo → "Instalar IA no servidor" (uma vez: numpy + onnxruntime)              │
aba IA → Modelo → "Enviar modelo"  ◄────────────────────────────────────────────────────┘
        │
        ├─► tela Rotular: ✨ Sugerir caixas (pré-rotulagem; atalho A; "sugerir ao abrir")
        └─► reconhecer.py: avistamentos nas gravações ──► aba Modelo: produto visto ✗ sem venda / ✔ paga ──► ▶ Ver na Revisão
```

## Próximos passos sugeridos

1. **Treino base de verdade** (ainda não houve): exportar o pacote mais recente e rodar
   `python rede_neural/treinar.py dataset_yolo.zip treinos/<data>` na RTX (ou no Mac, que agora funciona com MPS — mais lento).
   Padrão: `yolo11s.pt`, 960 px, 100 épocas, até 150 fotos de fundo. Guardar `historico.csv`. Enviar o `modelo_produtos.zip`
   pela aba Modelo (ou `--enviar http://100.117.219.7:8099`, pelo Tailscale).
2. **Mais dados onde importa**: meta de 100–150 caixas por produto, de câmeras e ângulos diferentes. Priorizar os produtos que mais vendem
   (Dashboard → Produtos / curva A). Com o primeiro modelo em uso, a pré-rotulagem acelera muito: "sugerir ao abrir" e só corrigir.
3. **Medir no servidor**: ver em `logs/reconhecer.log` quanto tempo cada trecho leva no notebook Juliana (CPU). Se atrasar,
   baixar `IA_FPS` (0,5), `IA_LARGURA` (1280) ou treinar um modelo menor (`--modelo yolo11n.pt`); subir `IA_THREADS` só se sobrar CPU.
4. **Recortes também no treino**: o `reconhecer.py` já olha o recorte das zonas na inferência; falta testar treinar com recortes
   das zonas (as zonas estão em `dados/prateleiras/config.json`) e/ou `imgsz` maior, e comparar o mAP no `historico.csv`.
5. **Ocorrência a partir do avistamento**: hoje o avistamento sem venda tem "Ver na Revisão"; o próximo passo é um botão que já
   abre a ocorrência com o clipe, e uma lista única "retiradas sem venda" juntando prateleiras (`produtos_vistos`) + avistamentos.

## Regras do projeto (não quebrar)

- **Nunca** commitar senha das câmeras ou segredos: `senha*.txt`, `chaves.txt`, `go2rtc.yaml`, `ui/config.js`, `gravador.env`, `dados/`.
- Fotos da IA, clipes e tudo em `dados/` **nunca** são apagados pela limpeza de disco (ela só mexe em `ui/rec/`).
- O notebook atualiza sozinho do GitHub a cada 10 min (`supervisor.py`); mudança só no painel não para a gravação,
  mas mudar `supervisor.py` reinicia tudo.
- Não mexer em exclusões do antivírus/Defender.
- Interface e textos em português, para quem não é técnico.

## Arquivos úteis para começar

- `app/ia.py` — formato dos rótulos e a exportação (`exportar()`, `COMO_TREINAR`).
- `app/ui/ia.js` — tela de catálogo/marcação.
- `app/prateleiras.py` — zonas e o analisador antes × depois.
- `app/gravador.py` — formato das gravações e índices.
- `rede_neural/treinar.py`, `rede_neural/TREINO.md` — treino, histórico e o `modelo_produtos.zip`.
- `app/detector.py` — a rede no servidor (ONNX Runtime + numpy; `python detector.py dados/ia/modelo foto.jpg` testa numa foto ou vídeo).
- `app/reconhecer.py` — avistamentos nas gravações (`--uma-vez` roda um ciclo só, para testar).
- `app/instalar_ia.py` — instalação de numpy + onnxruntime no Python embutido.
