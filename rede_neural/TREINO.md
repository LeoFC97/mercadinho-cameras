# Treino da IA dos produtos (no Mac)

O Mac com Apple Silicon é a máquina de treino. Um PC com placa NVIDIA (CUDA) também serve, se um dia for preciso.

1. Na aba **IA** do painel, clique em **Exportar pacote** e baixe o `dataset_yolo.zip`. Salve em `rede_neural/dados/` (pasta fora do Git).
2. Prepare o ambiente uma vez, dentro de `rede_neural/`: `uv venv --python 3.12 .venv` e
   `uv pip install --python .venv/bin/python ultralytics onnx onnxslim onnxruntime ipykernel jupyterlab pandas matplotlib pyyaml`.
   (No PC com CUDA: instale antes o PyTorch com CUDA, https://pytorch.org, e depois o mesmo `pip install`.)
3. Rode (aceita o `.zip` direto ou a pasta descompactada):

   ```
   .venv/bin/python treinar.py dados/dataset_yolo.zip treinos/2026-11-28_real
   ```

   Parâmetros fixos por padrão (100 épocas, até 150 fotos sem produto, `yolo11s.pt`, imagem 960 px, lote 16 no Mac), para que
   treinos futuros, com mais fotos, sejam comparáveis. Uns 30 min no M4 Max. Cada treino acrescenta uma linha em `treinos/historico.csv`.
   Opções: `--epocas`, `--fundo`, `--modelo`, `--imgsz`, `--batch`; `--perfil teste` (modelo pequeno, 640 px, 10 épocas) só
   confere se tudo funciona.

4. Resultado: `resultado.json` (mAP por produto), `run/weights/best.pt` (o modelo), `previsoes/` (fotos de validação com as caixas)
   e **`modelo_produtos.zip`** (`modelo.onnx` + `modelo.json`): é este arquivo que o servidor usa.

5. Pôr em uso na loja: aba **IA → Modelo** do painel → **Enviar modelo** (ou `--enviar http://100.117.219.7:8099` no `treinar.py`,
   pelo Tailscale). Na primeira vez, clique antes em **Instalar IA no servidor** na mesma aba: o supervisor instala numpy + onnxruntime
   no Python embutido (alguns minutos) e reinicia o painel. Depois disso a tela Rotular ganha **✨ Sugerir caixas** e o `reconhecer.py`
   passa a anotar os produtos vistos nas gravações.

O que olhar: **mAP50** (0 a 1; acima de 0,7 já é bom) e o `por_classe` — produtos com menos de ~20 marcações
costumam ficar perto de zero; é aí que vale tirar mais fotos. Para comparar experimentos de verdade, use o `avaliar.py` abaixo.

## Mais fotos por produto: sessão de fotos nas câmeras (`sessao_web.py`)

Com o Mac na rede da loja, a sessão de fotos roda numa página no navegador, sem precisar do servidor da loja: você escolhe a
câmera, clica no produto na lista, mostra o produto à câmera e desenha a caixa com o mouse; a caixa fica fixa onde foi desenhada
(R redesenha; `--rastreador vit` liga um rastreador que segue o produto). Cada toque na barra de espaço salva o quadro inteiro já
rotulado, no formato do export e com os mesmos índices de produto:

```
.venv/bin/python sessao_web.py                  # abre http://localhost:8787; senha das câmeras em app/senha_teste.txt
.venv/bin/python sessao_web.py --webcam 0       # testa em casa com a webcam do Mac (--video trecho.mp4 testa com um vídeo)
.venv/bin/python sessao_fotos.py --juntar dados/dataset_yolo.zip dados/dataset_com_sessoes   # export + sessões, para treinar
```

- Na página: a lista de câmeras vem de `app/cameras_conhecidas.json` (ou digite o IP, ou uma URL `rtsp://` completa; **Procurar câmeras**
  varre a rede, uns 2 min, e a lista se atualiza sozinha);
  a lista de produtos mostra quantas caixas cada um tem no export e na sessão, com os de menos fotos primeiro (em amarelo os com menos
  de 10); arrastar o mouse desenha a caixa; **espaço** (ou S) tira uma foto, o quadro inteiro já rotulado; **Redesenhar** (R);
  **Gravar contínuo** salva sozinho a cada ½ s, para quem preferir; trocar de
  produto pausa a gravação. Borda vermelha = o rastreador perdeu o produto: mostre de novo ou redesenhe. As miniaturas embaixo
  mostram o que foi salvo (ficam de uma vez para a outra) e o ✕ apaga um quadro que saiu ruim. Na primeira vez o modelo do rastreador
  (1,3 MB) é baixado; sem internet ele cai para o rastreador MIL, mais fraco, e avisa.
- Produtos que o export não conhece ficam em `rede_neural/produtos_extra.csv` (índices seguem os do export, a partir de 45; com
  código de barras, categoria e unidades vendidas em 3 meses, da planilha "produtos vendidos" do market4u, 30/11/2026: os 61 mais
  vendidos fora do export). O campo **cadastrar produto novo** da página acrescenta um e já o seleciona; use o nome exatamente como no
  market4u, para casar depois com o cadastro do painel. O `--juntar` leva esses nomes para o `data.yaml` do dataset final.
- As câmeras trocam de IP pelo DHCP (duas listas diferentes numa hora em 30/11). A página varre a porta 554 da rede ao abrir e a
  cada minuto; as que respondem aparecem primeiro na lista. Reservar IP fixo no roteador resolve de vez.
- `sessao_fotos.py --camera 192.168.18.229` faz o mesmo numa janela do OpenCV, com o produto escolhido por número no terminal.
- Sai em `rede_neural/sessoes/` (`images/`, `labels/`, `data.yaml`, `produtos.csv`, `sessoes.csv` com o registro), de propósito
  fora de `dados/`: o notebook e o `treinar.py` só leem datasets prontos em `dados/`, nunca a captura. O `--juntar` é a ponte: gera um
  dataset novo em `dados/` (export + sessões), e é esse que se aponta em `DATASET`. O nome dos arquivos
  (`data-hora-cam_XXX`) faz o `avaliar.py` manter os quadros da mesma sessão na mesma parte. Quadros repetidos (mesma caixa e
  mesma imagem) não são salvos. `--cada` muda o intervalo; `--rastreador mil` dispensa o modelo (o padrão `vit` baixa 1,3 MB uma vez).
- **Decisão de 30/11/2026: só a câmera do caixa** (MAC `98:e5:5b:96:e7:c7`, IP 192.168.18.240 naquele dia; o IP muda, então confira pela imagem do balcão). A primeira sessão (130 quadros, 10 produtos, produto parado no balcão, 50 a 200 px de
  1920) não mexeu no mAP: quadros do mesmo ponto são quase a mesma foto repetida. Protocolo que rende nessa câmera: produto **perto
  da câmera** (erguer em direção a ela, ocupar pelo menos 200 px), **na mão como o cliente segura**, em vários pontos do balcão e
  da esteira, com fundo variando (sacola, outros produtos, mão do caixa), em horários diferentes (luz muda). 20 quadros bem
  diferentes por produto valem mais que 100 iguais. Começar pelos produtos que já têm caixa na validação e vão mal.
- As fotos da sessão são **só treino** (decisão de 30/11): a validação vem de fotos avulsas, tiradas à parte. Opcionalmente,
  `--val-sessao 0.25` separa essa fração dos quadros de cada produto para a validação, por blocos de tempo (o
  último bloco de cada produto; produto com um bloco só cede o fim dele, que vale menos por ser parecido com o treino). Saem em
  `images/val_sessao`; o `data.yaml` valida export + sessão e o `data_sessao.yaml` mede só a câmera da sessão:
  `yolo val model=treinos/<treino>/run/weights/best.pt data=dados/dataset_com_sessoes/data_sessao.yaml imgsz=960`. Para a
  parte da sessão medir de verdade, fotografe cada produto em **duas ou mais rodadas separadas por mais de 1 min** (outro ponto,
  outra hora): a última rodada vira validação. Quadros de uma sessão são parecidos entre si e valem menos que fotos de clientes
  diferentes.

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
No Mac (MPS) e numa placa NVIDIA ele usa sozinho o perfil **completo** (`yolo11s`, 960 px, 100 épocas, os mesmos parâmetros do
`treinar.py`); o perfil **teste** (`yolo11n`, 640 px, 10 épocas, só para ver se funciona) é o padrão sem placa de vídeo, ou
descomentando `PERFIL = "teste"` na célula de configuração.

1. Salve o `dataset_yolo.zip` exportado em `rede_neural/dados/` (pasta fora do Git). Outro caminho ou nome: variável de ambiente `DATASET`.
2. Prepare o ambiente como no passo 2 acima (o mesmo `.venv`).
3. Abra com `.venv/bin/jupyter lab treino.ipynb` (ou no Cursor / VS Code, escolhendo o Python do `.venv`) e rode as células em ordem.
   O notebook só treina e avalia: lê o dataset apontado em `DATASET` (em `dados/`) e, na última parte, fotos avulsas em
   `dados/fotos_teste/`. Nada de gerar fotos aqui; isso é dos scripts (`sessao_web.py`, `sessao_fotos.py` e companhia), que entregam um dataset novo em `dados/`.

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
