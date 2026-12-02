# Formato .cobaia · v1 (rascunho de especificação)

O .cobaia guarda fotos e vídeos de dois jeitos. **Quem envia escolhe o modo:**

| Modo | Promessa | Download |
|---|---|---|
| **100% fiel** | Nenhum bit perdido. O original volta idêntico (mesmo SHA-256, tamanho, nome) | O arquivo original exato |
| **Máximo de compressão** | O menor arquivo que mantém a nota de qualidade VMAF ≥ 70 (perda de até 30%) | A versão compacta (AVIF / AV1). O original não é guardado |

## Princípio
**Apagar o que dá para prever e guardar só a surpresa, mais o endereço para reconstruir.**
- **Dentro do arquivo:** o JPEG é desmontado até os coeficientes DCT. Cada coeficiente é previsto pelos blocos vizinhos e pela continuidade dos pixels na borda entre os blocos. Só a diferença entre o previsto e o real é gravada, com um codificador aritmético adaptativo.
- **Entre arquivos:** um arquivo repetido vira só um endereço (o hash do primeiro). O modelo de previsão aprende com a galeria: cada foto nova começa sabendo como são as anteriores.
- **"O menor vence":** para cada arquivo, o .cobaia calcula o custo exato de cada caminho e guarda o menor, com 1 byte dizendo qual foi.

## Estrutura do arquivo
```
COBAIA (6 bytes) | versão (1) | modo (1) | tipo original (1) | método (1) | flags (2)
tamanho original (8) | SHA-256 do original (32)
tabela de blocos: [tipo, codec, tamanho cru, tamanho gravado] x N
blocos:
  META      cabeçalhos, EXIF, caixas do MP4/HEIC         zstd-19 ou xz (o menor)
  PREVIA    miniatura 256 px + tela 1080 px (AVIF)       só para a galeria; não entra na reconstrução
  DADOS     coeficientes JPEG  -> codificador aritmético .cobaia (modelo v2 + modelo da galeria)
            pixels de PNG      -> WebP sem perda (ou xz dos dados filtrados, o menor)
            vídeo/HEIC         -> como está (ou zstd quando ganha)
  RECONS    o que falta para remontar idêntico: parâmetros do zlib, script de scans do JPEG
            progressivo, bits de preenchimento, tamanhos dos IDAT, ordem das caixas
  REF       duplicata: hash do arquivo de onde copiar
```

## Métodos por tipo (o que já foi provado na bancada)
| Tipo | Como | Volta |
|---|---|---|
| JPEG de câmera (baseline) | coeficientes + modelo v2 (miolo 7x7, borda prevista pela esquerda/cima, DC pelas bordas) | idêntica, byte a byte (testado) |
| JPEG WhatsApp/web (progressivo) | coeficientes finais de todas as passadas + mesmo modelo; na volta, as passadas são geradas de novo com as regras do libjpeg | idêntica, byte a byte (testado) |
| JPEG com mapa HDR do iPhone (MPF) | o segundo JPEG, grudado no fim, é desmontado do mesmo jeito | idêntica (testado) |
| PNG / print | zlib aberto ("precomp"): pixels em WebP sem perda + filtros; na volta, zlib com os mesmos parâmetros | idêntica quando os parâmetros do zlib são encontrados (testado); senão genérico |
| HEIC / MOV / MP4 | separa o índice e os metadados (comprimem bem) da mídia (já no limite) | idêntica (testado) |
| Duplicata | só o endereço | idêntica |

## Modelo da galeria
A contagem de cada contexto é somada arquivo a arquivo. Uma foto nova usa essas contagens como ponto de partida (prior de Dirichlet com força 8). Para o leitor reconstruir, cada arquivo grava o identificador do estado da galeria que usou. Esses estados são congelados de tempos em tempos (por exemplo, a cada 100 fotos) e guardados uma vez só (poucas centenas de KB).

## O que falta para a versão de produção
1. Codificador aritmético e leitor do modelo em Rust ou C. O Python provou o tamanho (diferença de 0,04% para o codificador real), mas é lento demais para uso: ~5 s para desmontar uma foto de 12 MP.
2. Vídeo do WhatsApp (H.264 Baseline, entropia CAVLC): recodificar a entropia com o codificador aritmético, como o CABAC faz. A literatura mede de 9% a 14% de ganho do CABAC sobre o CAVLC. Isso ainda não foi testado aqui.
3. PNG de encoders que não são zlib (Chrome, ferramentas de print): reconstrução do deflate no estilo preflate.
4. Modo máximo: rodar a conversão (AV1/AVIF) no celular (WebCodecs) ou numa fila em segundo plano, porque o Celeron é lento para AV1.
