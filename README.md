# On.loc API (C++ / Drogon / MySQL)

Implementa o contrato de `API-MOCK.md`.

## Projeto relacionado

Esta é a **API** do sistema de vistoria da On.loc. O front-end (Angular) fica em
outro repositório: **[OnLocVistoria](https://github.com/lucasrennok/OnLocVistoria)**.

Para ligar os dois localmente: suba a API (abaixo) e, no `.env` do front, use
`API_BASE=http://localhost:8080/api` e `ENABLE_API_MOCKS=false`. O CORS da API
já libera `http://localhost:4200` (variável `CORS_ALLOW_ORIGIN`).

## Subir
    cp .env.example .env
    # preencha JWT_SECRET (openssl rand -hex 32) e SEED_DEFAULT_PASSWORD (só dev)
    docker compose up --build                         # API + MySQL
    docker compose --profile storage up --build       # + storage de fotos (RustFS)

O 1º build demora (compila o Drogon). API em http://localhost:8080; storage em :9000 (console :9001).

## Login de teste (com SEED_DEFAULT_PASSWORD definido)
    curl -X POST localhost:8080/api/auth/login -H 'Content-Type: application/json' \
         -d '{"email":"analista@onloc.com.br","password":"<SEED_DEFAULT_PASSWORD>"}'
    TOKEN=<token retornado>
    curl localhost:8080/api/users -H "Authorization: Bearer $TOKEN"
    curl localhost:8080/api/clients?search=alfa
    curl -X PATCH localhost:8080/api/inspections/i2/approve -H "Authorization: Bearer $TOKEN"

As rotas respondem com ou sem o prefixo `/api` (nginx pode repassar de qualquer forma).

## Estrutura
- src/main.cc            bootstrap (porta, pool MySQL, prefixo /api, seed de senhas)
- src/controllers/       rotas HTTP (uma classe por recurso)
- src/filters/           AuthFilter (JWT Bearer -> 401)
- src/repositories/      acesso ao banco (SQL parametrizado, transações)
- src/services/          presign S3/MinIO (AWS SigV4)
- src/auth, src/common/  JWT HS256, PBKDF2, validações, helpers
- db/init.sql            schema + seed do documento

## Testes

Há duas suítes de testes (GoogleTest):

- `unit_tests` — lógica pura (Crypto, JWT, validações, upload, filtros). Não precisa de banco.
- `integration_tests` — repositórios e controladores (HTTP). Precisa de um MySQL com o `db/init.sql` carregado;
  sem banco, os testes são pulados automaticamente (`GTEST_SKIP`).

Para rodar (com MySQL local, por exemplo via `docker compose up -d db` e carregando `db/init.sql`):

    cmake -S . -B build -DBUILD_TESTING=ON
    cmake --build build -j"$(nproc)"
    DB_HOST=127.0.0.1 DB_PORT=3306 DB_NAME=appdb DB_USER=root DB_PASSWORD=... \
      ctest --test-dir build --output-on-failure

Só os testes unitários, sem banco:

    ctest --test-dir build --output-on-failure -R unit_tests

A esteira (`.github/workflows/ci.yml`) sobe um MySQL de serviço, carrega o schema e roda as duas suítes.

A análise estática de segurança (SAST) roda no workflow `.github/workflows/semgrep.yml`
(Semgrep): em PRs, na `main`/`master` e sob demanda. Os resultados aparecem em
**Security → Code scanning** e a esteira falha se houver descobertas de severidade `ERROR`.

## Deploy (VPS)

O workflow `.github/workflows/deploy.yml` roda a cada push na `master` (ou manualmente) e, via SSH
na VPS, atualiza o código com `git fetch` + `git reset --hard origin/<branch>` (funciona mesmo depois
de reescrita de histórico e preserva o `.env`, que não é versionado) e reinicia com
`docker compose down` + `docker compose up --build -d`.

Configure os secrets em **Settings → Secrets and variables → Actions**:

- `VPS_HOST` — IP/host da VPS
- `VPS_USER` — usuário SSH (padrão: `root`)
- `VPS_PASSWORD` — senha do SSH
- `VPS_PORT` — porta SSH (opcional, padrão `22`)
- `VPS_APP_DIR` — diretório da aplicação na VPS (opcional, padrão `~/app`)

A VPS precisa ter o repositório clonado em `VPS_APP_DIR` e o arquivo `.env` criado
(não versionado, contém `JWT_SECRET`, `DB_*`, `S3_*` etc.). Por segurança, prefira uma chave
SSH (`key` no lugar de `password`).

## Notas
- IDs novos: prefixo + 16 hex (`c…`, `a…`, `l…`, `li…`, `i…`, `d…`, `u…`, `s…`). Seed mantém `u1`, `c1`…
- Erros extras além de 401/404: 400 (validação), 409 (conflito: e-mail duplicado, excluir com vínculos), 503 (S3 não configurado).
- `POST /users` aceita `password` opcional (mín. 8). Sem ela o usuário não consegue logar.
- Upload: `uploadUrl` é um PUT pré-assinado (5 min) direto no storage S3 (RustFS local); `fileUrl` é leitura pública do bucket.
  Atrás de proxy, ajuste `S3_PUBLIC_ENDPOINT` para a URL que o navegador usa (o host entra na assinatura).

## ORM do Drogon (opcional)
Hoje o acesso a dados usa SQL parametrizado (`?`). Para gerar modelos do ORM:
    docker compose up -d db
    docker compose run --rm --no-deps -v "$PWD/models:/app/models" --entrypoint drogon_ctl api create model /app/models


