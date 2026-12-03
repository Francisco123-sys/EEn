# Publicar o FINANCE PRO na Vercel

Precisa de contas gratuitas no GitHub, na Neon (base de dados) e na Vercel. O plano Hobby da Vercel é só
para uso não comercial; para uma empresa real é preciso o plano Pro.

## 1. Base de dados (Neon)

1. Em https://console.neon.tech crie um projecto (região na Europa).
2. Em **Connect**, copie a ligação com **Connection pooling** ligado (o endereço contém `-pooler`).

Essa ligação é uma palavra-passe: não a escreva em ficheiros do projecto nem a partilhe.

## 2. Preparar a base de dados (no seu computador, PowerShell)

```powershell
cd C:\Users\NARUTOHACKEA\finance-pro
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

$env:DATABASE_URL = Read-Host "Cole a ligacao da Neon"
flask --app run setup-db
flask --app run create-admin      # o seu administrador
flask --app run seed-demo         # empresa ficticia para a apresentacao (pode demorar alguns minutos)
Remove-Item Env:DATABASE_URL
```

Anote a palavra-passe que o `seed-demo` mostra: é a dos utilizadores de demonstração e só aparece uma vez.

## 3. Enviar para o GitHub (repositório privado)

```powershell
git init -b main
git add .
git status        # confirme que NAO aparecem .env, instance/ nem ficheiros .db
git commit -m "FINANCE PRO"
gh repo create finance-pro --private --source . --push
```

Sem o `gh`, crie um repositório privado em github.com e siga as instruções de «push an existing repository».

## 4. Vercel

1. https://vercel.com → **Add New → Project** → importe `finance-pro`. Deixe o *Framework Preset* em **Other**.
2. Em **Environment Variables** acrescente:

| Nome | Valor |
|---|---|
| `SECRET_KEY` | resultado de `python -c "import secrets; print(secrets.token_hex(32))"` |
| `DATABASE_URL` | a ligação *pooled* da Neon |
| `CRON_SECRET` | outro valor gerado com o mesmo comando |

3. **Deploy**.

## 5. Confirmar

- `https://<o-seu-projecto>.vercel.app/health` deve responder `{"status":"ok","database":"ok"}`.
- Inicie sessão com o administrador e active a autenticação de dois factores no perfil.

## Opcional

- **Anexar documentos:** bucket no Cloudflare R2 ou AWS S3 e variáveis `S3_BUCKET`, `S3_ENDPOINT_URL`,
  `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`. Sem isto, o carregamento de ficheiros é recusado.
- **Recuperar palavra-passe por email:** `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM`
  e `APP_BASE_URL` (o endereço público).

## Problemas comuns

| Sintoma | Causa provável |
|---|---|
| Erro 500 em todas as páginas | Falta `SECRET_KEY` ou `DATABASE_URL`. Veja **Logs** na Vercel e volte a publicar depois de corrigir. |
| `/health` devolve `database: unavailable` | Ligação da Neon errada ou incompleta (precisa de `sslmode=require`). |
| Erro sobre tabela ou coluna inexistente | Falta o passo 2 (`setup-db`) nessa base de dados. |
| Início de sessão volta sempre ao formulário | Use o endereço `https://`, não `http://`. |

## Actualizações

Cada `git push` publica de novo. Se a actualização mudar a base de dados, repita `flask --app run setup-db`
com a ligação da Neon antes de usar.
