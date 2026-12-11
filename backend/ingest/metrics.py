import logging

log = logging.getLogger(__name__)

# Keys are Ind-AS taxonomy element local names. Namespaces are ignored.
METRICS: dict[str, str] = {
    "RevenueFromOperations": "revenue_from_operations",
    "OtherIncome": "other_income",
    "Income": "total_income",
    "Expenses": "total_expenses",
    "CostOfMaterialsConsumed": "cost_of_materials_consumed",
    "PurchasesOfStockInTrade": "purchases_of_stock_in_trade",
    "ChangesInInventoriesOfFinishedGoodsWorkInProgressAndStockInTrade": (
        "changes_in_inventories"
    ),
    "EmployeeBenefitsExpense": "employee_benefits_expense",
    "FinanceCosts": "finance_costs",
    "DepreciationDepreciationAndAmortisationExpense": "depreciation_and_amortisation",
    "OtherExpenses": "other_expenses",
    "ExceptionalItemsBeforeTax": "exceptional_items",
    "ProfitLossBeforeTax": "profit_before_tax",
    "TaxExpense": "tax_expense",
    "CurrentTax": "current_tax",
    "DeferredTax": "deferred_tax",
    "ProfitLossForPeriod": "profit_after_tax",
    "ProfitLoss": "profit_after_tax",
    "OtherComprehensiveIncome": "other_comprehensive_income",
    "ComprehensiveIncome": "total_comprehensive_income",
    "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations": "basic_eps",
    "DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations": "diluted_eps",
    "BasicEarningsLossPerShareFromContinuingOperations": (
        "basic_eps_continuing_operations"
    ),
    "DilutedEarningsLossPerShareFromContinuingOperations": (
        "diluted_eps_continuing_operations"
    ),
    "BasicEarningsLossPerShare": "basic_eps",
    "DilutedEarningsLossPerShare": "diluted_eps",
    "ShareCapital": "share_capital",
    "OtherEquity": "other_equity",
    "Equity": "equity",
    "BorrowingsCurrent": "borrowings_current",
    "BorrowingsNoncurrent": "borrowings_non_current",
    "Assets": "total_assets",
    "Liabilities": "total_liabilities",
    "CurrentAssets": "current_assets",
    "NoncurrentAssets": "non_current_assets",
    "PropertyPlantAndEquipment": "property_plant_and_equipment",
    "Goodwill": "goodwill",
    "IntangibleAssetsOtherThanGoodwill": "intangible_assets",
    "Inventories": "inventories",
    "TradeReceivablesCurrent": "trade_receivables",
    "CashAndCashEquivalents": "cash_and_cash_equivalents",
    "TradePayablesCurrent": "trade_payables",
    "NetCashFlowsFromUsedInOperatingActivities": "cash_from_operations",
    "NetCashFlowsFromUsedInInvestingActivities": "cash_from_investing",
    "NetCashFlowsFromUsedInFinancingActivities": "cash_from_financing",
}


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def metric_for_tag(tag: str) -> str | None:
    metric = METRICS.get(local_name(tag))
    if metric is None:
        log.warning("unmapped XBRL tag: %s", tag)
    return metric
