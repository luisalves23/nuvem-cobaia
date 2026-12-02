# O que divulgar no vídeo (tudo medido e verificável)

## A frase
> Criei com o Claude meu próprio formato de arquivo, o `.cobaia`. Ele transforma um notebook velho numa nuvem de fotos, e as fotos ficam ~21% menores sem perder um único bit.

## Os números (todos de arquivos reais de celular; bancada em `docs/RESULTADOS.md`)
- **Foto de iPhone, 100% fiel:** 3,55 MB → 2,83 MB (−20,6%). Baixando de volta: idêntica, com o mesmo SHA-256.
- **Fotos do WhatsApp, 100% fiel:** de −17% a −37% (média ~23%).
- **Print de tela PNG, 100% fiel:** até −55%.
- **Zip/7z (zstd, xz) nessas mesmas fotos:** ~1%. Ou seja, o .cobaia economiza 15 a 20 vezes mais.
- **Modo máximo:** foto de iPhone de 3,55 MB → **124 KB**; vídeo do iPhone de 11 MB → **1,7 MB**. Perda de até ~30% (VMAF 70).
- **Arquivo repetido:** ocupa **0 byte** (vira só um endereço).
- **Prova de que é sem perda:** o codificador aritmético real codificou e decodificou **3 milhões de decisões sem nenhum erro**. Cada foto é conferida bit a bit antes de o envio ser apagado.

## O que mostrar na tela
1. O notebook velho na mesa e o `sudo ./instalar.sh` terminando com o QR code.
2. O celular lendo o QR e criando a conta (tela de boas-vindas).
3. Enviar fotos, escolher **100% fiel** e ver o "−21%" aparecer em cada uma.
4. A galeria com **"Você economizou X GB"**.
5. Abrir uma foto → "i" → **"Conferido bit a bit ✓"** e o SHA-256.
6. "Baixar original" → o celular confere e mostra "Idêntico ao original".
7. Enviar a mesma foto de novo → **0 byte** (duplicata).
8. Modo **Máximo:** foto de 3,5 MB vira 124 KB. Mostre a comparação lado a lado (`midia/antes-e-depois/`).
9. No terminal: `cobaia testar ~/Imagens`, a tabela com cada arquivo, a economia e "idêntica".

## O que NÃO prometer
- **"Vídeo sem perda fica menor":** não fica (~0%). O ganho grande do vídeo é no modo máximo.
- **"Fotos 90% menores sem perder nada":** impossível. O fiel dá ~21%; os 97% são do modo máximo, com perda.
- **"Melhor que o JPEG XL / Lepton":** estamos no mesmo nível deles (~20–22%) e acima no conjunto da galeria (WhatsApp, PNG e duplicatas). Ainda não foi medido lado a lado com eles.

## Ideia de série
- Ep. 1: "Transformei meu notebook velho na minha nuvem de fotos".
- Ep. 2: "Criei meu próprio formato de arquivo: o .cobaia".
- Ep. 3: "Acessei minha nuvem de fora de casa".
