# Resultados da bancada (02/12/2026)

**Banco de testes:** 43 arquivos reais de celular, sendo 32 MB de fotos e 171 MB de vídeos:
- fotos de iPhone 14/XR (JPEG 12 MP e HEIC);
- fotos do WhatsApp e da web (JPEG progressivo);
- prints de tela (PNG);
- vídeos MOV de iPhone e vídeos do WhatsApp;
- duplicatas.

Todos os testes foram feitos em cópias.

## Modo 100% fiel (volta idêntica: SHA-256 conferido em todos)
| Tipo | Arquivos | zstd -19 | xz -9e | **.cobaia** |
|---|---|---|---|---|
| JPEG de câmera (baseline) | 8 | −1,4% | −1,4% | **−21,9%** |
| JPEG WhatsApp/web (progressivo) | 9 | −4,3% | −4,1% | **−23,6%** |
| PNG / print | 8 | −1,4% | −1,2% | **−11,7%** (−33% a −55% quando o zlib é reproduzível) |
| HEIC iPhone | 3 | −0,1% | −0,1% | −0,1% |
| Vídeo iPhone | 9 | −0,2% | −0,2% | −0,2% |
| Vídeo WhatsApp | 4 | −1,6% | −1,3% | −1,6% |
| Duplicata | 2 | −0,8% | −0,8% | **−100%** |

- **Referências publicadas** para JPEG sem perda: Lepton (Dropbox) ~22%; JPEG XL (recompressão de JPEG) ~20%.
- **Prova do tamanho:** um codificador aritmético real codificou e decodificou 3 milhões de decisões sem nenhum erro. O arquivo ficou 0,04% maior que o tamanho calculado pelo modelo.
- **Velocidade do núcleo em numba**, numa foto de 12 MP neste PC de testes:
  - desmontar e remontar: 0,3 s cada;
  - compactar: ~2,5 s;
  - descompactar: ~1 s.

  Num notebook antigo, espere de 3 a 4 vezes mais.

## Modo máximo (o menor arquivo com VMAF ≥ 70, perda de até ~30%)
| Tipo | Redução | Nota VMAF |
|---|---|---|
| JPEG de câmera | **−97,7%** | 70–72 |
| JPEG WhatsApp | **−95,7%** | 70–72 |
| HEIC | **−97,1%** | 70–71 |
| PNG / print | **−98,2%** | 70–77 |
| Vídeo iPhone (AV1) | **−91,8%** | 70–80 |
| Vídeo WhatsApp (AV1) | **−49,8%** | 70 |

- **Codecs do software:** a busca de parâmetros usou AV1 (máximo absoluto). O software usa **AVIF** para fotos e **H.265** para vídeos, porque o AV1 não toca em iPhone sem decodificador de hardware.
- **Calibração do H.265:** nota 70 com CRF 37–39 nos vídeos do WhatsApp e em clipes 1080p, com redução de 88–92%. O software usa CRF 34 (1080p ou mais) e 36 (menores), um pouco mais de qualidade.
- **Nunca maior que o original:** se a versão compacta não ficar menor, o original é guardado.
- **3 vídeos HDR de iPhone** ficaram fora da medição: a comparação de quadros saiu desalinhada (edit list do MOV). Isso é para refazer.
