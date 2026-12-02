# Nuvem Cobaia

**Sua nuvem de fotos e vídeos rodando num notebook velho, com um formato de compressão próprio: o `.cobaia`.**

Você abre pelo celular, envia fotos e vídeos e escolhe como guardar:

| Modo | O que faz | Quanto economiza (medido em arquivos reais de celular) |
|---|---|---|
| **100% fiel** | Guarda **sem perder nenhum bit**. Na hora de baixar, o original volta **idêntico**: mesmo tamanho, mesmos bytes, mesmo SHA-256 | Fotos JPEG de câmera: **~21% menores** · fotos do WhatsApp: **~23%** · prints PNG: **até 55%** · arquivo repetido: **100%** |
| **Máximo** | O menor arquivo com perda de até ~30% da qualidade (nota VMAF ≈ 70) | Fotos: **~97% menores** · vídeos: **~85% menores** |

Tudo fica no seu notebook: não depende de nenhum serviço pago e funciona sem internet, na rede de casa.

---

## Instalar (Debian 13 / Ubuntu 24.04)

Requisitos: notebook 64 bits (x86_64 ou ARM64), 2 GB de RAM ou mais (testado para 4 GB), Wi-Fi ou cabo.

```bash
sudo apt install -y git
git clone https://github.com/luisalves23/nuvem-cobaia.git
cd nuvem-cobaia
sudo ./instalar.sh
```

> O repositório é privado. Para clonar no notebook, entre antes no GitHub pelo terminal: `sudo apt install -y gh && gh auth login` (escolha HTTPS e entre pelo navegador ou pelo código). Outro jeito é deixar o repositório público.

No fim, o instalador mostra o endereço e um **QR code**. Aponte a câmera do celular e abra; na primeira vez, crie a sua conta.

- O serviço liga sozinho junto com o notebook.
- Para atualizar: `sudo ./atualizar.sh` (fotos, vídeos e contas ficam).
- Para remover: `sudo ./desinstalar.sh` (os dados ficam em `/var/lib/nuvem-cobaia`, a menos que você use `--apagar-dados`).

### Usar no celular como app
No iPhone (Safari): Compartilhar → **Adicionar à Tela de Início**. No Android (Chrome): menu → **Instalar app**. Para instalar como app de verdade (PWA completo), o endereço precisa ser HTTPS; veja "Acessar fora de casa".

---

## O que dá para fazer
- **Galeria** no estilo do app Fotos: miniaturas por mês, foto em tela cheia com zoom e vídeo no player.
- **Envio em blocos que continua de onde parou** se o Wi-Fi cair. Dá para mandar vários arquivos de uma vez.
- **Painel de economia:** quanto você já economizou, quanto o disco do notebook tem livre e a fila de compactação.
- **Cada foto mostra:** original × guardado, o método usado, "Conferido bit a bit ✓" e o SHA-256.
- **Baixar o original idêntico:** o celular recalcula o SHA-256 e confirma "Idêntico ao original".
- **Duplicatas:** se você enviar a mesma foto duas vezes, a segunda vira só um endereço e ocupa 0 bytes.
- **Várias pessoas:** quem administra cria contas, e cada pessoa vê só os próprios arquivos.
- **Pendrive / pasta do PC** (no terminal do notebook):
  ```bash
  nuvem-cobaia importar /media/pendrive/fotos --usuario luis           # manda tudo para a nuvem (modo fiel)
  nuvem-cobaia importar /media/pendrive/videos --usuario luis --modo maximo
  nuvem-cobaia exportar /media/pendrive/backup --usuario luis          # devolve os originais idênticos
  nuvem-cobaia endereco                                                # mostra o endereço para o celular
  nuvem-cobaia senha luis                                              # troca a senha
  ```
- **Compactador avulso** (qualquer pasta, sem usar a nuvem):
  ```bash
  cobaia testar ~/Imagens                 # mostra quanto o .cobaia economizaria, conferindo cada arquivo
  cobaia compactar foto.jpg               # cria foto.jpg.cobaia
  cobaia extrair foto.jpg.cobaia          # devolve a foto original idêntica
  cobaia compactar --maximo video.mov     # cria a versão máxima
  ```

---

## Como o `.cobaia` compacta sem perder nada
Foto JPEG já vem comprimida. Por isso, compactadores comuns (zip, 7z) quase não diminuem: em fotos de celular, o zstd e o xz tiram ~1%.

O `.cobaia` não mexe nos pixels. Ele **desmonta o JPEG** até os números que o JPEG guarda (os coeficientes DCT de cada bloco 8×8) e **prevê cada número pelos vizinhos**:
- o miolo de cada bloco, pelo bloco de cima e da esquerda;
- a borda do bloco, pela **continuidade dos pixels** entre os blocos;
- o DC (a cor média), pelas bordas.

Só a **surpresa** (o que a previsão errou) é gravada, com um **codificador aritmético** que gasta menos bits quanto mais certa a previsão. Um modelo treinado em fotos de celular acompanha o software.

Na volta, ele refaz cada byte do JPEG original, inclusive as fotos progressivas do WhatsApp e o mapa de HDR que o iPhone grava dentro da foto. Antes de apagar o arquivo enviado, a nuvem **desempacota e compara o SHA-256**. Se não bater, guarda de outro jeito.

| Tipo | Como |
|---|---|
| JPEG de câmera | coeficientes + modelo de contexto (estilo Lepton/JPEG XL, com previsão pela borda) |
| JPEG progressivo (WhatsApp, web) | o mesmo, e as "passadas" do JPEG são refeitas na volta |
| PNG (prints) | descomprime o zlib de dentro, guarda os pixels em WebP sem perda e refaz o zlib idêntico |
| HEIC, vídeos | guardados como estão: já vêm comprimidos no limite (sem perda não há como diminuir) |
| Arquivo repetido | só o endereço do primeiro |

O modo **Máximo** usa AVIF para fotos e H.265 para vídeos, que tocam no iPhone e no Android. A configuração vem de uma bancada que mediu a nota VMAF de cada arquivo (`docs/RESULTADOS.md`).

## Limites, com honestidade
- **Vídeo e HEIC no modo fiel:** praticamente 0%. O ganho sem perda está nas fotos JPEG e PNG.
- **No modo máximo, o original não é guardado.** Use o fiel para o que você não pode perder.
- **Converter vídeo no modo máximo pesa num notebook velho:** pode levar alguns minutos por minuto de vídeo. Isso roda em segundo plano, e o resto continua funcionando.
- **PNG de alguns programas** (como prints do Chrome) usa um compressor que não conseguimos refazer idêntico. Esses ficam com ~1–2%.

## Acessar fora de casa (opcional)
Use um túnel com HTTPS, sem abrir porta no roteador:
- **Tailscale** (mais simples): instale no notebook e no celular, entre na mesma conta e acesse `http://NOME-DO-NOTEBOOK:8064`.
- **Cloudflare Tunnel** (endereço público com HTTPS): `cloudflared tunnel --url http://localhost:8064`. Para um endereço fixo, crie o túnel na sua conta Cloudflare e proteja com Cloudflare Access.

## Estrutura
```
cobaia/      o formato .cobaia (núcleo em numba, JPEG, PNG, modo máximo, linha de comando)
servidor/    API (FastAPI), fila de compactação, banco SQLite, ferramentas de terminal
web/         a interface (PWA, HTML/CSS/JS puros)
docs/        API, design, formato, resultados e o que divulgar
testes/      testes de ponta a ponta e do formato
```
Desenvolvimento local: `pip install -r requirements.txt` e depois `NUVEM_DADOS=./dados uvicorn servidor.app:app --port 8064`.

---
Feito no experimento "30 dias, 30 experimentos com Claude" do [@cobaia.dev](https://instagram.com/cobaia.dev).
