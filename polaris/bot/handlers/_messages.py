"""Hardcoded pt-BR strings used by the upload handlers.

Will be replaced by the i18n layer (feature 42). Keeping all strings together
makes the migration mechanical.
"""

PDF_IMAGE_REJECTED = (
    "Recebi um PDF em formato de imagem. Por favor, envie a versão em texto "
    "ou exporte do app do banco/cartão como PDF de texto."
)

UNKNOWN_FILE = (
    "Não consegui identificar esse arquivo. Esperava planilha de gastos, "
    "fatura de cartão ou extrato bancário."
)

BUDGET_EXCEEDED_TEMPLATE = (
    "Limite mensal de uso da IA atingido. Reset em {next_reset}."
)

CONFIRM_CLASSIFICATION_TEMPLATE = (
    "Identifiquei isso como **{category}**. Confirma para que eu processe?"
)

CONFIRM_PARSE_TEMPLATE = "Identifiquei {summary}. Confirma para que eu salve?"

CANCELED = "Operação cancelada. Você pode reenviar quando quiser."

SESSION_EXPIRED = "Sessão expirou. Por favor reenvie o arquivo."

ALREADY_PROCESSED = "Essa ação já foi processada."

CARD_NOT_FOUND_TEMPLATE = (
    "Identifiquei uma fatura mas não reconheci o cartão (final {last_four}). "
    "Qual desses é o seu cartão?"
)

CARD_AMBIGUOUS_TEMPLATE = (
    "Encontrei mais de um cartão com final {last_four}. Qual desses é o seu?"
)

REGISTER_NEW_CARD_PLACEHOLDER = (
    "Cadastro via chat ainda não implementado; por favor cadastre via CLI: "
    "`polaris cards add <nickname> <last_four> <brand>`."
)

INVOICE_AMBIGUOUS_MATCH_TEMPLATE = (
    "A linha '{description}' R$ {value} pode ser parcela de:"
)

STATEMENT_AMBIGUOUS_MATCH_TEMPLATE = (
    "A transação '{description}' R$ {value} casa com qual gasto fixo?"
)

DELTA_AMBIGUOUS_MATCH_TEMPLATE = (
    "A linha '{description}' R$ {value} é o mesmo template que:"
)

SUMMARY_SPREADSHEET_TEMPLATE = (
    "{created} criados, {updated} atualizados, {disabled} desativados, "
    "{unchanged} sem mudança."
)

SUMMARY_INVOICE_TEMPLATE = (
    "{purchases_created} compras novas, {purchases_matched} compras casadas, "
    "{lines} linhas registradas."
)

SUMMARY_STATEMENT_TEMPLATE = (
    "{created} transações novas, {updated} atualizadas, {duplicates} duplicatas, "
    "{paid} entradas marcadas como pagas."
)
