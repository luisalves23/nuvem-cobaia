# API da Nuvem Cobaia (contrato entre o servidor e a interface)

Base: o mesmo endereço da página (`/api/...`). JSON em UTF-8. Login por cookie de sessão `sessao` (HttpOnly).
Erros: HTTP 4xx/5xx com `{"erro": "mensagem em português para mostrar ao usuário"}`.

## Conta
| Método | Rota | Corpo | Resposta |
|---|---|---|---|
| GET | `/api/estado` | — | `{"configurado": bool, "usuario": {"nome": str, "admin": bool} \| null}` (primeira tela decide: criar conta, entrar ou galeria) |
| POST | `/api/conta` | `{"nome", "senha"}` | cria o **primeiro** usuário (admin) e já entra. Depois disso, só o admin cria contas |
| POST | `/api/entrar` | `{"nome", "senha"}` | `{"nome", "admin"}` + cookie |
| POST | `/api/sair` | — | `{}` |
| GET | `/api/usuarios` | — | (admin) `[{"nome", "admin", "arquivos", "guardado"}]` |
| POST | `/api/usuarios` | `{"nome", "senha", "admin": false}` | (admin) cria outra pessoa. Cada pessoa vê só os próprios arquivos |
| DELETE | `/api/usuarios/{nome}` | — | (admin) |

## Envio (em blocos, retomável)
1. `POST /api/envios` `{"nome": "IMG_0238.jpg", "tamanho": 3550388, "modo": "fiel" | "maximo", "modificado": 1764600000000}` → `{"id": "...", "recebido": 0, "bloco": 4194304}`
2. `PUT /api/envios/{id}?offset=N` com o corpo binário do bloco (até `bloco` bytes) → `{"recebido": N+len}`. Se `offset` não bater com o recebido, responde 409 com `{"recebido": X}` para retomar dali.
3. `GET /api/envios/{id}` → `{"recebido": X}` (para retomar após queda de conexão)
4. `POST /api/envios/{id}/concluir` → o objeto `arquivo` (abaixo), com `status: "na_fila"` ou `"pronto"` (duplicata)

## Arquivos
Objeto `arquivo`:
```json
{
  "id": "a1b2...", "nome": "IMG_0238.jpg", "tipo": "foto" | "video" | "outro",
  "modo": "fiel" | "maximo",
  "status": "na_fila" | "compactando" | "pronto" | "erro",
  "progresso": 0-100,
  "erro": null | "mensagem",
  "original": 3550388,            // bytes do arquivo enviado
  "guardado": 2785120,            // bytes que ocupa no notebook (sem contar a miniatura)
  "economia": 21.6,               // % = 1 - guardado/original
  "metodo": "JPEG por coeficientes (.cobaia)",
  "conferido": true,              // fiel: o servidor desempacotou e comparou o SHA-256 antes de apagar o envio
  "sha256": "…",                  // do original (fiel) ou do arquivo guardado (máximo)
  "duplicata_de": null | "id",
  "largura": 4032, "altura": 3024, "duracao": null | 12.5,
  "data": 1764600000000,          // data da foto/vídeo (EXIF ou do arquivo), em ms
  "enviado": 1764600000000
}
```
| Método | Rota | Resposta |
|---|---|---|
| GET | `/api/arquivos?tipo=foto\|video&depois=<id>&limite=200` | `{"arquivos": [arquivo...], "mais": bool}` (mais recentes primeiro, por `data`) |
| GET | `/api/arquivos/{id}` | `arquivo` |
| GET | `/api/arquivos/{id}/miniatura` | imagem WebP ~400 px (para a grade). 404 enquanto não estiver pronta |
| GET | `/api/arquivos/{id}/ver` | foto: imagem para a tela (WebP até 2048 px); vídeo: o vídeo para tocar (aceita `Range`) |
| GET | `/api/arquivos/{id}/baixar` | o arquivo para download: **fiel** = o original exato (mesmo nome e bytes); **máximo** = a versão compacta (`.avif` / `.mp4`). Cabeçalhos `X-SHA256` e `Content-Disposition` |
| DELETE | `/api/arquivos/{id}` | `{}` (apaga de verdade; confirmar na interface antes) |

## Resumo (painel)
`GET /api/resumo` →
```json
{
  "arquivos": 1240, "fotos": 1100, "videos": 140,
  "original": 18200000000, "guardado": 9100000000, "economia": 50.0,
  "por_modo": {"fiel": {"original": …, "guardado": …}, "maximo": {"original": …, "guardado": …}},
  "fila": 3,                          // aguardando ou compactando
  "disco": {"total": 64000000000, "livre": 31000000000},
  "notebook": {"nome": "nuvem", "ip": "192.168.0.10"}
}
```

## Observações para a interface
- Atualize a fila e o resumo a cada 2 s enquanto houver itens `na_fila` ou `compactando`. Pare de consultar quando não houver.
- Vídeo no modo máximo é H.265 (toca no iPhone e na maioria dos Android). Se o navegador não tocar, mostre o pôster e o botão "Baixar".
- O SHA-256 no navegador: `crypto.subtle` só existe em HTTPS. Use a implementação em JS puro que está em `web/sha256.js`.
