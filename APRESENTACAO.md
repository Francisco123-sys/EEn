# FINANCE PRO — guião de apresentação (cerca de 12 minutos)

## Antes de começar
- Abra a aplicação 5 minutos antes (o primeiro pedido na Vercel é mais lento).
- Tenha duas janelas: uma com `contabilista@demo.financepro.local`, outra (anónima) com
  `director@demo.financepro.local`. A palavra-passe é a mostrada pelo `seed-demo`.
- Diga logo que a empresa e os números são fictícios.

## 1. O problema (1 min)
Lojas e pequenas empresas controlam vendas, stock, despesas e impostos em folhas separadas, e os números
não batem certo. O FINANCE PRO junta tudo e gera a contabilidade a partir das operações.

## 2. Dashboard (1 min)
Indicadores, gráficos, botões de período (Hoje, Semana, Mês…) e modo escuro.

## 3. Uma venda do princípio ao fim (3 min) — o momento principal
1. **Facturação → Novo documento**: escolha um cliente e um produto; os totais aparecem sozinhos. **Emitir**.
2. Abra o **lançamento** ligado à factura: débitos iguais aos créditos, incluindo o custo da mercadoria.
3. **Produtos**: a quantidade baixou automaticamente.
4. Volte à factura e **registe um recebimento parcial**.

## 4. Uma compra com aprovação (2 min)
1. Como contabilista: **Stock → Nova compra → Gravar e submeter**.
2. Como director: abra a despesa e **Aprovar**. O stock só entra agora.
   (Compras acima do limite configurado pedem um segundo aprovador.)

## 5. Relatórios (2 min)
Balanço, demonstração de resultados e balancete. Exporte um em PDF e outro em Excel.

## 6. Gestão (1 min)
Salários e adiantamentos, empréstimos com plano de prestações, despesas recorrentes, activos fixos.

## 7. Segurança e controlo (1 min)
Perfis e permissões, quem regista não aprova, registo de actividades, dois factores, dados isolados por
empresa, cópia de segurança.

## 8. Fecho (1 min)
Pergunte no **Assistente**: «Quais clientes têm pagamentos em atraso?» e termine com os próximos passos.

## Respostas honestas a perguntas prováveis
- **«Submete declarações à Autoridade Tributária?»** Não. Calcula e organiza; a submissão é feita à parte.
- **«A facturação é certificada?»** Não é software certificado pela Autoridade Tributária.
- **«As taxas de imposto estão correctas?»** São configuráveis e as de exemplo estão marcadas como não
  validadas; um contabilista tem de as confirmar.
- **«Tem inteligência artificial?»** O assistente responde por regras sobre os dados da empresa; não é IA
  generativa.
- **«Converte moedas?»** Escolhe-se a moeda da empresa, mas não há conversão cambial automática.
- **«Liga-se ao banco ou ao M-Pesa?»** Não. Os movimentos são registados à mão ou importados por CSV.

## Plano B
Leve capturas de ecrã e a aplicação a correr no portátil (`flask --app run run`), caso falte Internet.
O aspecto usa ficheiros de CDN, por isso sem Internet a versão local aparece sem estilos: as capturas são
a alternativa segura.
