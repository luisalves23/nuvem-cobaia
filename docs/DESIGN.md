# Briefing de design · Nuvem Cobaia (interface web/PWA)

**O produto:** uma nuvem de fotos e vídeos que roda num notebook velho na casa da pessoa. Ela abre pelo celular, envia fotos e vídeos e escolhe como guardar. **A estrela é a economia de espaço**, mostrada com números grandes e honestos.

**Estilo:** Apple (app Fotos / Ajustes do iOS), clean, muito espaço em branco, tipografia do sistema, cantos arredondados, vidro fosco (backdrop-filter) nas barras, animações suaves e curtas (spring), claro e escuro seguindo o sistema. Mobile-first e responsivo até o desktop. **Sem frameworks e sem build:** HTML, CSS e JS puros em `web/` (o notebook só serve arquivos estáticos). Português do Brasil em tudo.

## Telas
1. **Boas-vindas / criar conta** (primeira vez, `configurado=false`): ícone grande, "Sua nuvem, no seu notebook", campos nome e senha, botão "Começar".
2. **Entrar.**
3. **Início (galeria):**
   - **Cabeçalho:** número grande "Você economizou **8,4 GB**" e uma linha menor com "1.240 arquivos · 9,1 GB guardados de 18,2 GB". Abaixo, uma barra do disco do notebook (usado/livre).
   - **Grade de miniaturas** quadradas, 3 colunas no celular e mais no desktop. Agrupa por mês ("Dezembro de 2026"). Vídeo mostra a duração no canto. Item na fila mostra um anel de progresso.
   - **Filtros:** segmented control com Tudo, Fotos e Vídeos.
   - **Botão flutuante "+"** para enviar.
4. **Enviar (sheet que sobe de baixo):** escolher arquivos (input múltiplo, aceita foto e vídeo; no celular abre a galeria) e escolher o modo em **dois cartões grandes**:
   - **100% fiel** · "Guarda sem perder nenhum bit. O original volta idêntico." · selo "Fotos ~22% menores".
   - **Máximo** · "Até 30% de perda de qualidade, quase nada de espaço." · selo "Fotos ~97% menores · vídeos ~85% menores" e um aviso discreto "o original não é guardado".
   - Depois disso, uma lista de envio com o progresso de cada arquivo (bytes enviados), depois "compactando…" e, no fim, "✓ 3,55 MB → 2,79 MB · −21,6%". Os envios continuam com a tela da galeria aberta.
5. **Visualizador:** tela cheia escura, deslizar entre itens, pinça para zoom na foto, player nativo no vídeo. Um botão "i" abre um painel com:
   - nome e data;
   - original × guardado em barras, com a economia em destaque;
   - modo, método e "Conferido bit a bit ✓";
   - SHA-256 em fonte mono, pequeno;
   - botões "Baixar original" (fiel) ou "Baixar" (máximo), e "Apagar", que pede confirmação na própria interface, sem `confirm()`.
   - Ao baixar no modo fiel, calcule o SHA-256 no navegador e mostre "✓ Idêntico ao original".
6. **Ajustes:**
   - armazenamento: disco, fila, economia por modo;
   - pessoas: o admin cria contas;
   - "Instalar no celular": instruções para Adicionar à Tela de Início;
   - "Sobre": como funciona o .cobaia, em 3 linhas;
   - sair.

## Detalhes
- Números no formato brasileiro (`8,4 GB`, `−21,6%`), com tabular-nums.
- Estados vazios bonitos: na galeria vazia, "Envie sua primeira foto" com o botão.
- Acessível: contraste, foco visível, alvos de toque de 44 px.
- PWA: `manifest.webmanifest` (nome "Nuvem Cobaia", ícones 192/512 e maskable, display standalone, cor tema), um `sw.js` que guarda o app em cache (só funciona em HTTPS ou localhost, então registre só se `isSecureContext`) e um `apple-touch-icon`.
- Ícone: uma nuvem simples com um ponto vermelho (#FF2D2D) e fundo escuro (#0C0B0B), em SVG, exportado para PNG.
- Performance: miniaturas com `loading="lazy"`, `content-visibility` e paginação infinita. Sem dependências externas: nada de CDN, porque tudo roda offline na rede de casa.
