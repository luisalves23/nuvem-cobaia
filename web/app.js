// ==========================================================================
// Nuvem Cobaia — Interface web/PWA (JavaScript puro, sem dependências)
// ==========================================================================

const LIMITE_PAGINA = 60;
const INTERVALO_POLLING_MS = 2000;
const MAX_ENVIOS_SIMULTANEOS = 2;
const MAX_TENTATIVAS_BLOCO = 5;

// ---------------- Formatadores em Português do Brasil ----------------

const fmtInteiro = new Intl.NumberFormat('pt-BR');
const fmtDec1 = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const fmtDec2 = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const fmtMesAno = new Intl.DateTimeFormat('pt-BR', { month: 'long', year: 'numeric' });
const fmtDataCurta = new Intl.DateTimeFormat('pt-BR', { day: 'numeric', month: 'short', year: 'numeric' });
const fmtDataCompleta = new Intl.DateTimeFormat('pt-BR', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
});

function formatarBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n <= 0) return '0 B';
  if (n < 1000) return `${fmtInteiro.format(Math.round(n))} B`;
  const kb = n / 1000;
  if (kb < 999.5) return `${kb >= 100 ? fmtInteiro.format(Math.round(kb)) : fmtDec1.format(kb)} KB`;
  const mb = n / 1e6;
  if (mb < 999.95) return `${mb >= 100 ? fmtDec1.format(mb) : fmtDec2.format(mb)} MB`;
  const gb = n / 1e9;
  if (gb < 999.95) return `${fmtDec1.format(gb)} GB`;
  return `${fmtDec2.format(n / 1e12)} TB`;
}

function formatarEconomia(pct) {
  const valor = Number(pct) || 0;
  if (valor <= 0) return '0,0%';
  return `\u2212${fmtDec1.format(valor)}%`;
}

function formatarDuracao(segundos) {
  const total = Math.max(0, Math.round(Number(segundos) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ss = String(s).padStart(2, '0');
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${ss}`;
  return `${m}:${ss}`;
}

function capitalizar(texto) {
  if (!texto) return '';
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}

function formatarTituloMes(ms) {
  const data = new Date(ms || Date.now());
  return capitalizar(fmtMesAno.format(data));
}

function chaveMes(ms) {
  const d = new Date(ms || Date.now());
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

function extrairNomeContentDisposition(header, fallback) {
  if (!header) return fallback;
  const utf8 = header.match(/filename\*=UTF-8''([^;]+)/i);
  if (utf8 && utf8[1]) {
    try {
      return decodeURIComponent(utf8[1]);
    } catch {
      // ignora erro de decode
    }
  }
  const simples = header.match(/filename="?([^";]+)"?/i);
  if (simples && simples[1]) return simples[1];
  return fallback;
}

// ---------------- Estado global da aplicação ----------------

const estado = {
  telaAtual: 'carregando',
  configurado: false,
  usuario: null,
  resumo: null,
  filtro: 'tudo',
  arquivos: [],
  mais: false,
  carregandoLista: false,
  selecionados: [],
  modoEnvio: 'fiel',
  envios: [],
  enviosAtivos: 0,
  visIndice: -1,
  visInfoAberta: false,
  pollingId: null,
  promptInstalar: null,
  toastTimer: null,
  usuarios: [],
};

// ---------------- Atalhos DOM ----------------

const $ = (id) => document.getElementById(id);

const telas = {
  carregando: $('tela-carregando'),
  boasVindas: $('tela-boas-vindas'),
  entrar: $('tela-entrar'),
  galeria: $('tela-galeria'),
  ajustes: $('tela-ajustes'),
};

function mostrarTela(nome) {
  estado.telaAtual = nome;
  Object.entries(telas).forEach(([chave, el]) => {
    el.hidden = chave !== nome;
  });
  window.scrollTo({ top: 0, behavior: 'instant' });
}

function mostrarToast(mensagem, duracao = 2800) {
  const el = $('toast');
  el.textContent = mensagem;
  el.hidden = false;
  clearTimeout(estado.toastTimer);
  estado.toastTimer = setTimeout(() => {
    el.hidden = true;
  }, duracao);
}

function atualizarBloqueioRolagem() {
  const bloqueado = !$('modal-enviar').hidden || !$('visualizador').hidden;
  document.body.classList.toggle('sem-rolagem', bloqueado);
}

// ---------------- Camada HTTP da API ----------------

class ErroApi extends Error {
  constructor(mensagem, status = 0) {
    super(mensagem);
    this.status = status;
  }
}

async function apiJson(rota, opcoes = {}, { ignorar401 = false } = {}) {
  const headers = new Headers(opcoes.headers || {});
  let body = opcoes.body;
  if (body && typeof body === 'object' && !(body instanceof Blob) && !(body instanceof ArrayBuffer)) {
    headers.set('Content-Type', 'application/json');
    body = JSON.stringify(body);
  }

  let res;
  try {
    res = await fetch(rota, {
      ...opcoes,
      headers,
      body,
      credentials: 'same-origin',
    });
  } catch {
    throw new ErroApi('Sem conexão com o notebook. Verifique se está na mesma rede.', 0);
  }

  let dados = null;
  const tipo = res.headers.get('content-type') || '';
  if (tipo.includes('application/json')) {
    try {
      dados = await res.json();
    } catch {
      dados = null;
    }
  }

  if (!res.ok) {
    const msg = (dados && dados.erro) || `Erro ao falar com o servidor (${res.status}).`;
    if (res.status === 401 && !ignorar401) {
      lidarSessaoExpirada();
    }
    throw new ErroApi(msg, res.status);
  }

  return dados;
}

function lidarSessaoExpirada() {
  pararPolling();
  fecharVisualizador();
  fecharSheetEnviar();
  estado.usuario = null;
  estado.arquivos = [];
  estado.resumo = null;
  mostrarTela('entrar');
  $('entrar-nome').focus();
}

// ---------------- Inicialização e Autenticação ----------------

async function iniciar() {
  registrarServiceWorker();
  configurarEventosGlobais();
  await verificarEstadoInicial();
}

function registrarServiceWorker() {
  if (window.isSecureContext && 'serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {
      // Silencioso se o navegador recusar em ambiente local
    });
  }
}

async function verificarEstadoInicial() {
  mostrarTela('carregando');
  $('splash-spinner').hidden = false;
  $('splash-erro').hidden = true;

  try {
    const info = await apiJson('/api/estado', {}, { ignorar401: true });
    estado.configurado = Boolean(info.configurado);
    estado.usuario = info.usuario || null;

    if (!estado.configurado) {
      mostrarTela('boasVindas');
      $('criar-nome').focus();
    } else if (!estado.usuario) {
      mostrarTela('entrar');
      $('entrar-nome').focus();
    } else {
      await entrarNaGaleria();
    }
  } catch (err) {
    $('splash-spinner').hidden = true;
    $('splash-erro-texto').textContent = err.message || 'Não foi possível conectar ao notebook.';
    $('splash-erro').hidden = false;
  }
}

async function entrarNaGaleria() {
  estado.filtro = 'tudo';
  atualizarSegmentedUI();
  $('galeria-grupos').innerHTML = '';
  $('galeria-vazia').hidden = true;
  await Promise.all([carregarResumo(), carregarArquivos({ reiniciar: true })]);
  mostrarTela('galeria');
  atualizarPolling();
}

async function enviarCriarConta(ev) {
  ev.preventDefault();
  const nome = $('criar-nome').value.trim();
  const senha = $('criar-senha').value;
  const erroEl = $('criar-erro');
  erroEl.hidden = true;

  if (nome.length < 2) {
    erroEl.textContent = 'Escolha um nome com pelo menos 2 caracteres.';
    erroEl.hidden = false;
    $('criar-nome').focus();
    return;
  }
  if (senha.length < 4) {
    erroEl.textContent = 'Crie uma senha com pelo menos 4 caracteres.';
    erroEl.hidden = false;
    $('criar-senha').focus();
    return;
  }

  const btn = $('btn-comecar');
  btn.disabled = true;
  btn.textContent = 'Criando conta…';

  try {
    const user = await apiJson('/api/conta', { method: 'POST', body: { nome, senha } }, { ignorar401: true });
    estado.configurado = true;
    estado.usuario = user;
    $('form-criar-conta').reset();
    await entrarNaGaleria();
  } catch (err) {
    erroEl.textContent = err.message;
    erroEl.hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = 'Começar';
  }
}

async function enviarLogin(ev) {
  ev.preventDefault();
  const nome = $('entrar-nome').value.trim();
  const senha = $('entrar-senha').value;
  const erroEl = $('entrar-erro');
  erroEl.hidden = true;

  if (!nome || !senha) {
    erroEl.textContent = 'Preencha seu nome e sua senha.';
    erroEl.hidden = false;
    return;
  }

  const btn = $('btn-entrar');
  btn.disabled = true;
  btn.textContent = 'Entrando…';

  try {
    const user = await apiJson('/api/entrar', { method: 'POST', body: { nome, senha } }, { ignorar401: true });
    estado.usuario = user;
    $('form-entrar').reset();
    await entrarNaGaleria();
  } catch (err) {
    erroEl.textContent = err.message;
    erroEl.hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = 'Entrar';
  }
}

async function sairDaConta() {
  try {
    await apiJson('/api/sair', { method: 'POST' }, { ignorar401: true });
  } catch {
    // Mesmo se falhar, limpa sessão local
  }
  pararPolling();
  fecharVisualizador();
  fecharSheetEnviar();
  estado.usuario = null;
  estado.arquivos = [];
  estado.resumo = null;
  estado.envios = [];
  $('galeria-grupos').innerHTML = '';
  $('galeria-vazia').hidden = true;
  atualizarPillEnvios();
  mostrarTela('entrar');
  $('entrar-nome').focus();
}

// ---------------- Resumo e Barra de Disco ----------------

async function carregarResumo() {
  try {
    estado.resumo = await apiJson('/api/resumo');
    renderizarResumo();
    if (estado.telaAtual === 'ajustes') {
      renderizarAjustesArmazenamento();
    }
  } catch (err) {
    if (err.status !== 401) {
      console.error('Erro ao carregar resumo:', err);
    }
  }
}

function aplicarBarraDisco(barraEl, usado, total) {
  const pct = total > 0 ? Math.min(100, Math.max(0, (usado / total) * 100)) : 0;
  barraEl.style.width = `${pct.toFixed(1)}%`;
  barraEl.classList.toggle('alerta', pct >= 80 && pct < 92);
  barraEl.classList.toggle('critico', pct >= 92);
  return Math.round(pct);
}

function renderizarResumo() {
  const r = estado.resumo;
  if (!r) return;

  const economizado = Math.max(0, (r.original || 0) - (r.guardado || 0));
  $('hero-economizado').textContent = formatarBytes(economizado);

  const badgePct = $('hero-badge-pct');
  if (r.original > 0 && r.economia > 0) {
    badgePct.textContent = formatarEconomia(r.economia);
    badgePct.hidden = false;
  } else {
    badgePct.hidden = true;
  }

  const detalheEl = $('hero-detalhe');
  if (r.arquivos === 0) {
    detalheEl.textContent = 'Nenhum arquivo guardado ainda';
  } else {
    const labelArq = r.arquivos === 1 ? '1 arquivo' : `${fmtInteiro.format(r.arquivos)} arquivos`;
    if (r.original > 0) {
      detalheEl.textContent = `${labelArq} · ${formatarBytes(r.guardado)} guardados de ${formatarBytes(r.original)}`;
    } else {
      detalheEl.textContent = `${labelArq} · compactando…`;
    }
  }

  const filaBadge = $('hero-fila-badge');
  if (r.fila > 0) {
    $('hero-fila-texto').textContent = r.fila === 1 ? '1 na fila' : `${fmtInteiro.format(r.fila)} na fila`;
    filaBadge.hidden = false;
  } else {
    filaBadge.hidden = true;
  }

  const total = r.disco?.total || 0;
  const livre = r.disco?.livre || 0;
  const usado = Math.max(0, total - livre);
  const pct = aplicarBarraDisco($('disco-barra-fill'), usado, total);
  $('disco-barra-wrap').setAttribute('aria-valuenow', String(pct));
  $('disco-texto').textContent = `${formatarBytes(usado)} usados · ${formatarBytes(livre)} livres`;
}

// ---------------- Galeria, Filtros e Paginação Infinita ----------------

function atualizarSegmentedUI() {
  const mapa = { tudo: 0, foto: 1, video: 2 };
  const seg = document.querySelector('.segmented');
  seg.dataset.indice = String(mapa[estado.filtro] ?? 0);
  seg.querySelectorAll('.segmented-btn').forEach((btn) => {
    const ativo = btn.dataset.filtro === estado.filtro;
    btn.classList.toggle('ativo', ativo);
    btn.setAttribute('aria-selected', ativo ? 'true' : 'false');
  });
}

async function mudarFiltro(novoFiltro) {
  if (estado.filtro === novoFiltro) return;
  estado.filtro = novoFiltro;
  atualizarSegmentedUI();
  await carregarArquivos({ reiniciar: true });
}

async function carregarArquivos({ reiniciar = false } = {}) {
  if (estado.carregandoLista) return;
  estado.carregandoLista = true;

  if (reiniciar) {
    estado.arquivos = [];
    estado.mais = false;
  }

  const params = new URLSearchParams();
  params.set('limite', String(LIMITE_PAGINA));
  if (estado.filtro === 'foto' || estado.filtro === 'video') {
    params.set('tipo', estado.filtro);
  }
  if (!reiniciar && estado.arquivos.length > 0) {
    params.set('depois', estado.arquivos[estado.arquivos.length - 1].id);
  }

  try {
    const resp = await apiJson(`/api/arquivos?${params.toString()}`);
    const novos = resp.arquivos || [];
    if (reiniciar) {
      estado.arquivos = novos;
    } else {
      const existentes = new Set(estado.arquivos.map((a) => a.id));
      for (const item of novos) {
        if (!existentes.has(item.id)) estado.arquivos.push(item);
      }
    }
    estado.mais = Boolean(resp.mais);
    renderizarGaleria();
    atualizarPolling();
  } catch (err) {
    if (err.status !== 401) {
      mostrarToast(err.message || 'Erro ao carregar galeria.');
    }
  } finally {
    estado.carregandoLista = false;
    $('galeria-sentinela').hidden = !estado.mais;
  }
}

function renderizarGaleria() {
  const gruposEl = $('galeria-grupos');
  const vaziaEl = $('galeria-vazia');

  if (estado.arquivos.length === 0) {
    gruposEl.innerHTML = '';
    vaziaEl.hidden = false;

    if (estado.filtro === 'foto') {
      $('vazio-titulo').textContent = 'Nenhuma foto por aqui';
      $('vazio-texto').textContent = 'Envie suas fotos e economize espaço direto no seu notebook.';
    } else if (estado.filtro === 'video') {
      $('vazio-titulo').textContent = 'Nenhum vídeo por aqui';
      $('vazio-texto').textContent = 'Envie seus vídeos para guardar com segurança na Nuvem Cobaia.';
    } else {
      $('vazio-titulo').textContent = 'Envie sua primeira foto';
      $('vazio-texto').textContent = 'Suas fotos e vídeos ficam salvos direto no seu notebook, ocupando bem menos espaço.';
    }
    $('galeria-sentinela').hidden = true;
    return;
  }

  vaziaEl.hidden = true;

  // Agrupar por mês preservando a ordem mais recente primeiro
  const grupos = [];
  const mapaGrupos = new Map();
  for (const arq of estado.arquivos) {
    const chave = chaveMes(arq.data || arq.enviado);
    let grupo = mapaGrupos.get(chave);
    if (!grupo) {
      grupo = {
        chave,
        titulo: formatarTituloMes(arq.data || arq.enviado),
        itens: [],
      };
      mapaGrupos.set(chave, grupo);
      grupos.push(grupo);
    }
    grupo.itens.push(arq);
  }

  const frag = document.createDocumentFragment();
  for (const g of grupos) {
    const sec = document.createElement('section');
    sec.className = 'grupo-mes';
    sec.dataset.mes = g.chave;

    const cab = document.createElement('div');
    cab.className = 'grupo-cabecalho';
    const h2 = document.createElement('h2');
    h2.className = 'grupo-titulo';
    h2.textContent = g.titulo;
    const cont = document.createElement('span');
    cont.className = 'grupo-contagem tabular';
    cont.textContent = g.itens.length === 1 ? '1 item' : `${fmtInteiro.format(g.itens.length)} itens`;
    cab.append(h2, cont);

    const grade = document.createElement('div');
    grade.className = 'grade-miniaturas';

    for (const arq of g.itens) {
      grade.appendChild(criarTileElemento(arq));
    }

    sec.append(cab, grade);
    frag.appendChild(sec);
  }

  gruposEl.innerHTML = '';
  gruposEl.appendChild(frag);
  $('galeria-sentinela').hidden = !estado.mais;
}

function criarTileElemento(arq) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'tile';
  btn.dataset.id = arq.id;
  btn.setAttribute('aria-label', `${arq.tipo === 'video' ? 'Vídeo' : 'Foto'} ${arq.nome}`);
  preencherTile(btn, arq);
  return btn;
}

function preencherTile(btn, arq, { forcarMiniatura = false } = {}) {
  btn.innerHTML = '';

  const placeholder = document.createElement('div');
  placeholder.className = 'tile-placeholder';
  placeholder.innerHTML =
    arq.tipo === 'video'
      ? '<svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><polygon points="5 3 19 12 5 21 5 3"/></svg>'
      : '<svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="8.5" cy="10.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>';
  btn.appendChild(placeholder);

  if (arq.status === 'pronto' || arq.status === 'compactando') {
    const img = document.createElement('img');
    img.className = 'tile-img carregando';
    img.loading = 'lazy';
    img.decoding = 'async';
    img.alt = arq.nome;
    img.src = `/api/arquivos/${encodeURIComponent(arq.id)}/miniatura${forcarMiniatura ? '?v=' + Date.now() : ''}`;
    img.addEventListener('load', () => {
      img.classList.remove('carregando');
      placeholder.hidden = true;
    });
    img.addEventListener('error', () => {
      img.remove();
    });
    btn.appendChild(img);
  }

  // Duração no canto para vídeos
  if (arq.tipo === 'video' && arq.status === 'pronto' && arq.duracao != null) {
    const badge = document.createElement('span');
    badge.className = 'tile-video-badge tabular';
    badge.innerHTML = `<svg viewBox="0 0 12 12" width="9" height="9" fill="currentColor" aria-hidden="true"><polygon points="2,1 11,6 2,11"/></svg>${formatarDuracao(arq.duracao)}`;
    btn.appendChild(badge);
  }

  // Anel de progresso para item na fila / compactando
  if (arq.status === 'na_fila' || arq.status === 'compactando') {
    const overlay = document.createElement('div');
    overlay.className = 'tile-progresso-overlay';

    const pct = Math.max(0, Math.min(100, Number(arq.progresso) || 0));
    const raio = 18;
    const circ = 2 * Math.PI * raio;
    const indeterminado = arq.status === 'na_fila' || pct <= 0;
    const offset = indeterminado ? circ * 0.72 : circ * (1 - pct / 100);

    overlay.innerHTML = `
      <svg class="anel-progresso ${indeterminado ? 'anel-indeterminado' : ''}" viewBox="0 0 44 44" aria-hidden="true">
        <circle class="anel-trilha" cx="22" cy="22" r="${raio}"></circle>
        <circle class="anel-valor" cx="22" cy="22" r="${raio}" stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}"></circle>
      </svg>
      <span class="tile-progresso-texto tabular">${arq.status === 'na_fila' ? 'Na fila' : `${Math.round(pct)}%`}</span>
    `;
    btn.appendChild(overlay);
  } else if (arq.status === 'erro') {
    const overlay = document.createElement('div');
    overlay.className = 'tile-erro-overlay';
    overlay.innerHTML = `
      <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
      <span>Erro</span>
    `;
    btn.appendChild(overlay);
  }
}

function atualizarTileNoDom(arq, virouPronto = false) {
  const btn = document.querySelector(`.tile[data-id="${CSS.escape(arq.id)}"]`);
  if (btn) {
    preencherTile(btn, arq, { forcarMiniatura: virouPronto });
  }
}

function inserirOuAtualizarArquivo(arq) {
  const idx = estado.arquivos.findIndex((a) => a.id === arq.id);
  if (idx >= 0) {
    const antes = estado.arquivos[idx].status;
    estado.arquivos[idx] = arq;
    atualizarTileNoDom(arq, antes !== 'pronto' && arq.status === 'pronto');
    return;
  }

  const combinaFiltro = estado.filtro === 'tudo' || estado.filtro === arq.tipo;
  if (!combinaFiltro) return;

  estado.arquivos.unshift(arq);
  estado.arquivos.sort((a, b) => (b.data || b.enviado || 0) - (a.data || a.enviado || 0));
  renderizarGaleria();
}

// ---------------- Polling a cada 2 s enquanto houver itens na fila ----------------

function temItensProcessando() {
  if (estado.resumo && estado.resumo.fila > 0) return true;
  if (estado.arquivos.some((a) => a.status === 'na_fila' || a.status === 'compactando')) return true;
  if (estado.envios.some((e) => e.estado === 'na_fila' || e.estado === 'compactando')) return true;
  return false;
}

function atualizarPolling() {
  if (!estado.usuario) {
    pararPolling();
    return;
  }
  if (temItensProcessando()) {
    if (!estado.pollingId) {
      estado.pollingId = setInterval(executarCicloPolling, INTERVALO_POLLING_MS);
    }
  } else {
    pararPolling();
  }
}

function pararPolling() {
  if (estado.pollingId) {
    clearInterval(estado.pollingId);
    estado.pollingId = null;
  }
}

async function executarCicloPolling() {
  if (!estado.usuario) {
    pararPolling();
    return;
  }

  const ids = new Set();
  for (const a of estado.arquivos) {
    if (a.status === 'na_fila' || a.status === 'compactando') ids.add(a.id);
  }
  for (const e of estado.envios) {
    if ((e.estado === 'na_fila' || e.estado === 'compactando') && e.arquivoId) ids.add(e.arquivoId);
  }

  const promessas = [...ids].map(async (id) => {
    try {
      const atualizado = await apiJson(`/api/arquivos/${encodeURIComponent(id)}`);
      const idx = estado.arquivos.findIndex((a) => a.id === id);
      if (idx >= 0) {
        const antes = estado.arquivos[idx].status;
        estado.arquivos[idx] = atualizado;
        atualizarTileNoDom(atualizado, antes !== 'pronto' && atualizado.status === 'pronto');
        if (estado.visIndice === idx) {
          renderizarVisualizadorAtual();
        }
      }

      for (const env of estado.envios) {
        if (env.arquivoId === id) {
          env.arquivo = atualizado;
          env.estado = atualizado.status;
          env.erro = atualizado.erro || null;
        }
      }
    } catch (err) {
      if (err.status === 404) {
        for (const env of estado.envios) {
          if (env.arquivoId === id) env.estado = 'erro';
        }
      }
    }
  });

  await Promise.all([...promessas, carregarResumo()]);
  renderizarListaEnvios();
  atualizarPillEnvios();
  atualizarPolling();
}

// ---------------- Sheet de Envio + Upload em Blocos com Retomada ----------------

function abrirSheetEnviar() {
  $('modal-enviar').hidden = false;
  atualizarBloqueioRolagem();
  renderizarSelecaoEnvio();
  renderizarListaEnvios();
}

function fecharSheetEnviar() {
  $('modal-enviar').hidden = true;
  atualizarBloqueioRolagem();
}

function selecionarModoEnvio(modo) {
  estado.modoEnvio = modo;
  document.querySelectorAll('.modo-card').forEach((card) => {
    const ativo = card.dataset.modo === modo;
    card.classList.toggle('selecionado', ativo);
    card.setAttribute('aria-checked', ativo ? 'true' : 'false');
  });
}

function adicionarArquivosSelecionados(fileList) {
  const novos = Array.from(fileList || []);
  if (novos.length === 0) return;
  estado.selecionados.push(...novos);
  renderizarSelecaoEnvio();
}

function renderizarSelecaoEnvio() {
  const qtd = estado.selecionados.length;
  const resumoEl = $('selecao-resumo');
  const btn = $('btn-iniciar-envio');

  if (qtd === 0) {
    resumoEl.hidden = true;
    $('zona-titulo').textContent = 'Escolher fotos e vídeos';
    $('zona-subtitulo').textContent = 'Toque para abrir a galeria ou solte arquivos aqui';
    btn.disabled = true;
    btn.textContent = 'Enviar';
    return;
  }

  const totalBytes = estado.selecionados.reduce((acc, f) => acc + (f.size || 0), 0);
  const label = qtd === 1 ? '1 arquivo selecionado' : `${fmtInteiro.format(qtd)} arquivos selecionados`;
  $('selecao-texto').textContent = `${label} · ${formatarBytes(totalBytes)}`;
  $('zona-titulo').textContent = 'Adicionar mais fotos ou vídeos';
  $('zona-subtitulo').textContent = 'Você pode escolher quantos quiser';
  resumoEl.hidden = false;
  btn.disabled = false;
  btn.textContent = qtd === 1 ? 'Enviar 1 arquivo' : `Enviar ${fmtInteiro.format(qtd)} arquivos`;
}

function iniciarFilaEnvios() {
  if (estado.selecionados.length === 0) return;

  const modo = estado.modoEnvio;
  const lote = estado.selecionados.splice(0);
  $('input-arquivos').value = '';
  renderizarSelecaoEnvio();

  for (const file of lote) {
    estado.envios.unshift({
      localId: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      file,
      nome: file.name || 'arquivo',
      modo,
      envioId: null,
      bloco: 4 * 1024 * 1024,
      recebido: 0,
      total: file.size || 0,
      estado: 'aguardando',
      arquivoId: null,
      arquivo: null,
      erro: null,
    });
  }

  renderizarListaEnvios();
  atualizarPillEnvios();
  bombearFilaEnvios();

  const secEnvios = $('sec-lista-envios');
  if (!secEnvios.hidden) {
    requestAnimationFrame(() => {
      secEnvios.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    });
  }
}

function bombearFilaEnvios() {
  while (estado.enviosAtivos < MAX_ENVIOS_SIMULTANEOS) {
    const prox = estado.envios.find((e) => e.estado === 'aguardando');
    if (!prox) break;
    estado.enviosAtivos += 1;
    executarEnvioRetomavel(prox).finally(() => {
      estado.enviosAtivos -= 1;
      atualizarPillEnvios();
      bombearFilaEnvios();
    });
  }
}

function enviarBlocoXhr(envioId, offset, blob, onProgresso) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', `/api/envios/${encodeURIComponent(envioId)}?offset=${offset}`, true);
    xhr.withCredentials = true;

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable) {
        onProgresso(offset + ev.loaded);
      }
    };

    xhr.onload = () => {
      let json = null;
      try {
        json = JSON.parse(xhr.responseText);
      } catch {
        json = null;
      }
      resolve({ status: xhr.status, json });
    };

    xhr.onerror = () => reject(new Error('Falha de rede durante o envio.'));
    xhr.ontimeout = () => reject(new Error('Tempo esgotado ao enviar bloco.'));
    xhr.send(blob);
  });
}

function aguardar(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function executarEnvioRetomavel(item) {
  item.erro = null;
  item.estado = 'enviando';
  renderizarListaEnvios();
  atualizarPillEnvios();

  try {
    // 1. Iniciar sessão de envio (ou consultar posição atual se retomando)
    if (!item.envioId) {
      const inicio = await apiJson('/api/envios', {
        method: 'POST',
        body: {
          nome: item.nome,
          tamanho: item.total,
          modo: item.modo,
          modificado: item.file.lastModified || Date.now(),
        },
      });
      item.envioId = inicio.id;
      item.recebido = Number(inicio.recebido) || 0;
      item.bloco = Number(inicio.bloco) || 4 * 1024 * 1024;
    } else {
      const statusRemoto = await apiJson(`/api/envios/${encodeURIComponent(item.envioId)}`);
      item.recebido = Number(statusRemoto.recebido) || 0;
    }

    // 2. Enviar em blocos com tratamento de 409 e retomada após queda de conexão
    let offset = item.recebido;
    let tentativas = 0;

    while (offset < item.total) {
      const fim = Math.min(item.total, offset + item.bloco);
      const fatia = item.file.slice(offset, fim);

      try {
        const resp = await enviarBlocoXhr(item.envioId, offset, fatia, (bytesAtual) => {
          item.recebido = Math.min(item.total, bytesAtual);
          atualizarItemEnvioNoDom(item);
          atualizarPillEnvios();
        });

        if (resp.status >= 200 && resp.status < 300) {
          offset = Number(resp.json?.recebido ?? fim);
          item.recebido = offset;
          tentativas = 0;
          atualizarItemEnvioNoDom(item);
          continue;
        }

        if (resp.status === 409 && resp.json && typeof resp.json.recebido === 'number') {
          // Servidor informa exatamente de onde retomar
          offset = resp.json.recebido;
          item.recebido = offset;
          atualizarItemEnvioNoDom(item);
          continue;
        }

        if (resp.status === 401) {
          lidarSessaoExpirada();
          throw new ErroApi('Sua sessão expirou.', 401);
        }

        if (resp.status >= 400 && resp.status < 500) {
          throw new ErroApi(resp.json?.erro || `Erro ao enviar (${resp.status}).`, resp.status);
        }

        throw new Error(resp.json?.erro || `Erro temporário (${resp.status}).`);
      } catch (err) {
        if (err instanceof ErroApi && err.status >= 400 && err.status < 500) {
          throw err;
        }
        tentativas += 1;
        if (tentativas > MAX_TENTATIVAS_BLOCO) {
          throw new Error('Conexão interrompida. Toque em "Tentar novamente" para retomar de onde parou.');
        }
        item.estado = 'retomando';
        atualizarItemEnvioNoDom(item);
        await aguardar(Math.min(5000, 900 * tentativas));

        // Consulta GET /api/envios/{id} para retomar do byte exato recebido
        try {
          const pos = await apiJson(`/api/envios/${encodeURIComponent(item.envioId)}`);
          offset = Number(pos.recebido) || offset;
          item.recebido = offset;
        } catch {
          // Tenta novamente no próximo ciclo
        }
        item.estado = 'enviando';
        atualizarItemEnvioNoDom(item);
      }
    }

    // 3. Concluir envio
    item.estado = 'concluindo';
    item.recebido = item.total;
    atualizarItemEnvioNoDom(item);

    const arquivo = await apiJson(`/api/envios/${encodeURIComponent(item.envioId)}/concluir`, {
      method: 'POST',
    });

    item.arquivoId = arquivo.id;
    item.arquivo = arquivo;
    item.estado = arquivo.status || 'na_fila';
    item.erro = arquivo.erro || null;

    inserirOuAtualizarArquivo(arquivo);
    await carregarResumo();
    renderizarListaEnvios();
    atualizarPillEnvios();
    atualizarPolling();
  } catch (err) {
    item.estado = 'erro';
    item.erro = err.message || 'Não foi possível enviar o arquivo.';
    renderizarListaEnvios();
    atualizarPillEnvios();
  }
}

function renderizarListaEnvios() {
  const sec = $('sec-lista-envios');
  const ul = $('lista-envios');
  const btnLimpar = $('btn-limpar-envios');

  if (estado.envios.length === 0) {
    sec.hidden = true;
    ul.innerHTML = '';
    return;
  }

  sec.hidden = false;
  const temConcluidos = estado.envios.some((e) => e.estado === 'pronto' || e.estado === 'erro');
  btnLimpar.hidden = !temConcluidos;

  ul.innerHTML = '';
  for (const item of estado.envios) {
    const li = document.createElement('li');
    li.className = 'envio-item';
    li.dataset.localId = item.localId;
    preencherItemEnvio(li, item);
    ul.appendChild(li);
  }
}

function atualizarItemEnvioNoDom(item) {
  const li = document.querySelector(`.envio-item[data-local-id="${CSS.escape(item.localId)}"]`);
  if (li) preencherItemEnvio(li, item);
}

function preencherItemEnvio(li, item) {
  const modoTexto = item.modo === 'fiel' ? '100% fiel' : 'Máximo';
  let statusHtml = '';
  let statusClasse = '';
  let barraHtml = '';

  if (item.estado === 'aguardando') {
    statusHtml = `<span>Aguardando na fila…</span><span class="tabular">${formatarBytes(item.total)}</span>`;
    barraHtml = '<div class="envio-barra"><div class="envio-barra-fill" style="width: 0%"></div></div>';
  } else if (item.estado === 'enviando' || item.estado === 'concluindo') {
    const pct = item.total > 0 ? Math.min(100, Math.round((item.recebido / item.total) * 100)) : 100;
    statusHtml = `<span class="tabular">${formatarBytes(item.recebido)} de ${formatarBytes(item.total)}</span><span class="tabular">${pct}%</span>`;
    barraHtml = `<div class="envio-barra"><div class="envio-barra-fill" style="width: ${pct}%"></div></div>`;
  } else if (item.estado === 'retomando') {
    const pct = item.total > 0 ? Math.min(100, Math.round((item.recebido / item.total) * 100)) : 0;
    statusHtml = `<span>Retomando conexão…</span><span class="tabular">${pct}%</span>`;
    barraHtml = `<div class="envio-barra"><div class="envio-barra-fill" style="width: ${pct}%"></div></div>`;
  } else if (item.estado === 'na_fila' || item.estado === 'compactando') {
    const prog = item.arquivo?.progresso;
    const pctTexto = prog && prog > 0 ? ` ${Math.round(prog)}%` : '';
    statusHtml = `<span>compactando…${pctTexto}</span><span class="tabular">${formatarBytes(item.total)}</span>`;
    const largura = prog && prog > 0 ? Math.min(100, prog) : 35;
    barraHtml = `<div class="envio-barra"><div class="envio-barra-fill compactando" style="width: ${largura}%"></div></div>`;
  } else if (item.estado === 'pronto' && item.arquivo) {
    statusClasse = 'sucesso';
    const a = item.arquivo;
    const resumoBytes = `✓ ${formatarBytes(a.original)} → ${formatarBytes(a.guardado)} · ${formatarEconomia(a.economia)}`;
    const extraDup = a.duplicata_de ? ' · já estava na nuvem' : '';
    statusHtml = `<span class="tabular">${resumoBytes}${extraDup}</span>`;
  } else if (item.estado === 'erro') {
    statusClasse = 'erro';
    statusHtml = `<span>${escaparHtml(item.erro || 'Erro ao enviar')}</span><button type="button" class="btn-texto-sutil btn-retomar-envio" data-retomar="${escaparHtml(item.localId)}">Tentar novamente</button>`;
  }

  li.innerHTML = `
    <div class="envio-linha-topo">
      <span class="envio-nome" title="${escaparHtml(item.nome)}">${escaparHtml(item.nome)}</span>
      <span class="envio-modo-tag">${modoTexto}</span>
    </div>
    <div class="envio-status ${statusClasse}">${statusHtml}</div>
    ${barraHtml}
  `;
}

function atualizarPillEnvios() {
  const pill = $('btn-pill-envios');
  const enviando = estado.envios.filter((e) =>
    ['aguardando', 'enviando', 'retomando', 'concluindo'].includes(e.estado)
  );
  const compactando = estado.envios.filter((e) => e.estado === 'na_fila' || e.estado === 'compactando');

  if (enviando.length > 0) {
    const total = enviando.reduce((s, e) => s + (e.total || 0), 0);
    const rec = enviando.reduce((s, e) => s + (e.recebido || 0), 0);
    const pct = total > 0 ? Math.min(100, Math.round((rec / total) * 100)) : 0;
    $('pill-envios-texto').textContent = `Enviando ${enviando.length} · ${pct}%`;
    pill.hidden = false;
  } else if (compactando.length > 0) {
    $('pill-envios-texto').textContent =
      compactando.length === 1 ? 'Compactando 1…' : `Compactando ${compactando.length}…`;
    pill.hidden = false;
  } else {
    pill.hidden = true;
  }
}

function escaparHtml(str) {
  return String(str)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

// ---------------- Visualizador (Swipe, Pinça/Zoom, Vídeo, Info, SHA-256) ----------------

const zoom = {
  scale: 1,
  x: 0,
  y: 0,
  pinchDist0: 0,
  pinchScale0: 1,
  arrastando: false,
  inicioX: 0,
  inicioY: 0,
  baseX: 0,
  baseY: 0,
  deslocSwipeX: 0,
  ultimoToque: 0,
  moveu: false,
};

function resetarZoom(animar = false) {
  zoom.scale = 1;
  zoom.x = 0;
  zoom.y = 0;
  zoom.deslocSwipeX = 0;
  aplicarTransformFoto(animar);
}

function aplicarTransformFoto(animar = false) {
  const img = $('vis-foto');
  img.style.transition = animar ? 'transform 0.28s var(--spring)' : 'none';
  img.style.transform = `translate3d(${zoom.x + zoom.deslocSwipeX}px, ${zoom.y}px, 0) scale(${zoom.scale})`;
}

function abrirVisualizadorPorId(id) {
  const idx = estado.arquivos.findIndex((a) => a.id === id);
  if (idx < 0) return;
  estado.visIndice = idx;
  estado.visInfoAberta = false;
  const vis = $('visualizador');
  vis.hidden = false;
  vis.classList.remove('chrome-oculto', 'info-aberta');
  $('vis-info-painel').hidden = true;
  $('vis-btn-info').classList.remove('ativo');
  $('vis-btn-info').setAttribute('aria-expanded', 'false');
  atualizarBloqueioRolagem();
  renderizarVisualizadorAtual();
}

function fecharVisualizador() {
  const vis = $('visualizador');
  if (vis.hidden) return;
  const video = $('vis-video');
  video.pause();
  video.removeAttribute('src');
  video.load();
  vis.hidden = true;
  estado.visIndice = -1;
  estado.visInfoAberta = false;
  atualizarBloqueioRolagem();
}

function navegarVisualizador(delta) {
  if (estado.visIndice < 0) return;
  const prox = estado.visIndice + delta;
  if (prox < 0 || prox >= estado.arquivos.length) return;
  estado.visIndice = prox;
  renderizarVisualizadorAtual();
}

function renderizarVisualizadorAtual() {
  const arq = estado.arquivos[estado.visIndice];
  if (!arq) {
    fecharVisualizador();
    return;
  }

  // Parar vídeo anterior
  const video = $('vis-video');
  video.pause();
  video.removeAttribute('src');

  $('vis-data').textContent = fmtDataCurta.format(new Date(arq.data || arq.enviado || Date.now()));
  $('vis-contador').textContent = `${fmtInteiro.format(estado.visIndice + 1)} de ${fmtInteiro.format(estado.arquivos.length)}`;

  $('vis-anterior').hidden = estado.visIndice <= 0;
  $('vis-proximo').hidden = estado.visIndice >= estado.arquivos.length - 1;

  const fotoBox = $('vis-foto-container');
  const videoBox = $('vis-video-container');
  const statusBox = $('vis-status-container');
  const fallbackBox = $('vis-video-fallback');

  fotoBox.hidden = true;
  videoBox.hidden = true;
  statusBox.hidden = true;
  fallbackBox.hidden = true;
  video.hidden = false;
  resetarZoom(false);

  if (arq.status === 'na_fila' || arq.status === 'compactando') {
    statusBox.hidden = false;
    $('vis-status-icone').hidden = false;
    $('vis-status-titulo').textContent =
      arq.status === 'na_fila' ? 'Na fila de compactação' : `Compactando… ${Math.round(arq.progresso || 0)}%`;
    $('vis-status-desc').textContent = 'Assim que terminar, a prévia aparece aqui automaticamente.';
  } else if (arq.status === 'erro') {
    statusBox.hidden = false;
    $('vis-status-icone').hidden = true;
    $('vis-status-titulo').textContent = 'Não foi possível processar este arquivo';
    $('vis-status-desc').textContent = arq.erro || 'Ocorreu um erro durante a compactação.';
  } else if (arq.tipo === 'video') {
    videoBox.hidden = false;
    const posterUrl = `/api/arquivos/${encodeURIComponent(arq.id)}/miniatura`;
    video.poster = posterUrl;
    $('vis-video-poster').src = posterUrl;
    video.src = `/api/arquivos/${encodeURIComponent(arq.id)}/ver`;
    video.load();
  } else {
    fotoBox.hidden = false;
    const img = $('vis-foto');
    img.alt = arq.nome;
    // Mostra a versão 2048px
    img.src = `/api/arquivos/${encodeURIComponent(arq.id)}/ver`;
  }

  preencherPainelInfo(arq);
}

function alternarPainelInfo(forcarEstado) {
  const abrir = typeof forcarEstado === 'boolean' ? forcarEstado : !estado.visInfoAberta;
  estado.visInfoAberta = abrir;
  $('vis-info-painel').hidden = !abrir;
  $('visualizador').classList.toggle('info-aberta', abrir);
  $('vis-btn-info').classList.toggle('ativo', abrir);
  $('vis-btn-info').setAttribute('aria-expanded', abrir ? 'true' : 'false');
  if (abrir) {
    $('visualizador').classList.remove('chrome-oculto');
  }
}

function preencherPainelInfo(arq) {
  $('info-nome').textContent = arq.nome;
  $('info-data').textContent = fmtDataCompleta.format(new Date(arq.data || arq.enviado || Date.now()));

  const orig = Number(arq.original) || 0;
  const guard = Number(arq.guardado) || 0;
  const economizado = Math.max(0, orig - guard);

  if (arq.status === 'pronto' && orig > 0) {
    $('info-economia-pct').textContent = formatarEconomia(arq.economia);
    $('info-economia-bytes').textContent = `${formatarBytes(economizado)} economizados`;
    $('info-original-bytes').textContent = formatarBytes(orig);
    $('info-guardado-bytes').textContent = formatarBytes(guard);
    const ratio = Math.max(3, Math.min(100, (guard / orig) * 100));
    $('info-guardado-barra').style.width = `${ratio.toFixed(1)}%`;
  } else {
    $('info-economia-pct').textContent = '—';
    $('info-economia-bytes').textContent = arq.status === 'erro' ? 'Erro' : 'Em andamento';
    $('info-original-bytes').textContent = formatarBytes(orig);
    $('info-guardado-bytes').textContent = '—';
    $('info-guardado-barra').style.width = '0%';
  }

  $('info-modo').textContent = arq.modo === 'fiel' ? '100% fiel' : 'Máximo';
  $('info-metodo').textContent = arq.metodo || '—';

  // Dimensões / duração
  const partesDetalhe = [];
  if (arq.largura && arq.altura) partesDetalhe.push(`${arq.largura} × ${arq.altura} px`);
  if (arq.duracao != null) partesDetalhe.push(formatarDuracao(arq.duracao));
  if (partesDetalhe.length > 0) {
    $('info-dimensoes').textContent = partesDetalhe.join(' · ');
    $('info-linha-dimensoes').hidden = false;
  } else {
    $('info-linha-dimensoes').hidden = true;
  }

  $('info-linha-conferido').hidden = !arq.conferido;
  $('info-sha256').textContent = arq.sha256 || '—';
  $('btn-copiar-sha').textContent = 'Copiar';

  // Limpa estados transitórios ao trocar de arquivo
  const banner = $('info-verificacao');
  banner.hidden = true;
  banner.className = 'verificacao-banner';
  banner.textContent = '';

  const btnBaixar = $('btn-info-baixar');
  btnBaixar.disabled = arq.status !== 'pronto';
  btnBaixar.textContent = arq.modo === 'fiel' ? 'Baixar original' : 'Baixar';

  $('btn-info-apagar').hidden = false;
  $('info-confirmar-apagar').hidden = true;
}

async function baixarArquivoAtual() {
  const arq = estado.arquivos[estado.visIndice];
  if (!arq || arq.status !== 'pronto') return;

  const btn = $('btn-info-baixar');
  const textoOriginal = arq.modo === 'fiel' ? 'Baixar original' : 'Baixar';
  const banner = $('info-verificacao');
  banner.hidden = true;

  btn.disabled = true;
  btn.textContent = arq.modo === 'fiel' ? 'Baixando e conferindo SHA-256…' : 'Baixando…';

  try {
    const res = await fetch(`/api/arquivos/${encodeURIComponent(arq.id)}/baixar`, {
      credentials: 'same-origin',
    });
    if (!res.ok) {
      let msg = `Não foi possível baixar (${res.status}).`;
      try {
        const j = await res.json();
        if (j?.erro) msg = j.erro;
      } catch {
        // ignora
      }
      throw new Error(msg);
    }

    const buf = await res.arrayBuffer();
    const bytes = new Uint8Array(buf);
    const headerSha = (res.headers.get('X-SHA256') || '').trim().toLowerCase();
    const cd = res.headers.get('Content-Disposition');
    const fallbackNome =
      arq.modo === 'fiel'
        ? arq.nome
        : `${arq.nome.replace(/\.[^.]+$/, '')}.${arq.tipo === 'video' ? 'mp4' : 'avif'}`;
    const nomeDownload = extrairNomeContentDisposition(cd, fallbackNome);

    if (arq.modo === 'fiel') {
      // Calcula SHA-256 em JS puro (web/sha256.js) para funcionar mesmo em HTTP local
      const calculado = window.sha256(bytes).toLowerCase();
      const esperado = (headerSha || arq.sha256 || '').trim().toLowerCase();
      if (esperado && calculado === esperado) {
        banner.className = 'verificacao-banner ok';
        banner.textContent = '✓ Idêntico ao original';
        banner.hidden = false;
        if (!estado.visInfoAberta) {
          mostrarToast('✓ Idêntico ao original');
        }
      } else if (esperado) {
        banner.className = 'verificacao-banner erro';
        banner.textContent = 'Atenção: o SHA-256 baixado não conferiu com o registrado.';
        banner.hidden = false;
      }
    }

    const blob = new Blob([bytes], { type: res.headers.get('Content-Type') || 'application/octet-stream' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = nomeDownload;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (err) {
    mostrarToast(err.message || 'Erro ao baixar arquivo.');
  } finally {
    btn.disabled = false;
    btn.textContent = textoOriginal;
  }
}

async function confirmarExclusaoAtual() {
  const arq = estado.arquivos[estado.visIndice];
  if (!arq) return;

  const btnConf = $('btn-confirmar-apagar');
  btnConf.disabled = true;
  btnConf.textContent = 'Apagando…';

  try {
    await apiJson(`/api/arquivos/${encodeURIComponent(arq.id)}`, { method: 'DELETE' });
    estado.arquivos.splice(estado.visIndice, 1);
    renderizarGaleria();
    await carregarResumo();
    mostrarToast('Arquivo apagado');

    if (estado.arquivos.length === 0) {
      fecharVisualizador();
    } else {
      if (estado.visIndice >= estado.arquivos.length) {
        estado.visIndice = estado.arquivos.length - 1;
      }
      renderizarVisualizadorAtual();
    }
  } catch (err) {
    mostrarToast(err.message || 'Erro ao apagar arquivo.');
  } finally {
    btnConf.disabled = false;
    btnConf.textContent = 'Confirmar exclusão';
  }
}

function configurarGestosVisualizador() {
  const container = $('vis-foto-container');
  const palco = $('vis-palco');

  const distEntre = (t1, t2) => Math.hypot(t2.clientX - t1.clientX, t2.clientY - t1.clientY);

  container.addEventListener(
    'touchstart',
    (ev) => {
      if (ev.touches.length === 2) {
        zoom.pinchDist0 = distEntre(ev.touches[0], ev.touches[1]);
        zoom.pinchScale0 = zoom.scale;
        zoom.arrastando = false;
      } else if (ev.touches.length === 1) {
        const t = ev.touches[0];
        zoom.arrastando = true;
        zoom.moveu = false;
        zoom.inicioX = t.clientX;
        zoom.inicioY = t.clientY;
        zoom.baseX = zoom.x;
        zoom.baseY = zoom.y;
        zoom.deslocSwipeX = 0;
      }
    },
    { passive: true }
  );

  container.addEventListener(
    'touchmove',
    (ev) => {
      if (ev.touches.length === 2 && zoom.pinchDist0 > 0) {
        ev.preventDefault();
        const dist = distEntre(ev.touches[0], ev.touches[1]);
        zoom.scale = Math.max(1, Math.min(5, zoom.pinchScale0 * (dist / zoom.pinchDist0)));
        if (zoom.scale <= 1.02) {
          zoom.x = 0;
          zoom.y = 0;
        }
        zoom.moveu = true;
        aplicarTransformFoto(false);
      } else if (ev.touches.length === 1 && zoom.arrastando) {
        const t = ev.touches[0];
        const dx = t.clientX - zoom.inicioX;
        const dy = t.clientY - zoom.inicioY;
        if (Math.hypot(dx, dy) > 8) zoom.moveu = true;

        if (zoom.scale > 1.02) {
          ev.preventDefault();
          zoom.x = zoom.baseX + dx;
          zoom.y = zoom.baseY + dy;
          aplicarTransformFoto(false);
        } else if (Math.abs(dx) > Math.abs(dy)) {
          ev.preventDefault();
          zoom.deslocSwipeX = dx;
          aplicarTransformFoto(false);
        }
      }
    },
    { passive: false }
  );

  container.addEventListener('touchend', (ev) => {
    if (ev.touches.length < 2) {
      zoom.pinchDist0 = 0;
    }
    if (ev.touches.length === 0) {
      if (zoom.arrastando) {
        zoom.arrastando = false;
        if (zoom.scale <= 1.02 && Math.abs(zoom.deslocSwipeX) > 56) {
          const dir = zoom.deslocSwipeX < 0 ? 1 : -1;
          zoom.deslocSwipeX = 0;
          navegarVisualizador(dir);
          return;
        }
        if (zoom.deslocSwipeX !== 0) {
          zoom.deslocSwipeX = 0;
          aplicarTransformFoto(true);
        }
        if (!zoom.moveu) {
          const agora = Date.now();
          if (agora - zoom.ultimoToque < 280) {
            zoom.ultimoToque = 0;
            if (zoom.scale > 1.1) {
              resetarZoom(true);
            } else {
              zoom.scale = 2.4;
              aplicarTransformFoto(true);
            }
          } else {
            zoom.ultimoToque = agora;
            if (!estado.visInfoAberta) {
              $('visualizador').classList.toggle('chrome-oculto');
            }
          }
        }
      }
      if (zoom.scale < 1.05) {
        resetarZoom(true);
      }
    }
  });

  // Duplo clique no desktop alterna zoom
  container.addEventListener('dblclick', () => {
    if (zoom.scale > 1.1) {
      resetarZoom(true);
    } else {
      zoom.scale = 2.3;
      aplicarTransformFoto(true);
    }
  });

  // Swipe horizontal no vídeo / palco (quando não está em zoom)
  let palcoTouchX = null;
  palco.addEventListener(
    'touchstart',
    (ev) => {
      if (ev.target.closest('#vis-foto-container') || ev.touches.length !== 1) return;
      palcoTouchX = ev.touches[0].clientX;
    },
    { passive: true }
  );
  palco.addEventListener('touchend', (ev) => {
    if (palcoTouchX === null) return;
    const dx = ev.changedTouches[0].clientX - palcoTouchX;
    palcoTouchX = null;
    if (Math.abs(dx) > 64) {
      navegarVisualizador(dx < 0 ? 1 : -1);
    }
  });
}

// ---------------- Tela de Ajustes ----------------

async function abrirAjustes() {
  mostrarTela('ajustes');
  $('aj-usuario-nome').textContent = estado.usuario?.nome || '—';
  $('sec-pessoas').hidden = !estado.usuario?.admin;
  $('form-nova-pessoa').hidden = true;
  $('nova-pessoa-erro').hidden = true;
  $('instalar-prompt-wrap').hidden = !estado.promptInstalar;

  await carregarResumo();
  renderizarAjustesArmazenamento();

  if (estado.usuario?.admin) {
    await carregarUsuarios();
  }
}

function renderizarAjustesArmazenamento() {
  const r = estado.resumo;
  if (!r) return;

  const total = r.disco?.total || 0;
  const livre = r.disco?.livre || 0;
  const usado = Math.max(0, total - livre);
  aplicarBarraDisco($('aj-disco-fill'), usado, total);
  $('aj-disco-numeros').textContent = `${formatarBytes(usado)} usados · ${formatarBytes(livre)} livres de ${formatarBytes(total)}`;

  const nb = r.notebook;
  $('aj-notebook-info').textContent = nb ? `${nb.nome} (${nb.ip})` : 'Notebook local';
  $('aj-fila-info').textContent =
    r.fila > 0
      ? r.fila === 1
        ? '1 arquivo na fila'
        : `${fmtInteiro.format(r.fila)} arquivos na fila`
      : 'Fila vazia';

  const preencherModo = (dados, pctEl, bytesEl) => {
    const orig = Number(dados?.original) || 0;
    const guard = Number(dados?.guardado) || 0;
    if (orig <= 0) {
      pctEl.textContent = '—';
      bytesEl.textContent = 'Sem arquivos neste modo';
      return;
    }
    const pct = (1 - guard / orig) * 100;
    const econ = Math.max(0, orig - guard);
    pctEl.textContent = formatarEconomia(pct);
    bytesEl.textContent = `${formatarBytes(guard)} de ${formatarBytes(orig)} (${formatarBytes(econ)} economizados)`;
  };

  preencherModo(r.por_modo?.fiel, $('aj-fiel-econ'), $('aj-fiel-bytes'));
  preencherModo(r.por_modo?.maximo, $('aj-max-econ'), $('aj-max-bytes'));
}

async function carregarUsuarios() {
  try {
    estado.usuarios = await apiJson('/api/usuarios');
    renderizarListaPessoas();
  } catch (err) {
    if (err.status !== 401) {
      mostrarToast(err.message || 'Erro ao carregar pessoas.');
    }
  }
}

function renderizarListaPessoas() {
  const ul = $('lista-pessoas');
  ul.innerHTML = '';

  for (const u of estado.usuarios) {
    const ehAtual = estado.usuario && u.nome === estado.usuario.nome;
    const li = document.createElement('li');
    li.className = 'pessoa-item';
    li.dataset.usuario = u.nome;

    const qtdArq = u.arquivos === 1 ? '1 arquivo' : `${fmtInteiro.format(u.arquivos || 0)} arquivos`;
    const meta = `${qtdArq} · ${formatarBytes(u.guardado || 0)}`;

    li.innerHTML = `
      <div class="pessoa-linha">
        <div class="pessoa-info">
          <div class="pessoa-avatar" aria-hidden="true">${escaparHtml((u.nome || '?').slice(0, 1))}</div>
          <div>
            <div class="pessoa-nome-linha">
              <span class="pessoa-nome">${escaparHtml(u.nome)}</span>
              ${u.admin ? '<span class="badge-admin">Admin</span>' : ''}
              ${ehAtual ? '<span class="texto-secundario">(você)</span>' : ''}
            </div>
            <div class="texto-secundario tabular">${meta}</div>
          </div>
        </div>
        ${ehAtual ? '' : `<button type="button" class="btn-perigo-texto btn-pedir-remover-pessoa" data-nome="${escaparHtml(u.nome)}">Remover</button>`}
      </div>
      <div class="pessoa-confirmar" hidden>
        <span>Remover <strong>${escaparHtml(u.nome)}</strong> e seus arquivos?</span>
        <div class="pessoa-confirmar-botoes">
          <button type="button" class="btn btn-secundario btn-sm btn-cancelar-remover-pessoa">Cancelar</button>
          <button type="button" class="btn btn-perigo btn-sm btn-confirmar-remover-pessoa" data-nome="${escaparHtml(u.nome)}">Remover</button>
        </div>
      </div>
    `;
    ul.appendChild(li);
  }
}

async function enviarNovaPessoa(ev) {
  ev.preventDefault();
  const nome = $('nova-pessoa-nome').value.trim();
  const senha = $('nova-pessoa-senha').value;
  const admin = $('nova-pessoa-admin').checked;
  const erroEl = $('nova-pessoa-erro');
  erroEl.hidden = true;

  if (nome.length < 2) {
    erroEl.textContent = 'Informe um nome com pelo menos 2 caracteres.';
    erroEl.hidden = false;
    return;
  }
  if (senha.length < 4) {
    erroEl.textContent = 'A senha precisa ter pelo menos 4 caracteres.';
    erroEl.hidden = false;
    return;
  }

  const btn = $('btn-criar-pessoa');
  btn.disabled = true;

  try {
    await apiJson('/api/usuarios', { method: 'POST', body: { nome, senha, admin } });
    $('form-nova-pessoa').reset();
    $('form-nova-pessoa').hidden = true;
    await carregarUsuarios();
    mostrarToast(`Conta "${nome}" criada`);
  } catch (err) {
    erroEl.textContent = err.message;
    erroEl.hidden = false;
  } finally {
    btn.disabled = false;
  }
}

async function removerPessoa(nome) {
  try {
    await apiJson(`/api/usuarios/${encodeURIComponent(nome)}`, { method: 'DELETE' });
    await carregarUsuarios();
    mostrarToast(`Conta "${nome}" removida`);
  } catch (err) {
    mostrarToast(err.message || 'Não foi possível remover a conta.');
  }
}

// ---------------- Eventos Globais ----------------

function configurarEventosGlobais() {
  // Retry de conexão inicial
  $('btn-tentar-conexao').addEventListener('click', verificarEstadoInicial);

  // Forms de autenticação
  $('form-criar-conta').addEventListener('submit', enviarCriarConta);
  $('form-entrar').addEventListener('submit', enviarLogin);

  // Mostrar/ocultar senha
  document.querySelectorAll('.btn-ver-senha').forEach((btn) => {
    btn.addEventListener('click', () => {
      const input = $(btn.dataset.alvo);
      const visivel = input.type === 'text';
      input.type = visivel ? 'password' : 'text';
      btn.setAttribute('aria-pressed', visivel ? 'false' : 'true');
      btn.setAttribute('aria-label', visivel ? 'Mostrar senha' : 'Ocultar senha');
    });
  });

  // Navegação principal
  $('btn-ajustes').addEventListener('click', abrirAjustes);
  $('btn-voltar-galeria').addEventListener('click', () => {
    mostrarTela('galeria');
    carregarResumo();
  });
  $('btn-sair').addEventListener('click', sairDaConta);

  // Filtros segmented control
  document.querySelectorAll('.segmented-btn').forEach((btn) => {
    btn.addEventListener('click', () => mudarFiltro(btn.dataset.filtro));
  });

  // Abrir visualizador ao clicar num tile da galeria
  $('galeria-grupos').addEventListener('click', (ev) => {
    const tile = ev.target.closest('.tile');
    if (tile && tile.dataset.id) {
      abrirVisualizadorPorId(tile.dataset.id);
    }
  });

  // Paginação infinita com IntersectionObserver
  const observer = new IntersectionObserver(
    (entries) => {
      if (entries.some((e) => e.isIntersecting) && estado.mais && !estado.carregandoLista) {
        carregarArquivos({ reiniciar: false });
      }
    },
    { rootMargin: '400px 0px' }
  );
  observer.observe($('galeria-sentinela'));

  // Sheet de Enviar
  $('btn-fab-enviar').addEventListener('click', abrirSheetEnviar);
  $('btn-vazio-enviar').addEventListener('click', abrirSheetEnviar);
  $('btn-pill-envios').addEventListener('click', abrirSheetEnviar);
  document.querySelectorAll('[data-fechar-enviar]').forEach((el) => {
    el.addEventListener('click', fecharSheetEnviar);
  });

  $('input-arquivos').addEventListener('change', (ev) => {
    adicionarArquivosSelecionados(ev.target.files);
    ev.target.value = '';
  });

  // Drag & drop na zona de arquivos (desktop)
  const zona = $('zona-arquivos');
  ['dragenter', 'dragover'].forEach((evt) => {
    zona.addEventListener(evt, (ev) => {
      ev.preventDefault();
      zona.classList.add('arrastando');
    });
  });
  ['dragleave', 'drop'].forEach((evt) => {
    zona.addEventListener(evt, (ev) => {
      ev.preventDefault();
      zona.classList.remove('arrastando');
    });
  });
  zona.addEventListener('drop', (ev) => {
    adicionarArquivosSelecionados(ev.dataTransfer?.files);
  });

  $('btn-limpar-selecao').addEventListener('click', () => {
    estado.selecionados = [];
    renderizarSelecaoEnvio();
  });

  document.querySelectorAll('.modo-card').forEach((card) => {
    card.addEventListener('click', () => selecionarModoEnvio(card.dataset.modo));
  });

  $('btn-iniciar-envio').addEventListener('click', iniciarFilaEnvios);

  $('btn-limpar-envios').addEventListener('click', () => {
    estado.envios = estado.envios.filter((e) => e.estado !== 'pronto' && e.estado !== 'erro');
    renderizarListaEnvios();
    atualizarPillEnvios();
  });

  $('lista-envios').addEventListener('click', (ev) => {
    const btn = ev.target.closest('.btn-retomar-envio');
    if (!btn) return;
    const item = estado.envios.find((e) => e.localId === btn.dataset.retomar);
    if (!item) return;
    item.estado = 'aguardando';
    item.erro = null;
    renderizarListaEnvios();
    bombearFilaEnvios();
  });

  // Visualizador
  $('vis-fechar').addEventListener('click', fecharVisualizador);
  $('vis-anterior').addEventListener('click', () => navegarVisualizador(-1));
  $('vis-proximo').addEventListener('click', () => navegarVisualizador(1));
  $('vis-btn-info').addEventListener('click', () => alternarPainelInfo());
  $('info-fechar').addEventListener('click', () => alternarPainelInfo(false));

  // Fallback de vídeo H.265 que o navegador não consegue tocar
  $('vis-video').addEventListener('error', () => {
    const arq = estado.arquivos[estado.visIndice];
    if (!arq || arq.tipo !== 'video' || arq.status !== 'pronto') return;
    $('vis-video').hidden = true;
    $('vis-video-fallback').hidden = false;
  });
  $('vis-fallback-baixar').addEventListener('click', baixarArquivoAtual);

  // Painel de Info: copiar SHA-256, baixar e apagar com confirmação inline
  $('btn-copiar-sha').addEventListener('click', async () => {
    const sha = $('info-sha256').textContent;
    if (!sha || sha === '—') return;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(sha);
      } else {
        const tmp = document.createElement('textarea');
        tmp.value = sha;
        tmp.style.position = 'fixed';
        tmp.style.opacity = '0';
        document.body.appendChild(tmp);
        tmp.select();
        document.execCommand('copy');
        tmp.remove();
      }
      $('btn-copiar-sha').textContent = 'Copiado ✓';
      setTimeout(() => {
        $('btn-copiar-sha').textContent = 'Copiar';
      }, 1800);
    } catch {
      mostrarToast('Não foi possível copiar o SHA-256.');
    }
  });

  $('btn-info-baixar').addEventListener('click', baixarArquivoAtual);

  $('btn-info-apagar').addEventListener('click', () => {
    $('btn-info-apagar').hidden = true;
    $('info-confirmar-apagar').hidden = false;
  });

  $('btn-cancelar-apagar').addEventListener('click', () => {
    $('info-confirmar-apagar').hidden = true;
    $('btn-info-apagar').hidden = false;
  });

  $('btn-confirmar-apagar').addEventListener('click', confirmarExclusaoAtual);

  configurarGestosVisualizador();

  // Ajustes: Pessoas
  $('btn-abrir-nova-pessoa').addEventListener('click', () => {
    const form = $('form-nova-pessoa');
    form.hidden = !form.hidden;
    $('nova-pessoa-erro').hidden = true;
    if (!form.hidden) $('nova-pessoa-nome').focus();
  });

  $('btn-cancelar-pessoa').addEventListener('click', () => {
    $('form-nova-pessoa').hidden = true;
    $('form-nova-pessoa').reset();
    $('nova-pessoa-erro').hidden = true;
  });

  $('form-nova-pessoa').addEventListener('submit', enviarNovaPessoa);

  $('lista-pessoas').addEventListener('click', (ev) => {
    const pedir = ev.target.closest('.btn-pedir-remover-pessoa');
    if (pedir) {
      const li = pedir.closest('.pessoa-item');
      li.querySelector('.pessoa-confirmar').hidden = false;
      pedir.hidden = true;
      return;
    }
    const cancelar = ev.target.closest('.btn-cancelar-remover-pessoa');
    if (cancelar) {
      const li = cancelar.closest('.pessoa-item');
      li.querySelector('.pessoa-confirmar').hidden = true;
      const btnPedir = li.querySelector('.btn-pedir-remover-pessoa');
      if (btnPedir) btnPedir.hidden = false;
      return;
    }
    const confirmar = ev.target.closest('.btn-confirmar-remover-pessoa');
    if (confirmar) {
      removerPessoa(confirmar.dataset.nome);
    }
  });

  // PWA install prompt
  window.addEventListener('beforeinstallprompt', (ev) => {
    ev.preventDefault();
    estado.promptInstalar = ev;
    if (estado.telaAtual === 'ajustes') {
      $('instalar-prompt-wrap').hidden = false;
    }
  });

  $('btn-instalar-pwa').addEventListener('click', async () => {
    if (!estado.promptInstalar) return;
    estado.promptInstalar.prompt();
    await estado.promptInstalar.userChoice;
    estado.promptInstalar = null;
    $('instalar-prompt-wrap').hidden = true;
  });

  // Atalhos de teclado
  document.addEventListener('keydown', (ev) => {
    if (!$('visualizador').hidden) {
      if (ev.key === 'Escape') {
        if (estado.visInfoAberta) alternarPainelInfo(false);
        else fecharVisualizador();
      } else if (ev.key === 'ArrowLeft') {
        navegarVisualizador(-1);
      } else if (ev.key === 'ArrowRight') {
        navegarVisualizador(1);
      } else if (ev.key === 'i' || ev.key === 'I') {
        alternarPainelInfo();
      }
      return;
    }

    if (!$('modal-enviar').hidden && ev.key === 'Escape') {
      fecharSheetEnviar();
    }
  });
}

iniciar();
