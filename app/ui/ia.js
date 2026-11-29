// ia.js — aba "Inteligência Artificial": montar a base de fotos para treinar a rede que reconhece os produtos.
// Rotular (caixas + produto, com sugestão automática da rede já treinada), Capturar (câmeras ao vivo em HD /
// gravações no horário das vendas), Produtos (o que a IA vai aprender), Imagens (galeria), Exportar (pacote YOLO
// para treinar no Mac) e Modelo (a rede em uso no servidor, instalação da IA e os produtos reconhecidos nas gravações).
import { api, lerAutor, salvarAutor, dataHora, hhmmss, brl, isoDia, two } from './comum.js';
const { useState, useEffect, useRef, useCallback, useMemo } = React;
const html = htm.bind(React.createElement);

const META = 150;   // marcações por produto para um treino razoável
const cor = (id) => `hsl(${(id * 67) % 360} 85% 58%)`;
const hojeIso = () => isoDia(Date.now() / 1000);
const addDias = (s, k) => { const [y, m, d] = s.split('-').map(Number); return isoDia(new Date(y, m - 1, d + k).getTime() / 1000); };
const brDia = s => s.split('-').reverse().join('/');
const pct = v => (v == null ? '…' : Math.round(v * 100) + '%');
const SUG_AUTO = 'mercadinho_ia_sugerir_auto';
const lerSugAuto = () => { try { return localStorage.getItem(SUG_AUTO) === '1'; } catch { return false; } };
const salvarSugAuto = (v) => { try { localStorage.setItem(SUG_AUTO, v ? '1' : '0'); } catch {} };

/* ---------------- anotador: desenhar caixas na foto ---------------- */
function Anotador({ img, caixas, setCaixas, classes, classeAtual, sel, setSel }) {
  const area = useRef(null), quadro = useRef(null);
  const [fit, setFit] = useState({ w: 0, h: 0 });
  const [novo, setNovo] = useState(null);           // caixa sendo desenhada
  const ini = useRef(null);
  useEffect(() => {
    const calc = () => {
      const a = area.current; if (!a || !img.w) return;
      const W = a.clientWidth, H = a.clientHeight, r = img.w / img.h;
      setFit(W / H > r ? { w: H * r, h: H } : { w: W, h: W / r });
    };
    calc();
    const ro = new ResizeObserver(calc); if (area.current) ro.observe(area.current);
    return () => ro.disconnect();
  }, [img.id, img.w, img.h]);
  const ponto = (e) => {
    const r = quadro.current.getBoundingClientRect();
    return { x: Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)), y: Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)) };
  };
  const down = (e) => {
    if (e.button !== 0 || e.target.closest('.an-box')) return;
    e.preventDefault(); quadro.current.setPointerCapture(e.pointerId);
    ini.current = ponto(e); setNovo({ x: ini.current.x, y: ini.current.y, w: 0, h: 0 }); setSel(-1);
  };
  const move = (e) => {
    if (!ini.current) return;
    const p = ponto(e), a = ini.current;
    setNovo({ x: Math.min(a.x, p.x), y: Math.min(a.y, p.y), w: Math.abs(p.x - a.x), h: Math.abs(p.y - a.y) });
  };
  const up = () => {
    if (!ini.current) return;
    ini.current = null;
    if (novo && novo.w > 0.008 && novo.h > 0.008) {
      const lst = [...caixas, { ...novo, classe: classeAtual }];
      setCaixas(lst); setSel(lst.length - 1);
    }
    setNovo(null);
  };
  const nome = (id) => (classes.find(c => c.id === id) || {}).nome || 'escolha o produto →';
  const caixa = (b, i, temp) => html`<div key=${temp ? 'novo' : i} class=${'an-box' + (sel === i ? ' sel' : '') + (b.classe == null ? ' sem' : '')}
      style=${{ left: b.x * 100 + '%', top: b.y * 100 + '%', width: b.w * 100 + '%', height: b.h * 100 + '%',
                borderColor: b.classe == null ? '#fff' : cor(b.classe) }}
      onPointerDown=${temp ? null : (e) => { e.stopPropagation(); setSel(i); }}>
      ${temp ? null : html`<span class="an-tag" style=${{ background: b.classe == null ? '#f0506e' : cor(b.classe) }}>${nome(b.classe)}${b.conf != null ? ' · ' + pct(b.conf) : ''}</span>`}
    </div>`;
  return html`<div class="an-area" ref=${area}>
    <div class="an-quadro" ref=${quadro} style=${{ width: fit.w + 'px', height: fit.h + 'px' }}
         onPointerDown=${down} onPointerMove=${move} onPointerUp=${up} onPointerCancel=${up}>
      <img src=${'/api/ia/img/' + img.id + '.jpg'} draggable="false" />
      ${caixas.map((b, i) => caixa(b, i))}
      ${novo ? caixa({ ...novo, classe: classeAtual }, -2, true) : null}
    </div>
  </div>`;
}

/* ---------------- escolha do produto ---------------- */
function Produtos({ classes, atual, onEscolher, onCriado, autor, venda, onToast }) {
  const [busca, setBusca] = useState('');
  const [criando, setCriando] = useState(false);
  const q = busca.trim().toLowerCase();
  const lista = classes.filter(c => !q || (c.nome + ' ' + (c.barras || '')).toLowerCase().includes(q));
  const criar = async (nome, extra = {}) => {
    try { const c = await api('/api/ia/classes', { json: { nome, autor, ...extra } }); onCriado(c); setBusca(''); setCriando(false); }
    catch (e) { onToast('Erro: ' + e.message); }
  };
  return html`<div class="ia-prod">
    ${venda ? html`<div class="ia-venda">
        <div class="md-rot">Vendido neste horário (${hhmmss(venda.t)})</div>
        ${(venda.produtos || []).map(p => { const c = classes.find(x => x.nome.toLowerCase() === p.toLowerCase());
          return html`<button key=${p} class="ia-vp" onClick=${() => c ? onEscolher(c.id) : criar(p)}>
            ${c ? html`<i style=${{ background: cor(c.id) }}></i>` : '+'} ${p}</button>`; })}
      </div>` : null}
    <input class="ia-busca" placeholder="Buscar produto…" value=${busca} onInput=${e => setBusca(e.target.value)}
      onKeyDown=${e => { if (e.key === 'Enter' && lista.length === 1) onEscolher(lista[0].id); }} />
    <div class="ia-plista">
      ${lista.map((c, i) => html`<button key=${c.id} class=${'ia-pitem' + (atual === c.id ? ' on' : '')} onClick=${() => onEscolher(c.id)}>
        <i style=${{ background: cor(c.id) }}></i><span>${c.nome}</span>
        ${i < 9 && !q ? html`<kbd>${i + 1}</kbd>` : null}<small>${c.caixas || 0}</small></button>`)}
      ${!lista.length ? html`<div class="vd-muted" style=${{ padding: '6px' }}>Nenhum produto${q ? ' com esse nome' : ''}.</div>` : null}
    </div>
    ${criando || (q && !lista.some(c => c.nome.toLowerCase() === q))
      ? html`<button class="vd-link" onClick=${() => busca.trim() ? criar(busca.trim()) : setCriando(true)}>+ Criar produto "${busca.trim() || '…'}"</button>`
      : html`<button class="vd-link" onClick=${() => setCriando(true)}>+ Novo produto (digite o nome na busca)</button>`}
  </div>`;
}

/* ---------------- Rotular ---------------- */
function Rotular({ resumo, recarregar, autor, onToast, abrirId, limparAbrir }) {
  const [fila, setFila] = useState(null);
  const [img, setImg] = useState(null);
  const [caixas, setCaixas] = useState([]);
  const [sel, setSel] = useState(-1);
  const [classeAtual, setClasseAtual] = useState(null);
  const [busy, setBusy] = useState(false);
  const classes = resumo?.classes || [];

  const carregarFila = useCallback(async (manter) => {
    try {
      const r = await api('/api/ia/imagens?status=pendente&limite=200&_=' + Date.now());
      setFila(r);
      if (!manter) abrir(r.imagens[0] || null);
    } catch (e) { onToast('Erro: ' + e.message); }
  }, []);
  const abrir = (im) => { setImg(im); setCaixas(im ? (im.caixas || []).map(b => ({ ...b })) : []); setSel(-1); };
  useEffect(() => { carregarFila(!!abrirId); }, []);
  useEffect(() => { if (!abrirId) return;
    api('/api/ia/imagens/' + abrirId).then(abrir).catch(e => onToast('Erro: ' + e.message)); limparAbrir(); }, [abrirId]);

  const escolher = (id) => {
    setClasseAtual(id);
    if (sel >= 0 && caixas[sel]) setCaixas(caixas.map((b, i) => i === sel ? { ...b, classe: id } : b));
  };
  const salvar = async (status) => {
    if (!img) return;
    if (!autor) { onToast('Escreva o seu nome no topo da aba antes de salvar.'); return; }
    if (status !== 'fundo' && caixas.some(b => b.classe == null)) { onToast('Escolha o produto de todas as caixas (as brancas).'); return; }
    if (status !== 'fundo' && !caixas.length) { onToast('Desenhe uma caixa em volta do produto, ou use "Sem produto".'); return; }
    setBusy(true);
    try {
      await api('/api/ia/imagens/' + img.id, { json: { autor, status, caixas: status === 'fundo' ? [] : caixas } });
      const resto = (fila?.imagens || []).filter(x => x.id !== img.id);
      setFila(f => ({ ...f, imagens: resto, total: Math.max(0, (f?.total || 1) - 1) }));
      abrir(resto[0] || null); recarregar();
      if (resto.length < 5) carregarFila(true);
    } catch (e) { onToast('Erro: ' + e.message); }
    setBusy(false);
  };
  const pular = () => { const lst = fila?.imagens || []; const i = lst.findIndex(x => x.id === img?.id); abrir(lst[(i + 1) % lst.length] || null); };
  // sugestão da rede já treinada: a IA desenha as caixas e a pessoa só confere/ajusta antes de salvar
  const temModelo = !!resumo?.modelo;
  const [sugAuto, setSugAuto] = useState(lerSugAuto());
  const [sugerindo, setSugerindo] = useState(false);
  const sugerir = async (im) => {
    const alvo = im || img;
    if (!alvo || !temModelo || sugerindo) return;
    setSugerindo(true);
    try {
      const r = await api('/api/ia/imagens/' + alvo.id + '/sugerir', { json: { conf: 0.25 } });
      const lst = (r.caixas || []).map(b => ({ classe: b.classe, x: b.x, y: b.y, w: b.w, h: b.h, conf: b.conf }));
      setCaixas(lst); setSel(-1);
      onToast(lst.length ? `A IA sugeriu ${lst.length} caixa(s): confira, ajuste e salve` : 'A IA não viu produto nesta foto');
    } catch (e) { onToast('Erro: ' + e.message); }
    setSugerindo(false);
  };
  useEffect(() => { if (sugAuto && temModelo && img && img.status === 'pendente' && !(img.caixas || []).length) sugerir(img); }, [img?.id]);
  const [armApagar, setArmApagar] = useState(false);
  useEffect(() => setArmApagar(false), [img?.id]);
  const apagarFoto = async () => {
    if (!armApagar) { setArmApagar(true); setTimeout(() => setArmApagar(false), 4000); return; }
    setArmApagar(false);
    try { await api('/api/ia/imagens/' + img.id + '/apagar', { json: {} });
      const resto = (fila?.imagens || []).filter(x => x.id !== img.id); setFila(f => ({ ...f, imagens: resto, total: (f?.total || 1) - 1 })); abrir(resto[0] || null); recarregar(); }
    catch (e) { onToast('Erro: ' + e.message); }
  };
  // atalhos: 1-9 produto, Del apaga caixa, Enter salva, S sem produto, A pede sugestão à IA
  // (um único listener que sempre chama a versão mais nova do tratador — trocar o listener a cada
  //  render fazia teclas se perderem quando outra parte da tela atualizava no mesmo instante)
  const teclaRef = useRef(null);
  useEffect(() => { const f = (e) => teclaRef.current && teclaRef.current(e); window.addEventListener('keydown', f); return () => window.removeEventListener('keydown', f); }, []);
  {
    const k = (e) => {
      if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
      if (e.key >= '1' && e.key <= '9' && classes[+e.key - 1]) escolher(classes[+e.key - 1].id);
      else if ((e.key === 'Delete' || e.key === 'Backspace') && sel >= 0) { setCaixas(caixas.filter((_, i) => i !== sel)); setSel(-1); }
      else if (e.key === 'Enter') salvar('rotulada');
      else if (e.key.toLowerCase() === 's') salvar('fundo');
      else if (e.key.toLowerCase() === 'a' && temModelo) sugerir();
    };
    teclaRef.current = k;
  }

  const lst = fila?.imagens || [];
  return html`<div class="ia-rot">
    <div class="ia-fila">
      <div class="md-rot">Fila (${fila?.total ?? '…'})</div>
      ${lst.map(x => html`<button key=${x.id} class=${'ia-th' + (img && x.id === img.id ? ' on' : '')} onClick=${() => abrir(x)}>
        <img src=${'/api/ia/img/' + x.id + '_m.jpg'} loading="lazy" /><span>${hhmmss(x.t)}${x.origem === 'venda' ? ' 🧾' : x.origem === 'ao_vivo' ? ' HD' : ''}</span></button>`)}
      ${fila && !lst.length ? html`<div class="vd-muted" style=${{ padding: '8px' }}>Fila vazia. Tire fotos na aba Capturar.</div>` : null}
    </div>
    <div class="ia-centro">
      ${img ? html`
        <div class="ia-info"><b>${dataHora(img.t)}</b><span class="vd-muted">${img.cam} · ${img.w}×${img.h} · ${img.origem === 'ao_vivo' ? 'ao vivo (HD)' : img.origem === 'venda' ? 'da gravação, no horário de uma venda' : 'da gravação'}${img.autor ? ' · foto de ' + img.autor : ''}</span>
          ${img.status !== 'pendente' ? html`<span class="oc-chip" style=${{ color: '#36d399', borderColor: '#36d399' }}>${img.status === 'fundo' ? 'sem produto' : 'rotulada'}${img.rotulado_por ? ' por ' + img.rotulado_por : ''}</span>` : null}</div>
        <${Anotador} img=${img} caixas=${caixas} setCaixas=${setCaixas} classes=${classes} classeAtual=${classeAtual} sel=${sel} setSel=${setSel} />
        <div class="ia-dica vd-muted">Arraste para desenhar uma caixa bem justa em volta de cada produto. Clique numa caixa para trocar o produto; Delete apaga. Enter salva.${temModelo ? ' A pede à IA que sugira as caixas.' : ''}</div>
        <div class="ia-acoes">
          <button class="vd-primary" disabled=${busy} onClick=${() => salvar('rotulada')}>✔ Salvar e próxima</button>
          ${temModelo ? html`<button class="iconbtn" style=${{ width: 'auto', padding: '0 12px', fontSize: '12.5px' }} disabled=${busy || sugerindo} onClick=${() => sugerir()} title="A rede já treinada desenha as caixas; você só confere e ajusta (atalho: A)">${sugerindo ? 'Pensando…' : '✨ Sugerir caixas'}</button>
            <label class="ia-sugauto" title="Ao abrir uma foto da fila sem caixas, já pede a sugestão da IA"><input type="checkbox" checked=${sugAuto} onChange=${e => { setSugAuto(e.target.checked); salvarSugAuto(e.target.checked); }} /> sugerir ao abrir</label>` : null}
          <button class="iconbtn" style=${{ width: 'auto', padding: '0 12px', fontSize: '12.5px' }} disabled=${busy} onClick=${() => salvar('fundo')} title="Nenhum produto à vista (ensina a IA o que não é produto)">Sem produto (S)</button>
          <button class="iconbtn" style=${{ width: 'auto', padding: '0 12px', fontSize: '12.5px' }} onClick=${pular}>Pular</button>
          ${sel >= 0 ? html`<button class="dbtn small" onClick=${() => { setCaixas(caixas.filter((_, i) => i !== sel)); setSel(-1); }}>Apagar caixa</button>` : null}
          <span style=${{ flex: 1 }}></span>
          <button class=${'dbtn small' + (armApagar ? ' armed' : '')} onClick=${apagarFoto} title="Tira da base (vai para a lixeira da IA, nada é apagado de vez)">${armApagar ? 'Confirmar?' : 'Tirar foto da base'}</button>
        </div>`
      : html`<div class="vd-empty"><span>${fila ? 'Nenhuma foto para rotular. Vá em Capturar.' : 'Carregando…'}</span></div>`}
    </div>
    <div class="ia-dir">
      <div class="md-rot">Produto da caixa</div>
      <${Produtos} classes=${classes} atual=${sel >= 0 && caixas[sel] ? caixas[sel].classe : classeAtual} onEscolher=${escolher}
        onCriado=${(c) => { recarregar(); escolher(c.id); }} autor=${autor} venda=${img?.venda} onToast=${onToast} />
      ${caixas.length ? html`<div class="md-rot" style=${{ marginTop: '10px' }}>Caixas nesta foto (${caixas.length})</div>
        ${caixas.map((b, i) => html`<button key=${i} class=${'ia-pitem' + (sel === i ? ' on' : '')} onClick=${() => setSel(i)}>
          <i style=${{ background: b.classe == null ? '#fff' : cor(b.classe) }}></i>
          <span>${(classes.find(c => c.id === b.classe) || {}).nome || '— escolha o produto'}</span></button>`)}` : null}
    </div>
  </div>`;
}

/* ---------------- Capturar ---------------- */
function Capturar({ cameras, nameOf, go2rtc, autor, onToast, onFeito }) {
  const [cams, setCams] = useState(cameras.map(c => c.id));
  const [qtd, setQtd] = useState(5);
  const [intervalo, setIntervalo] = useState(1);
  const [busy, setBusy] = useState(false);
  const [ultimas, setUltimas] = useState([]);
  const [tick, setTick] = useState(0);
  const [dia, setDia] = useState(hojeIso());
  const [vendas, setVendas] = useState(null);
  const [vErr, setVErr] = useState('');
  const [feitas, setFeitas] = useState({});
  const [viaPainel, setViaPainel] = useState({});   // câmeras cuja prévia vem do painel (se o go2rtc não der quadro)
  useEffect(() => { const id = setInterval(() => setTick(t => t + 1), 4000); return () => clearInterval(id); }, []);
  useEffect(() => { setVendas(null); setVErr('');
    api('/api/analise?dia=' + dia + '&_=' + Date.now()).then(a => { setVendas(a.vendas || []); if (!a.vendas_ok) setVErr(a.vendas_erro || 'vendas indisponíveis — conecte na barra Vendas'); })
      .catch(e => setVErr(e.message)); }, [dia]);
  const tog = id => setCams(cams.includes(id) ? cams.filter(x => x !== id) : [...cams, id]);
  const aoVivo = async () => {
    if (!cams.length) { onToast('Escolha pelo menos uma câmera.'); return; }
    setBusy(true);
    try { const r = await api('/api/ia/capturar', { json: { fonte: 'ao_vivo', cameras: cams, qtd, intervalo, autor } });
      setUltimas(r.imagens); onFeito(); onToast(`${r.imagens.length} foto(s) na fila para rotular` + (r.erros.length ? ' — ' + r.erros.join('; ') : '')); }
    catch (e) { onToast('Erro: ' + e.message); }
    setBusy(false);
  };
  const daVenda = async (v) => {
    if (!cams.length) { onToast('Escolha pelo menos uma câmera.'); return; }
    setFeitas(f => ({ ...f, [v.t]: 'gerando' }));
    try { const r = await api('/api/ia/capturar', { json: { fonte: 'gravacao', cameras: cams, tempos: [v.t - 8, v.t - 4, v.t], autor,
        venda: { t: v.t, total: v.total, produtos: v.produtos } } });
      setFeitas(f => ({ ...f, [v.t]: r.imagens.length })); onFeito(); }
    catch (e) { setFeitas(f => ({ ...f, [v.t]: 'erro' })); onToast('Erro: ' + e.message); }
  };
  return html`<div class="ia-cap">
    <section class="ia-card">
      <h3>📸 Ao vivo, em HD</h3>
      <p class="vd-muted">Segure o produto na frente da câmera (de vários jeitos: na mão, de lado, de costas, longe, perto) e tire uma sequência. Funciona melhor do que as gravações, que são em resolução menor.</p>
      <div class="ia-prev">
        ${cameras.map(c => html`<label key=${c.id} class=${'ia-cam' + (cams.includes(c.id) ? ' on' : '')}>
          <img src=${(viaPainel[c.id] ? '/api/ia/previa/' + encodeURIComponent(c.id) + '.jpg?_=' : go2rtc + '/api/frame.jpeg?src=' + encodeURIComponent(c.id + '_sub') + '&_=') + tick}
            onError=${e => { if (!viaPainel[c.id]) setViaPainel(v => ({ ...v, [c.id]: true })); else e.target.style.opacity = 0; }} onLoad=${e => { e.target.style.opacity = 1; }} />
          <span><input type="checkbox" checked=${cams.includes(c.id)} onChange=${() => tog(c.id)} /> ${nameOf(c)}</span></label>`)}
      </div>
      <div class="ia-linha">
        <label>Fotos por câmera <select value=${qtd} onChange=${e => setQtd(+e.target.value)}>${[1, 3, 5, 10, 20].map(n => html`<option key=${n} value=${n}>${n}</option>`)}</select></label>
        <label>Intervalo <select value=${intervalo} onChange=${e => setIntervalo(+e.target.value)}>${[0.5, 1, 2, 3].map(n => html`<option key=${n} value=${n}>${String(n).replace('.', ',')} s</option>`)}</select></label>
        <button class="vd-primary" disabled=${busy} onClick=${aoVivo}>${busy ? 'Tirando fotos…' : '📸 Tirar fotos agora'}</button>
      </div>
      ${ultimas.length ? html`<div class="ia-ult">${ultimas.map(x => html`<img key=${x.id} src=${'/api/ia/img/' + x.id + '_m.jpg'} />`)}</div>` : null}
    </section>
    <section class="ia-card">
      <h3>🧾 Das gravações, no horário das vendas</h3>
      <p class="vd-muted">Para cada venda, tira 3 fotos de cada câmera (8 e 4 segundos antes, e na hora). Na rotulagem aparece o que foi vendido, para você só marcar onde o produto está.</p>
      <div class="ia-linha">
        <div class="seg">
          <button onClick=${() => setDia(addDias(dia, -1))}>◀</button>
          <button class="on" style=${{ cursor: 'default' }}>${dia === hojeIso() ? 'Hoje' : brDia(dia)}</button>
          <button onClick=${() => setDia(addDias(dia, 1))} disabled=${dia >= hojeIso()}>▶</button>
        </div>
        <span class="vd-muted">${vendas ? vendas.length + ' venda(s)' : ''}</span>
      </div>
      ${vErr ? html`<div class="vd-err">${vErr}</div>` : null}
      <div class="ia-vlista">
        ${(vendas || []).slice().reverse().map(v => html`<div key=${v.t} class="ia-vitem">
          <b>${hhmmss(v.t)}</b><span>${v.produtos.join(', ')}</span><span class="vd-muted">${brl(v.total)}</span>
          ${feitas[v.t] === 'gerando' ? html`<span class="vd-muted">gerando…</span>`
            : typeof feitas[v.t] === 'number' ? html`<span style=${{ color: '#36d399' }}>✔ ${feitas[v.t]} foto(s)</span>`
            : html`<button class="vd-ver" onClick=${() => daVenda(v)}>📸 fotos</button>`}
        </div>`)}
        ${vendas && !vendas.length ? html`<div class="vd-muted">Nenhuma venda nesse dia.</div>` : null}
      </div>
    </section>
  </div>`;
}

/* ---------------- Produtos ---------------- */
function ListaProdutos({ resumo, recarregar, autor, onToast }) {
  const [sug, setSug] = useState(null);
  const [nome, setNome] = useState(''); const [barras, setBarras] = useState('');
  const [edit, setEdit] = useState(null);
  useEffect(() => { api('/api/ia/sugestoes?_=' + Date.now()).then(r => setSug(r.sugestoes)).catch(() => setSug([])); }, [resumo?.classes?.length]);
  const criar = async (d) => { try { await api('/api/ia/classes', { json: { ...d, autor } }); recarregar(); setNome(''); setBarras(''); } catch (e) { onToast('Erro: ' + e.message); } };
  const salvarEd = async () => { try { await api('/api/ia/classes/' + edit.id, { json: { nome: edit.nome, barras: edit.barras } }); setEdit(null); recarregar(); } catch (e) { onToast('Erro: ' + e.message); } };
  const apagar = async (c) => { try { await api('/api/ia/classes/' + c.id + '/apagar', { json: {} }); recarregar(); } catch (e) { onToast('Erro: ' + e.message); } };
  const cls = resumo?.classes || [];
  return html`<div class="ia-prods">
    <section class="ia-card">
      <h3>Produtos que a IA vai aprender (${cls.length})</h3>
      <form class="ia-linha" onSubmit=${e => { e.preventDefault(); if (nome.trim()) criar({ nome: nome.trim(), barras }); }}>
        <input class="ia-busca" style=${{ flex: 2 }} placeholder="Nome do produto (ex.: Coca-Cola lata 350 ml)" value=${nome} onInput=${e => setNome(e.target.value)} />
        <input class="ia-busca" style=${{ flex: 1 }} placeholder="Código de barras (opcional)" value=${barras} onInput=${e => setBarras(e.target.value)} />
        <button class="vd-primary">+ Adicionar</button>
      </form>
      <table class="ia-tab">
        <thead><tr><th>Produto</th><th>Código</th><th>Fotos</th><th style=${{ width: '34%' }}>Marcações (meta ${META})</th><th></th></tr></thead>
        <tbody>${cls.map(c => html`<tr key=${c.id}>
          <td>${edit && edit.id === c.id ? html`<input class="ia-busca" value=${edit.nome} onInput=${e => setEdit({ ...edit, nome: e.target.value })} />`
                : html`<span class="ia-pnome"><i style=${{ background: cor(c.id) }}></i>${c.nome}</span>`}</td>
          <td>${edit && edit.id === c.id ? html`<input class="ia-busca" value=${edit.barras || ''} onInput=${e => setEdit({ ...edit, barras: e.target.value })} />` : html`<span class="vd-muted">${c.barras || '—'}</span>`}</td>
          <td>${c.imagens}</td>
          <td><div class="ia-meta"><div style=${{ width: Math.min(100, c.caixas / META * 100) + '%', background: c.caixas >= META ? '#36d399' : 'var(--accent)' }}></div></div><small>${c.caixas}/${META}</small></td>
          <td class="ia-tdac">${edit && edit.id === c.id
              ? html`<button class="vd-link" onClick=${salvarEd}>Salvar</button> <button class="vd-link" onClick=${() => setEdit(null)}>Cancelar</button>`
              : html`<button class="vd-link" onClick=${() => setEdit({ id: c.id, nome: c.nome, barras: c.barras })}>Editar</button>
                     ${c.caixas ? null : html` <button class="vd-link" style=${{ color: '#ffb3c1' }} onClick=${() => apagar(c)}>Apagar</button>`}`}</td>
        </tr>`)}</tbody>
      </table>
      ${!cls.length ? html`<div class="vd-muted">Nenhum produto ainda. Adicione acima ou pelas sugestões das vendas.</div>` : null}
    </section>
    <section class="ia-card">
      <h3>Sugestões: mais vendidos nas planilhas do market4u</h3>
      ${sug === null ? html`<div class="vd-muted">Carregando…</div>` : !sug.length
        ? html`<div class="vd-muted">Nenhuma sugestão. Elas aparecem depois de buscar vendas na barra Vendas.</div>`
        : html`<div>
            <button class="vd-link" onClick=${async () => { for (const s of sug.slice(0, 10)) await api('/api/ia/classes', { json: { nome: s.nome, barras: s.barras, categoria: s.categoria, autor } }).catch(() => {}); recarregar(); }}>+ Adicionar os 10 mais vendidos</button>
            <div class="ia-sug">${sug.map(s => html`<button key=${s.nome} class="ia-vp" onClick=${() => criar({ nome: s.nome, barras: s.barras, categoria: s.categoria })} title=${s.categoria}>
              + ${s.nome} <small>${Math.round(s.vendas)} vend.</small></button>`)}</div>
          </div>`}
    </section>
  </div>`;
}

/* ---------------- Imagens (galeria) ---------------- */
function Galeria({ resumo, onEditar, onToast }) {
  const [status, setStatus] = useState('rotulada');
  const [classe, setClasse] = useState('');
  const [r, setR] = useState(null);
  useEffect(() => { setR(null);
    api(`/api/ia/imagens?status=${status}&classe=${classe}&limite=400&_=${Date.now()}`).then(setR).catch(e => onToast('Erro: ' + e.message)); }, [status, classe]);
  const cls = resumo?.classes || [];
  const nome = id => (cls.find(c => c.id === id) || {}).nome || '?';
  return html`<div class="ia-gal">
    <div class="ia-linha">
      <div class="seg">${[['rotulada', 'Rotuladas'], ['fundo', 'Sem produto'], ['pendente', 'Na fila'], ['todas', 'Todas']].map(([k, t]) =>
        html`<button key=${k} class=${status === k ? 'on' : ''} onClick=${() => setStatus(k)}>${t}</button>`)}</div>
      <select class="oc-sel" value=${classe} onChange=${e => setClasse(e.target.value)}>
        <option value="">Todos os produtos</option>${cls.map(c => html`<option key=${c.id} value=${c.id}>${c.nome}</option>`)}</select>
      <span class="vd-muted">${r ? r.total + ' foto(s)' : ''}</span>
    </div>
    <div class="ia-grade">
      ${(r?.imagens || []).map(x => html`<button key=${x.id} class="ia-gitem" onClick=${() => onEditar(x.id)} title=${'Abrir para editar — ' + dataHora(x.t)}>
        <div class="ia-gimg"><img src=${'/api/ia/img/' + x.id + '_m.jpg'} loading="lazy" />
          ${(x.caixas || []).map((b, i) => html`<div key=${i} class="ia-gbox" style=${{ left: b.x * 100 + '%', top: b.y * 100 + '%', width: b.w * 100 + '%', height: b.h * 100 + '%', borderColor: cor(b.classe) }}></div>`)}</div>
        <span>${x.status === 'fundo' ? 'sem produto' : (x.caixas || []).map(b => nome(b.classe)).slice(0, 2).join(', ') || 'na fila'}</span>
        <small class="vd-muted">${dataHora(x.t)} · ${x.cam}${x.rotulado_por ? ' · ' + x.rotulado_por : ''}</small>
      </button>`)}
    </div>
    ${r && !r.imagens.length ? html`<div class="vd-empty"><span>Nada aqui ainda.</span></div>` : null}
  </div>`;
}

/* ---------------- Exportar ---------------- */
function Exportar({ resumo, recarregar, onToast }) {
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  const gerar = async () => { setBusy(true); try { setRes(await api('/api/ia/exportar', { json: {} })); recarregar(); } catch (e) { onToast('Erro: ' + e.message); } setBusy(false); };
  const ex = resumo?.export;
  const prontos = (resumo?.classes || []).filter(c => c.caixas >= META).length;
  return html`<div class="ia-exp">
    <section class="ia-card">
      <h3>Pacote para treinar a IA</h3>
      <div class="ia-stats">
        <div><small>Fotos rotuladas</small><b>${resumo?.rotuladas ?? '…'}</b></div>
        <div><small>Sem produto</small><b>${resumo?.fundo ?? '…'}</b></div>
        <div><small>Marcações</small><b>${resumo?.caixas ?? '…'}</b></div>
        <div><small>Produtos na meta</small><b>${prontos}/${(resumo?.classes || []).length}</b></div>
      </div>
      <p class="vd-muted">Gera um arquivo .zip no formato YOLO (Ultralytics), com as fotos, as marcações, a lista de produtos e um passo a passo (COMO_TREINAR.txt) para treinar no Mac (pasta rede_neural do projeto). Cerca de 20% das fotos ficam separadas para conferir o resultado.</p>
      <div class="ia-linha">
        <button class="vd-primary" disabled=${busy} onClick=${gerar}>${busy ? 'Gerando…' : '📦 Gerar pacote'}</button>
        ${ex ? html`<a class="vd-link" href="/api/ia/exportar.zip">⬇ Baixar pacote (${(ex.tamanho / 1e6).toFixed(1)} MB, de ${dataHora(ex.em)})</a>` : null}
      </div>
      ${res ? html`<div class="md-info">Pronto: ${res.imagens} fotos (${res.treino} treino, ${res.validacao} validação), ${res.produtos} produto(s).</div>` : null}
      <div class="vd-muted" style=${{ marginTop: '10px' }}>Tudo fica guardado no notebook da loja em <code>${resumo?.pasta || 'dados/ia'}</code> (${resumo?.disco_mb ?? '…'} MB).
        🔒 A limpeza de espaço nunca apaga essa pasta${resumo?.lixeira ? ` — e as ${resumo.lixeira} foto(s) tiradas da base estão guardadas em lixeira/` : ''}.</div>
    </section>
  </div>`;
}

/* ---------------- Modelo: a rede em uso no servidor, instalação da IA e o que ela reconheceu nas gravações ---------------- */
function Modelo({ resumo, recarregar, onToast, onVer, cameras, nameOf }) {
  const [m, setM] = useState(null);           // GET /api/ia/modelo
  const [envio, setEnvio] = useState('');     // "Enviando… (xx MB)"
  const [armApagar, setArmApagar] = useState(false);
  const [dia, setDia] = useState(hojeIso());
  const [av, setAv] = useState(null);
  const [soSem, setSoSem] = useState(false);
  const arquivo = useRef(null);
  const carregar = useCallback(() => api('/api/ia/modelo?_=' + Date.now()).then(setM).catch(e => onToast('Erro: ' + e.message)), []);
  useEffect(() => { carregar(); }, []);
  useEffect(() => { if (!m?.instalando) return; const id = setInterval(carregar, 5000); return () => clearInterval(id); }, [m?.instalando]);
  useEffect(() => { setAv(null);
    api('/api/ia/avistamentos?dia=' + dia + '&_=' + Date.now()).then(setAv).catch(e => setAv({ erro: e.message, avistamentos: [], vendas_ok: true })); }, [dia]);
  const enviar = async (f) => {
    if (!f) return;
    setEnvio(`Enviando… (${(f.size / 1e6).toFixed(1)} MB)`);
    try {
      const r = await fetch('/api/ia/modelo', { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: f });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.erro || ('HTTP ' + r.status));
      onToast(`Modelo recebido: ${j.modelo?.produtos ?? '?'} produto(s)`); recarregar(); carregar();
    } catch (e) { onToast('Erro: ' + e.message); }
    setEnvio('');
    if (arquivo.current) arquivo.current.value = '';
  };
  const apagar = async () => {
    if (!armApagar) { setArmApagar(true); setTimeout(() => setArmApagar(false), 4000); return; }
    setArmApagar(false);
    try { await api('/api/ia/modelo/apagar', { json: {} }); onToast('Modelo apagado'); recarregar(); carregar(); }
    catch (e) { onToast('Erro: ' + e.message); }
  };
  const instalar = async () => {
    try { await api('/api/ia/instalar', { json: {} }); onToast('Pedido enviado: o servidor vai instalar e reiniciar o painel em alguns minutos');
      setM(x => ({ ...x, instalando: true })); setTimeout(carregar, 3000); }
    catch (e) { onToast('Erro: ' + e.message); }
  };
  const mod = m?.modelo;
  const ap50 = (nome) => { const p = (mod?.por_classe || []).find(x => x.classe === nome); return p ? pct(p.ap50) : '—'; };
  const fora = (mod?.classes || []).filter(c => !c.no_catalogo).length;
  const rc = m?.reconhecer;
  const estado = !rc ? null : !rc.ligado ? ['desligado (IA_RECONHECER=0)', '#f0506e'] : rc.ativo ? ['rodando', '#36d399'] : ['parado', 'var(--muted)'];
  const camNome = (id) => nameOf(cameras.find(c => c.id === id) || { id });
  const chip = (p) => p === false ? html`<span class="oc-chip" style=${{ color: '#f0506e', borderColor: '#f0506e' }}>✗ sem venda</span>`
    : p === true ? html`<span class="oc-chip" style=${{ color: '#36d399', borderColor: '#36d399' }}>✔ paga</span>`
    : html`<span class="oc-chip" style=${{ color: 'var(--muted)', borderColor: 'var(--line2)' }}>? vendas indisponíveis</span>`;
  const lista = (av?.avistamentos || []).filter(a => !soSem || a.paga === false);
  const botaoEnviar = (texto) => html`<button class="vd-primary" disabled=${!!envio} onClick=${() => arquivo.current && arquivo.current.click()}>${envio || texto}</button>`;
  return html`<div class="ia-mod">
    <input ref=${arquivo} type="file" accept=".zip,application/zip" style=${{ display: 'none' }} onChange=${e => enviar(e.target.files && e.target.files[0])} />
    <section class="ia-card">
      <h3>🧠 Rede neural em uso</h3>
      ${m === null ? html`<div class="vd-muted">Carregando…</div>`
      : !mod ? html`
        <p class="vd-muted">Nenhum modelo no servidor ainda. O modelo é gerado no Mac pelo script <code>rede_neural/treinar.py</code>, a partir do pacote da aba Exportar: ele cria o arquivo <code>modelo_produtos.zip</code>. Envie esse arquivo aqui para a IA passar a sugerir caixas na rotulagem e a reconhecer produtos nas gravações.</p>
        <div class="ia-linha">${botaoEnviar('⬆ Enviar modelo')}</div>`
      : html`
        <div class="ia-stats">
          <div><small>Treinado em</small><b>${mod.treinado_em || '…'}</b></div>
          <div><small>Produtos</small><b>${mod.produtos ?? (mod.classes || []).length}</b></div>
          <div><small>mAP50</small><b>${pct(mod.map50)}</b></div>
          <div><small>mAP50-95</small><b>${pct(mod.map50_95)}</b></div>
          <div><small>Imagem</small><b>${mod.imgsz} px</b></div>
          <div><small>Base</small><b>${mod.modelo_base || '—'}</b></div>
        </div>
        <div class="vd-muted">Recebido ${mod.recebido_em ? dataHora(mod.recebido_em) : '—'} · ${mod.tamanho_mb != null ? mod.tamanho_mb.toFixed(1) + ' MB' : ''}${mod.epocas ? ` · ${mod.epocas} épocas` : ''}${mod.placa ? ` · treinado em ${mod.placa}` : ''}${mod.minutos ? ` · ${mod.minutos} min` : ''}. mAP50 acima de 70% já é bom; produtos com AP50 baixo precisam de mais fotos.</div>
        ${fora ? html`<div class="ia-aviso">⚠ ${fora} produto(s) do modelo não ${fora === 1 ? 'está' : 'estão'} mais no catálogo da aba Produtos: a IA ainda reconhece, mas a caixa vem sem produto escolhido.</div>` : null}
        <table class="ia-tab">
          <thead><tr><th>Produto</th><th>Código</th><th>No catálogo</th><th>AP50</th></tr></thead>
          <tbody>${(mod.classes || []).map(c => html`<tr key=${c.indice}>
            <td><span class="ia-pnome"><i style=${{ background: c.id == null ? '#fff' : cor(c.id) }}></i>${c.nome}</span></td>
            <td><span class="vd-muted">${c.barras || '—'}</span></td>
            <td>${c.no_catalogo ? html`<span style=${{ color: '#36d399' }}>✔</span>` : html`<span style=${{ color: '#f0506e' }}>✗</span>`}</td>
            <td>${ap50(c.nome)}</td>
          </tr>`)}</tbody>
        </table>
        <div class="ia-linha">
          ${botaoEnviar('⬆ Trocar modelo')}
          <span style=${{ flex: 1 }}></span>
          <button class=${'dbtn small' + (armApagar ? ' armed' : '')} onClick=${apagar} title="Tira o modelo do servidor (a IA para de sugerir e de reconhecer)">${armApagar ? 'Confirmar?' : 'Apagar modelo'}</button>
        </div>`}
    </section>
    <section class="ia-card">
      <h3>🔧 Instalação da IA no servidor</h3>
      ${m === null ? html`<div class="vd-muted">Carregando…</div>`
      : m.ia_instalada ? html`<div><span style=${{ color: '#36d399' }}>✔ Instalada</span> <span class="vd-muted">${m.ia_msg || ''}</span></div>`
      : html`<div><span style=${{ color: '#f0506e' }}>✗ Faltam as bibliotecas numpy e onnxruntime no servidor</span> <span class="vd-muted">${m.ia_msg || ''}</span></div>
        <div class="ia-linha">
          <button class="vd-primary" disabled=${!!m.instalando} onClick=${instalar}>${m.instalando ? 'Instalando…' : 'Instalar IA no servidor'}</button>
          <span class="vd-muted">Baixa e instala as bibliotecas (alguns minutos) e reinicia o painel no fim. A gravação não para.</span>
        </div>`}
      ${(m?.instalando || (m?.instalar_log || []).length) ? html`<pre class="ia-log">${(m.instalar_log || []).join('\n') || 'aguardando o servidor…'}</pre>` : null}
    </section>
    <section class="ia-card">
      <h3>👁 Reconhecimento nas gravações</h3>
      <p class="vd-muted">Um processo do servidor lê os trechos com movimento, reconhece os produtos (recortando as zonas de prateleira quando existem) e cruza com as vendas: produto visto sem venda perto = suspeito.</p>
      ${rc ? html`<div class="ia-linha">
          <span class="oc-chip" style=${{ color: estado[1], borderColor: estado[1] }}>${estado[0]}</span>
          <span class="vd-muted">${rc.fps ? rc.fps + ' quadro(s)/s' : ''}${rc.conf ? ' · confiança mínima ' + pct(rc.conf) : ''}</span>
          ${Object.keys(rc.analisado_ate || {}).length ? html`<span class="vd-muted">analisado até: ${Object.entries(rc.analisado_ate).map(([c, t]) => `${camNome(c)} ${hhmmss(t)}`).join(' · ')}</span>` : null}
        </div>
        ${(rc.log || []).length ? html`<details><summary class="vd-link" style=${{ cursor: 'pointer' }}>ver log</summary><pre class="ia-log">${rc.log.join('\n')}</pre></details>` : null}` : null}
      <div class="ia-linha">
        <div class="seg">
          <button onClick=${() => setDia(addDias(dia, -1))}>◀</button>
          <button class="on" style=${{ cursor: 'default' }}>${dia === hojeIso() ? 'Hoje' : brDia(dia)}</button>
          <button onClick=${() => setDia(addDias(dia, 1))} disabled=${dia >= hojeIso()}>▶</button>
        </div>
        <label><input type="checkbox" checked=${soSem} onChange=${e => setSoSem(e.target.checked)} /> só sem venda</label>
        <span class="vd-muted">${av ? `${(av.avistamentos || []).length} avistamento(s)` + (av.sem_venda ? ` · ${av.sem_venda} sem venda` : '') : 'carregando…'}</span>
      </div>
      ${av?.erro ? html`<div class="vd-err">${av.erro}</div>` : av && !av.vendas_ok ? html`<div class="vd-err">${av.vendas_erro || 'vendas indisponíveis — importe a planilha na barra Vendas'}</div>` : null}
      <div class="ia-vlista">
        ${lista.map(a => html`<div key=${a.id} class=${'ia-avist' + (a.paga === false ? ' sem' : '')}>
          ${a.img ? html`<img src=${'/api/ia/avist/' + encodeURIComponent(a.img)} loading="lazy" />` : html`<div class="ia-avist-vazio"></div>`}
          <div><b>${hhmmss(a.inicio)}${a.fim > a.inicio + 1 ? '–' + hhmmss(a.fim) : ''}</b><br /><span class="vd-muted">${camNome(a.cam)}${a.zona ? ' · ' + a.zona : ''}</span></div>
          <div><span class="ia-pnome"><i style=${{ background: a.classe == null ? '#fff' : cor(a.classe) }}></i>${a.nome}</span><br />
            <span class="vd-muted">${pct(a.conf)}${a.n ? ` · ${a.n} quadro(s)` : ''}${(a.vendas_perto || []).length ? ` · vendas perto: ${a.vendas_perto.slice(0, 3).map(v => hhmmss(v.t) + ' ' + v.produto).join(', ')}` : ''}</span></div>
          <div class="ia-avist-ac">${chip(a.paga)}<button class="vd-ver" onClick=${() => onVer(a.inicio - 5)}>▶ Ver na Revisão</button></div>
        </div>`)}
        ${av && !lista.length ? html`<div class="vd-muted">${!mod ? 'Envie um modelo treinado (acima) para a IA começar a reconhecer produtos nas gravações.'
          : m && !m.ia_instalada ? 'Instale a IA no servidor (acima) para o reconhecimento funcionar.'
          : soSem && (av.avistamentos || []).length ? 'Todos os produtos vistos nesse dia têm venda perto.' : 'Nenhum produto reconhecido nesse dia.'}</div>` : null}
      </div>
    </section>
  </div>`;
}

/* ---------------- aba ---------------- */
export function IAView({ cameras, nameOf, go2rtc, onExit, extraButtons, onToast, onVer }) {
  const [aba, setAba] = useState('rotular');
  const [resumo, setResumo] = useState(null);
  const [autor, setAutor] = useState(lerAutor());
  const [abrirId, setAbrirId] = useState(null);
  const recarregar = useCallback(() => api('/api/ia/resumo?_=' + Date.now()).then(setResumo).catch(e => onToast('Erro: ' + e.message)), []);
  useEffect(() => { recarregar(); }, []);
  const abas = [['rotular', `Rotular${resumo ? ' (' + resumo.pendentes + ')' : ''}`], ['capturar', 'Capturar'], ['produtos', `Produtos${resumo ? ' (' + resumo.classes.length + ')' : ''}`], ['imagens', 'Imagens'], ['exportar', 'Exportar'], ['modelo', `Modelo${resumo?.modelo ? ' ✔' : ''}`]];
  return html`<div style=${{ height: '100%', display: 'flex', flexDirection: 'column', background: 'var(--bg)' }}>
    <div class="topbar">
      <button class="iconbtn" title="Voltar ao ao vivo" onClick=${onExit}>✕</button>
      <div class="brand"><h1>Inteligência Artificial</h1><small>${resumo ? `${resumo.rotuladas} fotos rotuladas · ${resumo.caixas} marcações` : ''}</small></div>
      <div class="seg">${abas.map(([k, t]) => html`<button key=${k} class=${aba === k ? 'on' : ''} onClick=${() => setAba(k)}>${t}</button>`)}</div>
      <div class="spacer"></div>
      <label class="ia-autor">👤 <input placeholder="seu nome" value=${autor} onInput=${e => { setAutor(e.target.value); salvarAutor(e.target.value.trim()); }} /></label>
      ${extraButtons || null}
    </div>
    <div class="ia-corpo">
      ${aba === 'rotular' ? html`<${Rotular} resumo=${resumo} recarregar=${recarregar} autor=${autor.trim()} onToast=${onToast} abrirId=${abrirId} limparAbrir=${() => setAbrirId(null)} />` : null}
      ${aba === 'capturar' ? html`<${Capturar} cameras=${cameras} nameOf=${nameOf} go2rtc=${go2rtc} autor=${autor.trim()} onToast=${onToast} onFeito=${recarregar} />` : null}
      ${aba === 'produtos' ? html`<${ListaProdutos} resumo=${resumo} recarregar=${recarregar} autor=${autor.trim()} onToast=${onToast} />` : null}
      ${aba === 'imagens' ? html`<${Galeria} resumo=${resumo} onToast=${onToast} onEditar=${(id) => { setAbrirId(id); setAba('rotular'); }} />` : null}
      ${aba === 'exportar' ? html`<${Exportar} resumo=${resumo} recarregar=${recarregar} onToast=${onToast} />` : null}
      ${aba === 'modelo' ? html`<${Modelo} resumo=${resumo} recarregar=${recarregar} onToast=${onToast} onVer=${onVer || (() => {})} cameras=${cameras} nameOf=${nameOf} />` : null}
    </div>
  </div>`;
}
