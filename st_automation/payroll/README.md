# Payroll

HR Operations prepares payroll through the native HRMS documents. A Payroll Entry created here has
`st_managed = 1` and changes only through this package, never directly in Desk or through REST.

| File | Purpose |
| --- | --- |
| `access.py` | Roles and User Permissions of every payroll endpoint |
| `period.py` | The one rule for payroll periods |
| `eligibility.py` | Who is payable, and the snapshot that confirms it |
| `drafts.py` | Calculates and stores draft salary slips, detects changed amounts |
| `corrections.py` | Exclude, re-include and recalculate employees of a payroll under review |
| `exclusions.py` | The Payroll Exclusion records and the history of one employee |
| `review.py` | Rows, counts, payable totals and pending list of the review screen |
| `readiness.py` | Who can work with payroll and why not (report Payroll Permission Readiness) |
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
   assignment, who lacks a structure, who was excluded by hand, and which slips exist. Required to
   prepare drafts and for every exclusion, re-inclusion and recalculation.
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
| Exclude and re-include employees | no | yes | yes | no | yes |
| See remarks and exclusion history | no | yes | yes | yes | yes |
| See employee loans | no | yes | yes | yes | yes |
| Submit officially | no | no | yes | no | yes |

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

The report **Payroll Permission Readiness** (System Manager) shows for each payroll user and company which
of these actions work, which User Permission stands in the way, and what an administrator could review.
It asks the same functions as the endpoints, shows no amounts and changes nothing.

## Exclusions

`Payroll Exclusion` holds one record for each time an employee is left out of a company and month: who,
when, why, the original run and slip, and how it ended. An open record (`Excluded` or `Supplementary
Drafted`) has a unique `active_key`, so the database refuses a second one. Records are written by this
package only. Nobody can edit, delete or rename them, including a System Manager.

- **Before drafts**: the employee is skipped by `drafts.generate`. If everybody is excluded, no Payroll
  Entry is made.
- **Draft slip**: the slip is discarded with the native `discard()` and stays as a cancelled record. It
  is in no total, cannot be submitted and does not block a new slip. A draft that was not prepared here,
  and a submitted slip, are refused.
- **Re-inclusion**, until the first slip of the period is submitted: everything is checked again and a new
  slip is calculated. If the original run was made for the employee, the slip goes back into it. Otherwise
  the employee gets a linked run. A cancelled slip is never used again. A result that is still negative is
  stored and held.
- **Recalculation** replaces a draft only if an amount changed.
- **Supplementary payroll**, after every main run is completed: only the selected employees, in a run
  linked to the main one by `st_original_entry`. The exclusion becomes `Supplementary Drafted` and stays
  open. Only official submission may set `Resolved`.

Each change takes the company lock, needs the current snapshot, and is saved completely or not at all.
While a background run is active, changes are refused. A queued run carries its snapshot, so it can never
bring back an employee who was excluded meanwhile. Outside this package, a new Salary Slip for an excluded
employee is refused as well (`exclusions.refuse_excluded`).

**Why the excluded employee stays in the `employees` table of the Payroll Entry.** That table belongs to a
submitted document and says for whom the run was made. HRMS uses it to create slips, to check attendance and to count
employees. Accrual, bank entry and submission read the salary slips of the run, and a cancelled slip is not
among them. HRMS also deletes all linked slips when an entry is cancelled, so
`ManagedPayrollEntry.get_linked_salary_slips` leaves cancelled slips out and the record survives.

Loans, demands, penalties, attendance, assignments, incentives and the ledger are never changed by any of
these actions.

## Loans and the ledger

Lending may deduct an instalment from the salary although the loan was never booked to the ledger, for
example because it was paid out while loan accounting was off. Submitting it would credit an account that
never held the money. The balance of the loan account cannot show this: loans of others are in it too.

`preflight.loan_differences` therefore compares each loan on its own, before the submission and once more
before it is saved. The ledger entries that name the loan (`against_voucher_type` Loan) have to equal the
outstanding principal of Lending, and cover its open interest and penalties. A loan without that proof stops
the submission, and the employee can be excluded until Finance has reviewed it.

A native disbursement is not required. If Finance approved another way, a Journal Entry line in the loan
account with Reference Type "Loan" and the loan as Reference Name proves it. If the opening balance is
already booked as one total, a Journal Entry with two lines in the same account, debit with the loan and
credit without, assigns the part of this loan and leaves the account balance unchanged. Nothing here creates
or suggests amounts for such entries by itself. With `loan_gl_consolidation`, Lending books interest later
and in total, so open interest cannot be proved and the loan is stopped.

Lending always dates the ledger entries of a repayment and a disbursement on the day they are submitted. The
value date, the last day of the payroll period, decides the interest only. A November payroll that is submitted
in December therefore leaves the loan repayments open in Payroll Payable at the end of November and clears them
in December. Submit before the books of the month are closed.

## Payslip emails

The email of a slip and the note that it exists (`email_queue`) are saved in one transaction while the row is
locked. A job that runs late, twice or is killed can therefore never cause a second email. Nothing is
concluded from elapsed time:

| State | Evidence | Can be sent again |
| --- | --- | --- |
| waiting | no email made yet, the job is queued or running | no |
| waiting, job lost | no email made, and the queue does not know the job | yes |
| queued, sent | record in the Email Queue | no |
| failed | the email could not be made, or the mail server refused it | yes, the same Email Queue record |
| unclear | the connection broke while sending, or the record was deleted | no, ask the employee |

## Background runs

`jobs.needed` estimates the time from the number of employees and loans. Longer runs go to the `long`
queue, so a worker for that queue must be running. The worker checks the user, roles, User Permissions,
snapshot and lock again. All drafts are saved in one transaction at the end: a failed or killed job has
saved nothing and can be started again. Without a worker the page says that the run is waiting, and the
waiting run can be cancelled.

## Tests

    bench --site <disposable site> run-tests --module st_automation.tests.test_payroll_integration

Also `test_payroll_access`, `test_payroll_loans`, `test_payroll_lending`, `test_payroll_review`,
`test_payroll_exclusions`, `test_payroll_supplementary` and `test_payroll_submission`. They delete payroll data of two
test companies and run only when the site configuration has `"st_payroll_disposable_site": 1`.

## Discarding old payroll

`corrections.discard_old_payroll` cancels salary slips and Payroll Entries of a month that were made outside
HR Operations and never reached accounting. Submitted slips need an HR Manager or System Manager, and the
loan repayments booked with them are cancelled through Lending. It refuses as a whole when a run has an
accounting entry or a loan has a later repayment. Nothing is deleted.

## Test mode

`st_payroll_test_mode: 1` in the site config lets every past and future month be prepared and submitted.
Without it, submission opens on the first day of the month, and drafts can be made up to next month. The
payroll page shows a warning while it is on. Submissions post real accounting entries, so never set it on
a site that pays real salaries.
