# Câmeras do Mercadinho

Sistema de câmeras para as Intelbras **iM3 C** (Wi‑Fi) do mercadinho. Ele faz quatro coisas:

- junta todas as câmeras num **feed central** (go2rtc);
- mostra um **painel React** com o ao vivo, uma tela de **Revisão**, onde você volta no tempo com todas as câmeras sincronizadas, e uma tela **Disco**, para ver o espaço usado por dia/câmera e apagar gravações pelo próprio painel;
- **grava só quando há movimento**;
- permite **acesso remoto** via Tailscale.

Tudo roda num computador dedicado à loja, ligado 24/7 (Windows ou Linux), sem depender de nuvem.

```
câmeras (RTSP, Wi-Fi) ──► go2rtc :1984 / :8554 ──► painel  http://<servidor>:8099
                                    │                 ├─ Ao vivo (WebRTC/MSE)
                                    └──► ffmpeg ──►   └─ Revisão (gravações sincronizadas)
                                         segmentos de 12s ─► gravador.py (movimento, índice, limpeza)
```

## Estrutura

| Pasta | O que tem |
|---|---|
| `app/` | Código comum: painel (`ui/`), gravador, varredura/configuração das câmeras e supervisor. |
| `windows/` | Corpo do instalador PowerShell e `build.py`, que gera o `.bat` único. |
| `linux/` | Cabeçalho do instalador, `build.sh`, serviço do gravador e o CLI `mercadinho`. |
| `mac/` | Atalhos `.command` para rodar no Mac (uso manual, sem serviço). |

### Principais arquivos em `app/`
- `supervisor.py` — mantém tudo de pé: go2rtc, painel, uma gravação ffmpeg por câmera e a manutenção. Reinicia o que cair e escreve `logs/status.json`. Atende pedidos deixados em `pedidos/` (`atualizar`, `reconfigurar`, `reiniciar`) — é assim que o painel e os atalhos agem sem precisar de administrador — e, com `AUTO_UPDATE=1` (padrão), confere o GitHub a cada 10 min e aplica sozinho um commit novo em `app/` (nunca sobrescreve `senha.txt`, `go2rtc.yaml`, `gravador.env`, `cameras_conhecidas.json`, `ui/config.js` nem as gravações).
- `painel_server.py` — servidor do painel. Suporta HTTP Range, necessário para o Safari/iPhone tocar as gravações, e expõe a API de disco (`GET /api/disk`, `POST /api/disk/delete`) usada pela tela Disco.
- `reconfigurar-auto.bat` — deixa o pedido `reconfigurar` para o supervisor (sem administrador). É o alvo do atalho "Reconfigurar câmeras". `reconfigurar.py` é a versão elevada, só necessária se o supervisor não estiver rodando.
- `servidor_24h.py` / `servidor-24h.bat` — Windows: deixa o notebook como servidor 24h (nunca dormir/hibernar, tampa sem ação, Wi-Fi e disco sem economia de energia, Windows Update sem reinício automático). Relatório em `logs\servidor_24h.log`.
- `market4u.py` — integração com o sistema de gestão market4u: entra com o usuário da loja (sessão e senha opcional guardadas só no servidor, em `dados/`, protegidas por DPAPI no Windows), aplica o filtro de data do relatório "Últimas vendas" e baixa a planilha (CSV). Usado pela barra lateral **Vendas** do painel (`ui/vendas.js`, API `/api/vendas*`), que lista as vendas do dia por compra e leva direto para a Revisão no horário de cada venda.
- `analise.py` / `ocorrencias.py` / `clipes.py` — Revisão inteligente: cruza o movimento gravado com as vendas do market4u e aponta os trechos **com movimento e sem venda** (faixa vermelha na linha do tempo, lista e botões ◀ ▶); **ocorrências** marcadas na Revisão com título, descrição e o nome de quem marcou, acompanhadas na aba **Ocorrências** (status, comentários, histórico); e **clipes** MP4 com as câmeras em mosaico, nome e data/hora na imagem (até 5 min; ao marcar uma ocorrência o clipe é gerado na hora para a prova não sumir com a limpeza). Dados em `dados/ocorrencias.json` e `ui/clipes/`.
- `ia.py` + aba **IA** (`ui/ia.js`) — base de fotos para treinar a rede que reconhece os produtos: lista de produtos (com sugestões dos mais vendidos no market4u), fotos em HD das câmeras ao vivo ou tiradas das gravações no horário de cada venda (já mostrando o que foi vendido), rotulagem desenhando caixas em volta de cada produto (atalhos 1–9, Enter, S), galeria e pacote **YOLO/Ultralytics** (.zip com `data.yaml`, fotos, marcações e `COMO_TREINAR.txt`) para treinar no Mac (`rede_neural/`). Tudo em `dados/ia/` no servidor. Na Revisão, o botão **📸 IA** manda o instante atual para a fila. Com o servidor parado, fotos novas saem do `rede_neural/sessao_web.py`: o Mac na rede da loja, a câmera numa página do navegador e os quadros salvos já rotulados.
- **A rede neural em uso** — `detector.py` roda o modelo treinado (`rede_neural/treinar.py` → `modelo_produtos.zip`, formato ONNX; `rede_neural/ver_rede.py` gera uma página que mostra como a rede decide, foto a foto) só com numpy + onnxruntime + ffmpeg, sem PyTorch; `instalar_ia.py` instala essas duas bibliotecas no Python embutido a pedido do painel. Na aba IA → **Modelo** se envia o modelo, se vê o mAP por produto e o estado do reconhecimento. Com o modelo em uso, a tela Rotular ganha **✨ Sugerir caixas** (pré-rotulagem: a rede desenha, a pessoa confere) e `reconhecer.py` (processo próprio, o supervisor sobe) lê os trechos com movimento, olha o recorte de cada zona de prateleira e grava **avistamentos** (`dados/ia/avistamentos/`), que a aba Modelo cruza com as vendas (**✗ sem venda** → ▶ Ver na Revisão) e que aparecem como `produtos_vistos` nas movimentações das prateleiras.
- `prateleiras.py` + aba **Prateleiras** (`ui/prateleiras.js`) — zonas de interesse desenhadas sobre a foto HD de cada câmera (polígono, pode ser em perspectiva) e catálogo dos itens de cada zona (retângulo por posição de produto, ligado aos produtos da IA). Um processo próprio (o supervisor sobe) lê os trechos gravados em baixa resolução, detecta quando alguém mexe numa zona (esperando a mão sair da frente) e compara **antes × depois** em cada item: o que mudou = item mexido, com "provável retirada/reposição". As movimentações são cruzadas com as vendas (✗ sem venda = suspeito) e têm antes/depois, ver na Revisão e marcar ocorrência. Ajustes: `PRAT_ATIV_TH`, `PRAT_ITEM_TH`, `PRAT_OCUP_MAX`, `PRAT_CALMA_S` no `gravador.env`. Dados em `dados/prateleiras/` (nunca apagados pela limpeza).
- `gravador.py` — calcula o movimento de cada segmento e mantém só os trechos com movimento (± 2 segmentos de folga). Também gera o índice por câmera/dia e aplica o teto de disco.
- `scan_cameras.py` → `setup_cameras.py` → `gen_config.py` — acham as câmeras na rede, testam a senha e geram o `go2rtc.yaml` e o `ui/config.js`.
- `ui/` — painel React (React + htm embarcados em `ui/vendor/`, funciona sem internet).

## Instalar

Os instaladores são um arquivo único, com tudo embutido, e ficam nas **Releases**. Para gerar a partir do código:

```bash
python3 windows/build.py    # -> dist/instalar-cameras-mercadinho.bat
bash linux/build.sh         # -> dist/instalar-mercadinho.sh
```

### Windows (notebook servidor)
Rode `instalar-cameras-mercadinho.bat` e aceite o pedido de administrador. O instalador:

1. Instala tudo em `C:\MercadinhoCameras`: Python embutido, ffmpeg e go2rtc.
2. Procura as câmeras e pede a senha RTSP.
3. Cria a tarefa agendada **"Mercadinho Cameras"**, que roda como SYSTEM no boot, sem login, com um vigia a cada 5 minutos.
4. Impede o notebook de dormir, inclusive com a tampa fechada.
5. Configura o firewall para liberar o painel só pela faixa do Tailscale.
6. Instala o Tailscale para acesso de fora.

Se as câmeras mudarem de IP, use o atalho **Reconfigurar câmeras** na área de trabalho.
O log da instalação fica em `C:\MercadinhoCameras\logs\instalacao.log`.

### Linux (Ubuntu/Debian)
Rode `sudo bash instalar-mercadinho.sh`. Ele cria os serviços systemd `mercadinho-go2rtc`, `mercadinho-painel` e `mercadinho-gravador`, além do ufw, do logind (tampa) e do Tailscale.
Para administrar, use `mercadinho status`, `mercadinho logs`, `sudo mercadinho reconfigurar`, `sudo mercadinho senha`.

### Mac (manual)
Use os atalhos de `mac/`, que rodam a partir de `app/`:

1. `1-procurar-cameras`
2. `2b-testar-senha`, com a senha em `app/senha_teste.txt`
3. `4-painel`
4. `5-gravador`

O binário do go2rtc para macOS deve ficar em `app/go2rtc`.

## Gravação: parâmetros

Os parâmetros ficam em `gravador.env` no servidor, ou em variáveis de ambiente:

| Variável | Padrão | Função |
|---|---|---|
| `GRACE_HOURS` | 2 | As últimas N horas nunca são apagadas, mesmo sem movimento. |
| `AUTO_UPDATE` / `UPDATE_EVERY_MIN` | 1 / 10 | Atualização automática a partir do GitHub (`REPO_GITHUB`, padrão `LeoFC97/mercadinho-cameras`). |
| `AUTO_SCAN` / `SCAN_EVERY_MIN` | 1 / 15 | Varredura automática da rede: câmera nova que aparece é configurada e passa a gravar sozinha (câmera que some não é removida). |
| `MOTION_THRESHOLD` | 0.8 | Sensibilidade do movimento: maior guarda menos, menor guarda mais. |
| `CAP_GB` / `FREE_FLOOR_GB` | 18 / 12 | Teto de disco: apaga o mais antigo antes de encher. |
| `RETENTION_HOURS` | 72 | Idade máxima das gravações. |
| `REC_STREAM` | sub | `sub` (leve) ou `main` (1080p). |
| `IA_RECONHECER` / `IA_FPS` / `IA_CONF` | 1 / 1 / 0.5 | Reconhecimento de produtos nas gravações (`reconhecer.py`): ligado, quadros por segundo analisados e confiança mínima. |
| `IA_THREADS` / `IA_LARGURA` / `IA_JUNTA_S` | 2 / 1920 / 20 | Threads do onnxruntime, largura máxima para decodificar e segundos entre detecções do mesmo produto que viram um avistamento só. |

## Segurança
- **A senha das câmeras nunca entra no repositório.** Ela é pedida na instalação e fica só no servidor (`go2rtc.yaml`), que está no `.gitignore`.
- Não exponha as portas 1984, 8554 ou 8099 para a internet. Para acessar de fora, use o Tailscale.
- Recomendado: reservar IP fixo para cada câmera no roteador (DHCP por MAC).

## Próximos passos
- Qualidade da IA dos produtos: o primeiro treino real (28/11/2026) deu mAP50 0,76 numa divisão só, mas a validação cruzada em
  5 partes (`rede_neural/avaliar.py`) mede **0,41 ± 0,05**: a rede acerta o produto em 1 de cada 6 caixas e não vê 3 de cada 4,
  porque há poucas fotos por produto (mediana de 5 caixas). Treinar em recortes não ajudou. O caminho é mais exemplos por produto
  (colagem de caixas em fundos reais e fotos novas em HD dos produtos fracos). Depois, pôr o modelo na loja e a ocorrência direto
  do avistamento sem venda (veja `rede_neural/README.md`).
