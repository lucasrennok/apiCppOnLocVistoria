# DAST — análise dinâmica de segurança da API

`dast.py` ataca a API **rodando**, de fora, como um invasor faria, e confere se cada
ataque é barrado. Ele complementa os testes GoogleTest (que testam o código por dentro)
e o Semgrep (que lê o código sem executar).

São **60 verificações em 8 categorias**:

| # | Categoria | O que o script tenta | Esperado |
|---|---|---|---|
| 1 | Autenticação das rotas (23) | Chamar cada rota protegida sem token | 401 |
| 2 | Exposição de dados (2) | Ler CPF/CNPJ sem token; achar hash de senha na listagem de usuários | Nada exposto |
| 3 | Manipulação de JWT (6) | Payload alterado, `alg=none`, outra chave, token malformado, assinatura removida, esquema `Basic` | 401 |
| 4 | Autorização por perfil (6) | Analista em rotas de Gestor (usuários, aprovar/reprovar); Gestor em `/users` | 403 / 200 |
| 5 | Injeção de SQL (7) | `' OR '1'='1`, comentário SQL, `UNION SELECT`, curingas `%` e `_`, injeção no ID da rota | Não entra, 0 resultados, 404 |
| 6 | Validação e erros (7) | JSON malformado, corpo que não é objeto, campos ausentes, 5.000 caracteres, valor fora da lista, path traversal no upload, erro vazando detalhes | 400 e nada vazado |
| 7 | Credenciais (3) | Mensagem e tempo de resposta para e-mail inexistente × senha errada; 30 tentativas de login seguidas | Iguais; 429 |
| 8 | Cabeçalhos e CORS (6) | Origem desconhecida no CORS, `nosniff`, HSTS, CSP, `X-Frame-Options`, versão no `Server` | Presentes e sem versão |

O script **não altera dados**: as requisições de escrita são barradas pela autenticação, pelo
perfil ou pela validação. O único efeito são as tentativas de login com senha errada.

## Como rodar

Só contra a API **local**. O script recusa qualquer host que não seja `localhost`/`127.0.0.1`,
e o DAST deste projeto nunca deve ser executado contra produção.

1. Suba a API local com `SEED_DEFAULT_PASSWORD` preenchida no `.env` (ver o README principal):

       docker compose up --build

2. Instale a dependência e rode, passando a mesma senha do seed:

       pip install -r tests/dast/requirements.txt
       python tests/dast/dast.py --senha "<SEED_DEFAULT_PASSWORD>"

Opções úteis:

- `--base-url http://localhost:8080/api` — endereço da API (padrão).
- `--json resultado.json` — salva o resultado também em JSON.
- A senha também pode vir da variável `DAST_SENHA`.

O processo termina com código 0 se tudo passar e 1 se alguma verificação falhar.

## Resultado atual

Última execução: **54/60** (`resultado-local.txt`). Antes da correção da falha F1
(rotas de dados sem `AuthFilter`, commit `078cd06`), o mesmo script dava **35/60**:
só 5 das 23 rotas exigiam token e o CPF/CNPJ dos clientes saía sem login.

As 6 verificações que ainda falham são de configuração, já registradas no relatório:

- **7. Credenciais — limite de tentativas (F2):** 30 logins seguidos não são bloqueados.
  Correção: limitar por IP e por conta (`limit_req` no nginx ou `RateLimiter` do Drogon), respondendo 429.
- **8. Cabeçalhos (F5):** faltam `X-Content-Type-Options`, HSTS, CSP e `X-Frame-Options`, e o
  cabeçalho `Server` mostra `drogon/1.9.10`. Correção: adicionar os cabeçalhos e esconder a versão
  no nginx (ou no `registerPreSendingAdvice` do `main.cc`). O HSTS só faz sentido atrás do HTTPS, no nginx.
