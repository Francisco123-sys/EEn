# FINANCE PRO — Sistema Integrado de Gestão Contabilística e Auditoria

Plataforma web (Flask + PostgreSQL/Neon) para contabilidade por partidas dobradas, finanças, fiscalidade, salários,
património, orçamento, controlo interno e auditoria. Configurada para Moçambique (MZN, NUIT, Africa/Maputo, PT-MZ).

> **Antes de uso real:** o plano de contas base, as taxas e escalões fiscais (carregados como **NÃO VALIDADOS**)
> e os prazos fiscais têm de ser validados por um contabilista certificado. A facturação não é software
> certificado pela Autoridade Tributária. O sistema não emite pareceres de auditoria nem declarações fiscais
> por si: fornece modelos e cálculos que profissionais habilitados revêem e aprovam.

## Módulos

| Área | O que faz |
|---|---|
| **Segurança** | Palavras-passe com hash, política de palavra-passe, CSRF, limitação de tentativas, 2FA (TOTP), expiração de sessão, cookies seguros, CSP, validação de ficheiros por assinatura, protecção contra injecção de fórmulas em CSV. |
| **Permissões** | 38 permissões e 6 perfis (Super Administrador, Contabilista, Director/Gestor, Funcionário, Auditor Interno, Auditor Externo), editáveis. Auditores nunca podem receber permissões de alteração financeira. |
| **Multi-empresa** | Todos os dados isolados por empresa (testado em cada módulo). |
| **Audit trail** | Só de inserção (ORM + trigger PostgreSQL), com valores anteriores/novos, utilizador, IP e resultado. |
| **Contabilidade** | Plano de contas hierárquico, lançamentos compostos, fluxo Rascunho → Pendente → Aprovado → Contabilizado → Estornado, diário, razão, balancete, encerramento mensal e anual. Cada operação dos módulos gera **um único** lançamento ligado à origem (restrição única), sem duplicados. |
| **Clientes e fornecedores** | Cadastro com NUIT, limite de crédito, extracto de conta corrente, antiguidade de saldos. |
| **Facturação** | Facturas, proformas (convertíveis), notas de crédito e de débito, descontos, IVA, numeração sequencial por série e ano, pagamentos parciais, anulação por procedimento autorizado, PDF. |
| **Despesas** | Compras e despesas operacionais com aprovação em 1 ou 2 níveis (limite configurável), segregação de funções, aviso orçamental, comprovativos anexos. |
| **Receitas** | Recebimentos sem factura (vendas a dinheiro, M-Pesa, outros rendimentos). |
| **Tesouraria** | Contas bancárias, caixas e carteiras móveis; transferências, depósitos e levantamentos; importação de extractos CSV com deduplicação; reconciliação automática e manual; fecho diário de caixa; previsão de fluxo de caixa a 13 semanas. Sem integrações financeiras simuladas: M-Pesa/e-Mola/bancos são registo manual ou CSV. |
| **Fiscal** | Impostos configuráveis com vigência, taxa ou escalões progressivos, validação profissional registada; apuramento mensal de IVA; obrigações (IVA, IRPS, INSS, manuais), calendário e pagamentos. |
| **Stock** | Produtos com SKU e código de barras, custo médio ponderado, compras que dão entrada após aprovação, vendas que dão saída e lançam o custo das mercadorias, devoluções por nota de crédito, danos, contagem física, alertas de stock mínimo, conferência com a conta 26. |
| **Compromissos** | Despesas recorrentes, adiantamentos salariais recuperados na folha, empréstimos com plano de prestações, devoluções a fornecedor, cópia de segurança dos dados da empresa. |
| **Assistente** | Perguntas em português sobre os dados da empresa (resultado, despesas, atrasos, duplicações, valores fora do padrão). Por regras, sem IA generativa; só leitura. |
| **Salários** | Colaboradores, contratos, horas extra, faltas, descontos, INSS, IRPS; folha mensal com aprovação por outra pessoa, contabilização, obrigações fiscais, pagamento, recibos PDF, custos por departamento. |
| **Activos fixos** | Linha recta ou quotas degressivas, valor residual, quadro de depreciação, cálculo mensal com recuperação de meses em falta. |
| **Orçamento** | Orçamentos anuais por conta e centro de custos, aprovação, execução (pro-rata, desvios, previsão de fecho), alertas. |
| **Demonstrações** | Balanço, demonstração de resultados, fluxos de caixa (método directo), alterações no capital próprio, relatórios de receitas e despesas — com período homólogo; exportação PDF/Excel/CSV. |
| **Auditoria** | Planeamento, programas e procedimentos, papéis de trabalho com versões e revisão por supervisor, constatações com ciclo de 7 estados (encerramento só por auditor autorizado com verificação registada), evidências, acções de seguimento, relatório completo com 4 modelos de parecer e aprovação pelo auditor. |
| **Irregularidades** | 14 regras (duplicados, falta de comprovativos, desequilíbrios, não reconciliados, excesso orçamental, pagamentos sem aprovação, períodos reabertos, impostos vencidos, diferenças de saldo, valores atípicos, procedimentos, documentos em falta, segregação de funções) — sempre apresentadas como **indícios**. |
| **Riscos e controlos** | Matriz 5×5 (inerente e residual), controlos internos com eficácia. |
| **Saúde financeira** | Pontuação 0–100 com metodologia, pesos configuráveis, fontes e limitações; «Dados insuficientes» quando aplicável; histórico de 6 meses. |
| **Documentos** | Carregamento validado, categorias, metadados, versões, pré-visualização, associação a qualquer operação; armazenamento persistente (R2/S3). |
| **Notificações** | Centro de notificações com estado de leitura e ligação ao registo; verificação diária (cron). |
| **Interface** | Dashboard com 15 indicadores e 10 gráficos, pesquisa global (Ctrl+K), modo claro/escuro, responsivo. |

## Instalação local

```bash
git clone <url-do-repositorio> finance-pro && cd finance-pro
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
copy .env.example .env            # Linux/macOS: cp .env.example .env
```

Defina `SECRET_KEY` em `.env`. Sem `DATABASE_URL` é usada SQLite em `instance/` (só desenvolvimento).

```bash
flask setup-db            # tabelas, perfis e contas base (repetir após actualizações)
flask create-admin        # Super Administrador inicial
flask seed-demo           # (opcional) empresa DEMONSTRATIVA com dados fictícios
flask run
```

O `seed-demo` imprime a palavra-passe aleatória dos 5 utilizadores demo (contabilista, dois directores,
auditor interno, auditor externo). Os dados demo são gerados através dos próprios módulos (facturas,
despesas, salários, IVA, depreciações, reconciliação, auditoria), por isso os relatórios são coerentes.

Outros comandos: `flask run-checks` (irregularidades + notificações, agendar diariamente),
`flask sync-chart` (acrescenta contas base em falta), `flask init-roles --reset`.

### Testes

```bash
pytest -q
```

76 testes: compromissos, stock (custo médio, devoluções, anulações, inventário), recuperação de palavra-passe, assistente, autenticação, 2FA, bloqueio, permissões de todos os perfis em todas as páginas, isolamento entre
empresas, partidas dobradas, estornos, períodos, facturação (totais, IVA, NC, pagamentos parciais, anulação),
aprovação em 2 níveis, tesouraria (importação, reconciliação, fecho de caixa), IVA, IRPS progressivo,
salários, depreciações, orçamento, demonstrações, encerramento/reabertura do exercício, irregularidades,
saúde financeira, documentos (validação, versões, isolamento), ciclo das constatações, revisão de papéis,
aprovação de pareceres, exportações PDF/XLSX/CSV.

## Neon

1. Crie o projecto em https://console.neon.tech e copie a connection string (`postgresql://…?sslmode=require`).
2. Defina-a em `DATABASE_URL` (no `.env` ou no Render). **Nunca no código.**
3. `flask db upgrade` — cria também o trigger que torna `audit_logs` inalterável.

Valores monetários: `NUMERIC(18,2)` e `Decimal` em todo o código.

## Publicação no Render

1. Envie para o GitHub (`.env`, `instance/` e bases locais estão no `.gitignore`).
2. Render → **New → Blueprint** → seleccione o repositório (`render.yaml`: serviço web + cron diário; ambos em planos pagos).
3. Preencha `DATABASE_URL` (Neon) no serviço web e no cron; `SECRET_KEY` é gerada.
4. **Documentos:** crie um bucket no Cloudflare R2 (ou AWS S3) e preencha `S3_BUCKET`, `S3_ENDPOINT_URL`,
   `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`. Sem isto, os carregamentos são recusados em produção (o disco
   do Render é apagado em cada deploy). Alternativa: Render Disk e `DOCUMENTS_DIR`.
5. O arranque executa migrações, perfis e contas base. Health check: `/health`.
6. Crie o administrador no *Shell*: `flask --app run create-admin`, e active o 2FA.

**Backups:** Neon point-in-time restore + `pg_dump` periódico para armazenamento externo, com testes de reposição.

## Publicação na Vercel

A Vercel não tem disco persistente: a base de dados (Neon) é obrigatória e os documentos exigem R2/S3.

1. Envie o projecto para o GitHub e importe-o em Vercel → **Add New → Project** (`vercel.json` já está configurado).
2. Variáveis de ambiente: `SECRET_KEY` (aleatória, longa), `DATABASE_URL` (ligação **pooled** da Neon),
   `CRON_SECRET` (aleatória) e, para documentos, `S3_*`. Para recuperar palavras-passe: `SMTP_*`, `MAIL_FROM`
   e `APP_BASE_URL`.
3. **As migrações não correm sozinhas na Vercel.** No seu computador, antes do primeiro acesso e após cada
   actualização com alterações à base de dados (PowerShell):

   ```powershell
   $env:DATABASE_URL = "<ligação da Neon>"
   flask --app run setup-db
   flask --app run create-admin
   Remove-Item Env:DATABASE_URL
   ```
4. Limites: carregamentos até 3 MB; cada pedido até 60 s. A verificação diária corre pelo Vercel Cron.

Use uma só base de dados por ambiente. Pode publicar no Render ou na Vercel; as duas a apontar à mesma base
funcionam, mas as actualizações do esquema têm de ser feitas em conjunto.

## Por fazer face ao caderno FINANCE PRO

- Conversão cambial entre moedas.
- Assistente com IA generativa e sugestão de classificações contabilísticas.
- Reposição automática a partir da cópia de segurança (a exportação existe; a base repõe-se pela Neon).
- Reembolso de compras já pagas; anulação de empréstimos, adiantamentos e devoluções (corrigir por lançamento
  não é possível nos registos de origem).

Guias: [publicar na Vercel](DEPLOY_VERCEL.md) · [apresentação](APRESENTACAO.md)

## Limitações conhecidas

- O custo médio segue a ordem de registo dos movimentos, não a data dos documentos.
- Publicação na Vercel e no Render ainda não experimentada em produção.
- Migrações e trigger testados em SQLite; executar `flask db upgrade` numa *branch* da Neon antes de produção.
- Moedas alternativas (USD/EUR/ZAR) existem no cadastro, mas não há conversão cambial automática.
- Não há integração automática com bancos, M-Pesa, e-Mola nem com a Autoridade Tributária.
- Escalões de IRPS de referência são **ilustrativos**; substituir pela tabela de retenção oficial.
