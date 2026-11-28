# Treino da IA dos produtos (PC com placa de vídeo)

1. Na aba **IA** do painel, clique em **Exportar pacote** e baixe o `dataset_yolo.zip`.
2. Descompacte numa pasta, por exemplo `C:\ia\dataset`.
3. Instale o Python 3.11/3.12, o PyTorch com CUDA (https://pytorch.org, escolha Windows + CUDA) e depois
   `pip install ultralytics onnx onnxslim onnxruntime`. (No Mac com Apple Silicon também funciona, pela MPS, só que mais devagar:
   veja "Pelo notebook" abaixo para montar o `.venv`.)
4. Rode (aceita o `.zip` direto ou a pasta descompactada):

   ```
   python treinar.py C:\ia\dataset_yolo.zip C:\ia\treinos\2026-11-04
   ```

   Parâmetros fixos por padrão (100 épocas, até 150 fotos sem produto, `yolo11s.pt`, imagem 960 px), para que
   treinos futuros, com mais fotos, sejam comparáveis. Cada treino acrescenta uma linha em `C:\ia\treinos\historico.csv`.
   Opções: `--epocas`, `--fundo`, `--modelo`, `--imgsz`, `--batch`; `--perfil teste` (modelo pequeno, 640 px, 10 épocas) só
   confere se tudo funciona.

5. Resultado: `resultado.json` (mAP por produto), `run\weights\best.pt` (o modelo), `previsoes\` (fotos de validação com as caixas)
   e **`modelo_produtos.zip`** (`modelo.onnx` + `modelo.json`): é este arquivo que o servidor usa.

6. Pôr em uso na loja: aba **IA → Modelo** do painel → **Enviar modelo** (ou `--enviar http://100.117.219.7:8099` no `treinar.py`,
   pelo Tailscale). Na primeira vez, clique antes em **Instalar IA no servidor** na mesma aba: o supervisor instala numpy + onnxruntime
   no Python embutido (alguns minutos) e reinicia o painel. Depois disso a tela Rotular ganha **✨ Sugerir caixas** e o `reconhecer.py`
   passa a anotar os produtos vistos nas gravações.

O que olhar: **mAP50** (0 a 1; acima de 0,7 já é bom) e o `por_classe` — produtos com menos de ~20 marcações
costumam ficar perto de zero; é aí que vale tirar mais fotos.

## Medir de verdade: validação cruzada (`avaliar.py`)

A divisão treino/validação do export é um sorteio por foto: com poucas caixas, muitos produtos ficam sem nenhuma na validação e a
métrica de um treino só não serve para comparar experimentos. O `avaliar.py` junta todas as fotos, divide em **5 partes** de forma
estratificada por produto e **sem separar fotos do mesmo grupo** (mesma câmera, mesmo intervalo de 5 min: são quase iguais),
treina 5 vezes e mede com um avaliador próprio, sempre na foto inteira:

```
python avaliar.py dataset_yolo.zip treinos/avaliacoes/<data>_foto_inteira --nome foto_inteira
python avaliar.py dataset_yolo.zip treinos/avaliacoes/<data>_recortes_960 --nome recortes_960 --modo recortes \
       --partes-de treinos/avaliacoes/<data>_foto_inteira/partes.json
```

- Padrão: 40 épocas (a curva estagna antes disso), `yolo11s.pt`, 960 px, até 150 fotos de fundo por treino; mesmo dataset + mesma
  `--semente` = mesmas partes, e `--partes-de` força a divisão de outra rodada, para comparar caixa a caixa.
- `--modo recortes` treina e prevê em janelas de `--lado` px (960) com `--sobreposicao` 0,5, pelo `recortes.py`: a foto HD não é
  encolhida e o produto fica no tamanho natural. Fotos menores que a janela seguem inteiras.
- Sai em `resumo.md` (pronto para colar num relatório): média ± desvio entre as partes de mAP50, mAP50-95, AP50 "tem produto" (sem
  distinguir qual), precisão e recall com confiança ≥ 0,25; com todas as caixas juntas, quanto a rede **acertou**, **confundiu o
  produto** ou **não viu**, os alarmes falsos em fotos sem produto, a tabela por produto com o número de caixas e as confusões mais
  comuns. `resumo.json` tem tudo em números; `parte_<k>/previsoes.json` guarda as previsões para reanalisar sem treinar de novo;
  `treinos/avaliacoes/historico.csv` ganha uma linha por rodada.
- A métrica usa o `last.pt` de cada parte (fim do treino), sem escolher época pela validação. Produtos com uma caixa só, ou com
  todas as fotos do mesmo instante, ficam sem exemplo de treino quando caem na validação: AP zero por construção; por isso o resumo
  também traz o mAP só dos produtos com 5 caixas ou mais.
- Custo medido no Mac M4 Max (28/11/2026): 1h13 a rodada em foto inteira e 2h20 em recortes. `--so-partes 0,1` roda só algumas partes e
  `--perfil teste` (2 épocas, `yolo11n`, 640 px) só confere se tudo funciona.

## Ver como a rede pensa (`ver_rede.py`)

```
python ver_rede.py treinos/<treino> dataset_yolo.zip        # gera treinos/<treino>/ver_rede.html (abre em qualquer navegador)
```

Página única com as fotos de validação: as caixas finais contra a marcação (verde acertou, laranja confundiu, vermelho alarme falso,
tracejado vermelho marcada e não vista), um controle de limiar, as camadas que dá para pôr sobre a foto (calor das candidatas da cabeça,
ativação P3/P4/P5 do backbone, Grad-CAM da caixa escolhida), a pontuação por produto ao clicar numa caixa, a curva de treino e a tabela
das avaliações cruzadas. Opções: `--fotos`, `--fundo`, `--conf-min`, `--cam`, `--saida`. Precisa do `.pt` (PyTorch), não do ONNX.

## Pelo notebook (`treino.ipynb`)

Faz o mesmo treino passo a passo, mostrando os dados, as marcações, o resultado por produto e as previsões lado a lado com as marcações.
Escolhe o perfil sozinho: **teste** no Mac (`yolo11n`, 640 px, 10 épocas, só para ver se funciona) e **completo** no PC com a RTX (`yolo11s`, 960 px, 100 épocas).

1. Salve o `dataset_yolo.zip` exportado em `rede_neural/dados/` (pasta fora do Git). Para testar sem o pacote de verdade, aponte `DATASET` para `dados/dataset_falso.zip`.
2. Prepare o ambiente dentro de `rede_neural/`:
   - Mac: `uv venv --python 3.12 .venv` e `uv pip install --python .venv/bin/python ultralytics ipykernel jupyterlab pandas matplotlib pyyaml`
   - PC com a RTX: PyTorch com CUDA (https://pytorch.org) e depois `pip install ultralytics ipykernel jupyterlab pandas matplotlib pyyaml`
3. Abra com `.venv/bin/jupyter lab treino.ipynb` (ou no VS Code, escolhendo o Python do `.venv`) e rode as células em ordem.

Os treinos ficam em `rede_neural/treinos/<data>_<perfil>/`, e o modelo é o `run/weights/best.pt`. A última célula gera o
`modelo_produtos.zip` desse treino (o mesmo que o `treinar.py` gera), para enviar na aba Modelo.

## No servidor

- Quem roda a rede é `app/detector.py`: ONNX Runtime no processador, só numpy + onnxruntime + ffmpeg (sem PyTorch). Para testar
  numa foto ou num trecho gravado: `python detector.py dados\ia\modelo foto.jpg` (no Mac, `rede_neural/.venv/bin/python app/detector.py
  rede_neural/treinos/<pasta>/modelo foto.jpg`). Mostra o produto, a confiança e o tempo por quadro.
- `app/reconhecer.py` roda sozinho (o supervisor sobe) e grava os avistamentos em `dados/ia/avistamentos/`. Ajustes no `gravador.env`:
  `IA_RECONHECER` (1/0), `IA_FPS` (1 quadro/s), `IA_CONF` (0,5), `IA_JUNTA_S` (20 s entre detecções do mesmo produto = um avistamento),
  `IA_THREADS` (2), `IA_MIN_M` (0,5: trecho mais parado que isso é pulado), `IA_LARGURA` (1920). O notebook da loja é fraco: se o
  `logs/reconhecer.log` mostrar atraso, baixe `IA_FPS` ou `IA_LARGURA`, ou treine com `--modelo yolo11n.pt`.
- Nada disso apaga gravação; o modelo e os avistamentos ficam em `dados/ia/` (protegidos da limpeza). Trocar o modelo manda o anterior
  para `dados/ia/lixeira/`.
