# Payroll

HR Operations prepares payroll through the native HRMS documents. A Payroll Entry created here has
`st_managed = 1` and changes only through this package, never directly in Desk or through REST.

| File | Purpose |
| --- | --- |
| `access.py` | Roles and User Permissions of every payroll endpoint |
| `period.py` | The one rule for payroll periods |
| `eligibility.py` | Who is payable, and the snapshot that confirms it |
| `drafts.py` | Calculates and stores draft salary slips, detects changed amounts |
| `jobs.py` | Runs `drafts.generate` in a background worker for expensive runs |
| `reconcile.py` | Status, totals and issues, always read from the documents |
| `extensions.py`, `guards.py` | Controller extensions and document events (see `hooks.py`) |
| `lock.py` | One payroll operation per company at a time |

## Amounts

There is one reviewed amount: the figures stored on the Salary Slip.

HRMS calculates the slip, with every loan instalment due by the end of the period, in a transaction
that is always rolled back. The finished slip is then stored as calculated. No loan demand, interest,
ledger entry or repayment is saved while drafting.

| Figure | Meaning |
| --- | --- |
| `Salary Slip.gross_pay` | Earnings |
| `Salary Slip.total_deduction` | Deductions without loans. HRMS keeps loans apart. |
| `Salary Slip.total_loan_repayment` | Sum of the `loans` table: instalments due by the period end, and penalties for overdue days up to the day of calculation |
| `Salary Slip.st_projected_loan` | Copy of `total_loan_repayment` at the time of drafting, kept for comparison after submission |
| `Salary Slip.net_pay` | `gross_pay - total_deduction - total_loan_repayment` |
| Deductions in the review, the dashboard and the salary slip list | `total_deduction + total_loan_repayment` |
| Printed salary slip | The stored fields. HRMS prints loans in their own section, so its "Total Deduction" is without loans. |
| Totals in the review and the dashboard | Sum over all slips except those on hold (negative net pay), which are counted separately |

Precision is that of the `net_pay` field for the company currency (System Settings). Rounding is done by
HRMS with the configured method. The app only adds amounts that are already rounded.

Drafts are provisional. Two things change them without anybody editing a record: a loan instalment that
stays unpaid earns a penalty every day, and a draft for a coming month knows nothing about that month yet.
Penalties for days that have not passed are never included.

## Confirmations

1. **Eligibility snapshot** (`eligibility.snapshot_of`): company, period, who is included, with which
   assignment, who is excluded, and which slips exist. Required to prepare drafts.
2. **Calculation snapshot** (`reconcile.calculation_snapshot`): the amounts of every slip as reviewed.
   Official submission must receive the value the reviewer saw.
3. **`drafts.changed_amounts(payroll_entry)`**: calculates every draft again and lists the differences.
   It compares results, so it covers structure, assignment, attendance, leave, incentives, additional
   salary, loan demands, repayments and penalties, and payroll settings alike. Official submission must
   refuse a run with differences until it was reviewed again.

The second and third are ready but not enforced yet, because official submission is switched off.

## Access

Roles decide the action, User Permissions decide the records.

| Action | HR User | Payroll Manager | HR Manager | Accounts Manager | System Manager |
| --- | --- | --- | --- | --- | --- |
| See payroll, totals and salary slips | yes | yes | yes | yes | yes |
| Prepare the main payroll | yes | yes | yes | no | yes |
| Prepare a supplementary payroll | no | yes | yes | no | yes |
| See employee loans | no | yes | yes | yes | yes |
| Submit officially (switched off) | no | no | yes | no | yes |

- User Permissions follow the native rule: one that is limited to a document type ("Applicable For")
  restricts that type only. An operation needs the company for every document type it uses.
- Company payroll shows the pay of everybody. A user who is limited to certain employees or departments
  is refused, instead of being shown totals that include people they may not see.
- The app grants no permission on Loan. Loans are read through endpoints that return only employee loans,
  only the fields on the screen. While a slip is calculated, Lending needs read access to the loan: it is
  shared with the session user inside the transaction that is rolled back, so nobody ever gains it.
- Creating and disbursing loans are not payroll actions. `access.require_lending` asks for the native
  create and submit permission on Loan and Loan Disbursement, and the documents are saved with the
  permissions of the session user. HRMS also needs read access to the employee. In practice that is the
  Loan Manager role together with HR User or HR Manager. Creating and disbursing in one step saves both
  documents or none.

## Background runs

`jobs.needed` estimates the time from the number of employees and loans. Longer runs go to the `long`
queue, so a worker for that queue must be running. The worker checks the user, roles, User Permissions,
snapshot and lock again. All drafts are saved in one transaction at the end: a failed or killed job has
saved nothing and can be started again.

## Tests

    bench --site <disposable site> run-tests --module st_automation.tests.test_payroll_integration

Also `test_payroll_access`, `test_payroll_loans` and `test_payroll_review`. They delete payroll data of two
test companies and run only when the site configuration has `"st_payroll_disposable_site": 1`.
