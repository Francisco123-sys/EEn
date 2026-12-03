"""Catálogo de permissões e perfis por omissão.

Os perfis de sistema podem ser ajustados pelo Super Administrador na interface. `sync_roles` cria o que falta;
quando uma permissão é nova, é acrescentada aos perfis de sistema que a incluem por omissão (sem apagar
personalizações). Com `reset=True` repõe as permissões por omissão.
"""
from app.extensions import db
from app.models import Permission, Role

PERMISSIONS = {
    # código: (módulo, descrição)
    "dashboard.view": ("Dashboard", "Consultar o dashboard"),
    "accounting.view": ("Contabilidade", "Consultar plano de contas, lançamentos e razões"),
    "accounting.create": ("Contabilidade", "Criar e editar lançamentos em rascunho"),
    "accounting.approve": ("Contabilidade", "Aprovar lançamentos, despesas e folhas salariais"),
    "accounting.post": ("Contabilidade", "Contabilizar lançamentos aprovados"),
    "accounting.reverse": ("Contabilidade", "Estornar lançamentos e anular documentos"),
    "accounting.accounts": ("Contabilidade", "Gerir o plano de contas"),
    "accounting.periods": ("Contabilidade", "Encerrar e reabrir períodos e exercícios"),
    "finance.view": ("Finanças", "Consultar clientes, fornecedores, facturas, despesas e pagamentos"),
    "finance.manage": ("Finanças", "Registar clientes, fornecedores, facturas, despesas, receitas e pagamentos"),
    "treasury.view": ("Tesouraria", "Consultar contas, movimentos e reconciliações"),
    "treasury.manage": ("Tesouraria", "Transferências, importação de extractos, reconciliação e fecho de caixa"),
    "tax.view": ("Fiscal", "Consultar impostos e obrigações fiscais"),
    "tax.manage": ("Fiscal", "Configurar impostos, apurar IVA e registar pagamentos"),
    "stock.view": ("Stock", "Consultar produtos, movimentos e valor do stock"),
    "stock.manage": ("Stock", "Gerir produtos, compras de mercadorias e acertos de inventário"),
    "payroll.view": ("Salários", "Consultar colaboradores e folhas salariais"),
    "payroll.manage": ("Salários", "Gerir colaboradores e processar salários"),
    "assets.view": ("Activos", "Consultar activos fixos"),
    "assets.manage": ("Activos", "Gerir activos e calcular depreciações"),
    "budget.view": ("Orçamento", "Consultar orçamentos e execução"),
    "budget.manage": ("Orçamento", "Criar e aprovar orçamentos"),
    "documents.view": ("Documentos", "Consultar documentos"),
    "documents.manage": ("Documentos", "Carregar e versionar documentos"),
    "reports.view": ("Relatórios", "Consultar demonstrações financeiras e exportar relatórios"),
    "risks.view": ("Riscos", "Consultar a matriz de riscos e controlos internos"),
    "risks.manage": ("Riscos", "Criar e actualizar riscos e controlos internos"),
    "audit.view": ("Auditoria", "Consultar auditorias, constatações e relatórios"),
    "audit.manage": ("Auditoria", "Planear auditorias, papéis de trabalho, constatações e evidências"),
    "audit.opinion": ("Auditoria", "Auditor autorizado: rever/aprovar papéis, pareceres e encerrar constatações"),
    "audit.respond": ("Auditoria", "Registar resposta da gestão e implementação de acções correctivas"),
    "irregularities.view": ("Auditoria", "Consultar irregularidades detectadas"),
    "irregularities.manage": ("Auditoria", "Executar a detecção e analisar irregularidades"),
    "admin.companies": ("Administração", "Gerir empresas"),
    "admin.users": ("Administração", "Gerir utilizadores"),
    "admin.roles": ("Administração", "Gerir perfis e permissões"),
    "admin.logs": ("Administração", "Consultar o registo de actividades"),
    "admin.settings": ("Administração", "Configurações da empresa (contas do sistema, limites, pesos)"),
}

VIEW_ALL = ["stock.view", "finance.view", "treasury.view", "tax.view", "payroll.view", "assets.view", "budget.view",
            "documents.view", "reports.view", "risks.view", "irregularities.view"]

ROLES = {
    "superadmin": ("Super Administrador", "Acesso total; gere empresas, utilizadores e configurações.", list(PERMISSIONS)),
    "contabilista": ("Contabilista", "Regista operações e lançamentos; prepara demonstrações.", [
        "dashboard.view", "accounting.view", "accounting.create", "accounting.post", "accounting.reverse",
        "accounting.accounts", "accounting.periods", "finance.manage", "stock.manage", "treasury.manage",
        "tax.manage", "payroll.manage", "assets.manage", "budget.manage", "documents.manage", "audit.view", "audit.respond",
        "admin.settings", *VIEW_ALL,
    ]),
    "auditor_interno": ("Auditor Interno", "Consulta informação, avalia controlos e gere riscos e auditorias. "
                        "Sem alteração de lançamentos.", [
        "dashboard.view", "accounting.view", "risks.manage", "admin.logs", "audit.view", "audit.manage",
        "audit.opinion", "irregularities.manage", *VIEW_ALL,
    ]),
    "auditor_externo": ("Auditor Externo", "Consulta documentos e demonstrações autorizados; regista conclusões e "
                        "pareceres. Sem alteração de lançamentos.", [
        "dashboard.view", "accounting.view", "audit.view", "audit.manage", "audit.opinion", *VIEW_ALL,
    ]),
    "director": ("Director / Gestor", "Acompanha indicadores, aprova despesas e responde a auditorias.", [
        "dashboard.view", "accounting.view", "accounting.approve", "budget.manage", "audit.view", "audit.respond",
        *VIEW_ALL,
    ]),
    "funcionario": ("Funcionário", "Regista vendas, recebimentos e despesas e consulta o stock. Não aprova.", [
        "dashboard.view", "finance.view", "finance.manage", "stock.view", "documents.view", "documents.manage",
    ]),
}

# Permissões que um auditor nunca pode ter (segregação de funções).
AUDITOR_FORBIDDEN = {"accounting.create", "accounting.approve", "accounting.post", "accounting.reverse",
                     "accounting.accounts", "accounting.periods", "finance.manage", "stock.manage", "treasury.manage",
                     "tax.manage", "payroll.manage", "assets.manage", "budget.manage", "audit.respond"}


def sync_roles(reset=False):
    perms, new_codes = {}, set()
    for code, (module, desc) in PERMISSIONS.items():
        p = Permission.query.filter_by(code=code).first()
        if p is None:
            p = Permission(code=code, module=module, description=desc)
            db.session.add(p)
            new_codes.add(code)
        else:
            p.module, p.description = module, desc
        perms[code] = p
    for code, (name, desc, codes) in ROLES.items():
        role = Role.query.filter_by(code=code).first()
        if role is None:
            role = Role(code=code, name=name, description=desc, is_system=True)
            db.session.add(role)
            role.permissions = [perms[c] for c in codes]
        elif reset:
            role.permissions = [perms[c] for c in codes]
        else:
            for c in codes:
                if c in new_codes and perms[c] not in role.permissions:
                    role.permissions.append(perms[c])
    db.session.commit()
