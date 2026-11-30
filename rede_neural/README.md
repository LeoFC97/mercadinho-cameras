# Rede neural dos produtos — ponto de partida para continuar no Claude Code

Contexto para quem (pessoa ou Claude) for continuar a IA das câmeras do mercadinho a partir daqui.
Abra este repositório no Claude Code (no Mac, que é a máquina de treino) e peça: *"leia rede_neural/README.md e vamos continuar"*.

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
| Script de treino | `rede_neural/treinar.py` (+ `TREINO.md`) | roda no Mac (MPS), que é a máquina de treino, ou numa placa NVIDIA (CUDA); parâmetros fixos para comparar treinos; grava `resultado.json`, uma linha em `historico.csv` e o **`modelo_produtos.zip`** (ONNX + metadados) que vai para o servidor |
| **Medir de verdade** | `rede_neural/avaliar.py` + `recortes.py` | validação cruzada em 5 partes, estratificada por produto e por grupo (fotos da mesma câmera no mesmo intervalo de 5 min ficam juntas); avaliador próprio sempre na foto inteira, que compara **treino em foto inteira × treino em recortes** nas mesmas fotos; `treinos/avaliacoes/<data>_<nome>/resumo.md` |
| **Sessão de fotos** | `rede_neural/sessao_web.py` (página no navegador) e `rede_neural/sessao_fotos.py` (janela + terminal) | com o Mac na rede da loja, abre a câmera direto, você clica no produto, desenha a caixa uma vez e um rastreador segue o produto: quadros salvos já rotulados em `rede_neural/sessoes/` (fora de `dados/`), no formato do export, com miniaturas e contagem por produto; `sessao_fotos.py --juntar` gera em `dados/` o dataset export + sessões que o notebook e o `treinar.py` consomem |
| **Ver como a rede pensa** | `rede_neural/ver_rede.py` | gera **uma página HTML** (sem servidor) com as fotos de validação: mapas de ativação do backbone (P3/P4/P5, EigenCAM), calor das ~10 mil candidatas da cabeça, caixas finais contra a marcação (acertou / confundiu / não viu), pontuação por produto ao clicar numa caixa, Grad-CAM, curva de treino e a tabela da validação cruzada; `treinos/<treino>/ver_rede.html` |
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
  Ketchup Predilecta (14), Monster Ultra (13), H2OH Limoneto (12), Paçoquita (12). **19 produtos têm 1 ou 2 caixas**, e 10 só têm
  fotos de um mesmo instante (mesma câmera, mesmos minutos), o que não conta como exemplos independentes.
- **Os produtos são pequenos.** 184 caixas estão em fotos 640×480 (tiradas das gravações): lado maior mediano de **47 px**. As outras
  77 estão em fotos HD 1920×1080: **125 px**, que viram 62 px quando a foto é encolhida para 960 (o treino em recortes existe por isso).
  A área mediana de um produto é 0,4% da foto.
- Uma cópia desse export está no Mac do Leonardo (`~/Downloads/produtos_mercadinho_2026-11-04.zip`); o export atual sai do painel da loja.

### Primeiro treino real (28/11/2026, Mac M4 Max, 28 min)

`treinar.py` com os parâmetros padrão (`yolo11s`, 960 px, 100 épocas, 150 fotos de fundo): **mAP50 0,756, mAP50-95 0,375,
precisão 0,60, recall 0,70** na divisão do export (`treinos/2026-11-28_1209_real/`, com o `modelo_produtos.zip` de 32,7 MB).
O que aprendemos:

- A curva estagna na época 20–30 (mAP50 0,70 na época 20, 0,71 na 100): mais épocas não ajudam; o limite são os dados.
- Só 27 dos 45 produtos tinham caixa na validação do export (56 caixas no total): 18 produtos nem podiam ser avaliados, e uma
  diferença de 3 pontos entre dois treinos é ruído. Daí o `avaliar.py`.
- Nas fotos 640×480 a rede acha 1 ou 2 de cada 3 ou 4 produtos marcados; é de lá que vem o recall de 0,70.
- O export ONNX quadrado (960×960) perde umas 4 caixas fracas em relação ao `.pt`, que usa letterbox retangular: numa foto 16:9,
  43% dos pixels viram borda cinza. Exportar em 960×544 recupera isso sem custo (`detector.py` já trata altura e largura separadas).
- `detector.py` bate com o Ultralytics rodando o mesmo `.onnx` (45 de 47 caixas iguais; as 2 diferentes estão em 0,26 de confiança).

### Avaliação cruzada (28/11/2026, Mac M4 Max): o número honesto é 0,41, não 0,76

Duas rodadas do `avaliar.py` com as **mesmas 5 partes** (536 fotos, 261 caixas, 45 produtos; `yolo11s`, 960 px, 40 épocas):
`foto_inteira` (como o `treinar.py`) e `recortes_960` (janelas de 960 px com 50% de sobreposição no treino e na previsão).
Tudo em `treinos/avaliacoes/2026-11-28_*/resumo.md` (tabela por produto, confusões, partes) e `treinos/avaliacoes/historico.csv`.

| | foto inteira | recortes 960 |
|---|---|---|
| mAP50 (média ± desvio das 5 partes) | **0,406 ± 0,054** | 0,368 ± 0,062 |
| mAP50-95 | 0,219 ± 0,039 | 0,214 ± 0,039 |
| AP50 "tem produto" (sem distinguir qual) | 0,515 ± 0,077 | 0,435 ± 0,057 |
| mAP50 só dos 25 produtos com 5+ caixas (caixas juntas) | 0,288 | 0,264 |
| com conf ≥ 0,25: acertou / confundiu / não viu (261 caixas) | 43 (16%) / 26 (10%) / **192 (74%)** | 51 (20%) / 27 (10%) / 183 (70%) |
| alarmes falsos em fotos sem produto (de 348) | 22 (16 fotos) | 35 (30 fotos) |
| tempo de previsão por foto / treino total | 15 ms / 73 min | 40 ms / 140 min |

Separando pelo tamanho da foto (reanálise das previsões salvas, caixas das 5 partes juntas):

| fotos | caixas | modo | acertou | confundiu | não viu | alarmes em fotos de fundo |
|---|---|---|---|---|---|---|
| 640×480 (gravações) | 184 | foto inteira | 30 (16%) | 17 (9%) | 137 (74%) | 15 (9 de 234) |
| 640×480 (gravações) | 184 | recortes 960 | 32 (17%) | 17 (9%) | 135 (73%) | 15 (11 de 234) |
| 1920×1080 (ao vivo) | 77 | foto inteira | 13 (17%) | 9 (12%) | 55 (71%) | 7 (7 de 114) |
| 1920×1080 (ao vivo) | 77 | recortes 960 | 19 (25%) | 10 (13%) | 48 (62%) | 20 (19 de 114) |

O que isso diz:

- **O mAP50 0,76 do primeiro treino era otimista**: era uma divisão só, com 56 caixas de 27 produtos na validação, e produtos com
  caixa única caem com AP 0,995 ou 0 por sorte. Medido 5 vezes, com todos os produtos, o modelo acha o produto certo em **1 de cada 6
  caixas** e não vê 3 de cada 4. A diferença entre partes (desvio 0,05) é o tamanho do ruído: mudança menor que isso não é melhoria.
- **Recortes não resolveram.** Nas fotos HD, que eram o alvo, o treino em recortes acertou 6 caixas a mais (19 × 13) e deixou de ver
  7 a menos, mas com quase 3× mais alarmes falsos nas fotos de fundo (20 × 7) e AP50 menor; nas 640×480 (que seguem inteiras) nada
  mudou. No total, mAP50 0,37 × 0,41, dentro do ruído. E os produtos HD **não** vão pior que os pequenos na foto inteira (mAP50 por
  parte 0,51 × 0,44): o tamanho do produto não é o gargalo principal. O gargalo é a **quantidade de exemplos por produto**.
- Metade do erro é estrutural: 10 produtos (índices 9, 17, 20, 27, 29, 30, 31, 37, 40, 41) têm uma caixa só ou todas as fotos de um
  mesmo instante, então ficam **sem nenhum exemplo de treino** quando caem na validação, e o AP deles é zero por construção. Outros
  9 têm 2–4 caixas. Só 5 produtos passam de 12 caixas, e são eles que puxam o mAP (Coca 1,5 L 0,68, Ketchup 0,58, Schweppes 0,55,
  Guaraviton 0,96 com 7 caixas).
- As confusões (10%) são entre produtos de forma parecida (garrafas PET entre si, latas entre si, embalagens de massa) e são
  consistentes nas duas rodadas: um classificador de recorte em dois estágios atacaria exatamente isso, mas hoje "não viu" pesa 7× mais.
- Para a apresentação: reportar **0,41 ± 0,05** como o estado atual, com a tabela acertou / confundiu / não viu, e deixar claro que
  o limite é o conjunto de dados (261 caixas para 45 classes, mediana de 5 caixas por produto), não a arquitetura.

### Painel "como a rede pensa" (`ver_rede.py`, 28/11/2026)

Um detector não cabe num desenho de pesos (9 milhões deles); o que dá para mostrar é **a imagem que sai de cada etapa**. O
`ver_rede.py` roda o `.pt` nas fotos de validação e gera `treinos/<treino>/ver_rede.html`, uma página única que abre em qualquer
navegador, sem servidor nem `.venv`, pronta para a apresentação:

```
.venv/bin/python ver_rede.py treinos/2026-11-28_1209_real ~/Downloads/produtos_mercadinho_2026-11-04.zip   # ~1 min, ~8 MB
```

- **foto → backbone → cabeça → NMS → caixas**: a faixa no alto mostra os números da foto atual (posições pontuadas, quantas passam
  de 0,01, quantas sobram depois do NMS e acima do limiar), e o controle de limiar refaz acertou / confundiu / não viu / alarmes na hora.
- **Camadas sobre a foto**: calor das candidatas (onde a cabeça hesitou, mesmo abaixo do limiar: explica o "não viu"), ativação P3/P4/P5
  (EigenCAM: onde o backbone "acende"), Grad-CAM da caixa escolhida (que pixels pesaram), e as candidatas antes do NMS.
- **Saída da rede**: ao clicar numa caixa, as 5 pontuações mais altas (é o neurônio de saída, só que com 45 produtos); ao clicar numa
  marcação não vista, o que a melhor posição da cabeça pontuou ali e por que ficou abaixo do limiar. Explica o "confundiu".
- Embaixo, a curva de treino por época (`run/results.csv`) e a tabela de todas as rodadas do `avaliar.py`.
- Opções: `--fotos 40 --fundo 6` (quantas fotos), `--conf-min 0.05` (candidatas guardadas), `--cam 3` (Grad-CAM das N caixas mais
  confiantes por foto), `--saida`. Teclas: ← → foto, C candidatas, M marcação, 0–5 camada.

## Como a rede chega à loja (fluxo completo, já implementado)

```
aba IA → Exportar ──► dataset_yolo.zip ──► rede_neural/treinar.py ou treino.ipynb (no Mac) ──► modelo_produtos.zip
                                                                                        │
aba IA → Modelo → "Instalar IA no servidor" (uma vez: numpy + onnxruntime)              │
aba IA → Modelo → "Enviar modelo"  ◄────────────────────────────────────────────────────┘
        │
        ├─► tela Rotular: ✨ Sugerir caixas (pré-rotulagem; atalho A; "sugerir ao abrir")
        └─► reconhecer.py: avistamentos nas gravações ──► aba Modelo: produto visto ✗ sem venda / ✔ paga ──► ▶ Ver na Revisão
```

## Próximos passos sugeridos

O foco agora é a **qualidade da rede** (inclusive para a apresentação do mestrado); a loja vem depois. A avaliação cruzada
fechou o diagnóstico: o limite são os dados (poucas caixas por produto), não a rede nem o tamanho do produto na foto.

1. **Toda comparação passa pelo `avaliar.py`** (mesmas partes, `--partes-de treinos/avaliacoes/2026-11-28_foto_inteira/partes.json`):
   a referência é **mAP50 0,406 ± 0,054**, 43 acertos em 261 caixas. Mudança menor que o desvio é ruído. Reportar média ± desvio,
   o mAP dos produtos com 5+ caixas e a divisão acertou / confundiu / não viu.
2. **Mais exemplos por produto, primeiro os que têm 1–4 caixas** (19 produtos): é o que move o número. Dois caminhos que se somam:
   - **Colagem** (copy-paste augmentation): recortar as caixas já marcadas e colá-las em fotos de fundo reais, na região das
     prateleiras, variando escala, brilho, leve rotação e desfoque; medir com o `avaliar.py` (colar só com fotos da parte de treino,
     nunca com as de validação). Fotos de produto da internet (Open Food Facts devolve pelo código de barras) entram aqui, mas o
     catálogo precisa ter os códigos preenchidos (hoje `produtos.csv` está sem nenhum).
   - **Sessão de fotos nas câmeras** (`sessao_web.py` no navegador, `sessao_fotos.py` no terminal; prontos): o Mac na loja, direto na câmera, caixa desenhada uma vez e o
     rastreador segue; dezenas de quadros por minuto e por produto. Começar pelos 19 produtos com 1–4 caixas, em 2–3 câmeras e
     horários diferentes. Medir com `--juntar` + `avaliar.py`, lembrando que quadros da mesma sessão valem menos que fotos de clientes.
3. **Dois estágios** (detector de uma classe "produto" + classificador do recorte por similaridade de embeddings) só depois de 2:
   hoje "não viu" (74%) pesa 7× mais que "confundiu" (10%), e o AP50 "tem produto" de 0,52 mostra que nem o detector de uma classe
   está pronto. Vale quando o sortimento mudar toda semana, porque produto novo entra sem retreinar.
4. **Recortes ficam na gaveta**: `recortes.py` está pronto e testado, mas com estes dados não ganhou (mais alarmes falsos nas fotos HD
   de fundo). Reavaliar quando houver mais fotos HD rotuladas. O export retangular 960×544 segue como ajuste barato a testar.
5. **Depois, a loja**: push do código, "Instalar IA no servidor", enviar o `modelo_produtos.zip`; medir em `logs/reconhecer.log` o
   custo no notebook Juliana (se atrasar: `IA_FPS` 0,5, `IA_LARGURA` 1280 ou `--modelo yolo11n.pt`); e a ocorrência direto do
   avistamento sem venda, juntando prateleiras (`produtos_vistos`) + avistamentos numa lista única.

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
- `rede_neural/avaliar.py` — validação cruzada estratificada e o avaliador (mAP, "tem produto", acertou/confundiu/não viu);
  `rede_neural/recortes.py` — janelas de 960 px para treinar e prever em tamanho natural.
- `rede_neural/sessao_web.py` — sessão de fotos no navegador (câmera ao vivo, lista de produtos com contagens, caixa pelo mouse, rastreador, miniaturas).
- `rede_neural/sessao_fotos.py` — a mesma sessão numa janela do OpenCV, pelo terminal; e o `--juntar` (export + sessões → dataset em `dados/`).
- `rede_neural/ver_rede.py` — painel "como a rede pensa" (HTML único: ativações, calor das candidatas, Grad-CAM, pontuação por produto).
- `app/detector.py` — a rede no servidor (ONNX Runtime + numpy; `python detector.py dados/ia/modelo foto.jpg` testa numa foto ou vídeo).
- `app/reconhecer.py` — avistamentos nas gravações (`--uma-vez` roda um ciclo só, para testar).
- `app/instalar_ia.py` — instalação de numpy + onnxruntime no Python embutido.
