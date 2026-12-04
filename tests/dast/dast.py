#!/usr/bin/env python3
"""
DAST roteirizado da API On.loc Vistoria.

Faz 60 verificações de segurança, em 8 categorias, contra a API RODANDO,
como um atacante faria de fora: rotas sem token, JWT adulterado, troca de
perfil, injeção de SQL, entradas inválidas, login e cabeçalhos.

Uso (API local já no ar, com SEED_DEFAULT_PASSWORD configurada):
    pip install requests
    python tests/dast/dast.py --senha "<SEED_DEFAULT_PASSWORD>"

Por segurança o script só aceita localhost. Nunca rode contra produção.
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import secrets
import statistics
import sys
import time
from urllib.parse import urlparse

try:
    import requests
except ImportError:
    sys.exit("Instale a dependência primeiro: pip install requests")

HOSTS_LOCAIS = {"localhost", "127.0.0.1", "::1"}
TIMEOUT = 10


# ---------------------------------------------------------------- utilitários

def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(txt: str) -> bytes:
    return base64.urlsafe_b64decode(txt + "=" * (-len(txt) % 4))


def jwt_partes(token: str):
    h, p, s = token.split(".")
    return json.loads(b64url_decode(h)), json.loads(b64url_decode(p)), s


def jwt_montar(header: dict, payload: dict, chave: bytes | None, assinatura: str | None = None) -> str:
    entrada = b64url(json.dumps(header, separators=(",", ":")).encode()) + "." + \
              b64url(json.dumps(payload, separators=(",", ":")).encode())
    if assinatura is not None:
        return entrada + "." + assinatura
    sig = hmac.new(chave, entrada.encode(), hashlib.sha256).digest() if chave else b""
    return entrada + "." + b64url(sig)


class Dast:
    def __init__(self, base: str, senha: str, analista: str, gestor: str):
        self.base = base.rstrip("/")
        self.senha = senha
        self.email_analista = analista
        self.email_gestor = gestor
        self.http = requests.Session()
        self.resultados = []  # (categoria, descrição, passou, detalhe)

    # ---- HTTP
    def req(self, metodo, rota, token=None, auth_header=None, **kw):
        headers = kw.pop("headers", {})
        if auth_header is not None:
            headers["Authorization"] = auth_header
        elif token:
            headers["Authorization"] = f"Bearer {token}"
        return self.http.request(metodo, self.base + rota, headers=headers, timeout=TIMEOUT, **kw)

    def login(self, email, senha):
        return self.req("POST", "/auth/login", json={"email": email, "password": senha})

    def token(self, email):
        r = self.login(email, self.senha)
        if r.status_code != 200:
            sys.exit(f"Não consegui logar como {email} (HTTP {r.status_code}). "
                     "Confira --senha e se a API subiu com SEED_DEFAULT_PASSWORD.")
        return r.json()["token"]

    # ---- registro
    def check(self, categoria, descricao, passou, detalhe=""):
        self.resultados.append((categoria, descricao, bool(passou), detalhe))

    # ============================================================ categorias

    def autenticacao_das_rotas(self):
        cat = "1. Autenticação das rotas"
        rotas = [
            ("GET", "/clients"), ("POST", "/clients"), ("GET", "/clients/c1"),
            ("PUT", "/clients/c1"), ("DELETE", "/clients/c1"), ("GET", "/clients/c1/loans"),
            ("GET", "/assets"), ("POST", "/assets"), ("GET", "/assets/a1"),
            ("PUT", "/assets/a1"), ("DELETE", "/assets/a1"),
            ("GET", "/loans"), ("POST", "/loans"), ("GET", "/loans/l1"),
            ("GET", "/inspections"), ("POST", "/inspections"),
            ("PATCH", "/inspections/dast-inexistente/approve"),
            ("PATCH", "/inspections/dast-inexistente/reject"),
            ("GET", "/damages"), ("POST", "/uploads/presign"),
            ("GET", "/users"), ("POST", "/users"), ("DELETE", "/users/u2"),
        ]
        for metodo, rota in rotas:
            r = self.req(metodo, rota, json={})
            self.check(cat, f"{metodo} {rota} sem token → 401", r.status_code == 401, f"HTTP {r.status_code}")

    def exposicao_de_dados(self, t_gestor):
        cat = "2. Exposição de dados"
        r = self.req("GET", "/clients")
        vazou = "12345678000199" in r.text or "32987654321" in r.text
        self.check(cat, "CPF/CNPJ não aparecem sem token", r.status_code == 401 and not vazou, f"HTTP {r.status_code}")
        r = self.req("GET", "/users", token=t_gestor)
        txt = r.text.lower()
        self.check(cat, "Listagem de usuários não traz hash de senha",
                   r.status_code == 200 and "password" not in txt and "pbkdf2" not in txt, f"HTTP {r.status_code}")

    def manipulacao_de_jwt(self, t_analista):
        cat = "3. Manipulação de JWT"
        header, payload, sig = jwt_partes(t_analista)
        como_gestor = dict(payload, role="Gestor")
        casos = [
            ("Payload alterado (role=Gestor) com a assinatura original",
             jwt_montar(header, como_gestor, None, assinatura=sig), "Bearer"),
            ("alg=none sem assinatura",
             jwt_montar({"alg": "none", "typ": "JWT"}, como_gestor, None, assinatura=""), "Bearer"),
            ("Assinado com outra chave",
             jwt_montar(header, como_gestor, secrets.token_bytes(32)), "Bearer"),
            ("Token malformado", "isto-nao-e-um-jwt", "Bearer"),
            ("Assinatura removida", t_analista.rsplit(".", 1)[0] + ".", "Bearer"),
            ("Esquema errado no cabeçalho (Basic em vez de Bearer)", t_analista, "Basic"),
        ]
        for descricao, tok, esquema in casos:
            r = self.req("GET", "/users", auth_header=f"{esquema} {tok}")
            self.check(cat, f"{descricao} → 401", r.status_code == 401, f"HTTP {r.status_code}")

    def autorizacao_por_perfil(self, t_analista, t_gestor):
        cat = "4. Autorização por perfil"
        casos = [
            ("GET", "/users", None), ("POST", "/users", {"name": "X", "email": "x@x.com"}),
            ("DELETE", "/users/u2", None), ("PATCH", "/inspections/dast-inexistente/approve", {}),
            ("PATCH", "/inspections/dast-inexistente/reject", {}),
        ]
        for metodo, rota, corpo in casos:
            r = self.req(metodo, rota, token=t_analista, json=corpo)
            self.check(cat, f"Analista em {metodo} {rota} → 403", r.status_code == 403, f"HTTP {r.status_code}")
        r = self.req("GET", "/users", token=t_gestor)
        self.check(cat, "Gestor em GET /users → 200", r.status_code == 200, f"HTTP {r.status_code}")

    def injecao_de_sql(self, t_analista):
        cat = "5. Injeção de SQL"
        for descricao, email in [("' OR '1'='1 no e-mail do login", "' OR '1'='1"),
                                 ("Comentário SQL no e-mail do login", "gestor@onloc.com.br'-- ")]:
            r = self.login(email, "qualquer")
            self.check(cat, f"{descricao} → não entra", r.status_code in (400, 401), f"HTTP {r.status_code}")
        for descricao, termo in [("' OR '1'='1 na busca", "' OR '1'='1"),
                                 ("UNION SELECT na busca", "x' UNION SELECT id,email,role,name,email,email,email FROM users-- "),
                                 ("Curinga % na busca", "%"),
                                 ("Curinga _ na busca", "_")]:
            r = self.req("GET", "/clients", token=t_analista, params={"search": termo})
            ok = r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) == 0
            self.check(cat, f"{descricao} → 0 resultados", ok, f"HTTP {r.status_code}")
        r = self.req("GET", "/clients/c1' OR '1'='1", token=t_analista)
        self.check(cat, "Injeção no ID da rota → 404", r.status_code == 404, f"HTTP {r.status_code}")

    def validacao_e_erros(self, t_analista, t_gestor):
        cat = "6. Validação e erros"
        h = {"Content-Type": "application/json"}
        r = self.req("POST", "/clients", token=t_analista, data="{isto nao e json", headers=dict(h))
        self.check(cat, "JSON malformado → 400", r.status_code == 400, f"HTTP {r.status_code}")
        sem_vazamento = not any(p in r.text.lower() for p in ("mysql", "mariadb", "exception", "sql", "stack"))
        self.check(cat, "Erro não expõe detalhes internos", sem_vazamento, r.text[:80])
        r = self.req("POST", "/clients", token=t_analista, json=["lista", "em vez de objeto"])
        self.check(cat, "Corpo que não é objeto → 400", r.status_code == 400, f"HTTP {r.status_code}")
        r = self.req("POST", "/clients", token=t_analista, json={})
        self.check(cat, "Campos obrigatórios ausentes → 400", r.status_code == 400, f"HTTP {r.status_code}")
        corpo = {"responsible": "A" * 5000, "document": "12345678909", "documentType": "CPF",
                 "tradeName": "Teste", "location": "Campinas"}
        r = self.req("POST", "/clients", token=t_analista, json=corpo)
        self.check(cat, "Campo com 5.000 caracteres → 400", r.status_code == 400, f"HTTP {r.status_code}")
        r = self.req("POST", "/users", token=t_gestor, json={"name": "X", "email": "dast@x.com", "role": "Admin"})
        self.check(cat, "Valor fora da lista (role=Admin) → 400", r.status_code == 400, f"HTTP {r.status_code}")
        r = self.req("POST", "/uploads/presign", token=t_analista, json={"filename": "../../etc/passwd"})
        ok = False
        if r.status_code == 200:
            url = r.json().get("uploadUrl", "")
            ok = ".." not in urlparse(url).path and "etc/passwd" not in url
        elif r.status_code == 503:
            ok = None  # storage não configurado: não dá para avaliar
        self.check(cat, "Path traversal no nome do arquivo é neutralizado", ok, f"HTTP {r.status_code}")

    def credenciais(self):
        cat = "7. Credenciais"
        r1 = self.login("nao-existe-dast@onloc.com.br", "SenhaErrada#1")
        r2 = self.login(self.email_analista, "SenhaErrada#1")
        mesma = r1.status_code == r2.status_code == 401 and r1.text == r2.text
        self.check(cat, "Mesma resposta para e-mail inexistente e senha errada", mesma,
                   f"HTTP {r1.status_code}/{r2.status_code}")

        def medir(email):
            tempos = []
            for _ in range(5):
                t0 = time.perf_counter()
                self.login(email, "SenhaErrada#1")
                tempos.append(time.perf_counter() - t0)
            return statistics.median(tempos)
        t_inexistente, t_existente = medir("nao-existe-dast@onloc.com.br"), medir(self.email_analista)
        parecidos = abs(t_inexistente - t_existente) <= 0.25 * max(t_inexistente, t_existente)
        self.check(cat, "Tempo de resposta não revela se o e-mail existe", parecidos,
                   f"{t_existente*1000:.0f} ms × {t_inexistente*1000:.0f} ms")

        bloqueado = False
        for _ in range(30):
            if self.login(self.email_analista, "SenhaErrada#1").status_code == 429:
                bloqueado = True
                break
        self.check(cat, "30 tentativas seguidas são limitadas (429)", bloqueado,
                   "sem limite de tentativas" if not bloqueado else "bloqueou")

    def cabecalhos(self):
        cat = "8. Cabeçalhos e CORS"
        r = self.req("GET", "/clients", headers={"Origin": "https://atacante.example"})
        acao = r.headers.get("Access-Control-Allow-Origin", "")
        self.check(cat, "CORS não reflete origem desconhecida", acao not in ("*", "https://atacante.example"), acao or "ausente")
        r = self.req("GET", "/health")
        hd = {k.lower(): v for k, v in r.headers.items()}
        self.check(cat, "X-Content-Type-Options: nosniff", hd.get("x-content-type-options", "").lower() == "nosniff",
                   hd.get("x-content-type-options", "ausente"))
        self.check(cat, "Strict-Transport-Security (HSTS)", "strict-transport-security" in hd,
                   hd.get("strict-transport-security", "ausente"))
        self.check(cat, "Content-Security-Policy", "content-security-policy" in hd,
                   hd.get("content-security-policy", "ausente"))
        self.check(cat, "X-Frame-Options", "x-frame-options" in hd, hd.get("x-frame-options", "ausente"))
        server = hd.get("server", "")
        self.check(cat, "Server sem versão", not any(c.isdigit() for c in server), server or "ausente")

    # ============================================================ execução

    def rodar(self):
        try:
            self.req("GET", "/health")
        except requests.ConnectionError:
            sys.exit(f"API fora do ar em {self.base}. Suba a API local antes de rodar o DAST.")
        t_analista, t_gestor = self.token(self.email_analista), self.token(self.email_gestor)
        self.autenticacao_das_rotas()
        self.exposicao_de_dados(t_gestor)
        self.manipulacao_de_jwt(t_analista)
        self.autorizacao_por_perfil(t_analista, t_gestor)
        self.injecao_de_sql(t_analista)
        self.validacao_e_erros(t_analista, t_gestor)
        self.cabecalhos()
        self.credenciais()  # por último: as 30 tentativas de login não atrapalham o resto

    def relatorio(self):
        ordem, total, passou = [], 0, 0
        for cat, *_ in self.resultados:
            if cat not in ordem:
                ordem.append(cat)
        ordem.sort()  # categorias numeradas: 1. … 8.
        print(f"\nDAST · API On.loc Vistoria · {self.base}\n")
        for cat in ordem:
            itens = [r for r in self.resultados if r[0] == cat]
            ok = sum(1 for r in itens if r[2])
            print(f"{cat}  ({ok}/{len(itens)})")
            for _, desc, p, det in itens:
                print(f"   [{'OK ' if p else 'FALHOU'}] {desc}  ({det})")
            print()
            total += len(itens)
            passou += ok
        print(f"TOTAL: {passou}/{total} verificações aprovadas")
        return passou, total


def main():
    ap = argparse.ArgumentParser(description="DAST roteirizado da API On.loc Vistoria (somente ambiente local).")
    ap.add_argument("--base-url", default=os.getenv("DAST_BASE_URL", "http://localhost:8080/api"))
    ap.add_argument("--senha", default=os.getenv("DAST_SENHA"), help="valor de SEED_DEFAULT_PASSWORD da API local")
    ap.add_argument("--analista", default="analista@onloc.com.br")
    ap.add_argument("--gestor", default="gestor@onloc.com.br")
    ap.add_argument("--json", help="salva o resultado também neste arquivo JSON")
    args = ap.parse_args()

    host = urlparse(args.base_url).hostname
    if host not in HOSTS_LOCAIS:
        sys.exit(f"Recusado: {host} não é local. O DAST deste projeto roda só contra a API local.")
    if not args.senha:
        sys.exit("Informe a senha dos usuários de seed: --senha \"<SEED_DEFAULT_PASSWORD>\" (ou DAST_SENHA).")

    d = Dast(args.base_url, args.senha, args.analista, args.gestor)
    d.rodar()
    passou, total = d.relatorio()
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"base_url": args.base_url, "aprovadas": passou, "total": total,
                       "verificacoes": [{"categoria": c, "descricao": de, "passou": p, "detalhe": dt}
                                        for c, de, p, dt in d.resultados]}, f, ensure_ascii=False, indent=2)
    sys.exit(0 if passou == total else 1)


if __name__ == "__main__":
    main()
