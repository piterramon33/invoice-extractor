# Evaluation

Fictional invoices, seed 2026, rules only (no model).

| | Development layouts | Held-out layouts |
|---|---:|---:|
| Invoices | 48 | 32 |
| Could be approved without a person | 36 | 24 |
| Were approved without a person | 36 | 12 |
| **Approved with an error in them** | **0** | **0** |
| Wrong or unreadable invoices sent to review | 12 of 12 | 8 of 8 |

## Accuracy per field (invoices with a text layer)

| Field | Development | Held-out |
|---|---:|---:|
| vendor_name | 100% | 100% |
| vendor_tax_id | 100% | 50% |
| customer_name | 100% | 50% |
| invoice_number | 100% | 53% |
| invoice_date | 100% | 50% |
| due_date | 100% | 50% |
| currency | 100% | 100% |
| subtotal | 100% | 50% |
| discount | 100% | 87% |
| tax_amount | 100% | 100% |
| total | 100% | 100% |
| line items, all exact | 100% | 50% |

## Planted reading errors

One error put into correct data, to see whether the checks notice.

| Error | Caught |
|---|---:|
| digit in a line amount | 55 of 55 |
| digit in a quantity | 55 of 55 |
| digit in the total | 55 of 55 |
| line dropped | 55 of 55 |
| tax missed | 55 of 55 |
| thousands read as decimals | 55 of 55 |
| digit in the invoice number | 0 of 55 |
| digit in the invoice date | 0 of 55 |

False alarms on the same data without errors: 0.
Time per invoice: 13.3 ms median, 2098.7 ms worst.
